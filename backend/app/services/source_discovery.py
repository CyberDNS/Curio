"""Find a site's sources (feeds, news sitemaps) from one address.

The address may be a feed or news sitemap itself (one offer), or a site's
page. For a page, the search looks at the feeds the page names, then at the
usual feed addresses, and at the news sitemaps the site's robots.txt lists,
following sitemap indexes. Every usable result is one offer, with a preview of
its latest articles.

The search is bounded: a fixed number of requests and bytes, and a deadline.
It goes through the polite fetcher (robots.txt, honest User-Agent) and the
address checks of safe_fetch on every hop.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

import feedparser
import httpx
from bs4 import BeautifulSoup

from app.services.news_sitemap import Sitemap, SitemapParseError, parse_sitemap_bytes
from app.services.polite_fetch import (
    FetchBudgetExceededError,
    Page,
    PoliteFetcher,
    RobotsDisallowedError,
    http_client,
)
from app.services.safe_fetch import (
    BlockedAddressError,
    FetchError,
    InvalidURLError,
    ResponseTooLargeError,
)
from app.services.sitemap_source import read_sitemap, sitemap_title

logger = logging.getLogger(__name__)

# Limits of one search, from the sites it was tried on: a home page of up to
# 1 MB, a feed of 100 KB, news sitemaps of 40 KB each and sitemap indexes of
# a few hundred children.
MAX_REQUESTS = 20
MAX_BYTES = 24 * 1024 * 1024
SEARCH_TIMEOUT = 30.0
MAX_PAGE_SIZE = 3 * 1024 * 1024
MAX_FEED_SIZE = 5 * 1024 * 1024
# Feeds named in a page that are tried
MAX_NAMED_FEEDS = 6
# Sitemaps read per search, and sitemaps that do not look like news per list
MAX_SITEMAPS = 8
MAX_OTHER_SITEMAPS = 3
PREVIEW_ARTICLES = 5

# Tried only when the page names no feed: the addresses of the common systems
# (WordPress, Ghost, Hugo, Jekyll, Drupal, ...) and of news sites
COMMON_FEED_PATHS = [
    "/feed",
    "/rss",
    "/rss.xml",
    "/feed.xml",
    "/atom.xml",
    "/index.xml",
    "/news.rss",
]
FALLBACK_SITEMAP_PATHS = ["/sitemap.xml"]

FEED_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/rdf+xml",
        "application/xml",
        "text/xml",
    }
)
FEED_ACCEPT = (
    "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
    "text/xml;q=0.9, */*;q=0.1"
)
PAGE_ACCEPT = "text/html, application/xhtml+xml, application/xml;q=0.9, */*;q=0.5"
_FEEDISH_PATH = re.compile(r"(^|[/._-])(rss|feeds?|atom)([/._-]|$)", re.IGNORECASE)
_NEWSISH = re.compile(r"news|nachrichten|actualite|nouvelles", re.IGNORECASE)

# Plain messages for the user, by status
MESSAGES = {
    "found": "",
    "nothing_found": (
        "No feed or news list was found on this site. Ask the site for the "
        "address of its RSS feed, or enter a feed address directly."
    ),
    "unreachable": (
        "The site could not be reached. Check the address, or try again later."
    ),
    "timeout": "The site answered too slowly. Try again later.",
    "refused": (
        "The site refused the search: it does not let automated readers in. "
        "Ask the site for the address of its RSS feed and enter it directly."
    ),
    "robots": (
        "The site's robots.txt does not allow Curio to read it, so it was not searched."
    ),
    "blocked": (
        "This address is on an internal network, and the operator of this Curio "
        "has not allowed it. They can add its host to ALLOWED_INTERNAL_HOSTS."
    ),
    "invalid": "This is not a valid web address.",
}
REFUSED_STATUSES = frozenset({401, 403, 429, 451})


@dataclass
class PreviewArticle:
    title: str
    link: str
    published_date: datetime | None


@dataclass
class SourceOffer:
    kind: str  # "rss" or "news_sitemap", as Feed.source_type
    url: str
    title: str
    article_count: int
    latest: list[PreviewArticle] = field(default_factory=list)


@dataclass
class DiscoveryResult:
    status: str
    offers: list[SourceOffer] = field(default_factory=list)

    @property
    def message(self) -> str:
        return MESSAGES[self.status]


def normalise_address(address: str) -> str | None:
    """A full http(s) URL for what a user typed ("example.org" -> https://...)."""
    address = address.strip()
    if not address or any(c.isspace() for c in address):
        return None
    if "://" not in address:
        address = "https://" + address.lstrip("/")
    if "/" not in address.split("://", 1)[1]:
        address += "/"
    try:
        url = httpx.URL(address)
    except httpx.InvalidURL:
        return None
    if url.scheme not in ("http", "https") or not url.host:
        return None
    return str(url)


def site_root(url: str) -> str:
    parsed = httpx.URL(url)
    return str(parsed.copy_with(path="/", query=None, fragment=None))


def _looks_like_html(body: bytes) -> bool:
    head = body[:2048].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html")) or b"<html" in head


def _looks_like_sitemap(body: bytes) -> bool:
    head = body[:4096]
    return b"<urlset" in head or b"<sitemapindex" in head


def _entry_date(entry) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    return datetime(*parsed[:6]) if parsed else None


def _latest(articles: list[PreviewArticle]) -> list[PreviewArticle]:
    dated = sorted(
        articles,
        key=lambda a: a.published_date or datetime.min,
        reverse=True,
    )
    return dated[:PREVIEW_ARTICLES]


def feed_offer(body: bytes, url: str, *, allow_empty: bool) -> SourceOffer | None:
    """An offer for a feed document, or None if it is no (usable) feed."""
    if _looks_like_html(body):
        return None
    parsed = feedparser.parse(body)
    if not parsed.version or (not parsed.entries and not allow_empty):
        return None
    articles = [
        PreviewArticle(
            title=entry.get("title", ""),
            link=entry.get("link", ""),
            published_date=_entry_date(entry),
        )
        for entry in parsed.entries
    ]
    return SourceOffer(
        kind="rss",
        url=url,
        title=parsed.feed.get("title") or httpx.URL(url).host,
        article_count=len(articles),
        latest=_latest(articles),
    )


def named_feeds(html: bytes, base: str) -> list[str]:
    """Feed addresses a page names: its <link rel=alternate> tags first,
    then links that look like feeds."""
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    for tag in soup.find_all("link", href=True):
        rel = [r.lower() for r in tag.get("rel") or []]
        kind = (tag.get("type") or "").split(";")[0].strip().lower()
        if "alternate" in rel and kind in FEED_TYPES:
            found.append(tag["href"])
    for tag in soup.find_all("a", href=True):
        href = tag["href"]
        try:
            path = httpx.URL(href).path
        except httpx.InvalidURL:
            continue
        if _FEEDISH_PATH.search(path):
            found.append(href)

    urls: list[str] = []
    for href in found:
        try:
            url = str(httpx.URL(base).join(href.strip()))
        except httpx.InvalidURL:
            continue
        if "comments" in url.lower() or not url.startswith(("http://", "https://")):
            continue
        if url not in urls:
            urls.append(url)
    return urls


class _Search:
    def __init__(self, fetcher: PoliteFetcher):
        self.fetcher = fetcher
        self.offers: list[SourceOffer] = []
        self.seen: set[str] = set()
        self.start_refused = False
        self.robots_refused = False

    def _add(self, offer: SourceOffer) -> None:
        if all(o.url != offer.url for o in self.offers):
            self.offers.append(offer)

    async def _fetch(self, url: str, max_size: int, accept: str) -> Page | None:
        """A page, or None when it cannot be read (budget errors pass through)."""
        if url in self.seen:
            return None
        self.seen.add(url)
        try:
            return await self.fetcher.fetch(url, max_size=max_size, accept=accept)
        except FetchBudgetExceededError:
            raise
        except (FetchError, httpx.RequestError) as e:
            logger.debug(f"Search: could not read {url}: {e!r}")
            return None

    async def run(self, start: str) -> None:
        page = await self._start_page(start)
        if page is not None and page.ok:
            if await self._direct_source(page):
                return
            if _looks_like_html(page.body) or "html" in page.content_type:
                for url in named_feeds(page.body, page.url)[:MAX_NAMED_FEEDS]:
                    await self._try_feed(url)
        origin = site_root(page.url if page is not None else start)
        if not any(o.kind == "rss" for o in self.offers):
            for path in COMMON_FEED_PATHS:
                await self._try_feed(origin.rstrip("/") + path)
        await self._search_sitemaps(origin)

    async def _start_page(self, start: str) -> Page | None:
        """The start address; network errors and refused addresses pass through."""
        self.seen.add(start)
        try:
            page = await self.fetcher.fetch(
                start, max_size=MAX_PAGE_SIZE, accept=PAGE_ACCEPT
            )
        except RobotsDisallowedError:
            self.robots_refused = True
            return None
        except ResponseTooLargeError:
            return None
        if page.status in REFUSED_STATUSES:
            self.start_refused = True
        return page

    async def _direct_source(self, page: Page) -> bool:
        """True if the start address is itself a feed or a sitemap."""
        offer = feed_offer(page.body, page.url, allow_empty=True)
        if offer is not None:
            self._add(offer)
            return True
        if _looks_like_sitemap(page.body):
            try:
                sitemap = parse_sitemap_bytes(page.body)
            except SitemapParseError:
                return False
            queue: list[str] = []
            self._take_sitemap(sitemap, page.url, queue)
            await self._read_sitemaps(queue)
            return True
        return False

    async def _try_feed(self, url: str) -> None:
        page = await self._fetch(url, MAX_FEED_SIZE, FEED_ACCEPT)
        if page is None or not page.ok:
            return
        offer = feed_offer(page.body, page.url, allow_empty=False)
        if offer is not None:
            self._add(offer)

    async def _search_sitemaps(self, origin: str) -> None:
        """The news sitemaps that robots.txt lists (else the usual address)."""
        try:
            listed = list((await self.fetcher.robots_for(origin)).sitemaps)
        except FetchBudgetExceededError:
            raise
        except (FetchError, httpx.RequestError):
            listed = []
        fallback = [origin.rstrip("/") + path for path in FALLBACK_SITEMAP_PATHS]
        await self._read_sitemaps(_rank(listed or fallback))

    async def _read_sitemaps(self, queue: list[str]) -> None:
        read = 0
        while queue and read < MAX_SITEMAPS:
            url = queue.pop(0)
            if url in self.seen:
                continue
            self.seen.add(url)
            read += 1
            try:
                sitemap, final = await read_sitemap(self.fetcher, url)
            except FetchBudgetExceededError:
                raise
            except (FetchError, SitemapParseError, httpx.RequestError) as e:
                logger.debug(f"Search: could not read sitemap {url}: {e!r}")
                continue
            self._take_sitemap(sitemap, final, queue)

    def _take_sitemap(self, sitemap: Sitemap, url: str, queue: list[str]) -> None:
        """Offer a news sitemap; put an index's likely children first in the queue."""
        if sitemap.kind == "sitemapindex":
            children = sorted(
                sitemap.children,
                key=lambda c: c.lastmod or datetime.min,
                reverse=True,
            )
            queue[:0] = _rank([c.url for c in children])
        elif sitemap.is_news:
            entries = sitemap.news_entries
            self._add(
                SourceOffer(
                    kind="news_sitemap",
                    url=url,
                    title=sitemap_title(sitemap, url),
                    article_count=len(entries),
                    latest=_latest(
                        [
                            PreviewArticle(e.title, e.link, e.published_date)
                            for e in entries
                        ]
                    ),
                )
            )


def _rank(urls: list[str]) -> list[str]:
    """Sitemaps that look like news lists; if none does, a few others."""
    newsy = [u for u in urls if _NEWSISH.search(u)]
    return newsy if newsy else urls[:MAX_OTHER_SITEMAPS]


def _www_variant(url: str) -> str | None:
    parsed = httpx.URL(url)
    if parsed.host.startswith("www.") or parsed.host.replace(".", "").isdigit():
        return None
    return str(parsed.copy_with(host="www." + parsed.host))


async def _run_first_reachable(search: "_Search", candidates: list[str]) -> None:
    """Run the search from the first address that answers. A host whose name
    does not resolve is not tried again with another scheme."""
    unresolved: set[str] = set()
    last_error: Exception | None = None
    for candidate in candidates:
        host = httpx.URL(candidate).host
        if host in unresolved:
            continue
        try:
            await search.run(candidate)
            return
        except httpx.RequestError as e:
            last_error = e
        except InvalidURLError as e:
            unresolved.add(host)
            last_error = e
    assert last_error is not None
    raise last_error


def _start_addresses(address: str, start: str, typed: bool) -> list[str]:
    """Where the search may start. A typed host without a scheme is tried with
    https first, then plain http (sites that serve no https), then each of
    them with "www."."""
    if not typed:
        return [start]
    no_scheme = "://" not in address
    candidates = [start]
    if no_scheme:
        candidates.append(str(httpx.URL(start).copy_with(scheme="http")))
    www = _www_variant(start)
    if www is not None:
        candidates.append(www)
        if no_scheme:
            candidates.append(str(httpx.URL(www).copy_with(scheme="http")))
    return candidates


async def discover_sources(address: str, *, typed: bool = True) -> DiscoveryResult:
    """Search one address for sources. typed: the user entered it, so a
    host that does not answer is tried again with http (when no scheme was
    typed) and with "www."; every attempt uses the same checks and budget."""
    start = normalise_address(address)
    if start is None:
        return DiscoveryResult(status="invalid")

    async with http_client() as client:
        # Hosts the operator lists in ALLOWED_INTERNAL_HOSTS, nothing else
        fetcher = PoliteFetcher(
            client,
            max_requests=MAX_REQUESTS,
            max_bytes=MAX_BYTES,
            allow_internal=True,
        )
        search = _Search(fetcher)
        try:
            async with asyncio.timeout(SEARCH_TIMEOUT):
                await _run_first_reachable(
                    search, _start_addresses(address, start, typed)
                )
        except FetchBudgetExceededError:
            logger.info(f"Search of {start} stopped at its request limit")
        except BlockedAddressError:
            return DiscoveryResult(status="blocked")
        except InvalidURLError:
            return DiscoveryResult(status="unreachable")
        except TimeoutError:
            if not search.offers:
                return DiscoveryResult(status="timeout")
        except httpx.TimeoutException:
            return DiscoveryResult(status="timeout")
        except (httpx.RequestError, FetchError):
            return DiscoveryResult(status="unreachable")

    if search.offers:
        offers = sorted(search.offers, key=lambda o: o.kind != "rss")
        return DiscoveryResult(status="found", offers=offers)
    if search.robots_refused:
        return DiscoveryResult(status="robots")
    if search.start_refused:
        return DiscoveryResult(status="refused")
    return DiscoveryResult(status="nothing_found")
