"""New sources are fetched and rated right after they are added.

Adding a source (by hand, as a topic, as a personal address or from an
imported feed list) puts it into one queue in memory. One worker takes the
queue in batches: it fetches only those sources, rates the unrated articles
of their readers and updates their newspapers, the way the regular update
does. Sources added while a batch runs go into the next batch.

The worker and the regular update take turns through one guard, so they
never fetch or rate at the same time. Rating stays guarded per article as
well, so nothing is rated twice, and the daily AI limits hold as in every
rating run. After a restart, a source still waiting is fetched by the next
regular update, which takes every source not fetched yet.
"""

import asyncio
import logging
import weakref
from collections.abc import Callable, Iterable

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.feed import NEWSLETTER, Feed
from app.models.user import User, UserState

logger = logging.getLogger(__name__)

# How far back the first fetch of a source goes, as the regular update
DAYS_BACK = 7

_guards: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def update_guard() -> asyncio.Lock:
    """The guard the first fetches and the regular update take turns with."""
    loop = asyncio.get_running_loop()
    guard = _guards.get(loop)
    if guard is None:
        guard = _guards[loop] = asyncio.Lock()
    return guard


class FirstFetches:
    def __init__(self, session_factory: Callable[[], Session] = SessionLocal):
        self._session_factory = session_factory
        # feed id -> user id, waiting for the next batch
        self._waiting: dict[int, int] = {}
        # feed id -> user id of the batch being fetched and rated
        self._running: dict[int, int] = {}
        self._draining = False

    def add(self, feeds: Iterable[Feed]) -> list[int]:
        """Queue new sources; newsletters come by email and are left out.

        Returns the ids queued. The caller starts ``run`` in the background.
        """
        queued = []
        for feed in feeds:
            if feed.source_type == NEWSLETTER or not feed.is_active:
                continue
            self._waiting[feed.id] = feed.user_id
            queued.append(feed.id)
        return queued

    def busy_for(self, user_id: int) -> bool:
        """Whether a new source of this reader waits or is fetched and rated."""
        return user_id in self._waiting.values() or user_id in self._running.values()

    def is_queued(self, feed_id: int) -> bool:
        return feed_id in self._waiting or feed_id in self._running

    async def run(self) -> None:
        """Work through the queue; returns at once when a run is going on."""
        if self._draining:
            return
        self._draining = True
        try:
            while self._waiting:
                async with update_guard():
                    batch, self._waiting = self._waiting, {}
                    self._running = batch
                    try:
                        await self._run_batch(batch)
                    except Exception as e:
                        logger.error(f"Error fetching new sources: {e!r}")
                    finally:
                        self._running = {}
        finally:
            self._draining = False

    async def _run_batch(self, batch: dict[int, int]) -> None:
        from app.services.llm_processor import LLMProcessor
        from app.services.newspaper_generator import NewspaperGenerator
        from app.services.rss_fetcher import RSSFetcher

        db = self._session_factory()
        try:
            # A source the regular update fetched meanwhile is not fetched again
            feeds = (
                db.query(Feed)
                .join(User, User.id == Feed.user_id)
                .filter(
                    Feed.id.in_(list(batch)),
                    Feed.is_active.is_(True),
                    Feed.last_fetched.is_(None),
                    Feed.source_type != NEWSLETTER,
                    User.state == UserState.ACTIVE,
                )
                .all()
            )
            if feeds:
                results = await RSSFetcher(db).fetch_feeds(feeds, days_back=DAYS_BACK)
                new = sum(result.new_articles for result in results)
                logger.info(f"Fetched {len(feeds)} new sources: {new} new articles")

            processor = LLMProcessor(db)
            generator = NewspaperGenerator(db)
            for user_id in sorted(set(batch.values())):
                try:
                    await processor.process_articles(user_id=user_id)
                    await generator.generate_newspaper_for_user(user_id)
                except Exception as e:
                    logger.error(
                        f"Error rating the new articles of user {user_id}: {e!r}"
                    )
                    db.rollback()
        finally:
            db.close()


# Global queue of the app
first_fetches = FirstFetches()
