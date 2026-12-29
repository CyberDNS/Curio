"""Personal feed addresses: a reader's own address for a source they pay for.

Many paid sites give their subscribers a feed address with a personal token.
Curio keeps such an address as a secret of its reader:

- it is shown and logged only in a shortened form (the site's host), also to
  its reader, and every log line is masked (core/secret_redaction.py);
- it is fetched for its reader alone, never together with another reader's
  feed of the same address, so its articles only ever reach this reader;
- its articles count as free for the reader, and so do those of the reader's
  other feeds of the same site, while the personal feed exists;
- Curio never searches its site for a replacement address.
"""

from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.core.secret_redaction import add_secret_url, set_secret_urls
from app.models.feed import NEWSLETTER, TOPIC, Feed

LABEL = "personal address"


def site_host(url: str | None) -> str | None:
    """The address's host, lower case and without "www.", or None."""
    try:
        host = urlsplit(url or "").hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower()
    return host.removeprefix("www.")


def shortened(url: str | None) -> str:
    """The only form in which a personal address is ever shown or logged."""
    return f"{site_host(url) or 'unknown site'} · {LABEL}"


def load_secret_urls(db: Session) -> None:
    """Mask the personal addresses of all readers in every log line."""
    set_secret_urls(
        url for (url,) in db.query(Feed.url).filter(Feed.is_personal.is_(True)).all()
    )


def remember(url: str) -> None:
    """Mask a newly entered personal address from now on."""
    add_secret_url(url)


def same_site_feeds(db: Session, feed: Feed) -> list[Feed]:
    """The reader's other web feeds of the personal feed's site."""
    host = site_host(feed.url)
    if host is None:
        return []
    others = (
        db.query(Feed)
        .filter(
            Feed.user_id == feed.user_id,
            Feed.id != feed.id,
            Feed.is_personal.is_(False),
            Feed.source_type.notin_((NEWSLETTER, TOPIC)),
        )
        .all()
    )
    return [other for other in others if site_host(other.url) == host]


def has_personal_feed_for(db: Session, user_id: int, url: str) -> bool:
    """Whether the reader has a personal feed of this address's site."""
    host = site_host(url)
    if host is None:
        return False
    return any(
        site_host(other) == host
        for (other,) in db.query(Feed.url)
        .filter(Feed.user_id == user_id, Feed.is_personal.is_(True))
        .all()
    )
