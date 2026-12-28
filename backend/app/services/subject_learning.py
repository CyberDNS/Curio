"""Which subjects a reader likes, learned from the articles they open.

Every article a reader opens leaves an ``ArticleOpen`` with the article's
embedding. A new article that is similar to several of them rates a little
higher for that reader only. Nothing new is asked of the AI: the embeddings are
the ones duplicate detection already made.

The boost is small and capped, so it can lift a borderline article but never
makes an uninteresting one a headline. A single open gives none. A down-vote
always wins: an article close enough to a down-voted one to be penalised gets
no boost, and down-voting an article takes back its open.

The boost is given only when an article is rated, so opening an article never
moves anything already on the reader's page.
"""

import json
import logging
from datetime import timedelta

import numpy as np
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.article_open import ArticleOpen

logger = logging.getLogger(__name__)

# Example titles shown per learned subject
EXAMPLE_TITLES = 3


def parse_embedding(raw: str | None) -> np.ndarray | None:
    """An embedding stored as a JSON array, or None if there is no usable one."""
    if not raw:
        return None
    try:
        vector = np.asarray(json.loads(raw), dtype=float)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if vector.ndim != 1 or not vector.size or not np.linalg.norm(vector):
        return None
    return vector


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / np.linalg.norm(vector)


def retention_cutoff():
    return utcnow() - timedelta(days=settings.OPEN_SIGNAL_RETENTION_DAYS)


def record_open(db: Session, article: Article) -> ArticleOpen | None:
    """Remember that the reader opened this article. Does not commit.

    A story counts once: opening it again, or through another source,
    refreshes the existing open. A down-voted article teaches nothing.
    """
    if article.user_vote == -1:
        return None
    story_id = article.story_id
    existing = (
        db.query(ArticleOpen)
        .filter(
            ArticleOpen.user_id == article.user_id,
            or_(
                ArticleOpen.story_id == story_id,
                ArticleOpen.article_id == article.id,
            ),
        )
        .order_by(ArticleOpen.opened_at.desc())
        .first()
    )
    if existing:
        existing.opened_at = utcnow()
        if existing.embedding is None and article.title_embedding:
            existing.embedding = article.title_embedding
        return existing
    signal = ArticleOpen(
        user_id=article.user_id,
        article_id=article.id,
        story_id=story_id,
        title=article.llm_title or article.title or "",
        source_name=article.source_name,
        embedding=article.title_embedding,
        opened_at=utcnow(),
    )
    db.add(signal)
    return signal


def forget_open(db: Session, article: Article) -> int:
    """Take back the open of a story the reader voted down. Does not commit."""
    return db.execute(
        delete(ArticleOpen).where(
            ArticleOpen.user_id == article.user_id,
            or_(
                ArticleOpen.article_id == article.id,
                ArticleOpen.story_id == article.story_id,
            ),
        )
    ).rowcount


def _recent_opens(db: Session, user_id: int) -> list[ArticleOpen]:
    """The reader's opens that still count, newest first."""
    downvoted = select(Article.id).where(
        Article.user_id == user_id, Article.user_vote == -1
    )
    return (
        db.query(ArticleOpen)
        .filter(
            ArticleOpen.user_id == user_id,
            ArticleOpen.opened_at >= retention_cutoff(),
            or_(
                ArticleOpen.article_id.is_(None),
                ArticleOpen.article_id.not_in(downvoted),
            ),
        )
        .order_by(ArticleOpen.opened_at.desc(), ArticleOpen.id.desc())
        .limit(settings.OPEN_SIGNAL_MAX_PER_USER)
        .all()
    )


def boost_for_count(similar_opens: int) -> float:
    """The boost for a new article similar to this many opened stories."""
    minimum = settings.OPEN_MIN_OPENS
    if similar_opens < minimum:
        return 0.0
    steps = max(1, settings.OPEN_FULL_BOOST_OPENS - minimum + 1)
    share = min(1.0, (similar_opens - minimum + 1) / steps)
    return settings.OPEN_MAX_BOOST * share


class OpenBoost:
    """Raises the score of new articles on subjects the reader often opens."""

    def __init__(self, db: Session, user_id: int):
        self.db = db
        self.user_id = user_id
        self._matrices: dict[int, np.ndarray] | None = None

    def _load(self) -> dict[int, np.ndarray]:
        """The unit embeddings of the reader's opens, one matrix per length."""
        if self._matrices is None:
            by_length: dict[int, list[np.ndarray]] = {}
            for signal in _recent_opens(self.db, self.user_id):
                vector = parse_embedding(signal.embedding)
                if vector is not None:
                    by_length.setdefault(len(vector), []).append(_unit(vector))
            self._matrices = {
                length: np.vstack(vectors) for length, vectors in by_length.items()
            }
        return self._matrices

    def similar_opens(self, article: Article) -> int:
        """How many opened stories are about the same subject as the article."""
        vector = parse_embedding(article.title_embedding)
        if vector is None:
            return 0
        matrix = self._load().get(len(vector))
        if matrix is None:
            return 0
        similarities = matrix @ _unit(vector)
        return int(np.count_nonzero(similarities >= settings.OPEN_SIMILARITY_THRESHOLD))

    def apply(self, article: Article) -> bool:
        """Raise the article's score if the reader often opens its subject.

        Call only for an article that got no down-vote penalty. Returns True
        if the score was raised.
        """
        if not article.relevance_score or not article.title_embedding:
            return False
        count = self.similar_opens(article)
        boost = boost_for_count(count)
        if boost <= 0:
            return False
        article.adjusted_relevance_score = min(1.0, article.relevance_score + boost)
        article.score_adjustment_reason = (
            f"You opened {count} articles on a similar subject"
        )
        return True


def is_boost(article: Article) -> bool:
    """Whether the article's adjusted score is a boost rather than a penalty."""
    return (
        article.adjusted_relevance_score is not None
        and article.relevance_score is not None
        and article.adjusted_relevance_score > article.relevance_score
    )


def learned_subjects(db: Session, user_id: int, min_opens: int = 1) -> list[dict]:
    """The subjects the reader opened, grouped by similarity.

    Each subject has the number of opened stories, when the last one was
    opened, a few example titles, their sources and the ids of its opens; the
    most opened first. Subjects with fewer than ``min_opens`` opens are left out.
    """
    groups: list[dict] = []
    for signal in _recent_opens(db, user_id):
        vector = parse_embedding(signal.embedding)
        unit = _unit(vector) if vector is not None else None
        group = None
        if unit is not None:
            group = next(
                (
                    g
                    for g in groups
                    if g["seed"] is not None
                    and len(g["seed"]) == len(unit)
                    and float(g["seed"] @ unit) >= settings.OPEN_SIMILARITY_THRESHOLD
                ),
                None,
            )
        if group is None:
            group = {"seed": unit, "opens": [], "units": []}
            groups.append(group)
        group["opens"].append(signal)
        if unit is not None:
            group["units"].append(unit)

    subjects = []
    for group in groups:
        opens = group["opens"]  # newest first
        if len(opens) < min_opens:
            continue
        sources = []
        for signal in opens:
            if signal.source_name and signal.source_name not in sources:
                sources.append(signal.source_name)
        subjects.append(
            {
                "opens": len(opens),
                "last_opened_at": opens[0].opened_at,
                "example_titles": [s.title for s in opens[:EXAMPLE_TITLES]],
                "sources": sources,
                "open_ids": [s.id for s in opens],
                "units": group["units"],
            }
        )
    subjects.sort(key=lambda s: (s["opens"], s["last_opened_at"]), reverse=True)
    return subjects


def forget_opens(db: Session, user_id: int, open_ids: list[int]) -> int:
    """Delete some of the reader's own opens by id. Commits. Returns how many."""
    removed = db.execute(
        delete(ArticleOpen).where(
            ArticleOpen.user_id == user_id, ArticleOpen.id.in_(open_ids)
        )
    ).rowcount
    db.commit()
    return removed


def prune_opens(db: Session) -> int:
    """Drop opens past the retention, and each reader's oldest beyond the cap.

    Commits. Returns the number of opens removed.
    """
    removed = db.execute(
        delete(ArticleOpen).where(ArticleOpen.opened_at < retention_cutoff())
    ).rowcount
    cap = settings.OPEN_SIGNAL_MAX_PER_USER
    over_cap = (
        db.query(ArticleOpen.user_id)
        .group_by(ArticleOpen.user_id)
        .having(func.count(ArticleOpen.id) > cap)
        .all()
    )
    for (user_id,) in over_cap:
        keep = (
            select(ArticleOpen.id)
            .where(ArticleOpen.user_id == user_id)
            .order_by(ArticleOpen.opened_at.desc(), ArticleOpen.id.desc())
            .limit(cap)
        )
        removed += db.execute(
            delete(ArticleOpen).where(
                ArticleOpen.user_id == user_id,
                ArticleOpen.id.not_in(keep.scalar_subquery()),
            )
        ).rowcount
    db.commit()
    return removed
