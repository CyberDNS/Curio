"""What the signed-in user needs to know about missing articles."""

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.clock import utcnow
from app.core.database import get_db
from app.models.article import Article
from app.models.feed import Feed
from app.models.system_status import SystemStatus
from app.models.user import User
from app.schemas.status import AIStatus, OperatorStatus, Status, StorageStatus
from app.services.system_status import STATUS_ID

router = APIRouter()

# The rating run only picks up unrated articles of the last day
RATING_WINDOW = timedelta(days=1)


@router.get("", response_model=Status)
def get_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Waiting articles and failing feeds of the user; service problems for operators."""
    waiting_articles = (
        db.query(Article)
        .filter(
            Article.user_id == current_user.id,
            Article.summary.is_(None),
            Article.created_at >= utcnow() - RATING_WINDOW,
        )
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
    if current_user.is_operator:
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
            ),
        )

    return Status(
        waiting_articles=waiting_articles,
        failing_feeds=failing_feeds,
        ratings_delayed=ai_failing,
        operator=operator,
    )
