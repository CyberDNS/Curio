"""Reading the pages of a source's articles during a fetch run.

A feed or news sitemap says little about an article; its page says more: the
description and image a sitemap lacks, and whether the publisher declares the
article to be behind a paywall (see paywall.py). Pages are read politely and
bounded (PoliteFetcher): robots.txt is respected, every address gets the
checks of the image proxy (internal hosts only when the operator allows
them), and each source reads a limited number of pages per run, each page at
most once. A page that cannot be read is no error: its article keeps what the
feed said and counts as free.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta

import httpx

from app.services import polite_fetch
from app.services.paywall import declared_paywall
from app.services.polite_fetch import FetchBudgetExceededError, PoliteFetcher
from app.services.safe_fetch import (
    FetchError,
    ResponseTooLargeError,
    UpstreamStatusError,
)

logger = logging.getLogger(__name__)

# Article pages read per source and run; the others follow in later runs
MAX_ARTICLE_PAGES_PER_RUN = 20
# Larger pages are not read; reading stops earlier once the page has said enough
MAX_PAGE_SIZE = 2 * 1024 * 1024
# Requests and bytes of one source's run: robots.txt files, the feed, the pages
MAX_REQUESTS_PER_RUN = MAX_ARTICLE_PAGES_PER_RUN + 10
MAX_BYTES_PER_RUN = 10 * 1024 * 1024 + MAX_ARTICLE_PAGES_PER_RUN * MAX_PAGE_SIZE

PAGE_ACCEPT = "text/html, application/xhtml+xml;q=0.9, */*;q=0.1"

# An article whose page could not be read is tried again in later runs, this
# many times in all and while it is recent enough for the newspaper; after
# that it counts as free.
MAX_PAGE_CHECK_ATTEMPTS = 3
PAGE_CHECK_WINDOW = timedelta(days=2)


class NotAnArticlePageError(FetchError):
    """The address answers with something other than an HTML page."""


class PageLimitReachedError(Exception):
    """The source has read all the pages it may in this run; nothing was fetched."""


@dataclass
class ArticlePage:
    url: str
    # The page up to the end of its <head> (all that was read if there is none)
    head: bytes
    # What the publisher's structured data says: True paywalled, False free,
    # None nothing said
    paywalled: bool | None
    # The whole page, when it was asked for and fit within MAX_PAGE_SIZE
    html: bytes | None = None


def _content_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").split(";")[0].strip().lower()


async def read_article_page(
    fetcher: PoliteFetcher, url: str, *, whole: bool = False
) -> ArticlePage:
    """Read an article page as far as needed.

    The head is always read. Most publishers put their structured data there;
    when the head says nothing about a paywall, reading goes on through the
    body until a script block answers or the page ends. With whole, the page
    is read to its end and kept (for its main text). Reading stops at
    MAX_PAGE_SIZE: a larger page counts with what was read up to there, as
    long as its head fit, and is not kept. Raises FetchError (or httpx
    errors) when it cannot be read.
    """
    async with fetcher.stream(url, max_size=MAX_PAGE_SIZE, accept=PAGE_ACCEPT) as (
        response,
        final,
        chunks,
    ):
        if not response.is_success:
            raise UpstreamStatusError(response.status_code)
        content_type = _content_type(response)
        if content_type and "html" not in content_type:
            raise NotAnArticlePageError(f"not a page ({content_type})")

        body = bytearray()
        head_end: int | None = None
        paywalled = None
        decided = False
        complete = False
        try:
            async for chunk in chunks:
                start = max(0, len(body) - 16)
                body.extend(chunk)
                new = bytes(body[start:]).lower()
                if head_end is None:
                    at = new.find(b"</head>")
                    if at < 0:
                        continue
                    head_end = start + at + len(b"</head>")
                    if whole:
                        continue
                elif whole or b"</script" not in new:
                    continue
                paywalled = declared_paywall(bytes(body))
                if paywalled is not None:
                    decided = True
                    break
            else:
                complete = True
        except ResponseTooLargeError:
            # Past the size cap: what was read still counts once the head is in
            if head_end is None:
                raise
        if not decided:
            paywalled = declared_paywall(bytes(body))
        head = bytes(body[:head_end]) if head_end is not None else bytes(body)
        return ArticlePage(
            url=str(final),
            head=head,
            paywalled=paywalled,
            html=bytes(body) if whole and complete else None,
        )


@dataclass
class ArticlePages:
    """The page reads one source may make in one run."""

    fetcher: PoliteFetcher
    max_pages: int = MAX_ARTICLE_PAGES_PER_RUN
    pages_read: int = 0
    # Links read (or tried) in this run: each page is read once
    links: set[str] = field(default_factory=set)

    @property
    def exhausted(self) -> bool:
        return self.pages_read >= self.max_pages or self.fetcher.exhausted

    async def read(self, link: str, *, whole: bool = False) -> ArticlePage | None:
        """The article's page, or None when it cannot be read. With whole the
        page is read to its end, for its main text.

        Raises PageLimitReachedError, without a request, when the run's limit
        is reached: the article is not to be counted as tried.
        """
        if self.exhausted:
            raise PageLimitReachedError
        self.pages_read += 1
        self.links.add(link)
        try:
            return await read_article_page(self.fetcher, link, whole=whole)
        except FetchBudgetExceededError as e:
            raise PageLimitReachedError from e
        except Exception as e:
            # Whatever went wrong, the article is stored as the feed gave it
            logger.info(f"Could not read the page {link}: {e!r}")
            return None


@asynccontextmanager
async def article_pages(
    max_requests: int = MAX_REQUESTS_PER_RUN,
) -> AsyncIterator[ArticlePages]:
    """Page reads for one source of a run, with a client of their own."""
    async with polite_fetch.http_client() as client:
        fetcher = PoliteFetcher(
            client,
            max_requests=max_requests,
            max_bytes=MAX_BYTES_PER_RUN,
            # Hosts the operator lists in ALLOWED_INTERNAL_HOSTS, nothing else
            allow_internal=True,
        )
        yield ArticlePages(fetcher)
