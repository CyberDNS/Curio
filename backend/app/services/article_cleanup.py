"""
Article cleanup service - removes old articles and associated images.

Runs periodically to clean up articles older than 8 days that are not saved.
Also removes orphaned image files.
"""

import logging
from datetime import timedelta

from sqlalchemy import and_, exists, not_
from sqlalchemy.orm import Session

from app.core.clock import as_utc, utcnow
from app.models.article import Article
from app.models.saved_article import SavedArticle
from app.services.image_storage import (
    META_SUFFIX,
    delete_image_files,
    image_references,
    images_dir,
    list_image_files,
    local_image_name,
)

logger = logging.getLogger(__name__)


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

        # Find articles that are:
        # 1. Older than cutoff date
        # 2. Not saved by any user
        # 3. Not duplicates of saved articles (to preserve the original)

        # Subquery to check if article is saved
        from sqlalchemy import select

        is_saved = exists(
            select(SavedArticle.id).where(SavedArticle.article_id == Article.id)
        )

        # Find articles to delete
        articles_to_delete = (
            self.db.query(Article)
            .filter(
                and_(
                    Article.published_date < cutoff_date,
                    not_(is_saved),
                )
            )
            .all()
        )

        # Collect image URLs before deletion
        image_urls_to_clean = []
        for article in articles_to_delete:
            if article.image_urls:
                image_urls_to_clean.extend(article.image_urls)

        deleted_count = len(articles_to_delete)
        article_ids = [a.id for a in articles_to_delete]

        # Delete articles
        if deleted_count > 0:
            # First, break circular dependencies by setting duplicate_of_id to NULL
            # for any articles that reference articles being deleted
            article_ids_set = set(article_ids)
            self.db.query(Article).filter(
                Article.duplicate_of_id.in_(article_ids_set)
            ).update({"duplicate_of_id": None}, synchronize_session=False)
            self.db.commit()

            # Now delete the articles
            for article in articles_to_delete:
                self.db.delete(article)

            self.db.commit()
            logger.info(f"Deleted {deleted_count} old articles")
        else:
            logger.info("No old articles to delete")

        # Clean up orphaned images
        cleaned_images = self.cleanup_orphaned_images(image_urls_to_clean)

        return {
            "deleted_articles": deleted_count,
            "article_ids": article_ids,
            "cutoff_date": as_utc(cutoff_date).isoformat(),
            "cleaned_images": cleaned_images,
        }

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
        from sqlalchemy import select

        cutoff_date = utcnow() - timedelta(days=days_to_keep)

        # Count articles that would be deleted
        is_saved = exists(
            select(SavedArticle.id).where(SavedArticle.article_id == Article.id)
        )

        deletable_count = (
            self.db.query(Article)
            .filter(
                and_(
                    Article.published_date < cutoff_date,
                    not_(is_saved),
                )
            )
            .count()
        )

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
