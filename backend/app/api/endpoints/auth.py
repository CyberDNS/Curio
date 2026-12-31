import asyncio
import logging

import httpx2
from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core import auth_mode
from app.core.auth import (
    check_user_state,
    create_access_token,
    create_token_pair,
    decode_token,
    get_current_user,
)
from app.core.clock import utcnow
from app.core.config import settings
from app.core.database import get_db
from app.core.logging_config import get_client_ip, log_security_event
from app.models.user import User, UserState
from app.services.single_user import reader_to_take_over
from app.services.users import is_admin, is_listed_admin, state_for_new_user

logger = logging.getLogger(__name__)

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

# Decided once at start (app.core.auth_mode); main refuses to start without any
OAUTH_CONFIGURED = auth_mode.current.provider
# The development bypass; never when a provider or single-user mode is set
DEV_MODE_ENABLED = auth_mode.current.dev

# Seconds to wait for the login provider; it can be slow right after a restart
OAUTH_TIMEOUT = 20

# Initialize OAuth only if properly configured
if OAUTH_CONFIGURED:
    oauth = OAuth()
    oauth.register(
        name="oidc",
        client_id=settings.OAUTH_CLIENT_ID,
        client_secret=settings.OAUTH_CLIENT_SECRET,
        server_metadata_url=settings.OAUTH_SERVER_METADATA_URL,
        client_kwargs={"scope": "openid email profile", "timeout": OAUTH_TIMEOUT},
    )


async def preload_provider_metadata(attempts: int = 5, pause: float = 10) -> None:
    """Fetch and cache the provider's metadata, so that the first login need not wait."""
    for attempt in range(1, attempts + 1):
        try:
            await oauth.oidc.load_server_metadata()
            logger.info("Login provider metadata loaded")
            return
        except httpx2.HTTPError as e:
            logger.warning(
                f"Login provider not reachable ({attempt}/{attempts}): {e!r}"
            )
        if attempt < attempts:
            await asyncio.sleep(pause)


def redirect_access_refused(state: str) -> RedirectResponse:
    """Back to the login page, which says why there is no session."""
    reason = "pending" if state == UserState.PENDING else "deactivated"
    response = RedirectResponse(url=f"{settings.CORS_ORIGINS[0]}/login?error={reason}")
    response.delete_cookie(key="auth_token")
    response.delete_cookie(key="refresh_token")
    return response


def redirect_provider_unavailable(error: httpx2.HTTPError) -> RedirectResponse:
    """Send the browser back to the login page, which shows what went wrong."""
    logger.error(f"Login provider not reachable: {error!r}")
    return RedirectResponse(
        url=f"{settings.CORS_ORIGINS[0]}/login?error=provider_unavailable"
    )


@router.get("/login")
@limiter.limit("10/minute")
async def login(request: Request, db: Session = Depends(get_db)):
    """Initiate OAuth2/OIDC login flow."""
    if auth_mode.current.single_user:
        # Nobody signs in: the newspaper is open at the address it was asked from
        return RedirectResponse(url="/")

    if not OAUTH_CONFIGURED and not DEV_MODE_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Authentication not available. OAuth is not configured and DEV_MODE is not enabled.",
        )

    if DEV_MODE_ENABLED:
        # Development mode - create a mock user and return token directly
        logger.warning("⚠️  Using insecure development authentication bypass")

        client_ip = get_client_ip(request)
        log_security_event(
            event_type="auth.login.dev_mode",
            message="Development mode authentication bypass used",
            level=logging.WARNING,
            ip_address=client_ip,
            user_agent=request.headers.get("user-agent"),
            request_method="GET",
            request_path="/api/auth/login",
        )

        # Find or create a dev user
        dev_user = db.query(User).filter(User.email == "dev@localhost").first()
        if not dev_user:
            dev_user = User(
                sub="dev-user-local",
                email="dev@localhost",
                name="Development User",
                picture="",
                preferred_username="dev",
                state=UserState.ACTIVE,
                # The development stack always has an administrator
                is_admin=True,
                last_login=utcnow(),
            )
            db.add(dev_user)
            db.commit()
            db.refresh(dev_user)
            logger.info("Created development user")

            log_security_event(
                event_type="auth.user.created",
                message="Development user account created",
                user_id=str(dev_user.id),
                username=dev_user.email,
                ip_address=client_ip,
                event_category="authentication",
            )
        else:
            dev_user.last_login = utcnow()
            dev_user.is_admin = True
            db.commit()

        # Create token pair
        access_token, refresh_token = create_token_pair(dev_user.id)

        log_security_event(
            event_type="auth.login.success",
            message="User logged in successfully (dev mode)",
            user_id=str(dev_user.id),
            username=dev_user.email,
            ip_address=client_ip,
            user_agent=request.headers.get("user-agent"),
            request_method="GET",
            request_path="/api/auth/login",
            event_category="authentication",
            auth_method="dev_mode",
        )

        # Redirect to frontend with tokens in HttpOnly cookies
        frontend_url = (
            settings.CORS_ORIGINS[0]
            if isinstance(settings.CORS_ORIGINS, list)
            else settings.CORS_ORIGINS
        )
        response = RedirectResponse(url=f"{frontend_url}/")

        # Set cookies with environment-aware security settings
        cookie_kwargs = {
            "httponly": True,  # XSS protection
            "secure": settings.COOKIE_SECURE,  # HTTPS only in production
            "samesite": settings.COOKIE_SAMESITE,  # CSRF protection
            "max_age": 60 * 60,  # 1 hour
        }
        if settings.COOKIE_DOMAIN:
            cookie_kwargs["domain"] = settings.COOKIE_DOMAIN

        response.set_cookie(key="auth_token", value=access_token, **cookie_kwargs)

        # Set refresh token cookie (7 days)
        refresh_cookie_kwargs = cookie_kwargs.copy()
        refresh_cookie_kwargs["max_age"] = 60 * 60 * 24 * 7
        response.set_cookie(
            key="refresh_token", value=refresh_token, **refresh_cookie_kwargs
        )

        return response

    # Production OAuth flow
    redirect_uri = settings.OAUTH_REDIRECT_URI
    try:
        return await oauth.oidc.authorize_redirect(request, redirect_uri)
    except httpx2.HTTPError as e:
        return redirect_provider_unavailable(e)


@router.get("/callback")
@limiter.limit("20/minute")
async def auth_callback(request: Request, db: Session = Depends(get_db)):
    """Handle OAuth2/OIDC callback and create/update user."""
    if not OAUTH_CONFIGURED:
        raise HTTPException(
            status_code=400,
            detail="OAuth not configured. For development, use /login endpoint with DEV_MODE=true",
        )

    try:
        # Get token and user info from OAuth provider
        token = await oauth.oidc.authorize_access_token(request)
        userinfo = token.get("userinfo")

        if not userinfo:
            raise HTTPException(status_code=400, detail="Failed to get user info")

        # Extract user data
        sub = userinfo.get("sub")
        email = userinfo.get("email")
        name = userinfo.get("name", "")
        picture = userinfo.get("picture", "")
        preferred_username = userinfo.get("preferred_username", "")

        if not sub or not email:
            raise HTTPException(
                status_code=400, detail="Missing required user information"
            )

        # The administrator list of the deployment decides, also for existing users
        listed_admin = is_listed_admin(email)

        # Find or create user
        user = db.query(User).filter(User.sub == sub).first()

        client_ip = get_client_ip(request)

        if user:
            # Update existing user
            user.email = email
            user.name = name
            user.picture = picture
            user.preferred_username = preferred_username
            user.is_admin = listed_admin
            if listed_admin and user.state == UserState.PENDING:
                user.state = UserState.ACTIVE
        elif (reader := reader_to_take_over(db)) is not None and (
            listed_admin or not settings.operator_emails
        ):
            # The first administrator after single-user mode keeps its reader
            user = reader
            user.sub = sub
            user.email = email
            user.name = name
            user.picture = picture
            user.preferred_username = preferred_username
            user.is_admin = listed_admin
            user.state = UserState.ACTIVE
            db.flush()
            logger.warning(
                f"{email} took over the reader of single-user mode with all its data"
            )
            log_security_event(
                event_type="auth.user.takeover",
                message="Reader of single-user mode taken over at sign-in",
                level=logging.WARNING,
                user_id=str(user.id),
                username=email,
                ip_address=client_ip,
                user_agent=request.headers.get("user-agent"),
                event_category="authentication",
                listed_admin=listed_admin,
            )
        else:
            # Create new user
            user = User(
                sub=sub,
                email=email,
                name=name,
                picture=picture,
                preferred_username=preferred_username,
                state=state_for_new_user(db, email),
                is_admin=listed_admin,
                last_login=None,
            )
            db.add(user)
            db.flush()
            logger.info(f"New user created: {email} ({user.state})")

            log_security_event(
                event_type="auth.user.created",
                message="New user account created via OAuth",
                user_id=str(user.id),
                username=email,
                ip_address=client_ip,
                user_agent=request.headers.get("user-agent"),
                event_category="authentication",
                auth_provider="oauth",
            )

        if user.state != UserState.ACTIVE:
            db.commit()
            logger.info(f"Sign-in refused, account {user.state}: {email}")
            log_security_event(
                event_type="auth.login.refused",
                message=f"Sign-in refused: account {user.state}",
                user_id=str(user.id),
                username=email,
                ip_address=client_ip,
                user_agent=request.headers.get("user-agent"),
                request_method="GET",
                request_path="/api/auth/callback",
                event_category="authentication",
            )
            return redirect_access_refused(user.state)

        user.last_login = utcnow()
        logger.info(f"User logged in: {email}")
        db.commit()
        db.refresh(user)

        # Create JWT token pair for the user
        access_token, refresh_token = create_token_pair(user.id)

        log_security_event(
            event_type="auth.login.success",
            message="User logged in successfully via OAuth",
            user_id=str(user.id),
            username=user.email,
            ip_address=client_ip,
            user_agent=request.headers.get("user-agent"),
            request_method="GET",
            request_path="/api/auth/callback",
            event_category="authentication",
            auth_method="oauth",
        )

        # Redirect to frontend with tokens in HttpOnly cookies
        frontend_url = (
            settings.CORS_ORIGINS[0]
            if isinstance(settings.CORS_ORIGINS, list)
            else settings.CORS_ORIGINS
        )
        response = RedirectResponse(url=f"{frontend_url}/")

        # Set cookies with environment-aware security settings
        cookie_kwargs = {
            "httponly": True,  # XSS protection
            "secure": settings.COOKIE_SECURE,  # HTTPS only in production
            "samesite": settings.COOKIE_SAMESITE,  # CSRF protection
            "max_age": 60 * 60,  # 1 hour
        }
        if settings.COOKIE_DOMAIN:
            cookie_kwargs["domain"] = settings.COOKIE_DOMAIN

        response.set_cookie(key="auth_token", value=access_token, **cookie_kwargs)

        # Set refresh token cookie (7 days)
        refresh_cookie_kwargs = cookie_kwargs.copy()
        refresh_cookie_kwargs["max_age"] = 60 * 60 * 24 * 7
        response.set_cookie(
            key="refresh_token", value=refresh_token, **refresh_cookie_kwargs
        )

        return response

    except httpx2.HTTPError as e:
        return redirect_provider_unavailable(e)

    except Exception as e:
        logger.error(f"OAuth callback error: {e}")

        log_security_event(
            event_type="auth.login.failure",
            message=f"OAuth authentication failed: {str(e)}",
            level=logging.ERROR,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            request_method="GET",
            request_path="/api/auth/callback",
            event_category="authentication",
            error_type=type(e).__name__,
        )

        raise HTTPException(status_code=400, detail=f"Authentication failed: {str(e)}")


@router.post("/refresh")
@limiter.limit("30/minute")
async def refresh_access_token(request: Request, db: Session = Depends(get_db)):
    """
    Refresh access token using refresh token.

    This endpoint allows clients to get a new access token without re-authenticating.
    The refresh token must be valid and not expired.
    """
    from fastapi.responses import JSONResponse

    logger.debug("Token refresh requested")

    # Log all cookies for debugging (names only, not values)
    cookie_names = list(request.cookies.keys())
    logger.debug(f"Available cookies: {cookie_names}")

    # Get refresh token from cookie
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        logger.warning("Refresh token not found in cookies")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token not found"
        )

    logger.debug(f"Refresh token found, length: {len(refresh_token)}")

    try:
        # Decode and validate refresh token
        payload = decode_token(refresh_token, token_type="refresh")
        user_id_str = payload.get("sub")

        if not user_id_str:
            logger.warning("Refresh token missing 'sub' claim")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
            )

        user_id = int(user_id_str)
        logger.debug(f"Refreshing token for user ID: {user_id}")

        # Verify user still exists and is active
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            logger.warning(f"User {user_id} not found during token refresh")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        check_user_state(user)

        # Create new access token (keep same refresh token)
        new_access_token = create_access_token(data={"sub": user_id})
        logger.info(f"Access token refreshed successfully for user {user.email}")

        log_security_event(
            event_type="auth.token.refreshed",
            message="Access token refreshed successfully",
            user_id=user_id,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            request_method="POST",
            request_path="/api/auth/refresh",
            event_category="authentication",
        )

        # Return new access token with secure cookie settings
        response = JSONResponse(content={"message": "Token refreshed successfully"})
        cookie_kwargs = {
            "httponly": True,
            "secure": settings.COOKIE_SECURE,
            "samesite": settings.COOKIE_SAMESITE,
            "max_age": 60 * 60,  # 1 hour
        }
        if settings.COOKIE_DOMAIN:
            cookie_kwargs["domain"] = settings.COOKIE_DOMAIN

        response.set_cookie(key="auth_token", value=new_access_token, **cookie_kwargs)

        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error refreshing token: {e}")

        log_security_event(
            event_type="auth.token.refresh_failed",
            message=f"Token refresh failed: {str(e)}",
            level=logging.WARNING,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            request_method="POST",
            request_path="/api/auth/refresh",
            event_category="authentication",
            error_type=type(e).__name__,
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )


@router.post("/logout")
async def logout(request: Request):
    """Logout endpoint - clears both auth and refresh tokens."""
    # Try to get user info before clearing tokens
    try:
        auth_token = request.cookies.get("auth_token")
        if auth_token:
            payload = decode_token(auth_token)
            user_id = payload.get("sub")
            log_security_event(
                event_type="auth.logout.success",
                message="User logged out successfully",
                user_id=user_id,
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent"),
                request_method="POST",
                request_path="/api/auth/logout",
                event_category="authentication",
            )
    except Exception:
        # If token is invalid, still proceed with logout
        pass

    response = {"message": "Logged out successfully"}
    from fastapi.responses import JSONResponse

    json_response = JSONResponse(content=response)

    # Delete both cookies
    json_response.delete_cookie(
        key="auth_token",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
    )
    json_response.delete_cookie(
        key="refresh_token",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
    )

    return json_response


@router.get("/me")
async def get_current_user_info(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get current user information."""
    logger.debug(
        f"Get user info for user ID: {current_user.id}, email: {current_user.email}"
    )
    return {
        "id": current_user.id,
        "email": current_user.email,
        "name": current_user.name,
        "picture": current_user.picture,
        "preferred_username": current_user.preferred_username,
        "is_admin": is_admin(db, current_user),
        # One reader without sign-in: no sign-out, no user management
        "single_user": auth_mode.current.single_user,
    }


# Debug endpoint removed for security - use proper logging for debugging authentication issues
# If needed for development, enable DEBUG logging level to see authentication details
