"""Fetch pages of other sites the way a polite reader does.

Curio names itself in the User-Agent, reads each site's robots.txt once and
fetches nothing it disallows, waits the crawl delay a site asks for (up to a
limit), reads at most a few addresses of a site at the same time, also across
the fetchers of one run, and stops after a fixed number of requests and bytes. Every request,
also behind a redirect, goes through the address checks of safe_fetch.
"""

import asyncio
import time
import weakref
import zlib
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass

import httpx

from app.core.version import get_version
from app.services.robots import ALLOW_ALL, DISALLOW_ALL, Robots, parse_robots
from app.services.safe_fetch import (
    FetchError,
    ResponseTooLargeError,
    open_url,
    parse_url,
)

PRODUCT = "curio"
PROJECT_URL = "https://github.com/CyberDNS/Curio"

# robots.txt files are small; Google reads at most 500 KiB of one
MAX_ROBOTS_SIZE = 512 * 1024
# A site that asks for more is still read, but not slower than this
MAX_CRAWL_DELAY = 5.0
REQUEST_TIMEOUT = httpx.Timeout(10.0)
# Requests to one site that run at the same time, whichever fetcher makes them
MAX_REQUESTS_PER_SITE = 2

# Per event loop: the open request slots of each site
_site_slots: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _site_slot(origin: str) -> asyncio.Semaphore:
    slots = _site_slots.setdefault(asyncio.get_running_loop(), {})
    if origin not in slots:
        slots[origin] = asyncio.Semaphore(MAX_REQUESTS_PER_SITE)
    return slots[origin]


def user_agent() -> str:
    return f"Curio/{get_version()} (+{PROJECT_URL})"


class FetchBudgetExceededError(FetchError):
    """The search or run has used all the requests or bytes it may."""


class RobotsDisallowedError(FetchError):
    """The site's robots.txt does not let Curio fetch this address."""

    status_code = 403


@dataclass
class Page:
    url: str
    status: int
    content_type: str
    body: bytes

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def http_client() -> httpx.AsyncClient:
    """The client for polite fetches; tests replace it with a fake web."""
    return httpx.AsyncClient(timeout=REQUEST_TIMEOUT)


def _origin(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.netloc.decode('ascii')}"


def _is_gzip(first: bytes) -> bool:
    # A gzip file (sitemap.xml.gz), not a gzip Content-Encoding: httpx undoes that
    return first.startswith(b"\x1f\x8b")


class PoliteFetcher:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        max_requests: int,
        max_bytes: int,
        allow_internal: bool = False,
    ):
        self.client = client
        self.max_requests = max_requests
        self.max_bytes = max_bytes
        self.allow_internal = allow_internal
        self.requests = 0
        self.bytes = 0
        self._robots: dict[str, Robots] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}
        self._last_request: dict[str, float] = {}
        self.headers = {"User-Agent": user_agent()}

    @property
    def exhausted(self) -> bool:
        return self.requests >= self.max_requests or self.bytes >= self.max_bytes

    async def robots_for(self, url: str | httpx.URL) -> Robots:
        """The robots.txt of the URL's site, fetched once per fetcher.

        Missing or refused (4xx): everything allowed. Server error: nothing
        allowed (RFC 9309). Network errors and refused addresses pass through.
        """
        origin = _origin(url if isinstance(url, httpx.URL) else parse_url(url))
        if origin in self._robots:
            return self._robots[origin]
        lock = self._robots_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin not in self._robots:
                self._robots[origin] = await self._load_robots(origin)
        return self._robots[origin]

    async def _load_robots(self, origin: str) -> Robots:
        async with self._open(f"{origin}/robots.txt", "text/plain", False) as (
            response,
            _,
        ):
            if response.status_code >= 500:
                return Robots(rules=DISALLOW_ALL, sitemaps=[])
            if not response.is_success:
                return Robots(rules=ALLOW_ALL, sitemaps=[])
            try:
                body = await self._read(response, MAX_ROBOTS_SIZE)
            except ResponseTooLargeError:
                return Robots(rules=ALLOW_ALL, sitemaps=[])
        return parse_robots(body.decode("utf-8", errors="replace"), PRODUCT)

    async def _before_hop(self, url: httpx.URL, check_robots: bool) -> None:
        if self.exhausted:
            raise FetchBudgetExceededError("Request limit reached")
        if check_robots:
            robots = await self.robots_for(url)
            if not robots.rules.allows(str(url)):
                raise RobotsDisallowedError("Disallowed by robots.txt")
            delay = min(robots.rules.crawl_delay or 0.0, MAX_CRAWL_DELAY)
            last = self._last_request.get(_origin(url))
            if delay and last is not None:
                wait = last + delay - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
        if self.exhausted:
            raise FetchBudgetExceededError("Request limit reached")
        self.requests += 1
        self._last_request[_origin(url)] = time.monotonic()

    @asynccontextmanager
    async def _open(
        self, url: str, accept: str, check_robots: bool
    ) -> AsyncIterator[tuple[httpx.Response, httpx.URL]]:
        async def before_hop(hop: httpx.URL) -> None:
            await self._before_hop(hop, check_robots)

        headers = {**self.headers, "Accept": accept}
        async with open_url(
            url,
            self.client,
            headers=headers,
            allow_internal=self.allow_internal,
            before_hop=before_hop,
        ) as opened:
            yield opened

    async def _chunks(self, response: httpx.Response) -> AsyncIterator[bytes]:
        async for chunk in response.aiter_bytes():
            self.bytes += len(chunk)
            if self.bytes > self.max_bytes:
                raise FetchBudgetExceededError("Byte limit reached")
            yield chunk

    async def _read(self, response: httpx.Response, max_size: int) -> bytes:
        content = bytearray()
        async for chunk in self._chunks(response):
            content.extend(chunk)
            if len(content) > max_size:
                raise ResponseTooLargeError(f"Larger than {max_size} bytes")
        return bytes(content)

    @asynccontextmanager
    async def stream(
        self, url: str, *, max_size: int, accept: str = "*/*"
    ) -> AsyncIterator[tuple[httpx.Response, httpx.URL, AsyncIterator[bytes]]]:
        """Open a URL and yield its response, final address and body chunks.

        A gzip file (sitemap.xml.gz) is unpacked on the fly. The unpacked body
        is limited to max_size; the caller may stop reading at any point.
        The site's request slot is held until then (robots.txt reads take none,
        so waiting for one cannot block a slot's holder).
        """
        async with _site_slot(_origin(parse_url(url))):
            async with self._open(url, accept, True) as (response, final):
                async with aclosing(self._body(response, max_size)) as chunks:
                    yield response, final, chunks

    async def _body(
        self, response: httpx.Response, max_size: int
    ) -> AsyncIterator[bytes]:
        size = 0
        inflater = None
        first = True
        async for chunk in self._chunks(response):
            if first:
                first = False
                if _is_gzip(chunk):
                    inflater = zlib.decompressobj(wbits=47)
            if inflater is not None:
                chunk = inflater.decompress(chunk, max_size - size + 1)
                if inflater.unconsumed_tail:
                    raise ResponseTooLargeError(f"Larger than {max_size} bytes")
            size += len(chunk)
            if size > max_size:
                raise ResponseTooLargeError(f"Larger than {max_size} bytes")
            if chunk:
                yield chunk

    async def fetch(
        self,
        url: str,
        *,
        max_size: int,
        accept: str = "*/*",
        stop_at: bytes | None = None,
    ) -> Page:
        """Fetch a URL (any status). stop_at ends the read early once seen,
        e.g. b"</head>" when only a page's metadata is needed."""
        async with self.stream(url, max_size=max_size, accept=accept) as (
            response,
            final,
            chunks,
        ):
            body = bytearray()
            async for chunk in chunks:
                body.extend(chunk)
                tail = body[-(len(chunk) + len(stop_at or b"")) :]
                if stop_at is not None and stop_at in tail.lower():
                    break
            return Page(
                url=str(final),
                status=response.status_code,
                content_type=response.headers.get("content-type", "")
                .split(";")[0]
                .strip()
                .lower(),
                body=bytes(body),
            )
