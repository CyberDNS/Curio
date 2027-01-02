import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.llm_processor import LLMProcessor
from app.services.newspaper_generator import NewspaperGenerator
from app.services.rss_fetcher import RSSFetcher

logger = logging.getLogger(__name__)


class FeedScheduler:
    def __init__(self):
        self.scheduler = AsyncIOScheduler()

    async def fetch_and_process(self):
        """
        Fetch RSS feeds and process with LLM.

        New pipeline:
        1. Fetch new articles from RSS feeds (7-day window for duplicate prevention)
        2. Clean up old articles (>8 days)
        3. Rate all unrated articles with LLM, per user (classify + score + deduplicate)
        4. Generate/update newspapers for all users (rule-based, incremental)
        """
        # New sources are fetched between two regular updates, never during one
        from app.services.first_fetch import update_guard

        async with update_guard():
            await self._fetch_and_process()

    async def _fetch_and_process(self):
        db = SessionLocal()
        try:
            # Fetch new articles from last 7 days (URL-based dedup)
            fetcher = RSSFetcher(db)
            article_count = await fetcher.fetch_all_feeds(days_back=7)
            logger.info(f"Scheduled fetch completed: {article_count} new articles")

            # Search the sites of feeds that have been failing for a day
            # for a new address (a suggestion the user accepts or not)
            from app.services.feed_repair import repair_failing_feeds

            try:
                await repair_failing_feeds(db)
            except Exception as e:
                logger.error(f"Searching for new addresses of failing feeds: {e!r}")
                db.rollback()

            # Clean up old articles (>8 days) and their images
            from app.services.article_cleanup import cleanup_old_articles

            # Runs in a worker thread: it deletes files and must not block the app
            cleanup_result = await asyncio.to_thread(
                cleanup_old_articles, db, days_to_keep=8
            )
            logger.info(
                f"Cleanup completed: {cleanup_result['deleted_articles']} articles "
                f"and {cleanup_result['cleaned_images']} images deleted"
            )

            # Rate all unrated articles of all users with LLM
            # (Classification, scoring, duplicate detection)
            processor = LLMProcessor(db)
            processed = await processor.process_articles()
            logger.info(f"Processed {processed} articles with LLM")

            # Generate/update newspapers for all users (rule-based curation)
            generator = NewspaperGenerator(db)
            results = await generator.generate_newspapers_for_all_users()
            logger.info(
                f"Generated newspapers: {results['successful']} successful, {results['failed']} failed"
            )

        except Exception as e:
            logger.error(f"Error in scheduled fetch: {str(e)}")
        finally:
            db.close()

    async def check_newsletters(self):
        """Read the newsletter mailbox; rate new issues right away.

        The mailbox is read in a worker thread with its own session. New
        articles are rated and the readers' newspapers updated at once,
        instead of waiting for the next feed run.
        """
        from app.services.newsletter_mailbox import check_and_record

        def check():
            db = SessionLocal()
            try:
                return check_and_record(db)
            finally:
                db.close()

        try:
            result = await asyncio.to_thread(check)
        except Exception as e:
            logger.error(f"Error in newsletter check: {e!r}")
            return
        if not result or not result.readers_with_articles:
            return

        db = SessionLocal()
        try:
            processor = LLMProcessor(db)
            generator = NewspaperGenerator(db)
            for user_id in sorted(result.readers_with_articles):
                await processor.process_articles(user_id=user_id)
                await generator.generate_newspaper_for_user(user_id)
        except Exception as e:
            logger.error(f"Error rating new newsletter issues: {e!r}")
        finally:
            db.close()

    def start(self):
        """Start the scheduler."""
        if settings.newsletters_enabled:
            self.scheduler.add_job(
                self.check_newsletters,
                trigger=IntervalTrigger(
                    minutes=max(1, settings.NEWSLETTER_CHECK_INTERVAL)
                ),
                id="check_newsletters",
                name="Read the newsletter mailbox",
                replace_existing=True,
                max_instances=1,
            )
        self.scheduler.add_job(
            self.fetch_and_process,
            trigger=IntervalTrigger(minutes=settings.RSS_FETCH_INTERVAL),
            id="fetch_feeds",
            name="Fetch RSS feeds and process",
            replace_existing=True,
        )
        self.scheduler.start()
        logger.info(
            f"Scheduler started with interval: {settings.RSS_FETCH_INTERVAL} minutes"
        )

    def next_fetch_at(self):
        """When the next scheduled fetch starts (naive UTC); None when the
        scheduler does not run."""
        from app.core.clock import to_naive_utc

        try:
            job = self.scheduler.get_job("fetch_feeds")
        except Exception:
            return None
        when = getattr(job, "next_run_time", None) if job else None
        return to_naive_utc(when) if when else None

    def shutdown(self):
        """Shutdown the scheduler."""
        self.scheduler.shutdown()
        logger.info("Scheduler shutdown")


# Global scheduler instance
scheduler = FeedScheduler()
