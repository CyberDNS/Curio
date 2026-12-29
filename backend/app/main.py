import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.api.endpoints import (
    actions,
    admin,
    articles,
    auth,
    categories,
    feeds,
    learned,
    newsletters,
    newspapers,
    proxy,
    saved_articles,
    status,
    tags,
)
from app.api.endpoints import settings as settings_endpoints
from app.core.config import settings
from app.core.logging_config import (
    CorrelationIdMiddleware,
    log_security_event,
    setup_security_logging,
)
from app.core.media import MediaFiles
from app.core.version import get_version
from app.services.scheduler import scheduler

# Configure structured JSON logging
security_logger = setup_security_logging()
logger = logging.getLogger(__name__)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Middleware to add security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        # HTTP Strict Transport Security (HSTS)
        if settings.ENABLE_HSTS and settings.is_production:
            hsts_value = f"max-age={settings.HSTS_MAX_AGE}"
            if settings.HSTS_INCLUDE_SUBDOMAINS:
                hsts_value += "; includeSubDomains"
            if settings.HSTS_PRELOAD:
                hsts_value += "; preload"
            response.headers["Strict-Transport-Security"] = hsts_value

        # X-Content-Type-Options: Prevent MIME type sniffing
        response.headers["X-Content-Type-Options"] = "nosniff"

        # X-Frame-Options: Prevent clickjacking
        response.headers["X-Frame-Options"] = "DENY"

        # X-XSS-Protection: Enable browser XSS filter (legacy)
        response.headers["X-XSS-Protection"] = "1; mode=block"

        # Referrer-Policy: Control referrer information
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # Content-Security-Policy: Defense in depth
        # Note: This is a basic policy. Adjust based on your needs.
        # Responses that set a stricter policy themselves (proxied images,
        # media files) keep theirs.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "frame-ancestors 'none';",
        )

        # Permissions-Policy: Restrict browser features
        response.headers["Permissions-Policy"] = (
            "geolocation=(), microphone=(), camera=(), payment=()"
        )

        return response


# Initialize rate limiter
limiter = Limiter(key_func=get_remote_address, default_limits=["100/minute"])


def _load_secret_urls() -> None:
    from app.core.database import SessionLocal
    from app.services.personal_feeds import load_secret_urls

    db = SessionLocal()
    try:
        load_secret_urls(db)
    except Exception as e:
        logger.error(f"Could not load the personal feed addresses to mask: {e!r}")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    # Startup
    logger.info("Starting Curio application...")

    # Security check: Ensure authentication is properly configured
    from app.api.endpoints.auth import (
        DEV_MODE_ENABLED,
        OAUTH_CONFIGURED,
        preload_provider_metadata,
    )

    if not OAUTH_CONFIGURED and not DEV_MODE_ENABLED:
        logger.critical(
            "❌ SECURITY ERROR: Application cannot start without authentication!\n"
            "   Option 1 (Production): Configure OAuth in .env file\n"
            "   Option 2 (Development): Set DEV_MODE=true in .env file\n\n"
            "   WARNING: DEV_MODE bypasses authentication and is INSECURE!"
        )
        raise RuntimeError(
            "Authentication not configured. Set up OAuth or enable DEV_MODE for development."
        )

    if DEV_MODE_ENABLED:
        logger.warning(
            "\n" + "=" * 80 + "\n"
            "⚠️  SECURITY WARNING: DEV_MODE IS ENABLED\n"
            "   Authentication is bypassed - any user can access the application\n"
            "   This mode should NEVER be used in production!\n"
            "=" * 80 + "\n"
        )

    # The tables come from the migrations (app.core.migrate runs before the app)

    # Personal feed addresses are masked in every log line from the start
    _load_secret_urls()

    # Start scheduler
    scheduler.start()

    # In the background: a slow login provider must not delay the start
    preload = (
        asyncio.create_task(preload_provider_metadata()) if OAUTH_CONFIGURED else None
    )

    yield

    # Shutdown
    logger.info("Shutting down Curio application...")
    if preload:
        preload.cancel()
    scheduler.shutdown()


app = FastAPI(
    title="Curio - Personalized News Aggregator",
    description="RSS feed aggregator with LLM-powered content curation",
    version=get_version(),
    lifespan=lifespan,
)

# Add correlation ID middleware (first, so all logs have correlation IDs)
app.add_middleware(CorrelationIdMiddleware)

# Add rate limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

# Add security headers middleware
app.add_middleware(SecurityHeadersMiddleware)

# Add session middleware for OAuth
app.add_middleware(SessionMiddleware, secret_key=settings.SECRET_KEY)

# Log application startup as security event
log_security_event(
    event_type="app.startup",
    message=f"Curio application starting (production={settings.is_production})",
    event_category="system",
    production=settings.is_production,
    debug=settings.DEBUG,
    dev_mode=settings.DEV_MODE,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(feeds.router, prefix="/api/feeds", tags=["feeds"])
app.include_router(articles.router, prefix="/api/articles", tags=["articles"])
app.include_router(categories.router, prefix="/api/categories", tags=["categories"])
app.include_router(newspapers.router, prefix="/api/newspapers", tags=["newspapers"])
app.include_router(settings_endpoints.router, prefix="/api/settings", tags=["settings"])
app.include_router(actions.router, prefix="/api/actions", tags=["actions"])
app.include_router(proxy.router, prefix="/api/proxy", tags=["proxy"])
app.include_router(
    saved_articles.router, prefix="/api/saved-articles", tags=["saved-articles"]
)
app.include_router(tags.router, prefix="/api/tags", tags=["tags"])
app.include_router(status.router, prefix="/api/status", tags=["status"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
app.include_router(learned.router, prefix="/api/learned", tags=["learned"])
app.include_router(newsletters.router, prefix="/api/newsletters", tags=["newsletters"])

# Mount media files for serving downloaded images
media_path = Path(settings.MEDIA_ROOT)
media_path.mkdir(parents=True, exist_ok=True)
app.mount("/api/media", MediaFiles(directory=str(media_path)), name="media")


@app.get("/")
def root():
    return {
        "name": "Curio",
        "version": get_version(),
        "description": "Personalized News Aggregator",
    }


@app.get("/health")
def health_check():
    return {"status": "healthy"}
