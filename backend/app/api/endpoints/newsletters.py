"""A reader's newsletters: personal address, waiting emails, newsletters.

Only there when the server has a newsletter mailbox; otherwise every route
answers 404. Everything here is the signed-in reader's own.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.models.article import Article
from app.models.feed import NEWSLETTER, Feed
from app.models.held_email import HeldEmail
from app.models.user import User
from app.schemas.newsletter import (
    Approved,
    NewsletterAddress,
    NewsletterUpdate,
    ReadingView,
    WaitingEmail,
)
from app.schemas.newsletter import Newsletter as NewsletterSchema
from app.services import newsletters
from app.services.newsletter_content import MODE_AUTO, safe_reading_html


def newsletters_enabled() -> None:
    if not settings.newsletters_enabled:
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(dependencies=[Depends(newsletters_enabled)])


def _newsletter(feed: Feed, last_issue_at=None) -> NewsletterSchema:
    return NewsletterSchema(
        id=feed.id,
        name=feed.source_title or feed.title or newsletters.sender_of(feed),
        sender=newsletters.sender_of(feed),
        mode=feed.newsletter_mode or MODE_AUTO,
        is_active=bool(feed.is_active),
        unsubscribe_url=feed.unsubscribe_url,
        last_issue_at=last_issue_at or feed.last_fetched,
    )


def _own_newsletter(db: Session, user: User, feed_id: int) -> Feed:
    feed = (
        db.query(Feed)
        .filter(
            Feed.id == feed_id,
            Feed.user_id == user.id,
            Feed.source_type == NEWSLETTER,
        )
        .first()
    )
    if not feed:
        raise HTTPException(status_code=404, detail="Newsletter not found")
    return feed


def _own_held(db: Session, user: User, held_id: int) -> HeldEmail:
    held = (
        db.query(HeldEmail)
        .filter(HeldEmail.id == held_id, HeldEmail.user_id == user.id)
        .first()
    )
    if not held:
        raise HTTPException(status_code=404, detail="Email not found")
    return held


@router.get("/address", response_model=NewsletterAddress)
def get_address(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    token = newsletters.ensure_token(db, current_user)
    return NewsletterAddress(address=newsletters.personal_address(token))


@router.post("/address/renew", response_model=NewsletterAddress)
def renew_address(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A new address; the old one stops working."""
    token = newsletters.renew_token(db, current_user)
    return NewsletterAddress(address=newsletters.personal_address(token))


@router.get("/waiting", response_model=list[WaitingEmail])
def get_waiting(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return (
        db.query(HeldEmail)
        .filter(HeldEmail.user_id == current_user.id)
        .order_by(HeldEmail.received_at.desc(), HeldEmail.id.desc())
        .all()
    )


@router.get("/waiting/{held_id}", response_model=ReadingView)
def read_waiting(
    held_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A waiting email in the reading view, e.g. to confirm a subscription."""
    held = _own_held(db, current_user, held_id)
    parsed, html = safe_reading_html(held.raw)
    return ReadingView(
        title=parsed.subject,
        source=held.sender_name or held.sender,
        sent_at=held.sent_at,
        html=html,
    )


@router.post("/waiting/{held_id}/approve", response_model=Approved)
def approve_waiting(
    held_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Approve the sender: it becomes a newsletter, its waiting emails issues."""
    held = _own_held(db, current_user, held_id)
    feed, created = newsletters.approve(db, current_user.id, held)
    return Approved(newsletter=_newsletter(feed), new_articles=created)


@router.delete("/waiting/{held_id}")
def discard_waiting(
    held_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    db.delete(_own_held(db, current_user, held_id))
    db.commit()
    return {"message": "Email discarded"}


@router.get("", response_model=list[NewsletterSchema])
def get_newsletters(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    feeds = (
        db.query(Feed)
        .filter(Feed.user_id == current_user.id, Feed.source_type == NEWSLETTER)
        .order_by(func.lower(Feed.source_title), Feed.id)
        .all()
    )
    last_issues = dict(
        db.query(Article.feed_id, func.max(Article.published_date))
        .filter(
            Article.user_id == current_user.id,
            Article.feed_id.in_([feed.id for feed in feeds]),
        )
        .group_by(Article.feed_id)
        .all()
    )
    return [_newsletter(feed, last_issues.get(feed.id)) for feed in feeds]


@router.put("/{feed_id}", response_model=NewsletterSchema)
def update_newsletter(
    feed_id: int,
    update: NewsletterUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change how issues become articles, stop or resume, or rename."""
    feed = _own_newsletter(db, current_user, feed_id)
    if update.mode is not None:
        feed.newsletter_mode = update.mode
    if update.is_active is not None:
        feed.is_active = update.is_active
    if update.name is not None and update.name.strip():
        feed.source_title = update.name.strip()[:200]
    db.commit()
    db.refresh(feed)
    return _newsletter(feed)
