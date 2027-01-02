"""A new reader's first steps: interests, sources, sections, first newspaper.

A reader without any source sees the setup on the front page until they make
their first newspaper or skip it; after that it never comes back. Where they
are is one per-user setting:

- not set: a reader with no source gets the setup, one with sources never does
- ``open``: the setup has begun (a source was added in it); it stays until
  the reader makes the first newspaper or skips
- ``making``: the first newspaper is being made
- ``done`` or ``skipped``: finished for good

Sources added in the setup are not fetched one by one: fetching starts with
"Make my first newspaper", so that the first articles are rated by the
interests the reader has just entered.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.article import Article
from app.models.feed import NEWSLETTER, Feed
from app.models.newspaper import Newspaper
from app.models.settings import UserSettings
from app.models.system_status import SystemStatus
from app.models.user import User
from app.services import ai_usage
from app.services.first_fetch import first_fetches
from app.services.system_status import STATUS_ID
from app.services.users import is_admin

KEY = "first_steps"
OPEN = "open"
MAKING = "making"
DONE = "done"
SKIPPED = "skipped"

# What the front page shows
SETUP = "setup"
NONE = "none"

# Why the first newspaper is not coming
AI_FAILING = "ai_failing"
LIMIT_REACHED = "limit_reached"
SOURCES_UNREADABLE = "sources_unreadable"
NO_ARTICLES = "no_articles"
NOT_RATED = "not_rated"
EDITION_EMPTY = "edition_empty"


def get_state(db: Session, user_id: int) -> str | None:
    setting = (
        db.query(UserSettings)
        .filter(UserSettings.user_id == user_id, UserSettings.key == KEY)
        .first()
    )
    return setting.value if setting else None


def set_state(db: Session, user_id: int, value: str) -> None:
    setting = (
        db.query(UserSettings)
        .filter(UserSettings.user_id == user_id, UserSettings.key == KEY)
        .first()
    )
    if setting:
        setting.value = value
    else:
        db.add(UserSettings(user_id=user_id, key=KEY, value=value))
    db.commit()


def _source_count(db: Session, user_id: int) -> int:
    return db.query(Feed).filter(Feed.user_id == user_id).count()


def hold_back_fetch(db: Session, user_id: int, just_added: int) -> bool:
    """Whether sources just added in the setup wait for the first newspaper.

    Only while the setup is open: anywhere else a new source is fetched at
    once. The setup then stays open until it is finished or skipped, also
    when the reader has a source by now.
    """
    state = get_state(db, user_id)
    if state == OPEN:
        return True
    if state is None and _source_count(db, user_id) <= just_added:
        set_state(db, user_id, OPEN)
        return True
    return False


def _fetchable_feeds(db: Session, user_id: int) -> list[Feed]:
    return (
        db.query(Feed)
        .filter(
            Feed.user_id == user_id,
            Feed.is_active.is_(True),
            Feed.source_type != NEWSLETTER,
        )
        .all()
    )


def _edition_has_stories(db: Session, user_id: int) -> bool:
    """Whether today's edition, as the newspaper generator dates it, has stories."""
    edition = (
        db.query(Newspaper)
        .filter(Newspaper.user_id == user_id, Newspaper.date == datetime.now().date())
        .first()
    )
    return bool(edition and (edition.structure or {}).get("today"))


def start(db: Session, user: User) -> bool:
    """Start making the first newspaper; the caller runs ``first_fetches.run``.

    Returns whether anything was queued.
    """
    set_state(db, user.id, MAKING)
    return bool(first_fetches.add(_fetchable_feeds(db, user.id)))


@dataclass
class Progress:
    step: str
    sources: int = 0
    articles: int = 0
    rated: int = 0
    problem: str | None = None
    # Only for administrators: what is wrong with the AI
    ai_error_kind: str | None = None
    resets_at: datetime | None = None
    # The queue was lost (a restart): the caller starts ``first_fetches.run``
    requeued: bool = False


def progress(db: Session, user: User) -> Progress:
    """Where the reader is, and for the first newspaper how far it is."""
    state = get_state(db, user.id)
    sources = _source_count(db, user.id)
    if state in (DONE, SKIPPED):
        return Progress(step=NONE, sources=sources)
    if state == OPEN or (state is None and sources == 0):
        return Progress(step=SETUP, sources=sources)
    if state != MAKING:
        return Progress(step=NONE, sources=sources)

    articles = db.query(Article).filter(Article.user_id == user.id)
    total = articles.count()
    rated = articles.filter(Article.summary.isnot(None)).count()
    busy = first_fetches.busy_for(user.id)
    result = Progress(step=MAKING, sources=sources, articles=total, rated=rated)

    if busy:
        return result
    if _edition_has_stories(db, user.id):
        # The first newspaper is there: the setup never comes back
        set_state(db, user.id, DONE)
        result.step = NONE
        return result

    feeds = _fetchable_feeds(db, user.id)
    if total == 0:
        # Curio restarted before the sources were tried: try them now
        untried = [f for f in feeds if f.last_fetched is None and not f.last_error_at]
        if untried and first_fetches.add(untried):
            result.requeued = True
            return result
        if feeds and all(f.failing_since is not None for f in feeds):
            result.problem = SOURCES_UNREADABLE
        else:
            result.problem = NO_ARTICLES
        return result

    if rated > 0:
        # Rated, but none is recent or close enough to the interests
        result.problem = EDITION_EMPTY
        return result

    # Articles came but none is rated
    system = db.get(SystemStatus, STATUS_ID)
    if system and system.ai_failing_since:
        result.problem = AI_FAILING
        if is_admin(db, user):
            result.ai_error_kind = system.ai_last_error_kind
    elif ai_usage.limit_reached(db, user.id):
        result.problem = LIMIT_REACHED
        result.resets_at = ai_usage.next_reset()
    else:
        result.problem = NOT_RATED
    return result


def reopen(db: Session, user_id: int) -> None:
    """Back to the setup, when the first newspaper could not be made."""
    if get_state(db, user_id) == MAKING and not first_fetches.busy_for(user_id):
        set_state(db, user_id, OPEN)
