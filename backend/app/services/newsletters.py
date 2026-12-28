"""Newsletters of one reader: personal address, waiting emails, issues.

An email reaches a reader through the token in their personal address. From
a sender the reader has approved (a feed of the source type "newsletter"), an
issue becomes articles of that reader only; from any other sender it waits
in held_emails until the reader approves or discards it. A stopped
newsletter's emails are dropped.
"""

import base64
import logging
import re
import secrets
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.feed import NEWSLETTER, Feed
from app.models.held_email import HeldEmail
from app.models.user import User, UserState
from app.services.newsletter_content import (
    MAX_ITEMS,
    MODE_AUTO,
    MODE_LINKS,
    ParsedEmail,
    make_issue,
    parse_email,
)

logger = logging.getLogger(__name__)

# Emails from senders not approved are discarded after this time
HOLD_DAYS = 14
# Internal link of an issue that is one long text (it has no page elsewhere)
ISSUE_LINK_PREFIX = "newsletter:"
TOKEN_PATTERN = r"[a-z2-7]{16,64}"

# What happened to an email for one reader
HELD = "held"
STORED = "stored"
DROPPED = "dropped"


def new_token() -> str:
    """24 random characters (120 bits), not derived from the account."""
    return base64.b32encode(secrets.token_bytes(15)).decode().lower()


def address_pattern() -> re.Pattern | None:
    """Matches a personal address and captures its token."""
    pattern = settings.NEWSLETTER_ADDRESS.strip().lower()
    if pattern.count("{token}") != 1:
        return None
    before, after = pattern.split("{token}")
    return re.compile(f"^{re.escape(before)}({TOKEN_PATTERN}){re.escape(after)}$")


def personal_address(token: str) -> str:
    return settings.NEWSLETTER_ADDRESS.strip().replace("{token}", token)


def ensure_token(db: Session, user: User) -> str:
    if not user.newsletter_token:
        user.newsletter_token = new_token()
        db.commit()
    return user.newsletter_token


def renew_token(db: Session, user: User) -> str:
    """A new address; mail to the old one is no longer accepted."""
    user.newsletter_token = new_token()
    db.commit()
    return user.newsletter_token


def tokens_in(delivered_to: list[str], visible: list[str]) -> set[str]:
    """Tokens of the personal addresses an email was delivered to.

    The delivery headers count first; To and Cc only when they name none.
    """
    pattern = address_pattern()
    if pattern is None:
        return set()
    for addresses in (delivered_to, visible):
        found = {m.group(1) for a in addresses if (m := pattern.match(a.strip()))}
        if found:
            return found
    return set()


def sender_url(sender: str) -> str:
    return f"mailto:{sender}"


def sender_of(feed: Feed) -> str:
    return (feed.url or "").removeprefix("mailto:")


def newsletter_of(db: Session, user_id: int, sender: str) -> Feed | None:
    return (
        db.query(Feed)
        .filter(
            Feed.user_id == user_id,
            Feed.source_type == NEWSLETTER,
            Feed.url == sender_url(sender),
        )
        .first()
    )


def deliver(db: Session, user_id: int, raw: bytes, parsed: ParsedEmail) -> str:
    """Give an email to one reader. Does not commit."""
    feed = newsletter_of(db, user_id, parsed.sender) if parsed.sender else None
    if feed is None:
        hold(db, user_id, raw, parsed)
        return HELD
    if not feed.is_active:
        return DROPPED  # The reader stopped this newsletter
    store_issue(db, feed, parsed)
    return STORED


def hold(db: Session, user_id: int, raw: bytes, parsed: ParsedEmail) -> None:
    exists = (
        db.query(HeldEmail.id)
        .filter(
            HeldEmail.user_id == user_id,
            HeldEmail.message_key == parsed.message_key,
        )
        .first()
    )
    if exists:
        return
    db.add(
        HeldEmail(
            user_id=user_id,
            sender=parsed.sender or "unknown",
            sender_name=(parsed.sender_name or "")[:200] or None,
            subject=parsed.subject,
            sent_at=parsed.sent_at,
            message_key=parsed.message_key,
            raw=raw,
        )
    )


def _existing_links(db: Session, user_id: int, links: list[str]) -> set[str]:
    if not links:
        return set()
    return {
        link
        for (link,) in db.query(Article.link)
        .filter(Article.user_id == user_id, Article.link.in_(links))
        .all()
    }


def store_issue(db: Session, feed: Feed, parsed: ParsedEmail) -> list[Article]:
    """An issue as articles of the newsletter's reader. Does not commit.

    A long text becomes one article with Curio's reading view; a collection
    of links one article per item. Articles the reader already has are
    skipped. Newsletter articles are never paywalled and never read from
    the web: their text and pictures come from the email only.
    """
    issue = make_issue(parsed)
    mode = feed.newsletter_mode or MODE_AUTO
    kind = issue.kind if mode == MODE_AUTO else mode
    if parsed.unsubscribe:
        feed.unsubscribe_url = parsed.unsubscribe
    now = utcnow()
    published = parsed.sent_at if parsed.sent_at and parsed.sent_at <= now else now
    common = {
        "user_id": feed.user_id,
        "feed_id": feed.id,
        "published_date": published,
        "author": feed.source_title or feed.title,
        "paywalled": False,
        "paywall_checked": True,
    }

    if kind == MODE_LINKS and issue.items:
        items = issue.items[:MAX_ITEMS]
        have = _existing_links(db, feed.user_id, [item.url for item in items])
        articles = [
            Article(
                title=item.title,
                link=item.url,
                description=item.description,
                image_urls=[item.image] if item.image else [],
                **common,
            )
            for item in items
            if item.url not in have
        ]
    else:
        link = ISSUE_LINK_PREFIX + parsed.message_key
        if _existing_links(db, feed.user_id, [link]):
            return []
        text = issue.text
        articles = [
            Article(
                title=issue.title,
                link=link,
                description=_teaser(text),
                # The text goes to the AI inside its fenced article block only
                full_text=text[:100_000],
                newsletter_html=issue.reading_html,
                image_urls=[issue.image] if issue.image else [],
                **common,
            )
        ]
    db.add_all(articles)
    feed.last_fetched = now
    return articles


def _teaser(text: str, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def _newsletter_name(held: HeldEmail) -> str:
    if held.sender_name:
        return held.sender_name
    return held.sender.rsplit("@", 1)[-1]


def approve(db: Session, user_id: int, held: HeldEmail) -> tuple[Feed, int]:
    """Approve the sender of a waiting email: it becomes a newsletter, and
    every email waiting from it is processed as an issue. Commits.

    Returns the newsletter and the number of new articles."""
    feed = newsletter_of(db, user_id, held.sender)
    if feed is None:
        name = _newsletter_name(held)
        feed = Feed(
            user_id=user_id,
            url=sender_url(held.sender),
            source_type=NEWSLETTER,
            title=name,
            source_title=name,
            newsletter_mode=MODE_AUTO,
            load_full_text=False,
            is_active=True,
        )
        db.add(feed)
        db.flush()
    else:
        feed.is_active = True

    waiting = (
        db.query(HeldEmail)
        .filter(HeldEmail.user_id == user_id, HeldEmail.sender == held.sender)
        .order_by(HeldEmail.received_at, HeldEmail.id)
        .all()
    )
    created = 0
    for email in waiting:
        try:
            created += len(store_issue(db, feed, parse_email(email.raw)))
        except Exception as e:
            logger.error(
                f"Could not turn waiting email {email.id} into articles: {e!r}"
            )
        db.delete(email)
    db.commit()
    return feed, created


def prune_held(db: Session) -> int:
    """Discard waiting emails older than HOLD_DAYS. Commits."""
    cutoff = utcnow() - timedelta(days=HOLD_DAYS)
    count = (
        db.query(HeldEmail)
        .filter(HeldEmail.received_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return count


def active_tokens(db: Session) -> dict[str, int]:
    """Token → reader, for active readers only."""
    return {
        token: user_id
        for token, user_id in db.query(User.newsletter_token, User.id)
        .filter(User.newsletter_token.isnot(None), User.state == UserState.ACTIVE)
        .all()
    }
