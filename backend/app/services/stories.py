"""Stories: one subject, one story, whatever the source or the language.

Articles about the same subject form a flat group per reader (see
``Article.duplicate_of_id``). Which article leads a story is chosen when the
newspaper is put together, so that the reader's story language applies
without touching the data. Opening any article of a story, or dismissing it,
counts for the whole story.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select, union_all
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.article import Article
from app.models.settings import UserSettings
from app.services.duplicate_detector import (
    current_part,
    earlier_ids,
    lead_key,
    newest_update,
    seen_before_update,
)
from app.services.subscriptions import ranking_score, score

# The reader's setting: the language whose version of a story leads.
# Empty (or no setting) means no preference: the most relevant article leads.
STORY_LANGUAGE_KEY = "story_language"

# An English subject line is one short line; longer answers are cut
MAX_SUBJECT_LENGTH = 300

# How much each further source covering a story adds to its importance, and
# for how many further sources at most. Small on purpose: it decides between
# stories of (nearly) equal rating, but never lifts a story above one rated
# clearly higher, and it never helps a story past the newspaper's minimum
# rating, which the rating alone has to meet.
SOURCE_BONUS = 0.01
MAX_SOURCE_BONUS_COUNT = 3

_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


def language_code(value) -> str | None:
    """A language code from the AI's answer ("FR", "fr-BE" → "fr"), or None."""
    if not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-").split("-")[0]
    return code if _LANGUAGE.match(code) else None


def subject_line(value) -> str | None:
    """The English subject line from the AI's answer, or None."""
    if not isinstance(value, str):
        return None
    line = " ".join(value.split())
    return line[:MAX_SUBJECT_LENGTH] or None


def story_language(db: Session, user_id: int) -> str | None:
    """The reader's story language, or None for no preference."""
    setting = (
        db.query(UserSettings)
        .filter(UserSettings.user_id == user_id, UserSettings.key == STORY_LANGUAGE_KEY)
        .first()
    )
    return language_code(setting.value) if setting else None


def pick_lead(
    members: Iterable[Article],
    language: str | None = None,
    preferences: Mapping[int, int] | None = None,
    placed: Article | None = None,
) -> Article:
    """The article that leads a story for its reader.

    A version in the reader's story language goes first; then the usual rule
    (``lead_key``): not locked behind a paywall, from the source the reader
    prefers, most relevant, earliest. The article a story was ``placed`` with
    in today's edition keeps the lead unless language or paywall decide.
    """

    def key(a: Article) -> tuple:
        free, *rest = lead_key(a, preferences)
        return (
            language is not None and a.language == language,
            free,
            a is placed,
            *rest,
        )

    return max(members, key=key)


def was_seen(articles: Iterable[Article]) -> bool:
    """Whether the reader saw any of these articles: on screen for a moment,
    opened or dismissed. The one rule for "not seen yet" on story level, for
    the menu counts, the "New" mark and the order of the page."""
    return any(a.is_shown or a.is_read or a.is_dismissed for a in articles)


@dataclass
class Story:
    """The articles of one story of one reader."""

    id: int
    members: list[Article] = field(default_factory=list)
    lead: Article | None = None

    @property
    def current(self) -> list[Article]:
        """The articles from the story's newest update on; all of them when
        it never came back as an update. Only they decide the story's state
        and importance: the earlier part is what the reader already saw."""
        return current_part(self.members)

    @property
    def update(self) -> Article | None:
        """The article that brought the story back as an update, if it did."""
        return newest_update(self.members)

    @property
    def seen_before_update(self) -> Article | None:
        """What the reader saw of the story before its newest update."""
        return seen_before_update(self.members)

    @property
    def earlier_ids(self) -> set[int]:
        """The ids of the articles before the story's newest update."""
        return earlier_ids(self.members)

    @property
    def others(self) -> list[Article]:
        """Every article but the lead: the current part best first, then the
        earlier part, best first."""
        earlier = self.earlier_ids
        rest = [a for a in self.members if a is not self.lead]
        return sorted(
            rest, key=lambda a: (a.id not in earlier, *lead_key(a)), reverse=True
        )

    @property
    def left_front_page(self) -> bool:
        """Seen, opened or dismissed: any of its articles was on screen for a
        moment, clicked, or dismissed. It goes to the bottom of its section,
        not the front page. Since an update, only the update and what joined
        it count."""
        return was_seen(self.current)

    @property
    def opened_or_dismissed(self) -> bool:
        return any(a.is_read or a.is_dismissed for a in self.current)

    def left_front_page_before(self, moment: datetime) -> bool:
        """Seen, opened or dismissed before this moment (naive UTC). Since an
        update, only the update and what joined it count. An article without
        a time counts as dealt with now."""
        return any(
            (a.is_shown or a.is_read or a.is_dismissed)
            and a.seen_at is not None
            and a.seen_at < moment
            for a in self.current
        )

    @property
    def score(self) -> float:
        return max(score(a) for a in self.current)

    @property
    def ranking(self) -> float:
        return max(ranking_score(a) for a in self.current)

    @property
    def source_count(self) -> int:
        """How many distinct sources (feeds) cover this story; an article
        without a feed counts as a source of its own."""
        return len({a.feed_id or -a.id for a in self.current})

    @property
    def importance(self) -> float:
        """How much the story matters to its reader: its ranking (the rating
        after down-votes, learned interests and paywall demotion), raised a
        little for each further source that covers it."""
        further = min(self.source_count - 1, MAX_SOURCE_BONUS_COUNT)
        return self.ranking + SOURCE_BONUS * further

    @property
    def importance_key(self) -> tuple[float, int]:
        """Sorts stories by importance, more sources first on a tie."""
        return (self.importance, self.source_count)


def load_stories(
    db: Session,
    user_id: int,
    articles: Iterable[Article],
    language: str | None = None,
    processed_only: bool = True,
    preferences: Mapping[int, int] | None = None,
    edition_date: str | None = None,
) -> dict[int, Story]:
    """The reader's stories of these articles, with all their members.

    Only the reader's own articles take part, whatever the links say.
    Returns the stories by story id, each with its lead chosen from its
    current part. With an ``edition_date``, a story already placed in that
    day's edition keeps the article it was placed with (``pick_lead``), so the
    page holds still, unless the story came back as an update since.
    """
    articles = [a for a in articles if a.user_id == user_id]
    story_ids = {a.story_id for a in articles}
    members: dict[int, Article] = {a.id: a for a in articles}
    ids = list(story_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        # The roots and the members of the stories: the ids come from two
        # index searches in one statement; as one condition joined with "or",
        # SQLite would read every article of the reader
        ids_in_stories = union_all(
            select(Article.id).where(Article.user_id == user_id, Article.id.in_(chunk)),
            select(Article.id).where(
                Article.user_id == user_id, Article.duplicate_of_id.in_(chunk)
            ),
        )
        query = db.query(Article).filter(Article.id.in_(ids_in_stories))
        if processed_only:
            query = query.filter(Article.summary.isnot(None))
        for a in query.all():
            members.setdefault(a.id, a)

    stories: dict[int, Story] = {}
    for a in members.values():
        story = stories.setdefault(a.story_id, Story(id=a.story_id))
        story.members.append(a)
    for story in stories.values():
        # Since an update, the story is led from its current part: the article
        # the reader saw gives way, also in today's edition
        current = story.current
        placed = next(
            (
                a
                for a in current
                if edition_date and edition_date in (a.newspaper_appearances or {})
            ),
            None,
        )
        story.lead = pick_lead(current, language, preferences, placed)
    return stories


def set_story_dismissed(db: Session, article: Article, dismissed: bool) -> None:
    """Dismiss (or bring back) the whole story of an article."""
    stories = load_stories(db, article.user_id, [article], processed_only=False)
    for member in stories[article.story_id].members:
        member.is_dismissed = dismissed
        if dismissed and member.seen_at is None:
            member.seen_at = utcnow()
