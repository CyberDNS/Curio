from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.clock import as_utc
from app.core.database import get_db
from app.models.user import User
from app.services import ai_usage
from app.services.llm_processor import LLMProcessor
from app.services.rss_fetcher import RSSFetcher

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

LIMIT_REACHED_MESSAGE = (
    "Your daily AI limit is reached, so no articles were rated. "
    "Rating continues at 00:00 UTC."
)


def _limit_reached_answer(**fields) -> dict:
    """The answer of a rating action when the user's daily AI limit is reached."""
    return {
        "message": LIMIT_REACHED_MESSAGE,
        "limit_reached": True,
        "resets_at": as_utc(ai_usage.next_reset()).isoformat(),
        **fields,
    }


@router.post("/fetch-feeds")
@limiter.limit("30/minute")
async def fetch_feeds(
    request: Request,
    background_tasks: BackgroundTasks,
    feed_id: int = None,
    days_back: int = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manually trigger RSS feed fetching.

    Args:
        feed_id: Optional specific feed ID to fetch. If None, fetches all feeds.
        days_back: Optional number of days to go back (not currently used, for future implementation)
    """
    from app.models.feed import Feed

    fetcher = RSSFetcher(db)

    if feed_id:
        # Fetch specific feed
        feed = (
            db.query(Feed)
            .filter(Feed.id == feed_id, Feed.user_id == current_user.id)
            .first()
        )
        if not feed:
            raise HTTPException(status_code=404, detail="Feed not found")
        if feed.is_newsletter:
            raise HTTPException(status_code=400, detail="Newsletters arrive by email")

        result = await fetcher.fetch_single_feed(feed, days_back=days_back)
        name = feed.source_title or feed.title or feed.url

        if result.error:
            return {
                "success": False,
                "message": f"Feed '{name}' could not be fetched: {result.error}",
                "new_articles": 0,
                "error": result.error,
            }
        return {
            "success": True,
            "message": f"Feed '{name}' fetched successfully",
            "new_articles": result.new_articles,
            "error": None,
        }
    else:
        # Fetch all of the user's feeds
        article_count = await fetcher.fetch_all_feeds(
            days_back=days_back, user_id=current_user.id
        )
        return {
            "success": True,
            "message": "All feeds fetched",
            "new_articles": article_count,
            "error": None,
        }


@router.post("/process-articles")
@limiter.limit("10/hour")
async def process_articles(
    request: Request,
    days_back: int = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Manually trigger LLM processing of articles.

    Args:
        days_back: Optional number of days to go back for selecting unprocessed articles
    """
    from datetime import timedelta

    from app.core.clock import utcnow
    from app.models.article import Article

    if ai_usage.limit_reached(db, current_user.id):
        return _limit_reached_answer(processed_count=0)

    processor = LLMProcessor(db)

    # If days_back is specified, filter articles by date
    article_ids = None
    if days_back is not None:
        cutoff_date = utcnow() - timedelta(days=days_back)
        articles = (
            db.query(Article)
            .filter(
                Article.user_id == current_user.id,
                Article.summary.is_(None),
                Article.created_at >= cutoff_date,
            )
            .all()
        )
        article_ids = [a.id for a in articles]
        if not article_ids:
            return {
                "message": "Articles processed successfully",
                "processed_count": 0,
            }

    processed = await processor.process_articles(
        article_ids=article_ids, user_id=current_user.id
    )
    if current_user.id in processor.limited_users:
        return {
            **_limit_reached_answer(processed_count=processed),
            "message": (
                f"Rated {processed} articles; then your daily AI limit was "
                "reached. The rest wait until 00:00 UTC."
            ),
        }
    return {"message": "Articles processed successfully", "processed_count": processed}


@router.post("/regenerate-summaries")
@limiter.limit("5/hour")
async def regenerate_summaries(
    request: Request,
    category_id: int = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Regenerate the signed-in user's article summaries."""
    from app.models.category import Category

    if category_id:
        category = (
            db.query(Category)
            .filter(Category.id == category_id, Category.user_id == current_user.id)
            .first()
        )
        if not category:
            raise HTTPException(status_code=404, detail="Category not found")

    # The summaries stay as they are when none could be made again today
    if ai_usage.limit_reached(db, current_user.id):
        return _limit_reached_answer(count=0)

    processor = LLMProcessor(db)
    count = await processor.regenerate_summaries(category_id, user_id=current_user.id)
    if current_user.id in processor.limited_users:
        return {
            **_limit_reached_answer(count=count),
            "message": (
                f"Regenerated {count} summaries; then your daily AI limit was "
                "reached. The rest wait until 00:00 UTC."
            ),
        }
    return {"message": "Summaries regenerated successfully", "count": count}


@router.post("/reprocess-article/{article_id}")
@limiter.limit("20/hour")
async def reprocess_article(
    article_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Reprocess a single article with LLM and recalculate duplicate detection."""
    from app.models.article import Article

    # Reset the article's LLM data and duplicate status
    article = (
        db.query(Article)
        .filter(Article.id == article_id, Article.user_id == current_user.id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # The article keeps its rating when it could not be rated again today
    if ai_usage.limit_reached(db, current_user.id):
        return _limit_reached_answer(processed=False)

    article.summary = None
    article.llm_title = None
    article.llm_subtitle = None
    article.llm_summary = None
    article.llm_category_suggestion = None
    article.relevance_score = 0.0
    # Reset duplicate status to recalculate
    article.is_duplicate = False
    article.duplicate_of_id = None
    article.update_of_id = None
    article.title_embedding = None
    db.commit()

    # Reprocess the article (includes duplicate detection)
    processor = LLMProcessor(db)
    processed = await processor.process_articles(
        article_ids=[article_id], user_id=current_user.id
    )

    return {"message": "Article reprocessed successfully", "processed": processed > 0}


@router.post("/run-full-update")
@limiter.limit("5/hour")
async def run_full_update(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Run the full scheduled update workflow in the background:
    1. Fetch articles from all RSS feeds
    2. Process new articles with LLM
    3. Regenerate today's newspaper

    This does what the scheduler does automatically.
    Returns immediately to prevent 504 timeouts.
    """

    from app.services.newspaper_generator import NewspaperGenerator

    limit_reached = ai_usage.limit_reached(db, current_user.id)

    async def run_full_update_task():
        """Background task for full update to prevent timeouts."""
        # Step 1: Fetch articles from all feeds
        fetcher = RSSFetcher(db)
        await fetcher.fetch_all_feeds(days_back=7, user_id=current_user.id)

        # Step 2: Process articles with LLM (last 24 hours)
        processor = LLMProcessor(db)
        await processor.process_articles(user_id=current_user.id)

        # Step 3: Regenerate today's newspaper
        generator = NewspaperGenerator(db)
        await generator.generate_newspaper_for_user(current_user.id)

    # Run in background to prevent 504 timeout
    background_tasks.add_task(run_full_update_task)

    if limit_reached:
        return {
            "message": (
                "Full update started in background. Your daily AI limit is "
                "reached: new articles are rated from 00:00 UTC."
            ),
            "status": "processing",
            "limit_reached": True,
            "resets_at": as_utc(ai_usage.next_reset()).isoformat(),
        }
    return {
        "message": "Full update started in background. This may take a few minutes.",
        "status": "processing",
    }


@router.post("/download-article-images")
@limiter.limit("30/minute")
async def download_article_images(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Download images for articles that have external URLs."""
    import httpx

    from app.models.article import Article

    articles = db.query(Article).filter(Article.user_id == current_user.id).all()
    updated_count = 0

    # One fetcher for all images: the image folder is listed once
    fetcher = RSSFetcher(db)
    async with httpx.AsyncClient(timeout=30.0) as client:
        for article in articles:
            updated = False

            # Download images if they're external
            if article.image_urls:
                new_urls = []
                for url in article.image_urls:
                    if url.startswith("/static/"):
                        new_urls.append(url)
                    else:
                        local_path = await fetcher._download_image(url, client)
                        if local_path:
                            new_urls.append(local_path)

                if new_urls:
                    article.image_urls = new_urls
                    updated = True

            if updated:
                updated_count += 1

        db.commit()

    return {
        "message": "Article images downloaded successfully",
        "updated_count": updated_count,
    }
