import asyncio
import hashlib
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import feedparser
import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed
from app.services import system_status
from app.services.image_storage import IMAGE_URL_PREFIX, ImageStorage
from app.services.safe_image_fetch import ImageFetchError, fetch_image

logger = logging.getLogger(__name__)


MAX_FEED_REDIRECTS = 5
PERMANENT_REDIRECT_CODES = {301, 308}


class FeedFetchError(Exception):
    """A feed could not be fetched; the message is a short reason for the user."""


@dataclass
class FeedFetchResult:
    new_articles: int = 0
    error: str | None = None


def describe_fetch_error(error: BaseException) -> str:
    """A short reason for a failed fetch, without URLs or response bodies."""
    if isinstance(error, FeedFetchError):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        if 300 <= code < 400:
            return f"redirect (HTTP {code})"
        return f"HTTP {code}"
    if isinstance(error, httpx.TooManyRedirects):
        return "too many redirects"
    if isinstance(error, httpx.TimeoutException):
        return "timed out"
    if isinstance(error, httpx.ConnectError):
        text = str(error).lower()
        if "refused" in text:
            return "connection refused"
        if "name" in text or "resolve" in text or "nodename" in text:
            return "host not found"
        return "could not connect"
    if isinstance(error, httpx.RequestError):
        return "network error"
    return "unexpected error"


class RSSFetcher:
    def __init__(self, db: Session):
        self.db = db
        self._storage: ImageStorage | None = None
        self._claimed_links: set[str] = set()
        # Image storage state as last written in this run (None: not yet known)
        self._storage_full: bool | None = None

    async def _get_storage(self) -> ImageStorage:
        """The image folder of the current run; listed once per run."""
        if self._storage is None:
            self._storage = ImageStorage(self.db)
            await self._storage.load()
        return self._storage

    async def fetch_feed(
        self,
        feed: Feed,
        days_back: int = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict]:
        """Fetch and parse a single RSS feed; records the feed's health."""
        try:
            articles = await self._download_feed(feed, days_back, client)
        except Exception as e:
            self._record_feed_failure(feed, e)
            self._commit(feed)
            return []
        self._record_feed_success(feed)
        self._commit(feed)
        return articles

    async def _download_feed(
        self,
        feed: Feed,
        days_back: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict]:
        """Download and parse a feed; raises when it cannot be read.

        After the download there is no await, so the caller records the result
        before another feed gets to the session.
        """
        if client is None:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                max_redirects=MAX_FEED_REDIRECTS,
            ) as own_client:
                response = await own_client.get(feed.url)
        else:
            response = await client.get(feed.url)
        response.raise_for_status()

        self._update_moved_feed_url(feed, response)

        parsed = feedparser.parse(response.text)

        # A page that is not a feed parses to nothing; an empty feed has a version
        if not parsed.entries and (parsed.bozo or not parsed.version):
            raise FeedFetchError("not a valid feed")

        # Update feed metadata
        if parsed.feed.get("title"):
            feed.title = parsed.feed.title
        if parsed.feed.get("description"):
            feed.description = parsed.feed.description

        # Calculate cutoff date if days_back is specified
        cutoff_date = None
        if days_back is not None:
            cutoff_date = datetime.now(UTC) - timedelta(days=days_back)

        articles = []
        for entry in parsed.entries:
            published_date = self._parse_date(
                entry.get("published") or entry.get("updated")
            )

            # Skip articles older than cutoff_date if specified
            # Only filter if we have both cutoff_date and a valid published_date
            if cutoff_date and published_date:
                # Ensure both datetimes are timezone-aware for comparison
                if published_date.tzinfo is None:
                    published_date = published_date.replace(tzinfo=UTC)
                if published_date < cutoff_date:
                    continue

            # Extract all image URLs from RSS entry
            extracted_images = self._extract_images(entry)

            article_data = {
                "title": entry.get("title", "No Title"),
                "link": entry.get("link", ""),
                "description": entry.get("summary", entry.get("description", "")),
                "content": (
                    entry.get("content", [{}])[0].get("value", "")
                    if entry.get("content")
                    else ""
                ),
                "author": entry.get("author", ""),
                "published_date": published_date,
                "extracted_images": extracted_images,  # Store temporarily for download
            }
            articles.append(article_data)

        logger.debug(f"Fetched {len(articles)} articles from {feed.url}")
        return articles

    def _record_feed_success(self, feed: Feed) -> None:
        feed.last_fetched = utcnow()
        feed.last_error = None
        feed.last_error_at = None
        feed.failing_since = None

    def _record_feed_failure(self, feed: Feed, error: BaseException) -> None:
        reason = describe_fetch_error(error)
        logger.error(f"Error fetching feed {feed.url}: {reason}: {error!r}")
        now = utcnow()
        feed.last_error = reason
        feed.last_error_at = now
        if feed.failing_since is None:
            feed.failing_since = now

    def _commit(self, feed: Feed) -> None:
        try:
            self.db.commit()
        except Exception as e:
            logger.error(f"Error saving the state of feed {feed.url}: {e!r}")
            self.db.rollback()

    def _update_moved_feed_url(self, feed: Feed, response: httpx.Response) -> None:
        """Store the new address of a feed that moved permanently.

        Only when every redirect hop was permanent. The change is committed by
        the caller together with the other feed updates.
        """
        try:
            history = list(response.history)
            if not history:
                return
            if not all(r.status_code in PERMANENT_REDIRECT_CODES for r in history):
                return

            old_url = feed.url
            new_url = str(response.url)
            if new_url == old_url:
                return

            if old_url.lower().startswith("https://") and new_url.lower().startswith(
                "http://"
            ):
                logger.info(
                    f"Not updating address of feed {feed.id} from {old_url} to "
                    f"{new_url}: redirect downgrades https to http"
                )
                return

            duplicate = (
                self.db.query(Feed)
                .filter(
                    Feed.user_id == feed.user_id,
                    Feed.url == new_url,
                    Feed.id != feed.id,
                )
                .first()
            )
            if duplicate:
                logger.info(
                    f"Not updating address of feed {feed.id} from {old_url} to "
                    f"{new_url}: another feed of this user already uses it"
                )
                return

            feed.url = new_url
            logger.info(
                f"Feed {feed.id} moved permanently: address changed from "
                f"{old_url} to {new_url}"
            )
        except Exception as e:
            logger.warning(f"Could not process redirect of feed {feed.id}: {e}")

    async def fetch_single_feed(
        self, feed: Feed, days_back: int = None
    ) -> FeedFetchResult:
        """Fetch a single feed and store articles with image caching."""
        [result] = await self._fetch_feeds([feed], days_back)
        logger.info(f"Fetched {result.new_articles} new articles from {feed.url}")
        return result

    async def fetch_all_feeds(
        self, days_back: int = None, user_id: int | None = None
    ) -> int:
        """Fetch all active feeds (of one user, if given) and store articles.

        Feeds are fetched FEED_FETCH_CONCURRENCY at a time.
        """
        query = self.db.query(Feed).filter(Feed.is_active.is_(True))
        if user_id is not None:
            query = query.filter(Feed.user_id == user_id)
        feeds = query.all()
        results = await self._fetch_feeds(feeds, days_back)
        total_articles = sum(result.new_articles for result in results)
        logger.info(f"Fetched total of {total_articles} new articles")
        return total_articles

    async def _fetch_feeds(
        self, feeds: list[Feed], days_back: int | None
    ) -> list[FeedFetchResult]:
        """One fetch run: list the image folder once, then fetch feeds in parallel.

        Network work (feed, images) runs in parallel. Database work runs
        between awaits only, so one feed's rows never mix with another's in
        the shared session.
        """
        from app.core.config import settings

        self._storage = ImageStorage(self.db)
        await self._storage.load()
        self._claimed_links = set()

        feed_urls = [feed.url for feed in feeds]
        semaphore = asyncio.Semaphore(max(1, settings.FEED_FETCH_CONCURRENCY))

        async with httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
            max_redirects=MAX_FEED_REDIRECTS,
        ) as client:

            async def fetch_one(feed: Feed) -> FeedFetchResult:
                async with semaphore:
                    return await self._fetch_and_store(feed, client, days_back)

            results = await asyncio.gather(
                *(fetch_one(feed) for feed in feeds), return_exceptions=True
            )

        outcomes = []
        for url, result in zip(feed_urls, results, strict=True):
            if isinstance(result, BaseException):
                logger.error(f"Error fetching feed {url}: {result!r}")
                result = FeedFetchResult(error=describe_fetch_error(result))
            outcomes.append(result)
        return outcomes

    async def _fetch_and_store(
        self, feed: Feed, client: httpx.AsyncClient, days_back: int | None
    ) -> FeedFetchResult:
        """Fetch one feed, record its health, download the images of its new
        articles and store them."""
        # Records and commits the feed's health on its own, so that a failing
        # article cannot undo it; a success clears last_error.
        articles_data = await self.fetch_feed(feed, days_back=days_back, client=client)
        if feed.last_error:
            return FeedFetchResult(error=feed.last_error)

        new_articles = self._claim_new_articles(articles_data)

        for article_data in new_articles:
            image_urls = []
            for img_url in article_data.pop("extracted_images", []):
                local_path = await self._download_image(img_url, client)
                # If the download fails, keep the original URL
                image_urls.append(local_path or img_url)
            article_data["image_urls"] = image_urls

        return FeedFetchResult(new_articles=self._store_articles(feed, new_articles))

    def _claim_new_articles(self, articles_data: list[dict]) -> list[dict]:
        """Articles not in the database yet and not taken by another feed of this run."""
        links = list({a["link"] for a in articles_data})
        existing = set()
        for i in range(0, len(links), 500):
            chunk = links[i : i + 500]
            existing.update(
                link
                for (link,) in self.db.query(Article.link)
                .filter(Article.link.in_(chunk))
                .all()
            )

        new_articles = []
        for article_data in articles_data:
            link = article_data["link"]
            if link in existing or link in self._claimed_links:
                continue
            self._claimed_links.add(link)
            new_articles.append(article_data)
        return new_articles

    def _store_articles(self, feed: Feed, articles_data: list[dict]) -> int:
        """Store a feed's new articles; a bad article does not lose the others."""
        if not articles_data:
            return 0
        feed_id, user_id = feed.id, feed.user_id

        try:
            self.db.add_all(
                Article(user_id=user_id, feed_id=feed_id, **data)
                for data in articles_data
            )
            self.db.commit()
            return len(articles_data)
        except Exception as e:
            self.db.rollback()
            logger.warning(f"Storing articles one by one after error: {e}")

        stored = 0
        for data in articles_data:
            try:
                self.db.add(Article(user_id=user_id, feed_id=feed_id, **data))
                self.db.commit()
                stored += 1
            except Exception as e:
                # Handle duplicate key or other errors for individual articles
                logger.error(f"Skipping article {data.get('link')}: {str(e)}")
                self.db.rollback()
        return stored

    def _record_storage_state(self, full: bool) -> None:
        """Record whether images are refused because the storage is full.

        Written through its own session, so that a rollback of the articles
        in the shared session cannot lose it; only written when it changes.
        """
        if self._storage_full is full:
            return
        try:
            system_status.record_storage_state(self.db.get_bind(), full)
            self._storage_full = full
        except Exception as e:
            logger.error(f"Could not record the image storage state: {e!r}")

    def _parse_date(self, date_string: str | None) -> datetime | None:
        """Parse various date formats from RSS feeds."""
        if not date_string:
            return None

        try:
            from email.utils import parsedate_to_datetime

            return parsedate_to_datetime(date_string)
        except (TypeError, ValueError):
            try:
                return datetime.fromisoformat(date_string.replace("Z", "+00:00"))
            except ValueError:
                logger.warning(f"Could not parse date: {date_string}")
                return None

    def _extract_images(self, entry: dict) -> list[str]:
        """Extract all image URLs from an RSS feed entry."""
        images = []

        # Try media:content or media:thumbnail (common in RSS 2.0 feeds)
        if hasattr(entry, "media_content") and entry.media_content:
            for media in entry.media_content:
                if media.get("medium") == "image" or media.get("type", "").startswith(
                    "image/"
                ):
                    url = media.get("url")
                    if url:
                        images.append(url)

        if hasattr(entry, "media_thumbnail") and entry.media_thumbnail:
            for thumb in entry.media_thumbnail:
                url = thumb.get("url")
                if url:
                    images.append(url)

        # Try enclosures (podcasts and some feeds use this)
        if hasattr(entry, "enclosures") and entry.enclosures:
            for enclosure in entry.enclosures:
                if enclosure.get("type", "").startswith("image/"):
                    url = enclosure.get("href") or enclosure.get("url")
                    if url:
                        images.append(url)

        # Try to parse HTML content for images
        content_html = None
        if entry.get("content"):
            content_html = entry.content[0].get("value", "")
        elif entry.get("summary"):
            content_html = entry.summary

        if content_html:
            soup = BeautifulSoup(content_html, "html.parser")

            # First try to find og:image meta tag
            og_image = soup.find("meta", property="og:image")
            if og_image and og_image.get("content"):
                images.append(og_image["content"])

            # Find all img tags
            img_tags = soup.find_all("img")
            for img in img_tags:
                if img.get("src"):
                    img_url = img["src"]
                    # Filter out tracking pixels and small images
                    if self._is_valid_image(img_url, img):
                        images.append(img_url)

        # Remove duplicates while preserving order
        return list(dict.fromkeys(images))

    def _is_valid_image(self, url: str, img_tag) -> bool:
        """Check if the image URL is likely a real content image."""

        # Filter out common tracking pixel patterns
        tracking_patterns = [
            r"1x1",
            r"pixel",
            r"tracker",
            r"beacon",
            r"analytics",
        ]

        url_lower = url.lower()
        for pattern in tracking_patterns:
            if re.search(pattern, url_lower):
                return False

        # Check image dimensions if available
        width = img_tag.get("width")
        height = img_tag.get("height")

        if width and height:
            try:
                w = int(width)
                h = int(height)
                # Reject very small images (likely tracking pixels)
                if w < 50 or h < 50:
                    return False
            except ValueError:
                pass

        return True

    async def _download_image(
        self, image_url: str, client: httpx.AsyncClient
    ) -> str | None:
        """Download an image with security validation and save it locally.

        Security features:
        - File size limit enforcement (MAX_IMAGE_SIZE per file)
        - Internal addresses refused, also behind redirects (safe_image_fetch)
        - Content-Type and magic byte validation, raster images only (no SVG)
        - Total storage limit (MAX_TOTAL_STORAGE); old images make room
        """
        try:
            # Skip if already a local path
            if image_url.startswith("/media/"):
                return image_url

            from app.core.config import settings

            storage = await self._get_storage()

            # Generate a unique filename based on URL hash using SHA-256
            # SHA-256 is cryptographically stronger than MD5 and resistant to collision attacks
            url_hash = hashlib.sha256(image_url.encode()).hexdigest()

            # Get file extension from URL or default to .jpg
            ext = os.path.splitext(image_url.split("?")[0])[1]
            if not ext or ext not in [
                ".jpg",
                ".jpeg",
                ".png",
                ".gif",
                ".webp",
                ".avif",
            ]:
                ext = ".jpg"

            filename = f"{url_hash}{ext}"

            # Check if image already exists (from the folder listing of this run)
            was_in_use = storage.is_in_use(filename)
            # Claimed before any await, so eviction can't delete it meanwhile
            if storage.claim(filename):
                # Collision detection: the .meta sidecar holds the original URL.
                # Without one, assume it's the correct file (legacy).
                stored_url = await storage.original_url(filename)
                if stored_url is None or stored_url == image_url:
                    return f"{IMAGE_URL_PREFIX}{filename}"
                if not was_in_use:
                    storage.release(filename)
                # Hash collision detected! Add timestamp suffix to make unique
                logger.warning(f"Hash collision detected for {image_url}")
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                filename = f"{url_hash}_{timestamp}{ext}"

            if storage.full:
                logger.warning(
                    f"Image storage is full ({storage.total} bytes) with images of "
                    f"saved articles. Cannot download {image_url}"
                )
                self._record_storage_state(full=True)
                return None

            # Fetch with the same checks as the image proxy: no internal
            # addresses (also not through redirects), raster images only.
            try:
                image = await fetch_image(
                    image_url, client, max_size=settings.MAX_IMAGE_SIZE
                )
            except ImageFetchError as e:
                logger.warning(f"Skipped image {image_url}: {e}")
                return None
            content = image.content
            mime_type = image.content_type

            # Save the image and its metadata file (the original URL, for
            # collision detection and as fallback when the image is removed)
            if not await storage.save(filename, content, image_url):
                logger.warning(
                    f"Image storage is full ({storage.total} bytes) with images of "
                    f"saved articles. Cannot download {image_url}"
                )
                self._record_storage_state(full=True)
                return None
            self._record_storage_state(full=False)

            logger.debug(
                f"Downloaded and validated image: {filename} ({len(content)} bytes, type: {mime_type})"
            )
            return f"{IMAGE_URL_PREFIX}{filename}"

        except httpx.RequestError as e:
            logger.warning(f"Network error downloading image {image_url}: {str(e)}")
            return None
        except Exception as e:
            logger.warning(f"Failed to download image {image_url}: {str(e)}")
            return None
