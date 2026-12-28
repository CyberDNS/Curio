"""Users of the instance: who is an administrator, who may sign up, and deletion."""

import logging

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.ai_usage import AIUsage
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.category import Category
from app.models.feed import Feed
from app.models.held_email import HeldEmail
from app.models.instance_setting import InstanceSetting
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle, Tag, saved_article_tags
from app.models.settings import UserSettings
from app.models.source_preference_reset import SourcePreferenceReset
from app.models.user import User, UserState

logger = logging.getLogger(__name__)

SIGNUP_MODE_KEY = "signup_mode"
SIGNUP_OPEN = "open"  # Everyone the login provider accepts
SIGNUP_APPROVAL = "approval"  # Only users an administrator approves
SIGNUP_MODES = (SIGNUP_OPEN, SIGNUP_APPROVAL)


def is_listed_admin(email: str | None) -> bool:
    """Whether the deployment lists this email as administrator."""
    return bool(email) and email.strip().lower() in settings.operator_emails


def oldest_active_user_id(db: Session) -> int | None:
    return db.scalar(
        select(User.id)
        .where(User.state == UserState.ACTIVE)
        .order_by(User.created_at.asc(), User.id.asc())
        .limit(1)
    )


def admin_ids(db: Session) -> set[int]:
    """The ids of all administrators.

    Administrators are the active users flagged at sign-in from OPERATOR_EMAILS
    (or the development user). Without such a list, the oldest active user is
    the administrator.
    """
    flagged = set(
        db.scalars(
            select(User.id).where(
                User.state == UserState.ACTIVE, User.is_admin.is_(True)
            )
        )
    )
    if flagged or settings.operator_emails:
        return flagged
    oldest = oldest_active_user_id(db)
    return {oldest} if oldest is not None else set()


def is_admin(db: Session, user: User) -> bool:
    if user.state != UserState.ACTIVE:
        return False
    if user.is_admin:
        return True
    return user.id in admin_ids(db)


def get_signup_mode(db: Session) -> str:
    row = db.get(InstanceSetting, SIGNUP_MODE_KEY)
    if row and row.value in SIGNUP_MODES:
        return row.value
    return SIGNUP_OPEN


def set_signup_mode(db: Session, mode: str) -> None:
    if mode not in SIGNUP_MODES:
        raise ValueError(f"Unknown sign-up mode: {mode}")
    row = db.get(InstanceSetting, SIGNUP_MODE_KEY)
    if row is None:
        db.add(InstanceSetting(key=SIGNUP_MODE_KEY, value=mode))
    else:
        row.value = mode
    db.commit()


def state_for_new_user(db: Session, email: str) -> str:
    """The state of an account created at its first sign-in."""
    if is_listed_admin(email) or get_signup_mode(db) == SIGNUP_OPEN:
        return UserState.ACTIVE
    # The first user of an instance has nobody to approve them
    if oldest_active_user_id(db) is None:
        return UserState.ACTIVE
    return UserState.PENDING


def delete_user(db: Session, user_id: int) -> dict:
    """Delete a user with all their data. Commits.

    Images of the user's articles are removed afterwards, unless an article of
    another user still uses them.

    Returns the number of deleted articles and image files.
    """
    from app.services.article_cleanup import ArticleCleanupService

    own_articles = select(Article.id).where(Article.user_id == user_id)
    own_saved = select(SavedArticle.id).where(
        or_(SavedArticle.user_id == user_id, SavedArticle.article_id.in_(own_articles))
    )
    image_urls = [
        url
        for (urls,) in db.query(Article.image_urls).filter(Article.user_id == user_id)
        for url in urls or []
    ]
    article_count = db.query(Article).filter(Article.user_id == user_id).count()

    db.execute(
        delete(saved_article_tags).where(
            or_(
                saved_article_tags.c.saved_article_id.in_(own_saved),
                saved_article_tags.c.tag_id.in_(
                    select(Tag.id).where(Tag.user_id == user_id)
                ),
            )
        )
    )
    db.execute(
        delete(SavedArticle).where(
            or_(
                SavedArticle.user_id == user_id,
                SavedArticle.article_id.in_(own_articles),
            )
        )
    )
    db.execute(delete(Tag).where(Tag.user_id == user_id))
    # Another article may point at one of these as its original
    db.execute(
        update(Article)
        .where(Article.duplicate_of_id.in_(own_articles))
        .values(duplicate_of_id=None)
    )
    db.execute(
        update(Article)
        .where(Article.update_of_id.in_(own_articles))
        .values(update_of_id=None)
    )
    db.execute(delete(ArticleOpen).where(ArticleOpen.user_id == user_id))
    db.execute(delete(Article).where(Article.user_id == user_id))
    for model in (
        Newspaper,
        UserSettings,
        SourcePreferenceReset,
        Feed,
        Category,
        AIUsage,
        HeldEmail,
    ):
        db.execute(delete(model).where(model.user_id == user_id))
    db.execute(delete(User).where(User.id == user_id))
    db.commit()
    db.expire_all()

    cleaned_images = ArticleCleanupService(db).cleanup_orphaned_images(image_urls)
    logger.info(
        f"Deleted user {user_id} with {article_count} articles "
        f"and {cleaned_images} images"
    )
    return {"deleted_articles": article_count, "cleaned_images": cleaned_images}
