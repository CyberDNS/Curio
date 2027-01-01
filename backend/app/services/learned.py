"""What Curio has learned about a reader, and how the reader corrects it.

Two things are learned: subjects, from the articles a reader votes down, and
sources, from the articles a reader opens and votes down. Every function here
works on one reader's own rows only. None of them asks the AI: scores are
worked out again from the stored embeddings.
"""

import json
import logging
from datetime import datetime

import numpy as np
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article, with_texts
from app.models.article_open import ArticleOpen
from app.models.feed import Feed
from app.models.source_preference_reset import SourcePreferenceReset
from app.services import subject_learning
from app.services.downvote_handler import DownvoteHandler
from app.services.source_preference import source_preferences
from app.services.subject_learning import OpenBoost

logger = logging.getLogger(__name__)


def feed_name(feed: Feed | None) -> str | None:
    if feed is None:
        return None
    return feed.display_name


def _embedding(article: Article) -> np.ndarray | None:
    if not article.title_embedding:
        return None
    try:
        vector = np.array(json.loads(article.title_embedding), dtype=float)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if vector.ndim != 1 or not np.linalg.norm(vector):
        return None
    return vector / np.linalg.norm(vector)


def _penalised(db: Session, user_id: int) -> list[Article]:
    """The reader's articles that are scored lower because of a down-vote.

    An article raised for subjects the reader opens also has a reason, but a
    higher score; it is left alone.
    """
    return (
        db.query(Article)
        .options(*with_texts(Article.title_embedding))
        .filter(
            Article.user_id == user_id,
            Article.score_adjustment_reason.isnot(None),
            Article.adjusted_relevance_score < Article.relevance_score,
        )
        .all()
    )


def rescore_penalised(db: Session, user_id: int) -> int:
    """Score the reader's penalised articles again against their down-votes now.

    An article no down-vote is similar enough to any more gets its relevance
    score back and loses its reason. Commits. Returns how many articles changed.
    """
    handler = DownvoteHandler(db, user_id)
    changed = 0
    for article in _penalised(db, user_id):
        before = (article.adjusted_relevance_score, article.score_adjustment_reason)
        handler.apply_downvote_penalty(article)
        if (article.adjusted_relevance_score, article.score_adjustment_reason) != (
            before
        ):
            changed += 1
    db.commit()
    if changed:
        logger.info(f"User {user_id}: {changed} articles scored again")
    return changed


def rescore_boosted(db: Session, user_id: int) -> int:
    """Score the reader's raised articles again against the opens that remain.

    An article too few opens support any more gets its relevance score back and
    loses its reason; one that still has some keeps a boost worked out from them.
    Penalised articles are left alone. Commits. Returns how many changed.
    """
    boosted = (
        db.query(Article)
        .options(*with_texts(Article.title_embedding))
        .filter(
            Article.user_id == user_id,
            Article.score_adjustment_reason.isnot(None),
            Article.adjusted_relevance_score > Article.relevance_score,
        )
        .all()
    )
    boost = OpenBoost(db, user_id)
    changed = 0
    for article in boosted:
        before = (article.adjusted_relevance_score, article.score_adjustment_reason)
        article.adjusted_relevance_score = article.relevance_score
        article.score_adjustment_reason = None
        boost.apply(article)
        if (article.adjusted_relevance_score, article.score_adjustment_reason) != (
            before
        ):
            changed += 1
    db.commit()
    if changed:
        logger.info(f"User {user_id}: {changed} raised articles scored again")
    return changed


def _raised_embeddings(db: Session, user_id: int) -> list[np.ndarray]:
    """The unit embeddings of the reader's articles that are scored higher.

    Down-voted articles and articles held back by a down-vote are not raised.
    """
    articles = (
        db.query(Article)
        .options(*with_texts(Article.title_embedding))
        .filter(
            Article.user_id == user_id,
            Article.user_vote != -1,
            Article.score_adjustment_reason.isnot(None),
            Article.adjusted_relevance_score > Article.relevance_score,
        )
        .all()
    )
    return [v for v in (_embedding(a) for a in articles) if v is not None]


def opened_subjects(db: Session, user_id: int) -> list[dict]:
    """The subjects the reader opens often enough to raise similar articles.

    Each has ``raises``: how many of the reader's articles with a raised score
    are about it. An article about two subjects counts for both.
    """
    subjects = subject_learning.learned_subjects(
        db, user_id, min_opens=settings.OPEN_MIN_OPENS
    )
    raised = _raised_embeddings(db, user_id)
    threshold = settings.OPEN_SIMILARITY_THRESHOLD
    for subject in subjects:
        units = subject.pop("units")
        count = 0
        for vector in raised:
            if any(
                unit.shape == vector.shape and float(unit @ vector) >= threshold
                for unit in units
            ):
                count += 1
        subject["raises"] = count
    return subjects


def remove_opened_subject(db: Session, user_id: int, open_ids: list[int]) -> bool:
    """Forget the opens of one subject and score the raised articles again.

    False, and nothing changed, if any id is not one of the reader's opens.
    """
    ids = set(open_ids)
    owned = (
        db.query(func.count(ArticleOpen.id))
        .filter(ArticleOpen.user_id == user_id, ArticleOpen.id.in_(ids))
        .scalar()
    )
    if not ids or owned != len(ids):
        return False
    subject_learning.forget_opens(db, user_id, list(ids))
    rescore_boosted(db, user_id)
    return True


def learned_subjects(db: Session, user_id: int) -> list[dict]:
    """The reader's down-votes, newest first, each with how many articles it holds back."""
    downvoted = (
        db.query(Article)
        .options(*with_texts(Article.title_embedding))
        .options(joinedload(Article.feed))
        .filter(Article.user_id == user_id, Article.user_vote == -1)
        .order_by(
            Article.vote_updated_at.is_(None),
            Article.vote_updated_at.desc(),
            Article.id.desc(),
        )
        .all()
    )
    penalised = [
        vector
        for vector in (_embedding(a) for a in _penalised(db, user_id))
        if vector is not None
    ]
    threshold = settings.DOWNVOTE_SIMILARITY_THRESHOLD

    subjects = []
    for article in downvoted:
        vector = _embedding(article)
        held_back = 0
        if vector is not None:
            held_back = sum(
                1
                for other in penalised
                if other.shape == vector.shape
                and float(np.dot(other, vector)) > threshold
            )
        subjects.append(
            {
                "article_id": article.id,
                "title": article.llm_title or article.title,
                "source": feed_name(article.feed),
                "downvoted_at": article.vote_updated_at,
                "held_back": held_back,
            }
        )
    return subjects


def remove_learned_subject(db: Session, user_id: int, article_id: int) -> bool:
    """Undo the reader's down-vote of one article and score again. False if none."""
    article = (
        db.query(Article)
        .filter(
            Article.id == article_id,
            Article.user_id == user_id,
            Article.user_vote == -1,
        )
        .first()
    )
    if article is None:
        return False
    article.user_vote = 0
    article.vote_updated_at = None
    db.commit()
    rescore_penalised(db, user_id)
    return True


def learned_sources(db: Session, user_id: int) -> list[dict]:
    """The reader's sources that are not neutral, strongest preference first."""
    levels = source_preferences(db, user_id)
    if not levels:
        return []
    feeds = (
        db.query(Feed).filter(Feed.user_id == user_id, Feed.id.in_(levels.keys())).all()
    )
    sources = [
        {"feed_id": feed.id, "name": feed_name(feed), "level": levels[feed.id]}
        for feed in feeds
    ]
    sources.sort(key=lambda s: (-s["level"], (s["name"] or "").lower()))
    return sources


def reset_source(
    db: Session, user_id: int, feed_id: int, now: datetime | None = None
) -> bool:
    """Forget what was learned about one of the reader's sources. False if not theirs."""
    feed = db.query(Feed).filter(Feed.id == feed_id, Feed.user_id == user_id).first()
    if feed is None:
        return False
    now = now or utcnow()
    reset = (
        db.query(SourcePreferenceReset)
        .filter(
            SourcePreferenceReset.user_id == user_id,
            SourcePreferenceReset.feed_id == feed_id,
        )
        .first()
    )
    if reset is None:
        db.add(SourcePreferenceReset(user_id=user_id, feed_id=feed_id, reset_at=now))
    else:
        reset.reset_at = now
    db.commit()
    return True
