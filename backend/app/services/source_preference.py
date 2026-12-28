"""Which sources a reader prefers, learned from their own articles.

A reader prefers a source when they often open its articles, and dislikes it
when they often vote its articles down. Only the reader's own rows count, so
one reader never changes another reader's newspaper. Nothing is stored and no
AI is asked: the preference is worked out from the articles when needed.

The preference is a level: 0 is neutral, higher is preferred, lower is
disliked. It counts the reader's opens of a source minus their down-votes,
however many articles the source sends: a busy source is not harder to
prefer than a quiet one. A single open does not change which article leads a
story; two or three do. Every doubling of the count is one level more, so a
source the reader opens much more often than another leads over it, while
sources opened about as often stay equal and the AI score decides.

A reader can reset a source: from then on only the opens and down-votes after
the reset count for it, so it starts neutral and can be learned again.
"""

import math
from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.article import Article
from app.models.source_preference_reset import SourcePreferenceReset

# Only the articles of this many recent days count
PREFERENCE_DAYS = 60


def preference_level(opened: int, downvoted: int) -> int:
    """The preference level of one source from the reader's counts for it.

    Net opens 0 or 1 give 0, 2-3 give 1, 4-7 give 2, 8-15 give 3, and so on;
    net down-votes the same way below 0.
    """
    net = opened - downvoted
    if abs(net) < 2:
        return 0
    return int(math.copysign(int(math.log2(abs(net))), net))


def source_preferences(db: Session, user_id: int) -> dict[int, int]:
    """The reader's preference level per feed id; neutral sources are left out."""
    since = utcnow() - timedelta(days=PREFERENCE_DAYS)
    reset_at = SourcePreferenceReset.reset_at
    not_reset = reset_at.is_(None)
    opened = and_(
        Article.opened_at.isnot(None),
        or_(not_reset, Article.opened_at > reset_at),
    )
    downvoted = and_(
        Article.user_vote == -1,
        or_(not_reset, Article.vote_updated_at > reset_at),
    )
    rows = (
        db.query(
            Article.feed_id,
            func.sum(case((opened, 1), else_=0)),
            func.sum(case((downvoted, 1), else_=0)),
        )
        .outerjoin(
            SourcePreferenceReset,
            and_(
                SourcePreferenceReset.user_id == user_id,
                SourcePreferenceReset.feed_id == Article.feed_id,
            ),
        )
        .filter(
            Article.user_id == user_id,
            Article.feed_id.isnot(None),
            Article.created_at >= since,
        )
        .group_by(Article.feed_id)
        .all()
    )
    levels = {}
    for feed_id, opened, downvoted in rows:
        level = preference_level(opened or 0, downvoted or 0)
        if level:
            levels[feed_id] = level
    return levels


def preference_of(article: Article, preferences: Mapping[int, int] | None) -> int:
    if not preferences or article.feed_id is None:
        return 0
    return preferences.get(article.feed_id, 0)
