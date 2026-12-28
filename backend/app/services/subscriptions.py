"""Paywalls and the sources a reader subscribes to.

An article is locked for its reader when its source puts it behind a paywall
and the reader does not subscribe to that source (``Article.is_paywalled``).
Locked articles rank a little lower than free ones of similar importance, and
Curio counts the locked articles a reader opened or that led a story, to name
the paid source the reader runs into most often. All of it stays on the server.
"""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed

# How much a locked article loses against a free one when Curio orders
# articles (scores run from 0 to 1): it goes after a free article of similar
# importance, but an important locked story still beats a weak free one.
PAYWALL_DEMOTION = 0.1

# The hint counts the locked articles of this many recent days
WORTH_SUBSCRIBING_DAYS = 30


def score(article: Article) -> float:
    """The article's rating for its reader: the adjusted rating when there is
    one (also when a down-vote brought it to 0), else the AI's rating."""
    if article.adjusted_relevance_score is not None:
        return article.adjusted_relevance_score
    return article.relevance_score or 0.0


def ranking_score(article: Article) -> float:
    """The score Curio orders articles by: a locked article is demoted."""
    return score(article) - (PAYWALL_DEMOTION if article.is_paywalled else 0.0)


@dataclass
class WorthSubscribing:
    feed_id: int
    source: str
    article_count: int
    days: int


def worth_subscribing(db: Session, user_id: int) -> WorthSubscribing | None:
    """The paid source whose locked articles this reader met most lately.

    Counts the reader's paywalled articles from sources they do not subscribe
    to that they opened or that led a story in their newspaper. None when
    there are none. Equal counts are decided by source name, then feed.
    """
    since = utcnow() - timedelta(days=WORTH_SUBSCRIBING_DAYS)
    rows = (
        db.query(Article.feed_id, Article.is_read, Article.newspaper_appearances)
        .join(Feed, Feed.id == Article.feed_id)
        .filter(
            Article.user_id == user_id,
            Feed.user_id == user_id,
            Article.paywalled.is_(True),
            Feed.is_subscribed.is_(False),
            Article.created_at >= since,
        )
        .all()
    )
    counts: dict[int, int] = {}
    for feed_id, is_read, appearances in rows:
        if is_read or appearances:
            counts[feed_id] = counts.get(feed_id, 0) + 1
    if not counts:
        return None

    feeds = {f.id: f for f in db.query(Feed).filter(Feed.id.in_(counts.keys())).all()}

    def name(feed: Feed) -> str:
        return feed.source_title or feed.title or feed.url

    feed_id = min(
        counts, key=lambda fid: (-counts[fid], name(feeds[fid]).casefold(), fid)
    )
    return WorthSubscribing(
        feed_id=feed_id,
        source=name(feeds[feed_id]),
        article_count=counts[feed_id],
        days=WORTH_SUBSCRIBING_DAYS,
    )
