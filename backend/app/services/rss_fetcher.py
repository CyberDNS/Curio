import asyncio
import hashlib
import logging
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta

import feedparser
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.clock import to_naive_utc, utcnow
from app.core.secret_redaction import add_secret_url
from app.models.article import Article
from app.models.feed import NEWSLETTER, TOPIC, Feed
from app.models.user import User, UserState
from app.services import system_status, topic_search
from app.services.article_page import (
    MAX_ARTICLE_PAGES_PER_RUN,
    MAX_PAGE_CHECK_ATTEMPTS,
    PAGE_CHECK_WINDOW,
    ArticlePage,
    ArticlePages,
    PageLimitReachedError,
    article_pages,
)
from app.services.duplicate_detector import repick_leads_for_user
from app.services.full_text import (
    extract_full_text,
    feed_text_length,
    usable_full_text,
)
from app.services.image_storage import IMAGE_URL_PREFIX, ImageStorage
from app.services.news_sitemap import SitemapParseError
from app.services.personal_feeds import load_secret_urls, shortened
from app.services.polite_fetch import RobotsDisallowedError
from app.services.safe_fetch import (
    BlockedAddressError,
    FetchError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    UpstreamStatusError,
    internal_address_refusal,
    open_url,
    read_limited,
)
from app.services.safe_image_fetch import ImageFetchError, fetch_image
from app.services.sitemap_source import (
    NewsSitemapReader,
    NotANewsSitemapError,
    apply_page_metadata,
)
from app.services.topic_search import (
    HeadlineIndex,
    SearchBusyError,
    TopicSearchError,
    clean_link,
    site_name,
    topic_of,
)

logger = logging.getLogger(__name__)


# Largest feed document read, in bytes
MAX_FEED_SIZE = 20 * 1024 * 1024
PERMANENT_REDIRECT_CODES = {301, 308}
# A topic's item is dropped when the reader has an article with the same
# address (without tracking parameters) from this many days back...
TOPIC_SAME_LINK_DAYS = 14
# ...or an almost identical headline from this many days back
TOPIC_SAME_HEADLINE_DAYS = 3
# Requests for a topic's article pages in one run: every page is on another
# site, whose robots.txt is read first
TOPIC_PAGE_REQUESTS = 2 * MAX_ARTICLE_PAGES_PER_RUN + 10


class FeedFetchError(Exception):
    """A feed could not be fetched; the message is a short reason for the user."""


@dataclass
class FeedDownload:
    """A downloaded and parsed feed address, before it is applied to feeds."""

    # Where the feed was read, after redirects (None for a news sitemap)
    final_url: str | None
    redirects: list[int]  # Status of each redirect followed
    title: str | None
    description: str | None
    articles: list[dict]


@dataclass
class FeedFetchResult:
    new_articles: int = 0
    error: str | None = None


def describe_fetch_error(error: BaseException) -> str:
    """A short reason for a failed fetch, without URLs or response bodies."""
    if isinstance(error, FeedFetchError | TopicSearchError):
        return str(error)
    if isinstance(error, RobotsDisallowedError):
        return "not allowed by the site's robots.txt"
    if isinstance(error, BlockedAddressError):
        return internal_address_refusal(error.host)
    if isinstance(error, TooManyRedirectsError):
        return "too many redirects"
    if isinstance(error, UpstreamStatusError):
        return f"HTTP {error.upstream_status}"
    if isinstance(error, ResponseTooLargeError):
        return "too large"
    if isinstance(error, NotANewsSitemapError | SitemapParseError):
        return "not a news sitemap"
    if isinstance(error, FetchError):
        return "could not fetch"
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
        # (user id, link) of the articles taken in this run
        self._claimed_links: set[tuple[int, str]] = set()
        # Image storage state as last written in this run (None: not yet known)
        self._storage_full: bool | None = None
        # Per user: the headlines and cleaned addresses taken in this run
        self._run_headlines: dict[int, HeadlineIndex] = {}
        self._run_clean_links: dict[int, set[str]] = {}
        # Per user: their recent topic articles by cleaned address (id)
        self._topic_links: dict[int, dict[str, int]] = {}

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
        """Fetch and parse a single feed; records the feed's health."""
        try:
            if feed.source_type == "news_sitemap":
                async with NewsSitemapReader() as reader:
                    download = await self._download_news_sitemap(
                        reader, feed.url, days_back
                    )
            elif feed.source_type == TOPIC:
                download = await self._download_topic(feed, days_back)
            else:
                download = await self._download_feed(feed.url, days_back, client)
        except Exception as e:
            self._record_feed_failure(feed, e)
            self._commit(feed)
            return []
        self._apply_download(feed, download)
        self._commit(feed)
        return download.articles

    def _apply_download(self, feed: Feed, download: FeedDownload) -> None:
        """Record a successful download on a feed: new address, metadata, health."""
        if download.final_url is not None:
            self._update_moved_feed_url(feed, download.final_url, download.redirects)
        if download.title:
            feed.title = download.title
        if download.description:
            feed.description = download.description
        self._record_feed_success(feed)

    @staticmethod
    async def _get_feed(
        url: str, client: httpx.AsyncClient
    ) -> tuple[bytes, str, list[int]]:
        """The body of a feed address, where it was found, and the redirects.

        Every hop gets the address check of the image proxy: internal
        addresses only for hosts the operator lists in ALLOWED_INTERNAL_HOSTS.
        """
        redirects: list[int] = []
        async with open_url(url, client, allow_internal=True, redirects=redirects) as (
            response,
            final_url,
        ):
            if response.status_code >= 400:
                raise UpstreamStatusError(response.status_code)
            if 300 <= response.status_code < 400:
                raise FeedFetchError(f"redirect (HTTP {response.status_code})")
            body = await read_limited(response, MAX_FEED_SIZE)
        return body, str(final_url), redirects

    async def _download_feed(
        self,
        url: str,
        days_back: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> FeedDownload:
        """Download and parse a feed address; raises when it cannot be read.

        Touches no feed: the caller applies the result to every feed with
        this address, without an await in between.
        """
        if client is None:
            async with httpx.AsyncClient(timeout=30.0) as own_client:
                body, final_url, redirects = await self._get_feed(url, own_client)
        else:
            body, final_url, redirects = await self._get_feed(url, client)

        parsed = feedparser.parse(body)

        # A page that is not a feed parses to nothing; an empty feed has a version
        if not parsed.entries and (parsed.bozo or not parsed.version):
            raise FeedFetchError("not a valid feed")

        # Calculate cutoff date if days_back is specified
        cutoff_date = None
        if days_back is not None:
            cutoff_date = utcnow() - timedelta(days=days_back)

        articles = []
        for entry in parsed.entries:
            published_date = self._parse_date(
                entry.get("published") or entry.get("updated")
            )

            # Skip articles older than cutoff_date if specified
            if cutoff_date and published_date and published_date < cutoff_date:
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

        logger.debug(f"Fetched {len(articles)} articles from {url}")
        return FeedDownload(
            final_url=final_url,
            redirects=redirects,
            title=parsed.feed.get("title"),
            description=parsed.feed.get("description"),
            articles=articles,
        )

    async def _download_news_sitemap(
        self, reader: NewsSitemapReader, url: str, days_back: int | None
    ) -> FeedDownload:
        """Read a news sitemap; its articles get their page metadata later,
        once it is known which of them are new."""
        title, articles = await reader.read(url, days_back)
        logger.debug(f"Fetched {len(articles)} articles from news sitemap {url}")
        return FeedDownload(
            final_url=None,
            redirects=[],
            title=title,
            description=None,
            articles=articles,
        )

    @staticmethod
    async def _download_topic(feed: Feed, days_back: int | None) -> FeedDownload:
        """Search the news for a topic; the items carry their publisher."""
        try:
            items = await topic_search.search(topic_of(feed))
        except SearchBusyError:
            # Temporary: recorded apart from real failures
            raise
        except TopicSearchError as e:
            raise FeedFetchError(str(e)) from e
        cutoff = utcnow() - timedelta(days=days_back) if days_back is not None else None
        articles = [
            item.as_article()
            for item in items
            if not (cutoff and item.published_date and item.published_date < cutoff)
        ]
        logger.debug(f"Found {len(articles)} articles for topic {feed.id}")
        return FeedDownload(
            final_url=None,
            redirects=[],
            title=None,
            description=None,
            articles=articles,
        )

    def _record_feed_success(self, feed: Feed) -> None:
        feed.last_fetched = utcnow()
        feed.last_error = None
        feed.last_error_at = None
        feed.failing_since = None

    def _record_feed_failure(self, feed: Feed, error: BaseException) -> None:
        if isinstance(error, SearchBusyError):
            self._record_topic_busy(feed)
            return
        reason = describe_fetch_error(error)
        logger.error(f"Error fetching feed {feed.safe_url}: {reason}: {error!r}")
        now = utcnow()
        feed.last_error = reason
        feed.last_error_at = now
        if feed.failing_since is None:
            feed.failing_since = now

    @staticmethod
    def _record_topic_busy(feed: Feed) -> None:
        """The search service asked to search less often: the topic is
        searched again at the next run. Only temporary, so it does not count
        as failing (failing_since stays as it was)."""
        logger.info(f"Topic {feed.id} waits for the next run: {topic_search.BUSY}")
        feed.last_error = topic_search.BUSY
        feed.last_error_at = utcnow()

    def _commit(self, feed: Feed) -> None:
        try:
            self.db.commit()
        except Exception as e:
            logger.error(f"Error saving the state of feed {feed.safe_url}: {e!r}")
            self.db.rollback()

    def _update_moved_feed_url(
        self, feed: Feed, new_url: str, redirects: list[int]
    ) -> None:
        """Store the new address of a feed that moved permanently.

        Only when every redirect hop was permanent. The change is committed by
        the caller together with the other feed updates.
        """
        try:
            if not redirects:
                return
            if not all(code in PERMANENT_REDIRECT_CODES for code in redirects):
                return

            old_url = feed.url
            if new_url == old_url:
                return
            if feed.is_personal:
                # The new address holds the token too: never log it
                add_secret_url(new_url)
            old_label = feed.safe_url
            new_label = shortened(new_url) if feed.is_personal else new_url

            if old_url.lower().startswith("https://") and new_url.lower().startswith(
                "http://"
            ):
                logger.info(
                    f"Not updating address of feed {feed.id} from {old_label} to "
                    f"{new_label}: redirect downgrades https to http"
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
                    f"Not updating address of feed {feed.id} from {old_label} to "
                    f"{new_label}: another feed of this user already uses it"
                )
                return

            feed.url = new_url
            logger.info(
                f"Feed {feed.id} moved permanently: address changed from "
                f"{old_label} to {new_label}"
            )
        except Exception as e:
            logger.warning(f"Could not process redirect of feed {feed.id}: {e}")

    async def fetch_single_feed(
        self, feed: Feed, days_back: int = None
    ) -> FeedFetchResult:
        """Fetch a single feed and store articles with image caching."""
        [result] = await self._fetch_feeds([feed], days_back)
        logger.info(f"Fetched {result.new_articles} new articles from {feed.safe_url}")
        return result

    async def fetch_feeds(
        self, feeds: list[Feed], days_back: int | None = None
    ) -> list[FeedFetchResult]:
        """Fetch just these feeds (one run) and store their articles."""
        return await self._fetch_feeds(feeds, days_back)

    async def fetch_all_feeds(
        self, days_back: int = None, user_id: int | None = None
    ) -> int:
        """Fetch all active feeds (of one user, if given) and store articles.

        Feeds are fetched FEED_FETCH_CONCURRENCY at a time.
        """
        results = await self.fetch_feeds_of_active_users(days_back, user_id)
        total_articles = sum(result.new_articles for result in results)
        logger.info(f"Fetched total of {total_articles} new articles")
        return total_articles

    async def fetch_feeds_of_active_users(
        self, days_back: int | None = None, user_id: int | None = None
    ) -> list[FeedFetchResult]:
        """Fetch the active feeds of active users (of one user, if given).

        Feeds of users who are deactivated or wait for approval are skipped.
        """
        query = (
            self.db.query(Feed)
            .join(User, User.id == Feed.user_id)
            .filter(
                Feed.is_active.is_(True),
                User.state == UserState.ACTIVE,
                Feed.source_type != NEWSLETTER,  # They come by email
            )
        )
        if user_id is not None:
            query = query.filter(Feed.user_id == user_id)
        return await self._fetch_feeds(query.all(), days_back)

    async def _fetch_feeds(
        self, feeds: list[Feed], days_back: int | None
    ) -> list[FeedFetchResult]:
        """One fetch run: list the image folder once, then fetch feeds in parallel.

        Feeds with the same address (of several users) are downloaded once.
        Network work (feed, images) runs in parallel. Database work runs
        between awaits only, so one feed's rows never mix with another's in
        the shared session.
        """
        from app.core.config import settings

        self._storage = ImageStorage(self.db)
        await self._storage.load()
        self._claimed_links = set()
        self._run_headlines = {}
        self._run_clean_links = {}
        self._topic_links = {}

        # The personal addresses of all readers are masked in every log line
        load_secret_urls(self.db)

        # Key: address, source type, and for a personal feed its id: a
        # personal feed is fetched for its reader alone, never grouped
        groups: dict[tuple[str, str, int | None], list[Feed]] = {}
        # Newsletters come by email; they are never fetched, nor grouped
        newsletters = [feed for feed in feeds if feed.source_type == NEWSLETTER]
        feeds_to_fetch = [feed for feed in feeds if feed.source_type != NEWSLETTER]
        for feed in feeds_to_fetch:
            key = (
                feed.url,
                feed.source_type or "rss",
                feed.id if feed.is_personal else None,
            )
            groups.setdefault(key, []).append(feed)
        semaphore = asyncio.Semaphore(max(1, settings.FEED_FETCH_CONCURRENCY))

        # Redirects are followed by hand, each hop checked (safe_fetch)
        async with httpx.AsyncClient(timeout=30.0) as client:

            async def fetch_one(key: tuple[str, str, int | None], group: list[Feed]):
                url, source_type, _ = key
                if source_type == TOPIC:
                    # Waiting for the search service's turn holds no slot
                    return await self._fetch_and_store_topic(
                        group, client, days_back, semaphore
                    )
                async with semaphore:
                    if source_type == "news_sitemap":
                        async with NewsSitemapReader() as reader:
                            return await self._fetch_and_store(
                                url, group, client, days_back, reader
                            )
                    return await self._fetch_and_store(url, group, client, days_back)

            results = await asyncio.gather(
                *(fetch_one(key, group) for key, group in groups.items()),
                return_exceptions=True,
            )

        by_feed: dict[int, FeedFetchResult] = {
            id(feed): FeedFetchResult() for feed in newsletters
        }
        for group, result in zip(groups.values(), results, strict=True):
            if isinstance(result, BaseException):
                logger.error(f"Error fetching feed {group[0].safe_url}: {result!r}")
                error = FeedFetchResult(error=describe_fetch_error(result))
                result = [error] * len(group)
            for feed, outcome in zip(group, result, strict=True):
                by_feed[id(feed)] = outcome
        return [by_feed[id(feed)] for feed in feeds]

    async def _fetch_and_store(
        self,
        url: str,
        feeds: list[Feed],
        client: httpx.AsyncClient,
        days_back: int | None,
        sitemap_reader: NewsSitemapReader | None = None,
    ) -> list[FeedFetchResult]:
        """Download one address for all its feeds, record each feed's health,
        download the images of the new articles once and store a copy of
        each article for every feed's user.

        The pages of the new articles are read, a limited number per run, to
        learn whether the source puts them behind a paywall; then the pages
        of recent articles that could not be checked before (see
        _check_older_pages).

        With a sitemap_reader the address is a news sitemap: its new articles
        also get their description and image from their pages, and only those
        whose page was read are taken (the others stay new for the next run).

        A new article whose feed text is short has its page read to the end,
        when one of its feeds allows it, and keeps the page's main text for the
        AI (see full_text.py)."""
        try:
            if sitemap_reader is not None:
                download = await self._download_news_sitemap(
                    sitemap_reader, url, days_back
                )
            else:
                download = await self._download_feed(url, days_back, client)
        except Exception as e:
            for feed in feeds:
                self._record_feed_failure(feed, e)
                self._commit(feed)
            return [FeedFetchResult(error=describe_fetch_error(e)) for _ in feeds]

        # Each feed's health is committed on its own, so that a failing
        # article cannot undo it; a success clears last_error.
        for feed in feeds:
            self._apply_download(feed, download)
            self._commit(feed)

        new_by_feed = [
            self._claim_new_articles(feed.user_id, download.articles, feed)
            for feed in feeds
        ]
        whole = self._wanting_full_text(feeds, new_by_feed)
        async with self._article_pages(sitemap_reader) as pages:
            if sitemap_reader is not None:
                new_by_feed = await self._add_page_metadata(
                    pages, feeds, new_by_feed, whole
                )
            else:
                await self._check_new_pages(pages, new_by_feed, whole)
            results = await self._store_new_articles(feeds, new_by_feed, client)
            await self._check_older_pages(pages, feeds)
        return results

    async def _fetch_and_store_topic(
        self,
        feeds: list[Feed],
        client: httpx.AsyncClient,
        days_back: int | None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> list[FeedFetchResult]:
        """Search the news once for all readers who follow the same topic,
        record each topic's health, and store each reader's new articles.

        Items the reader already has (same address, or an almost identical
        headline) are dropped, and each topic takes at most
        TOPIC_DAILY_ARTICLES a day, newest first. Their pages are read like a
        news sitemap's: for the description, picture, paywall, main text and
        the publisher's name; those over the run's page limit wait."""
        try:
            download = await self._download_topic(feeds[0], days_back)
        except Exception as e:
            for feed in feeds:
                self._record_feed_failure(feed, e)
                self._commit(feed)
            return [FeedFetchResult(error=describe_fetch_error(e)) for _ in feeds]

        for feed in feeds:
            self._apply_download(feed, download)
            self._commit(feed)

        async with semaphore or nullcontext():
            return await self._store_topic_articles(feeds, download, client)

    async def _store_topic_articles(
        self, feeds: list[Feed], download: FeedDownload, client: httpx.AsyncClient
    ) -> list[FeedFetchResult]:
        new_by_feed = [
            self._claim_topic_articles(feed, download.articles) for feed in feeds
        ]
        whole = self._wanting_full_text(feeds, new_by_feed)
        async with article_pages(TOPIC_PAGE_REQUESTS) as pages:
            pages.max_pages = MAX_ARTICLE_PAGES_PER_RUN
            new_by_feed = await self._add_page_metadata(
                pages, feeds, new_by_feed, whole
            )
            results = await self._store_new_articles(feeds, new_by_feed, client)
            await self._check_older_pages(pages, feeds)
        return results

    def _claim_topic_articles(self, feed: Feed, articles: list[dict]) -> list[dict]:
        """The items of a topic its reader gets in this run, newest first:
        not one the reader already has by address or almost identical
        headline, and no more than what is left of the topic's daily number."""
        from app.core.config import settings

        user_id = feed.user_id
        now = utcnow()
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        taken_today = (
            self.db.query(func.count(Article.id))
            .filter(Article.feed_id == feed.id, Article.created_at >= day_start)
            .scalar()
            if feed.id is not None
            else 0
        )
        left = settings.TOPIC_DAILY_ARTICLES - (taken_today or 0)
        if left <= 0:
            return []

        recent = self.db.query(Article.link, Article.title, Article.created_at).filter(
            Article.user_id == user_id,
            Article.created_at >= now - timedelta(days=TOPIC_SAME_LINK_DAYS),
        )
        known_links: set[str] = set()
        headline_since = now - timedelta(days=TOPIC_SAME_HEADLINE_DAYS)
        known_headlines = HeadlineIndex()
        for link, title, created in recent:
            if link:
                known_links.add(clean_link(link))
            if title and created and created >= headline_since:
                known_headlines.add(title)
        links = list({a["link"] for a in articles})
        for i in range(0, len(links), 500):
            known_links.update(
                link
                for (link,) in self.db.query(Article.link).filter(
                    Article.user_id == user_id, Article.link.in_(links[i : i + 500])
                )
            )
        run_links = self._run_clean_links.setdefault(user_id, set())
        run_headlines = self._run_headlines.setdefault(user_id, HeadlineIndex())

        chosen = []
        for data in sorted(
            articles,
            key=lambda a: a["published_date"] or datetime.min,
            reverse=True,
        ):
            if len(chosen) >= left:
                break
            link = data["link"]
            if (
                link in known_links
                or link in run_links
                or (user_id, link) in self._claimed_links
                or known_headlines.contains_similar(data["title"])
                or run_headlines.contains_similar(data["title"])
            ):
                continue
            self._claimed_links.add((user_id, link))
            run_links.add(link)
            run_headlines.add(data["title"])
            chosen.append(data)
        return chosen

    def _move_from_topics(self, feed: Feed, articles: list[dict]) -> set[str]:
        """Articles the reader has from a topic that this feed brings too
        count as this feed's from now on, keeping their rating. Returns the
        links of the feed's entries that were such articles."""
        if feed.id is None:
            return set()
        by_link = self._topic_links.get(feed.user_id)
        if by_link is None:
            rows = (
                self.db.query(Article.id, Article.link)
                .join(Feed, Feed.id == Article.feed_id)
                .filter(
                    Article.user_id == feed.user_id,
                    Feed.source_type == TOPIC,
                    Article.created_at
                    >= utcnow() - timedelta(days=TOPIC_SAME_LINK_DAYS),
                )
                .all()
            )
            by_link = {clean_link(link): id_ for id_, link in rows if link}
            self._topic_links[feed.user_id] = by_link
        if not by_link:
            return set()
        moved: set[str] = set()
        for data in articles:
            article_id = by_link.pop(clean_link(data["link"]), None)
            article = self.db.get(Article, article_id) if article_id else None
            if article is None:
                continue
            article.feed_id = feed.id
            article.publisher = None
            # The feed's own address, so that its next runs know the article
            taken = (
                self.db.query(Article.id)
                .filter(
                    Article.user_id == feed.user_id,
                    Article.link == data["link"],
                    Article.id != article.id,
                )
                .first()
            )
            if taken is None:
                article.link = data["link"]
            moved.add(data["link"])
        if moved:
            try:
                self.db.commit()
                logger.info(
                    f"{len(moved)} articles of user {feed.user_id} came from a "
                    f"topic and now count as feed {feed.id}'s"
                )
            except Exception as e:
                self.db.rollback()
                logger.error(f"Could not move articles from topics: {e!r}")
                return set()
        return moved

    @staticmethod
    @asynccontextmanager
    async def _article_pages(
        sitemap_reader: NewsSitemapReader | None,
    ) -> AsyncIterator[ArticlePages]:
        """The page reads of one source in this run: a news sitemap's share
        its reader's fetcher, a feed's get a fetcher of their own."""
        if sitemap_reader is not None:
            yield ArticlePages(sitemap_reader.fetcher, MAX_ARTICLE_PAGES_PER_RUN)
            return
        async with article_pages() as pages:
            pages.max_pages = MAX_ARTICLE_PAGES_PER_RUN
            yield pages

    async def _store_new_articles(
        self,
        feeds: list[Feed],
        new_by_feed: list[list[dict]],
        client: httpx.AsyncClient,
    ) -> list[FeedFetchResult]:
        """Download the new articles' images once and store each feed's copies."""

        # Images are downloaded once per entry, whichever users get it
        image_urls: dict[int, list[str]] = {}
        for new_articles in new_by_feed:
            for article_data in new_articles:
                if id(article_data) in image_urls:
                    continue
                urls = []
                for img_url in article_data["extracted_images"]:
                    local_path = await self._download_image(img_url, client)
                    # If the download fails, keep the original URL
                    urls.append(local_path or img_url)
                image_urls[id(article_data)] = urls

        results = []
        for feed, new_articles in zip(feeds, new_by_feed, strict=True):
            # A source switched off gets no page text, also when another
            # reader's copy of the same article has it
            left_out = {"extracted_images"}
            if feed.load_full_text is False:
                left_out.add("full_text")
            rows = [
                {
                    **{k: v for k, v in data.items() if k not in left_out},
                    "image_urls": list(image_urls[id(data)]),
                }
                for data in new_articles
            ]
            results.append(
                FeedFetchResult(new_articles=self._store_articles(feed, rows))
            )
        return results

    @staticmethod
    def _unique(new_by_feed: list[list[dict]]) -> list[dict]:
        """The new article entries of all feeds, each once, newest first."""
        chosen: dict[int, dict] = {}
        for new_articles in new_by_feed:
            for data in new_articles:
                chosen.setdefault(id(data), data)
        return sorted(
            chosen.values(),
            key=lambda a: a["published_date"] or datetime.min,
            reverse=True,
        )

    @staticmethod
    def _wanting_full_text(
        feeds: list[Feed], new_by_feed: list[list[dict]]
    ) -> set[int]:
        """The new entries (by id) whose page is read for its main text:
        their feed text is short and one of their feeds allows it."""
        from app.core.config import settings

        wanted = set()
        for feed, new_articles in zip(feeds, new_by_feed, strict=True):
            if feed.load_full_text is False:
                continue
            for data in new_articles:
                if feed_text_length(data) < settings.FULL_TEXT_SHORT_FEED_CHARS:
                    wanted.add(id(data))
        return wanted

    @staticmethod
    async def _add_full_text(data: dict, page: ArticlePage | None) -> None:
        """Keep the page's main text on the entry when it says more than the
        feed did; otherwise the article is rated with the feed's text."""
        if page is None or page.html is None:
            return
        try:
            text = await asyncio.to_thread(extract_full_text, page.html, page.url)
        except Exception as e:
            # A page that breaks the extraction leaves the feed's text
            logger.warning(f"Could not take the text of {page.url}: {e!r}")
            return
        text = usable_full_text(text, feed_text_length(data))
        if text:
            data["full_text"] = text

    async def _check_page(
        self, pages: ArticlePages, data: dict, whole: bool = False
    ) -> ArticlePage | None:
        """Read a new article's page and set its paywall flag on the entry,
        before the entry is copied for each reader. With whole the page is
        read to its end, for its main text.

        Without the page (unreadable, or the run's limit reached) the article
        is free and not checked yet; later runs try again."""
        data["paywalled"] = False
        data["paywall_checked"] = False
        data["paywall_check_attempts"] = 0
        try:
            page = await pages.read(data["link"], whole=whole)
        except PageLimitReachedError:
            return None
        data["paywall_check_attempts"] = 1
        if page is not None:
            data["paywalled"] = bool(page.paywalled)
            data["paywall_checked"] = True
        return page

    async def _check_new_pages(
        self,
        pages: ArticlePages,
        new_by_feed: list[list[dict]],
        whole: set[int] = frozenset(),
    ) -> None:
        """Check the pages of a feed's new articles for a paywall, newest
        first, and take the main text of those in whole."""
        for data in self._unique(new_by_feed):
            page = await self._check_page(pages, data, id(data) in whole)
            await self._add_full_text(data, page)

    async def _check_older_pages(self, pages: ArticlePages, feeds: list[Feed]) -> None:
        """Check the stored articles of these feeds whose page was not read yet.

        They were stored before Curio checked pages, over a run's limit, or
        when their page could not be read. Only articles recent enough for
        the newspaper are checked, newest first, each a limited number of
        times, within the pages this source has left in the run; the others
        stay free. One page read sets the flag on every reader's copy.
        When articles turn out to be paywalled, the stories they belong to
        may get another lead.
        """
        feed_ids = [feed.id for feed in feeds if feed.id is not None]
        if pages.exhausted or not feed_ids:
            return
        unchecked = (
            Article.feed_id.in_(feed_ids),
            Article.paywall_checked.is_(False),
            Article.paywall_check_attempts < MAX_PAGE_CHECK_ATTEMPTS,
        )
        rows = (
            self.db.query(Article.link, Article.published_date, Article.created_at)
            .filter(*unchecked, Article.created_at >= utcnow() - PAGE_CHECK_WINDOW)
            .all()
        )
        newest: dict[str, datetime] = {}
        for link, published, created in rows:
            at = published or created or datetime.min
            if link and link not in pages.links and at > newest.get(link, datetime.min):
                newest[link] = at
        links = sorted(newest, key=newest.__getitem__, reverse=True)

        paywalled_for: set[int] = set()
        for link in links:
            try:
                page = await pages.read(link)
            except PageLimitReachedError:
                break
            copies = self.db.query(Article).filter(Article.link == link, *unchecked)
            if page is None:
                values = {
                    Article.paywall_check_attempts: Article.paywall_check_attempts + 1
                }
            else:
                values = {
                    Article.paywalled: bool(page.paywalled),
                    Article.paywall_checked: True,
                    Article.paywall_check_attempts: Article.paywall_check_attempts + 1,
                }
                if page.paywalled:
                    paywalled_for.update(
                        user_id for (user_id,) in copies.with_entities(Article.user_id)
                    )
            try:
                copies.update(values, synchronize_session=False)
                self.db.commit()
            except Exception as e:
                self.db.rollback()
                logger.error(f"Could not record the paywall check of {link}: {e!r}")
        for user_id in sorted(paywalled_for):
            try:
                repick_leads_for_user(self.db, user_id)
            except Exception as e:
                self.db.rollback()
                logger.error(f"Could not choose story leads again: {e!r}")

    async def _add_page_metadata(
        self,
        pages: ArticlePages,
        feeds: list[Feed],
        new_by_feed: list[list[dict]],
        whole: set[int] = frozenset(),
    ) -> list[list[dict]]:
        """Read the pages of the newest new articles, up to the run's limit.
        One read gives both the metadata and, for those in whole, the main text.

        The other new articles are given back (unclaimed), so the next run
        takes them with their metadata."""
        newest = self._unique(new_by_feed)[:MAX_ARTICLE_PAGES_PER_RUN]
        keep = {id(data) for data in newest}
        for data in newest:
            page = await self._check_page(pages, data, id(data) in whole)
            if page is not None:
                await apply_page_metadata(data, page)
                await self._add_full_text(data, page)
                if "publisher" in data:
                    name = await asyncio.to_thread(site_name, page.head)
                    if name:
                        data["publisher"] = name

        result = []
        for feed, new_articles in zip(feeds, new_by_feed, strict=True):
            for data in new_articles:
                if id(data) not in keep:
                    self._claimed_links.discard((feed.user_id, data["link"]))
            result.append([data for data in new_articles if id(data) in keep])
        return result

    def _claim_new_articles(
        self, user_id: int, articles_data: list[dict], feed: Feed | None = None
    ) -> list[dict]:
        """A user's articles not in the database yet and not taken by another
        feed of this user in this run. Other users' copies do not count.

        An article the user has from a topic that this feed brings as well
        moves to the feed (see _move_from_topics)."""
        links = list({a["link"] for a in articles_data})
        existing = set()
        for i in range(0, len(links), 500):
            chunk = links[i : i + 500]
            existing.update(
                link
                for (link,) in self.db.query(Article.link)
                .filter(Article.user_id == user_id, Article.link.in_(chunk))
                .all()
            )

        candidates = [
            a for a in articles_data if (user_id, a["link"]) not in self._claimed_links
        ]
        moved: set[str] = set()
        if feed is not None and feed.source_type != TOPIC and candidates:
            moved = self._move_from_topics(feed, candidates)
        new_articles = [
            a
            for a in candidates
            if a["link"] not in existing and a["link"] not in moved
        ]

        run_links = self._run_clean_links.setdefault(user_id, set())
        run_headlines = self._run_headlines.setdefault(user_id, HeadlineIndex())
        for article_data in new_articles:
            self._claimed_links.add((user_id, article_data["link"]))
            run_links.add(clean_link(article_data["link"]))
            run_headlines.add(article_data.get("title") or "")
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
        """Parse a feed date into UTC without a timezone, as the columns store it.

        A date without a timezone (RFC 822 "-0000", ISO without offset) counts as UTC.
        """
        if not date_string:
            return None

        try:
            from email.utils import parsedate_to_datetime

            parsed = parsedate_to_datetime(date_string)
        except (TypeError, ValueError):
            try:
                parsed = datetime.fromisoformat(date_string.replace("Z", "+00:00"))
            except ValueError:
                logger.warning(f"Could not parse date: {date_string}")
                return None
        return to_naive_utc(parsed)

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
