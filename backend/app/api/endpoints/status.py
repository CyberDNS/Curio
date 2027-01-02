"""What the signed-in user needs to know about missing articles."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.data_dir import data_dir_unmapped
from app.core.database import get_db
from app.core.version import get_version
from app.models.article import Article
from app.models.feed import Feed
from app.models.system_status import SystemStatus
from app.models.user import User
from app.schemas.status import (
    AIStatus,
    MailboxStatus,
    OperatorStatus,
    OwnAIUsage,
    Status,
    StorageStatus,
)
from app.services import ai_usage
from app.services.first_fetch import first_fetches
from app.services.system_status import STATUS_ID
from app.services.users import is_admin

router = APIRouter()


@router.get("", response_model=Status)
def get_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Waiting articles and failing feeds of the user; service problems for operators."""
    # Every unrated article: the rating run picks them all up, whatever their age
    waiting_articles = (
        db.query(Article)
        .filter(Article.user_id == current_user.id, Article.summary.is_(None))
        .count()
    )
    failing_feeds = (
        db.query(Feed)
        .filter(
            Feed.user_id == current_user.id,
            Feed.is_active.is_(True),
            Feed.failing_since.isnot(None),
        )
        .count()
    )

    system = db.get(SystemStatus, STATUS_ID)
    ai_failing = bool(system and system.ai_failing_since)

    operator = None
    if is_admin(db, current_user):
        operator = OperatorStatus(
            ai=AIStatus(
                failing=ai_failing,
                error_kind=system.ai_last_error_kind if ai_failing else None,
                failing_since=system.ai_failing_since if system else None,
                last_success_at=system.ai_last_success_at if system else None,
            ),
            storage=StorageStatus(
                full=bool(system and system.storage_full_since),
                full_since=system.storage_full_since if system else None,
                data_unmapped=data_dir_unmapped(),
            ),
            mailbox=_mailbox_status(system) if settings.newsletters_enabled else None,
        )

    usage = ai_usage.usage_today(db, current_user.id)
    limit = ai_usage.daily_limit(db, current_user.id)
    own_usage = OwnAIUsage(
        articles_today=usage.articles_today,
        tokens_today=usage.tokens_today,
        daily_limit=limit,
        limit_reached=limit is not None and usage.articles_today >= limit,
        resets_at=ai_usage.next_reset(),
    )

    return Status(
        waiting_articles=waiting_articles,
        failing_feeds=failing_feeds,
        ratings_delayed=ai_failing,
        operator=operator,
        ai_usage=own_usage,
        fetching_new_sources=first_fetches.busy_for(current_user.id),
        newsletters=settings.newsletters_enabled,
        version=get_version(),
    )


def _mailbox_status(system: SystemStatus | None) -> MailboxStatus:
    failing = bool(system and system.mailbox_failing_since)
    return MailboxStatus(
        failing=failing,
        error_kind=system.mailbox_last_error_kind if failing else None,
        failing_since=system.mailbox_failing_since if system else None,
        last_success_at=system.mailbox_last_success_at if system else None,
    )
