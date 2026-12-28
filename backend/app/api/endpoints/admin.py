"""Administration of the instance: users, who may sign up, AI limits and
instance-wide actions.

Every route requires an administrator.
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.database import SessionLocal, get_db
from app.core.logging_config import log_security_event
from app.models.user import User, UserState
from app.schemas.admin import (
    ActionResult,
    AdminUser,
    AIUsageOut,
    DefaultAILimit,
    SignupMode,
    UserAILimit,
    UserAILimitOut,
)
from app.services import ai_usage
from app.services import users as user_service

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_admin)])

# Days the cleanup keeps articles, as in the scheduled run
DAYS_TO_KEEP = 8


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _user_out(
    db: Session,
    user: User,
    me: User,
    admins: set[int],
    usage: dict[int, ai_usage.Usage] | None = None,
    default_limit: int | None = None,
) -> AdminUser:
    if usage is None:
        usage = ai_usage.usage_by_user(db, [user.id])
        default_limit = ai_usage.get_default_limit(db)
    own = usage.get(user.id, ai_usage.Usage())
    mode = ai_usage.limit_mode(user)
    return AdminUser(
        id=user.id,
        name=user.name,
        email=user.email,
        state=user.state,
        is_admin=user.id in admins,
        is_me=user.id == me.id,
        created_at=user.created_at,
        last_login=user.last_login,
        ai_usage=AIUsageOut(**vars(own)),
        ai_limit=UserAILimitOut(
            mode=mode,
            value=user.ai_daily_limit if mode == ai_usage.LIMIT_OWN else None,
            effective=ai_usage.effective_limit(user, default_limit),
        ),
    )


def _target(db: Session, user_id: int, me: User) -> User:
    """A user an administrator may change: not themselves, not an administrator."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == me.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You cannot change your own account here",
        )
    if user_service.is_admin(db, user):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Administrators are set by the server (OPERATOR_EMAILS)",
        )
    return user


def _set_state(db: Session, user: User, state: str, me: User) -> AdminUser:
    user.state = state
    db.flush()
    # Without OPERATOR_EMAILS the oldest active user is administrator:
    # activating an older account would take the role from the current one
    if not user_service.is_admin(db, me):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This would make another user administrator in your place",
        )
    db.commit()
    db.refresh(user)
    log_security_event(
        event_type="admin.user.state",
        message=f"User state changed to {state}",
        user_id=str(user.id),
        username=user.email,
        event_category="administration",
        admin_id=str(me.id),
    )
    return _user_out(db, user, me, user_service.admin_ids(db))


@router.get("/users", response_model=list[AdminUser])
def list_users(db: Session = Depends(get_db), me: User = Depends(require_admin)):
    admins = user_service.admin_ids(db)
    users = db.query(User).order_by(User.created_at.asc(), User.id.asc()).all()
    usage = ai_usage.usage_by_user(db)
    default_limit = ai_usage.get_default_limit(db)
    return [_user_out(db, user, me, admins, usage, default_limit) for user in users]


@router.put("/users/{user_id}/ai-limit", response_model=AdminUser)
def set_user_ai_limit(
    user_id: int,
    body: UserAILimit,
    db: Session = Depends(get_db),
    me: User = Depends(require_admin),
):
    """Set a user's daily AI limit: the default, no limit, or their own number."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if body.mode == ai_usage.LIMIT_OWN and body.value is None:
        raise HTTPException(
            status_code=422,
            detail="Give the number of articles per day",
        )
    ai_usage.set_user_limit(db, user, body.mode, body.value)
    db.refresh(user)
    return _user_out(db, user, me, user_service.admin_ids(db))


@router.get("/ai-limit", response_model=DefaultAILimit)
def get_default_ai_limit(db: Session = Depends(get_db)):
    return DefaultAILimit(limit=ai_usage.get_default_limit(db))


@router.put("/ai-limit", response_model=DefaultAILimit)
def set_default_ai_limit(body: DefaultAILimit, db: Session = Depends(get_db)):
    """The daily AI limit of every user without an exception; null for no limit."""
    ai_usage.set_default_limit(db, body.limit)
    return DefaultAILimit(limit=ai_usage.get_default_limit(db))


@router.post("/users/{user_id}/deactivate", response_model=AdminUser)
def deactivate_user(
    user_id: int, db: Session = Depends(get_db), me: User = Depends(require_admin)
):
    return _set_state(db, _target(db, user_id, me), UserState.DEACTIVATED, me)


@router.post("/users/{user_id}/reactivate", response_model=AdminUser)
def reactivate_user(
    user_id: int, db: Session = Depends(get_db), me: User = Depends(require_admin)
):
    user = _target(db, user_id, me)
    if user.state != UserState.DEACTIVATED:
        raise HTTPException(status_code=409, detail="This user is not deactivated")
    return _set_state(db, user, UserState.ACTIVE, me)


@router.post("/users/{user_id}/approve", response_model=AdminUser)
def approve_user(
    user_id: int, db: Session = Depends(get_db), me: User = Depends(require_admin)
):
    user = _target(db, user_id, me)
    if user.state != UserState.PENDING:
        raise HTTPException(
            status_code=409, detail="This user is not waiting for approval"
        )
    return _set_state(db, user, UserState.ACTIVE, me)


@router.delete("/users/{user_id}", response_model=ActionResult)
def delete_user(
    user_id: int, db: Session = Depends(get_db), me: User = Depends(require_admin)
):
    """Delete a user with all their data (also used to reject a sign-up)."""
    user = _target(db, user_id, me)
    email = user.email
    result = user_service.delete_user(db, user.id)
    log_security_event(
        event_type="admin.user.deleted",
        message="User deleted with all their data",
        user_id=str(user_id),
        username=email,
        event_category="administration",
        admin_id=str(me.id),
    )
    return ActionResult(
        message=(
            f"Deleted {email} with {result['deleted_articles']} articles "
            f"and {result['cleaned_images']} images"
        ),
        details=result,
    )


@router.get("/signup", response_model=SignupMode)
def get_signup_mode(db: Session = Depends(get_db)):
    return SignupMode(mode=user_service.get_signup_mode(db))


@router.put("/signup", response_model=SignupMode)
def set_signup_mode(body: SignupMode, db: Session = Depends(get_db)):
    user_service.set_signup_mode(db, body.mode)
    return SignupMode(mode=user_service.get_signup_mode(db))


@router.post("/actions/cleanup", response_model=ActionResult)
def cleanup_now(db: Session = Depends(get_db)):
    """Delete old articles that nobody saved, and their images, for all users."""
    from app.services.article_cleanup import cleanup_old_articles

    result = cleanup_old_articles(db, days_to_keep=DAYS_TO_KEEP)
    details = {
        "deleted_articles": result["deleted_articles"],
        "cleaned_images": result["cleaned_images"],
    }
    return ActionResult(
        message=(
            f"Deleted {details['deleted_articles']} articles older than "
            f"{DAYS_TO_KEEP} days and {details['cleaned_images']} images"
        ),
        details=details,
    )


async def rate_and_generate_for_all_users() -> None:
    """Rate waiting articles and update the newspapers of all active users."""
    from app.services.llm_processor import LLMProcessor
    from app.services.newspaper_generator import NewspaperGenerator

    db = SessionLocal()
    try:
        await LLMProcessor(db).process_articles()
        await NewspaperGenerator(db).generate_newspapers_for_all_users()
    except Exception as e:
        logger.error(f"Rating after fetching all feeds failed: {e!r}")
    finally:
        db.close()


@router.post("/actions/fetch-all", response_model=ActionResult)
async def fetch_all_now(
    background_tasks: BackgroundTasks, db: Session = Depends(get_db)
):
    """Fetch the feeds of all active users; rating continues in the background."""
    from app.services.rss_fetcher import RSSFetcher

    results = await RSSFetcher(db).fetch_feeds_of_active_users(days_back=7)
    details = {
        "feeds": len(results),
        "new_articles": sum(r.new_articles for r in results),
        "failed_feeds": sum(1 for r in results if r.error),
    }
    background_tasks.add_task(rate_and_generate_for_all_users)
    return ActionResult(
        message=(
            f"Fetched {_count(details['feeds'], 'feed')}: "
            f"{_count(details['new_articles'], 'new article')}, "
            f"{_count(details['failed_feeds'], 'feed')} failed. Rating and "
            "newspapers continue in the background."
        ),
        details=details,
    )
