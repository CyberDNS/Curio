"""Loosely related stories added to Today.

Stories whose relevance score lies in the band from ``WIDEN_MIN_SCORE`` (0.4)
up to the newspaper's minimum (0.6) can be added to Today. How many depends
on the ``widen_view`` setting (off, few, more) and on the number of regular
Today stories.

Down-votes win: a story the reader voted down, or one similar to their
down-votes, is never chosen and leaves the edition. The check runs against
the down-votes as they are when the page is put together, with the
embeddings Curio already has; it never asks the AI.
"""

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.article import Article
from app.models.settings import UserSettings
from app.services.downvote_handler import DownvoteHandler

logger = logging.getLogger(__name__)

# The reader's setting: how many loosely related stories ("off", "few", "more")
WIDEN_VIEW_KEY = "widen_view"
WIDEN_OFF = "off"
WIDEN_FEW = "few"
WIDEN_MORE = "more"
DEFAULT_WIDEN_VIEW = WIDEN_FEW

# The AI's band for "loosely related to the reader's interests"; the top of
# the band is the newspaper's minimum rating
WIDEN_MIN_SCORE = 0.4


@dataclass(frozen=True)
class Share:
    per_ten: int  # stories per ten regular front-page stories
    most: int


SHARES = {
    WIDEN_FEW: Share(per_ten=1, most=3),
    WIDEN_MORE: Share(per_ten=2, most=5),
}


def widen_view(db: Session, user_id: int) -> str:
    """The reader's choice; no or an unknown setting means the default."""
    setting = (
        db.query(UserSettings)
        .filter(UserSettings.user_id == user_id, UserSettings.key == WIDEN_VIEW_KEY)
        .first()
    )
    value = (setting.value or "").strip().lower() if setting else ""
    if value in (WIDEN_OFF, *SHARES):
        return value
    return DEFAULT_WIDEN_VIEW


def widening_count(choice: str, regular_count: int) -> int:
    """How many widening stories go with this many regular front-page stories.

    At least one as soon as there is a regular story, never more than the
    choice's maximum, and none without regular stories or when switched off.
    """
    share = SHARES.get(choice)
    if share is None or regular_count <= 0:
        return 0
    about = int(regular_count * share.per_ten / 10 + 0.5)
    return max(1, min(share.most, about))


class DownvoteGuard:
    """Tells whether a story is too close to what the reader voted down.

    Builds the down-vote prototypes once, when first needed, and only reuses
    the similarity part of ``DownvoteHandler``: it never makes an AI client.
    The embeddings of the articles it may be asked about (``expect``) are read
    in one statement, and only when the reader has down-votes to compare with.
    """

    def __init__(self, db: Session, user_id: int):
        self._db = db
        self._user_id = user_id
        self._handler = DownvoteHandler(db, user_id)
        self._prototypes: list[np.ndarray] | None = None
        self._expected: set[int] = set()
        self._embeddings: dict[int, str | None] = {}

    def expect(self, articles: Iterable[Article]) -> None:
        """The articles this build may ask about, so that their embeddings
        are read together when first needed."""
        self._expected.update(a.id for a in articles if a.id is not None)

    def _get_prototypes(self) -> list[np.ndarray]:
        if self._prototypes is None:
            self._prototypes = self._handler.get_prototypes()
        return self._prototypes

    def _embedding(self, article: Article) -> str | None:
        if "title_embedding" not in inspect(article).unloaded:
            return article.title_embedding
        if article.id not in self._embeddings:
            wanted = (self._expected - self._embeddings.keys()) | {article.id}
            self._embeddings.update(dict.fromkeys(wanted))
            self._embeddings.update(
                self._db.query(Article.id, Article.title_embedding)
                .filter(Article.user_id == self._user_id, Article.id.in_(wanted))
                .all()
            )
        return self._embeddings[article.id]

    def _looks_downvoted(self, article: Article) -> bool:
        prototypes = self._get_prototypes()
        if not prototypes:
            return False
        embedding = self._embedding(article)
        if not embedding:
            return False
        try:
            vector = np.array(json.loads(embedding), dtype=float)
        except (json.JSONDecodeError, TypeError, ValueError):
            return False
        threshold = settings.DOWNVOTE_SIMILARITY_THRESHOLD
        return any(
            self._handler.cosine_similarity(vector, prototype) >= threshold
            for prototype in prototypes
            if prototype.shape == vector.shape
        )

    def rejects(self, members: Iterable[Article]) -> bool:
        """Whether a story with these articles must not be added as loosely related: one
        was voted down, had its rating lowered for looking like down-voted
        content, or is as similar to the down-votes as the penalty threshold."""
        members = list(members)
        for a in members:
            if a.user_vote == -1:
                return True
            if (
                a.adjusted_relevance_score is not None
                and a.relevance_score is not None
                and a.adjusted_relevance_score < a.relevance_score
            ):
                return True
        return any(self._looks_downvoted(a) for a in members)
