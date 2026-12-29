"""Find a new address for feeds that died, typically after a site's rebuild.

A feed that has been failing for a day gets its site searched again, at most
once a day. A working source with another address is stored as a suggestion
on the feed; nothing changes until the user accepts it.
"""

import logging
import re
from datetime import timedelta

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.feed import NEWSLETTER, TOPIC, Feed
from app.services.source_discovery import (
    DiscoveryResult,
    SourceOffer,
    discover_sources,
    site_root,
)

logger = logging.getLogger(__name__)

FAILING_FOR = timedelta(days=1)
SEARCH_EVERY = timedelta(days=1)
# Sites searched per scheduled run; the others wait for the next run
MAX_SITES_PER_RUN = 5

_WORD = re.compile(r"[a-z0-9]+")


def _words(url: str) -> set[str]:
    parsed = httpx.URL(url)
    return set(_WORD.findall(f"{parsed.path} {parsed.query.decode()}".lower()))


def choose_replacement(
    feed: Feed, offers: list[SourceOffer], taken: set[str]
) -> SourceOffer | None:
    """The offer most like the dead feed: same kind first, then the address
    with most words in common. Addresses the user already has are skipped."""
    old_words = _words(feed.url)
    candidates = [o for o in offers if o.url != feed.url and o.url not in taken]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda o: (o.kind == feed.source_type, len(old_words & _words(o.url))),
    )


def apply_search(db: Session, feed: Feed, result: DiscoveryResult) -> None:
    """Store what a search of the feed's site found as the feed's suggestion."""
    feed.rediscovered_at = utcnow()
    if result.status != "found":
        # A failed search says nothing new; keep what an earlier one found
        return
    taken = {
        url
        for (url,) in db.query(Feed.url)
        .filter(Feed.user_id == feed.user_id, Feed.id != feed.id)
        .all()
    }
    offer = choose_replacement(feed, result.offers, taken)
    feed.suggested_url = offer.url if offer else None
    feed.suggested_source_type = offer.kind if offer else None


async def rediscover_feed(db: Session, feed: Feed) -> DiscoveryResult:
    """Search a feed's site again now and store the suggestion."""
    result = await discover_sources(site_root(feed.url), typed=False)
    apply_search(db, feed, result)
    db.commit()
    return result


def accept_suggestion(feed: Feed) -> None:
    """Switch the feed to its suggested address; settings and articles stay."""
    feed.url = feed.suggested_url
    feed.source_type = feed.suggested_source_type or "rss"
    feed.suggested_url = None
    feed.suggested_source_type = None
    # The search just read the new address; the next fetch confirms it
    feed.last_error = None
    feed.last_error_at = None
    feed.failing_since = None


async def repair_failing_feeds(db: Session) -> int:
    """Search the sites of feeds failing for a day; returns the feeds updated."""
    now = utcnow()
    feeds = (
        db.query(Feed)
        .filter(
            Feed.is_active.is_(True),
            # Newsletters and topics have no site to search for a new address
            Feed.source_type.notin_((NEWSLETTER, TOPIC)),
            # A personal address is renewed at its site, never replaced
            Feed.is_personal.is_(False),
            Feed.failing_since.isnot(None),
            Feed.failing_since <= now - FAILING_FOR,
            or_(
                Feed.rediscovered_at.is_(None),
                Feed.rediscovered_at <= now - SEARCH_EVERY,
            ),
        )
        .order_by(Feed.failing_since)
        .all()
    )
    sites: dict[str, list[Feed]] = {}
    for feed in feeds:
        try:
            root = site_root(feed.url)
        except (httpx.InvalidURL, TypeError):
            continue
        sites.setdefault(root, []).append(feed)

    updated = 0
    for root, group in list(sites.items())[:MAX_SITES_PER_RUN]:
        try:
            result = await discover_sources(root, typed=False)
        except Exception as e:
            logger.error(f"Search of {root} for failing feeds failed: {e!r}")
            continue
        for feed in group:
            apply_search(db, feed, result)
            updated += 1
        try:
            db.commit()
        except Exception as e:
            logger.error(f"Could not save the search of {root}: {e!r}")
            db.rollback()
        logger.info(f"Searched {root} for {len(group)} failing feeds: {result.status}")
    return updated
