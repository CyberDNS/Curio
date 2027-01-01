"""
Article cleanup service - removes old articles and associated images.

Runs periodically to clean up articles older than 8 days that are not saved.
Articles their reader voted down are kept as long as opened articles count
(``OPEN_SIGNAL_RETENTION_DAYS``), so a down-vote keeps outweighing them.
Also removes orphaned image files and opens past their retention.
"""

import logging
import time
from datetime import timedelta

from sqlalchemy import and_, delete, exists, not_, or_, select
from sqlalchemy.orm import Session

from app.core.clock import as_utc, utcnow
from app.core.config import settings
from app.core.database import begin_write
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.saved_article import SavedArticle
from app.services.image_storage import (
    META_SUFFIX,
    delete_image_files,
    image_references,
    images_dir,
    list_image_files,
    local_image_name,
)
from app.services.subject_learning import prune_opens

logger = logging.getLogger(__name__)

# Articles deleted in one write transaction. Small enough that the lock is
# held for a few milliseconds, large enough that many go quickly.
PORTION_SIZE = 200
# The pause between two portions, in seconds: SQLite's busy handler is not
# fair, so without it a waiting writer might not get the lock in between
PAUSE_SECONDS = 0.05


def _deletable(cutoff_date):
    """Unsaved articles older than the cutoff, except recent down-votes."""
    is_saved = exists(
        select(SavedArticle.id).where(SavedArticle.article_id == Article.id)
    )
    downvote_cutoff = min(
        cutoff_date,
        utcnow() - timedelta(days=settings.OPEN_SIGNAL_RETENTION_DAYS),
    )
    return and_(
        Article.published_date < cutoff_date,
        not_(is_saved),
        or_(
            Article.user_vote.is_(None),
            Article.user_vote != -1,
            Article.published_date < downvote_cutoff,
        ),
    )


class ArticleCleanupService:
    """Service for cleaning up old articles and their images."""

    def __init__(self, db: Session):
        self.db = db

    def cleanup_old_articles(self, days_to_keep: int = 8) -> dict:
        """
        Delete articles older than specified days that are not saved.

        Args:
            days_to_keep: Number of days to keep articles (default 8)

        Returns:
            dict with cleanup statistics
        """
        logger.info(
            f"Starting article cleanup (keeping articles from last {days_to_keep} days)"
        )

        cutoff_date = utcnow() - timedelta(days=days_to_keep)
        deletable = _deletable(cutoff_date)

        # The candidates, read without holding the write lock
        candidate_ids = [
            article_id
            for (article_id,) in self.db.query(Article.id)
            .filter(deletable)
            .order_by(Article.id)
            .all()
        ]

        # Deleted in portions, each in a short write transaction of its own,
        # so that readers building their edition never wait long for the lock
        article_ids: list[int] = []
        image_urls_to_clean: list[str] = []
        for start in range(0, len(candidate_ids), PORTION_SIZE):
            if start:
                # Let the writers that waited meanwhile go first
                time.sleep(PAUSE_SECONDS)
            portion = candidate_ids[start : start + PORTION_SIZE]
            deleted, image_urls = self._delete_portion(portion, deletable)
            article_ids.extend(deleted)
            image_urls_to_clean.extend(image_urls)

        deleted_count = len(article_ids)
        if deleted_count:
            logger.info(f"Deleted {deleted_count} old articles")
        else:
            logger.info("No old articles to delete")

        # Clean up orphaned images
        cleaned_images = self.cleanup_orphaned_images(image_urls_to_clean)

        # Opens outlive their articles, but not their retention
        pruned_opens = prune_opens(self.db)
        if pruned_opens:
            logger.info(f"Dropped {pruned_opens} opened-article signals")

        return {
            "deleted_articles": deleted_count,
            "article_ids": article_ids,
            "cutoff_date": as_utc(cutoff_date).isoformat(),
            "cleaned_images": cleaned_images,
            "pruned_opens": pruned_opens,
        }

    def _delete_portion(self, ids: list[int], deletable) -> tuple[list[int], list]:
        """Delete these articles if they may still go, in one transaction.

        Returns the ids deleted and their image URLs. Whatever pointed at them
        stays without the link: other articles of their story or update, and
        the reader's opens.
        """
        try:
            begin_write(self.db)
            # Checked again under the lock: one may have been saved meanwhile
            rows = (
                self.db.query(Article.id, Article.image_urls)
                .filter(Article.id.in_(ids), deletable)
                .all()
            )
            deleted = [row.id for row in rows]
            if deleted:
                self.db.query(Article).filter(
                    Article.duplicate_of_id.in_(deleted)
                ).update({"duplicate_of_id": None}, synchronize_session=False)
                self.db.query(Article).filter(Article.update_of_id.in_(deleted)).update(
                    {"update_of_id": None}, synchronize_session=False
                )
                # Opens stay, without their article
                self.db.query(ArticleOpen).filter(
                    ArticleOpen.article_id.in_(deleted)
                ).update({"article_id": None}, synchronize_session=False)
                self.db.execute(delete(Article).where(Article.id.in_(deleted)))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        image_urls = [url for row in rows for url in (row.image_urls or [])]
        return deleted, image_urls

    def cleanup_orphaned_images(self, candidate_urls: list[str] | None = None) -> int:
        """
        Remove image files that are no longer referenced by any article.

        Args:
            candidate_urls: Image URLs to check. None checks every file in the
                image folder; an empty list checks nothing.

        Returns:
            Number of images deleted
        """
        directory = images_dir()
        if not directory.exists():
            logger.info("Images directory does not exist, skipping cleanup")
            return 0

        if candidate_urls is None:
            candidates = {
                name
                for name in list_image_files(directory)
                if not name.endswith(META_SUFFIX)
            }
        else:
            candidates = {local_image_name(url) for url in candidate_urls} - {None}
        if not candidates:
            logger.info("Cleaned up 0 orphaned images")
            return 0

        references, _ = image_references(self.db)
        orphaned = sorted(candidates - references.keys())
        deleted_count = len(delete_image_files(directory, orphaned))

        logger.info(f"Cleaned up {deleted_count} orphaned images")
        return deleted_count

    def get_cleanup_stats(self, days_to_keep: int = 8) -> dict:
        """
        Get statistics about what would be cleaned up (dry run).

        Args:
            days_to_keep: Number of days to keep articles

        Returns:
            dict with statistics
        """
        cutoff_date = utcnow() - timedelta(days=days_to_keep)

        # Count articles that would be deleted
        is_saved = exists(
            select(SavedArticle.id).where(SavedArticle.article_id == Article.id)
        )

        deletable_count = self.db.query(Article).filter(_deletable(cutoff_date)).count()

        # Count saved articles (will be kept)
        saved_count = (
            self.db.query(Article)
            .filter(Article.published_date < cutoff_date)
            .filter(is_saved)
            .count()
        )

        return {
            "cutoff_date": as_utc(cutoff_date).isoformat(),
            "articles_to_delete": deletable_count,
            "old_saved_articles_kept": saved_count,
            "days_to_keep": days_to_keep,
        }


def cleanup_old_articles(db: Session, days_to_keep: int = 8) -> dict:
    """
    Convenience function to run article cleanup.

    Args:
        db: Database session
        days_to_keep: Number of days to keep articles (default 8)

    Returns:
        dict with cleanup results
    """
    service = ArticleCleanupService(db)
    return service.cleanup_old_articles(days_to_keep)
