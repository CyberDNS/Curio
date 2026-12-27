"""A news sitemap as a source of articles, like a feed.

The sitemap gives each article's link, title, date and sometimes an image. The
description (and an image if the sitemap has none) comes from the article
page's own metadata (Open Graph, meta description). Only a limited number of
article pages are read per run, never pages robots.txt disallows, and every
address is checked like the image proxy's (with the operator's allowed
internal hosts).
"""

import asyncio
import logging
from datetime import timedelta

import httpx
from bs4 import BeautifulSoup

from app.core.clock import utcnow
from app.services.news_sitemap import Sitemap, SitemapParser
from app.services.polite_fetch import PoliteFetcher, http_client
from app.services.safe_fetch import FetchError, UpstreamStatusError

logger = logging.getLogger(__name__)

# A news sitemap holds at most 1000 entries; 10 MB is far more than that
MAX_SITEMAP_SIZE = 10 * 1024 * 1024
# Article pages read per sitemap and run; the others follow in the next runs
MAX_ARTICLE_PAGES_PER_RUN = 20
# The metadata is in the page's <head>; reading stops there
MAX_PAGE_SIZE = 2 * 1024 * 1024
# Requests and bytes of one sitemap's run: robots.txt files, the sitemap, the pages
MAX_REQUESTS_PER_RUN = MAX_ARTICLE_PAGES_PER_RUN + 10
MAX_BYTES_PER_RUN = MAX_SITEMAP_SIZE + MAX_ARTICLE_PAGES_PER_RUN * MAX_PAGE_SIZE

SITEMAP_ACCEPT = "application/xml, text/xml;q=0.9, */*;q=0.1"
PAGE_ACCEPT = "text/html, application/xhtml+xml;q=0.9, */*;q=0.1"


class NotANewsSitemapError(FetchError):
    """The address answers, but not with a news sitemap."""


async def read_sitemap(fetcher: PoliteFetcher, url: str) -> tuple[Sitemap, str]:
    """Read a sitemap as it streams in, stopping once it is clear what it is.

    Returns the sitemap and its final address. Raises UpstreamStatusError for
    an error status and SitemapParseError when it is no sitemap.
    """
    async with fetcher.stream(
        url, max_size=MAX_SITEMAP_SIZE, accept=SITEMAP_ACCEPT
    ) as (response, final, chunks):
        if not response.is_success:
            raise UpstreamStatusError(response.status_code)
        parser = SitemapParser()
        async for chunk in chunks:
            parser.feed(chunk)
            if parser.done:
                break
        return parser.close(), str(final)


def sitemap_title(sitemap: Sitemap, url: str) -> str:
    """A label such as "Example News (fr)" for a news sitemap."""
    name = sitemap.publication or httpx.URL(url).host
    return f"{name} ({sitemap.language})" if sitemap.language else name


def page_metadata(html: bytes) -> tuple[str, str | None]:
    """The description and image a page declares for itself."""
    soup = BeautifulSoup(html, "html.parser")

    def meta(*keys: str) -> str:
        for key in keys:
            tag = soup.find("meta", attrs={"property": key}) or soup.find(
                "meta", attrs={"name": key}
            )
            if tag and tag.get("content", "").strip():
                return tag["content"].strip()
        return ""

    description = meta("og:description", "description", "twitter:description")
    image = meta("og:image", "og:image:url", "twitter:image") or None
    return description, image


class NewsSitemapReader:
    """Reads one news sitemap and the metadata of its new articles' pages."""

    def __init__(self):
        self._client: httpx.AsyncClient | None = None
        self.fetcher: PoliteFetcher | None = None

    async def __aenter__(self) -> "NewsSitemapReader":
        self._client = http_client()
        self.fetcher = PoliteFetcher(
            self._client,
            max_requests=MAX_REQUESTS_PER_RUN,
            max_bytes=MAX_BYTES_PER_RUN,
            # Hosts the operator lists in ALLOWED_INTERNAL_HOSTS, nothing else
            allow_internal=True,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def read(self, url: str, days_back: int | None) -> tuple[str, list[dict]]:
        """The sitemap's title and its articles, newest first, as article dicts."""
        sitemap, final = await read_sitemap(self.fetcher, url)
        if sitemap.kind != "urlset" or (sitemap.url_count and not sitemap.is_news):
            raise NotANewsSitemapError("not a news sitemap")

        cutoff = utcnow() - timedelta(days=days_back) if days_back is not None else None
        articles = []
        for entry in sitemap.news_entries:
            if cutoff and entry.published_date < cutoff:
                continue
            articles.append(
                {
                    "title": entry.title,
                    "link": entry.link,
                    "description": "",
                    "content": "",
                    "author": "",
                    "published_date": entry.published_date,
                    "extracted_images": entry.image_urls[:1],
                }
            )
        articles.sort(key=lambda a: a["published_date"], reverse=True)
        return sitemap_title(sitemap, final), articles

    async def add_page_metadata(self, articles: list[dict]) -> None:
        """Fill in description and image from each article's page, in place.

        A page that cannot be read (disallowed, failing, the run's limit
        reached) leaves its article as the sitemap described it.
        """
        for article in articles[:MAX_ARTICLE_PAGES_PER_RUN]:
            try:
                page = await self.fetcher.fetch(
                    article["link"],
                    max_size=MAX_PAGE_SIZE,
                    accept=PAGE_ACCEPT,
                    stop_at=b"</head>",
                )
            except (FetchError, httpx.RequestError) as e:
                logger.info(f"No page metadata for {article['link']}: {e!r}")
                continue
            if not page.ok or (page.content_type and "html" not in page.content_type):
                continue
            description, image = await asyncio.to_thread(page_metadata, page.body)
            if description:
                article["description"] = description
            if image and not article["extracted_images"]:
                try:
                    article["extracted_images"] = [str(httpx.URL(page.url).join(image))]
                except httpx.InvalidURL:
                    pass
