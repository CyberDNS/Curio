"""Topics: sources that are a news search instead of a site's feed.

A topic keeps only what the reader asked for: search words, a language, an
optional region and an optional site. The search service that answers it is
chosen once per instance (TOPIC_SEARCH_SERVICE, SEARXNG_URL); each service
turns a topic into its own query, so switching the service changes no stored
topic.

Every service gives back the same normalised items: headline, the publisher's
own address and name, date and picture where there is one.
"""

import asyncio
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.clock import to_naive_utc
from app.services.polite_fetch import user_agent

logger = logging.getLogger(__name__)

SEARCH_TIMEOUT = httpx.Timeout(30.0)
# Longest wait for one search, in seconds: a preview waits about as long as
# a reader does, a background run longer
PREVIEW_WAIT = 45.0
RUN_WAIT = 180.0
# Answers "busy" one search takes before it gives up
MAX_ATTEMPTS = 3
# After a "busy" answer without Retry-After, the service rests a few seconds
# longer each time, up to a ceiling
BUSY_STEP = 10.0
BUSY_CEILING = 60.0
# A Retry-After longer than this is not believed
RETRY_AFTER_CEILING = 3600.0
# A request is only sent with at least this many seconds left to answer
MIN_REQUEST_TIME = 10.0
# The reason a topic records while the service asks to search less often
BUSY = "the search service is busy and asks to search less often"
# Largest answer read from a search service
MAX_RESPONSE_SIZE = 5 * 1024 * 1024

# Languages a topic can be searched in (ISO 639-1), with GDELT's names
LANGUAGES: dict[str, tuple[str, str]] = {
    # code: (label, GDELT name)
    "en": ("English", "english"),
    "de": ("German", "german"),
    "fr": ("French", "french"),
    "nl": ("Dutch", "dutch"),
    "it": ("Italian", "italian"),
    "es": ("Spanish", "spanish"),
    "pt": ("Portuguese", "portuguese"),
    "da": ("Danish", "danish"),
    "sv": ("Swedish", "swedish"),
    "no": ("Norwegian", "norwegian"),
    "fi": ("Finnish", "finnish"),
    "pl": ("Polish", "polish"),
    "cs": ("Czech", "czech"),
    "hu": ("Hungarian", "hungarian"),
    "ro": ("Romanian", "romanian"),
    "el": ("Greek", "greek"),
    "tr": ("Turkish", "turkish"),
    "ru": ("Russian", "russian"),
    "uk": ("Ukrainian", "ukrainian"),
    "ar": ("Arabic", "arabic"),
    "ja": ("Japanese", "japanese"),
    "zh": ("Chinese", "chinese"),
}

# Regions a topic can be limited to (ISO 3166-1 alpha-2), with GDELT's names
REGIONS: dict[str, tuple[str, str]] = {
    "at": ("Austria", "austria"),
    "au": ("Australia", "australia"),
    "be": ("Belgium", "belgium"),
    "ca": ("Canada", "canada"),
    "ch": ("Switzerland", "switzerland"),
    "cz": ("Czechia", "czechrepublic"),
    "de": ("Germany", "germany"),
    "dk": ("Denmark", "denmark"),
    "es": ("Spain", "spain"),
    "fi": ("Finland", "finland"),
    "fr": ("France", "france"),
    "gb": ("United Kingdom", "unitedkingdom"),
    "gr": ("Greece", "greece"),
    "ie": ("Ireland", "ireland"),
    "in": ("India", "india"),
    "it": ("Italy", "italy"),
    "jp": ("Japan", "japan"),
    "lu": ("Luxembourg", "luxembourg"),
    "nl": ("Netherlands", "netherlands"),
    "no": ("Norway", "norway"),
    "nz": ("New Zealand", "newzealand"),
    "pl": ("Poland", "poland"),
    "pt": ("Portugal", "portugal"),
    "se": ("Sweden", "sweden"),
    "us": ("United States", "unitedstates"),
}

# Query parameters that only track where a reader came from
_TRACKING_PARAMS = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|ocid|cmpid|"
    r"ref|ref_src|ref_url|referrer|src|source|ito|xtor|at_medium|at_campaign|"
    r"__twitter_impression|smid|guccounter|_ga|_gl)$",
    re.IGNORECASE,
)
_SITE = re.compile(r"^(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")


class TopicSearchError(Exception):
    """A search failed; the message is a short reason for the reader."""

    # busy, unreachable, refused (the search words) or failed
    kind = "failed"


class SearchBusyError(TopicSearchError):
    """The service asks to search less often; temporary, tried again later."""

    kind = "busy"

    def __init__(self, message: str = BUSY, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class SearchUnreachableError(TopicSearchError):
    """The service cannot be reached or does not answer in time."""

    kind = "unreachable"

    def __init__(self, message: str, timed_out: bool = False):
        super().__init__(message)
        self.timed_out = timed_out


class SearchRefusedError(TopicSearchError):
    """The service does not accept the search words; the message says what
    to change."""

    kind = "refused"

    def __init__(self, advice: str = "try other words"):
        super().__init__(
            f"the search service did not accept the search words: {advice}"
        )
        self.advice = advice


class InvalidTopicError(ValueError):
    """A topic's words, language, region or site cannot be searched."""


@dataclass(frozen=True)
class Topic:
    words: str
    language: str | None = None
    region: str | None = None
    site: str | None = None

    @property
    def key(self) -> str:
        """The topic's address in the feeds table: the same for every reader
        who follows the same words, language, region and site, so that each
        is searched once per run. Independent of the search service."""
        params = {
            "language": self.language or "",
            "region": self.region or "",
            "site": self.site or "",
        }
        return f"topic:{self.words.lower()}?{urlencode(params)}"


def make_topic(
    words: str | None,
    language: str | None = None,
    region: str | None = None,
    site: str | None = None,
) -> Topic:
    """A topic from what the reader typed; raises InvalidTopicError."""
    words = " ".join((words or "").split())
    if len(words) < 2:
        raise InvalidTopicError("Enter at least one search word")
    if len(words) > 200:
        raise InvalidTopicError("The search words are too long")
    language = (language or "").strip().lower() or None
    if language is not None and language not in LANGUAGES:
        raise InvalidTopicError("Unknown language")
    region = (region or "").strip().lower() or None
    if region is not None and region not in REGIONS:
        raise InvalidTopicError("Unknown region")
    site = normalise_site(site)
    return Topic(words=words, language=language, region=region, site=site)


def normalise_site(site: str | None) -> str | None:
    """A site's host name ("reuters.com") from what the reader typed."""
    site = (site or "").strip().lower()
    if not site:
        return None
    if "://" not in site:
        site = f"https://{site}"
    try:
        host = urlsplit(site).hostname or ""
    except ValueError:
        host = ""
    host = host.rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not _SITE.match(host):
        raise InvalidTopicError("Enter a site as its address, e.g. reuters.com")
    return host


def topic_of(feed) -> Topic:
    """The topic a feed row stands for."""
    return Topic(
        words=feed.topic_words or "",
        language=feed.topic_language,
        region=feed.topic_region,
        site=feed.topic_site,
    )


def clean_link(url: str) -> str:
    """An article's address without tracking parameters and fragment."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    params = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in params if not _TRACKING_PARAMS.match(k)]
    # An untouched query keeps its own spelling
    query = parts.query if len(kept) == len(params) else urlencode(kept)
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, query, "")
    )


def publisher_from_host(url: str) -> str | None:
    """A publisher name from an address, until its page says better."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host or None


@dataclass
class TopicItem:
    title: str
    link: str  # The publisher's own address
    publisher: str | None
    published_date: datetime | None = None
    image: str | None = None

    def as_article(self) -> dict:
        """The item as the fetcher's article entry."""
        return {
            "title": self.title,
            "link": self.link,
            "description": "",
            "content": "",
            "author": "",
            "published_date": self.published_date,
            "extracted_images": [self.image] if self.image else [],
            "publisher": self.publisher,
        }


def _item(title, link, publisher, published, image) -> TopicItem | None:
    """A normalised item; None without a headline or a publisher address."""
    title = " ".join(str(title or "").split())
    link = str(link or "").strip()
    if not title or not link.lower().startswith(("http://", "https://")):
        return None
    link = clean_link(link)
    image = str(image).strip() if image else None
    if image and not image.lower().startswith(("http://", "https://")):
        image = None
    return TopicItem(
        title=title,
        link=link,
        publisher=publisher or publisher_from_host(link),
        published_date=published,
        image=image,
    )


class _Pacing:
    """Spaces the requests to one service across the whole server process:
    previews, scheduled runs and "fetch all" of every reader, whatever event
    loop or thread they run in.

    One request at a time; the next one starts at least `interval` seconds
    after the last one ended. After a "busy" answer the service rests for
    its Retry-After, or else a few seconds longer each time, up to a ceiling.
    """

    # Seconds between two looks while another request is under way
    POLL = 0.25
    # Replaced in tests: no real seconds are waited there
    clock = staticmethod(time.monotonic)
    sleep = staticmethod(asyncio.sleep)

    def __init__(self, interval: float):
        self.interval = interval
        self._lock = threading.Lock()
        self._in_flight = False
        self._last: float | None = None
        self._rest_until = 0.0
        self._busy_count = 0

    def _ready_at(self) -> float:
        ready = self._rest_until
        if self._last is not None:
            ready = max(ready, self._last + self.interval)
        return ready

    def retry_in(self) -> float:
        """Seconds until the service may be asked again."""
        with self._lock:
            return max(0.0, self._ready_at() - self.clock())

    async def wait(self, deadline: float | None = None) -> None:
        """Wait for this request's turn; raises SearchBusyError when the turn
        would come after the deadline (a clock() time)."""
        while True:
            with self._lock:
                now = self.clock()
                ready = self._ready_at()
                if self._in_flight:
                    ready = max(ready, now + self.POLL)
                if deadline is not None and ready + MIN_REQUEST_TIME > deadline:
                    if ready > now or self._in_flight:
                        raise SearchBusyError()
                if not self._in_flight and ready <= now:
                    self._in_flight = True
                    self._last = now
                    return
                delay = ready - now
            await self.sleep(delay)

    def done(self, busy: bool = False, retry_after: float | None = None) -> None:
        """A request ended: the next waits `interval` from now; after a
        "busy" answer the service rests too."""
        with self._lock:
            now = self.clock()
            self._in_flight = False
            self._last = now
            if not busy:
                self._busy_count = 0
                return
            self._busy_count += 1
            if retry_after is not None:
                rest = min(max(retry_after, 0.0), RETRY_AFTER_CEILING)
            else:
                rest = min(BUSY_STEP * self._busy_count, BUSY_CEILING)
            self._rest_until = max(self._rest_until, now + rest)


@dataclass
class _Answer:
    status: int
    body: bytes
    content_type: str
    retry_after: float | None


def _retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (seconds or an HTTP date)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


async def _get(
    client: httpx.AsyncClient,
    url: str,
    params: dict,
    answer_within: float | None = None,
) -> _Answer:
    """The answer to a search: its body is at most MAX_RESPONSE_SIZE."""
    try:
        async with client.stream(
            "GET",
            url,
            params=params,
            headers={"User-Agent": user_agent()},
            timeout=(
                httpx.Timeout(answer_within)
                if answer_within
                else httpx.USE_CLIENT_DEFAULT
            ),
        ) as response:
            body = b""
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_RESPONSE_SIZE:
                    raise TopicSearchError("the search service answered too much")
            return _Answer(
                status=response.status_code,
                body=body,
                content_type=response.headers.get("content-type", ""),
                retry_after=_retry_after(response.headers.get("retry-after")),
            )
    except httpx.TimeoutException as e:
        raise SearchUnreachableError(
            "the search service did not answer in time", timed_out=True
        ) from e
    except httpx.RequestError as e:
        raise SearchUnreachableError("the search service cannot be reached") from e


def _log_unusable(service: str, answer: _Answer) -> None:
    """The status and the start of an answer that cannot be used."""
    logger.warning(
        f"{service} answered HTTP {answer.status} ({answer.content_type or '-'}): "
        f"{answer.body[:200]!r}"
    )


class SearchService:
    key: str = ""
    name: str = ""
    # Seconds between two requests to the service
    interval: float = 0.0

    def __init__(self):
        self.pacing = _Pacing(self.interval)

    @property
    def url(self) -> str:
        """The address the search words are sent to, for the add form."""
        raise NotImplementedError

    async def search(
        self, topic: Topic, client: httpx.AsyncClient, wait: float = RUN_WAIT
    ) -> list[TopicItem]:
        """Search, waiting at most `wait` seconds for the service's turn:
        a "busy" answer is tried again after the service has rested, until
        the time is up or MAX_ATTEMPTS answers were "busy"."""
        deadline = self.pacing.clock() + wait
        attempts = 0
        while True:
            await self.pacing.wait(deadline)
            answer_within = max(
                1.0, min(SEARCH_TIMEOUT.read, deadline - self.pacing.clock())
            )
            try:
                items = await self._search(topic, client, answer_within)
            except SearchBusyError as e:
                self.pacing.done(busy=True, retry_after=e.retry_after)
                attempts += 1
                logger.info(
                    f"{self.name} asks to search less often; "
                    f"next search in {self.pacing.retry_in():.0f} s"
                )
                if attempts >= MAX_ATTEMPTS:
                    raise
                continue
            except BaseException:
                self.pacing.done()
                raise
            self.pacing.done()
            return items

    async def _search(
        self,
        topic: Topic,
        client: httpx.AsyncClient,
        answer_within: float | None = None,
    ) -> list[TopicItem]:
        raise NotImplementedError


# What GDELT says about search words it refuses, and what to change
_GDELT_REFUSALS = (
    (
        "too short",
        "use words of at least three letters, or put a short one in a phrase in quotes",
    ),
    ("too common", "add a less common word"),
    ("too long", "use fewer search words"),
    ("or'd", "put words joined by OR in parentheses"),
    ("parenthes", "check the parentheses"),
    ("quot", "check the quotation marks"),
)


def _gdelt_refusal(text: str) -> str:
    lowered = text.lower()
    for clue, advice in _GDELT_REFUSALS:
        if clue in lowered:
            return advice
    return "try other words"


_BAD_ESCAPE = re.compile(rb'\\(?!["\\/bfnrtu])')


def _gdelt_json(body: bytes):
    """GDELT's JSON, which at times holds control characters or stray
    backslashes in headlines; raises ValueError for anything else."""
    try:
        return json.loads(body, strict=False)
    except ValueError:
        return json.loads(_BAD_ESCAPE.sub(rb"\\\\", body), strict=False)


class GdeltSearch(SearchService):
    """The GDELT DOC 2.0 API: free, no key, the publisher's own links,
    headlines only. It asks for one request every five seconds per address,
    and answers more often with HTTP 429 and a plain text."""

    key = "gdelt"
    name = "GDELT"
    interval = 6.0
    endpoint = "https://api.gdeltproject.org/api/v2/doc/doc"
    max_records = 75

    @property
    def url(self) -> str:
        return "https://www.gdeltproject.org/"

    @staticmethod
    def query(topic: Topic) -> str:
        parts = [topic.words]
        if topic.language:
            parts.append(f"sourcelang:{LANGUAGES[topic.language][1]}")
        if topic.region:
            parts.append(f"sourcecountry:{REGIONS[topic.region][1]}")
        if topic.site:
            parts.append(f"domain:{topic.site}")
        return " ".join(parts)

    async def _search(
        self,
        topic: Topic,
        client: httpx.AsyncClient,
        answer_within: float | None = None,
    ) -> list[TopicItem]:
        answer = await _get(
            client,
            self.endpoint,
            {
                "query": self.query(topic),
                "mode": "ArtList",
                "format": "json",
                "maxrecords": str(self.max_records),
                "timespan": "1d",
                "sort": "DateDesc",
            },
            answer_within,
        )
        text = answer.body[:2000].decode("utf-8", "replace").strip()
        if answer.status == 429 or "limit requests" in text.lower():
            _log_unusable(self.name, answer)
            raise SearchBusyError(retry_after=answer.retry_after)
        if answer.status >= 400:
            _log_unusable(self.name, answer)
            raise TopicSearchError(f"the search service answered HTTP {answer.status}")
        if not text:
            return []
        try:
            data = _gdelt_json(answer.body)
        except ValueError as e:
            _log_unusable(self.name, answer)
            if "html" in answer.content_type.lower() or text.startswith("<"):
                raise TopicSearchError(
                    "the search service gave an answer Curio cannot read"
                ) from e
            # GDELT explains a query it refuses in plain text
            raise SearchRefusedError(_gdelt_refusal(text)) from e
        if not isinstance(data, dict):
            _log_unusable(self.name, answer)
            raise TopicSearchError(
                "the search service gave an answer Curio cannot read"
            )
        items = []
        for entry in data.get("articles") or []:
            if not isinstance(entry, dict):
                continue
            item = _item(
                entry.get("title"),
                entry.get("url"),
                None,
                _gdelt_date(entry.get("seendate")),
                entry.get("socialimage"),
            )
            if item:
                items.append(item)
        return items


def _gdelt_date(value) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y%m%dT%H%M%SZ")
    except (TypeError, ValueError):
        return None


class SearxngSearch(SearchService):
    """A SearXNG instance the operator runs, with JSON output switched on."""

    key = "searxng"
    name = "SearXNG"
    interval = 1.0

    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url.rstrip("/")

    @property
    def url(self) -> str:
        return self.base_url

    @staticmethod
    def params(topic: Topic) -> dict:
        words = topic.words
        if topic.site:
            words = f"{words} site:{topic.site}"
        if topic.language and topic.region:
            language = f"{topic.language}-{topic.region.upper()}"
        else:
            language = topic.language or "all"
        return {
            "q": words,
            "format": "json",
            "categories": "news",
            "language": language,
            "time_range": "day",
        }

    async def _search(
        self,
        topic: Topic,
        client: httpx.AsyncClient,
        answer_within: float | None = None,
    ) -> list[TopicItem]:
        answer = await _get(
            client, f"{self.base_url}/search", self.params(topic), answer_within
        )
        if answer.status == 403:
            raise TopicSearchError("SearXNG refuses JSON: switch on its json format")
        if answer.status == 429:
            _log_unusable(self.name, answer)
            raise SearchBusyError(retry_after=answer.retry_after)
        if answer.status >= 400:
            _log_unusable(self.name, answer)
            raise TopicSearchError(f"the search service answered HTTP {answer.status}")
        try:
            data = json.loads(answer.body)
        except ValueError as e:
            _log_unusable(self.name, answer)
            raise TopicSearchError(
                "SearXNG did not answer with JSON: switch on its json format"
            ) from e
        items = []
        for entry in (data or {}).get("results") or []:
            if not isinstance(entry, dict):
                continue
            item = _item(
                entry.get("title"),
                entry.get("url"),
                None,
                _iso_date(entry.get("publishedDate")),
                entry.get("img_src") or entry.get("thumbnail"),
            )
            if item:
                items.append(item)
        items.sort(key=lambda i: i.published_date or datetime.min, reverse=True)
        return items


def _iso_date(value) -> datetime | None:
    if not value:
        return None
    try:
        return to_naive_utc(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


_services: dict[tuple, SearchService] = {}


def search_service() -> SearchService | None:
    """The instance's search service; None when topics are switched off."""
    from app.core.config import settings

    choice = (settings.TOPIC_SEARCH_SERVICE or "").strip().lower()
    searxng = (settings.SEARXNG_URL or "").strip()
    if choice in ("off", "none"):
        return None
    if not choice:
        choice = "searxng" if searxng else "gdelt"
    if choice == "searxng" and not searxng:
        logger.error("TOPIC_SEARCH_SERVICE is searxng, but SEARXNG_URL is empty")
        return None
    key = (choice, searxng)
    if key not in _services:
        if choice == "searxng":
            _services[key] = SearxngSearch(searxng)
        elif choice == "gdelt":
            _services[key] = GdeltSearch()
        else:
            logger.error(f"Unknown TOPIC_SEARCH_SERVICE {choice!r}")
            return None
    return _services[key]


def search_client() -> httpx.AsyncClient:
    """The client for searches; tests replace it with a fake service."""
    return httpx.AsyncClient(timeout=SEARCH_TIMEOUT, follow_redirects=False)


async def search(
    topic: Topic,
    client: httpx.AsyncClient | None = None,
    service: SearchService | None = None,
    wait: float = RUN_WAIT,
) -> list[TopicItem]:
    """Search the instance's service for a topic, waiting at most `wait`
    seconds while it is busy; raises TopicSearchError."""
    service = service or search_service()
    if service is None:
        raise TopicSearchError("topics are switched off on this server")
    if client is not None:
        return await service.search(topic, client, wait)
    async with search_client() as own:
        return await service.search(topic, own, wait)


def retry_in() -> float | None:
    """Seconds until the instance's service may be asked again."""
    service = search_service()
    return service.pacing.retry_in() if service else None


def site_name(head: bytes) -> str | None:
    """The name a page gives its site (og:site_name), if any."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(head, "html.parser")
    for key in ("og:site_name", "application-name"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find(
            "meta", attrs={"name": key}
        )
        if tag and tag.get("content", "").strip():
            name = " ".join(tag["content"].split())
            if 0 < len(name) <= 80:
                return name
    return None


# Headlines that differ only in punctuation, case, a publisher suffix or a
# word or two are the same article from another site
_HEADLINE_WORD = re.compile(r"\w+", re.UNICODE)
_PUBLISHER_SUFFIX = re.compile(r"\s+[-|–—]\s+[^-|–—]{1,60}$")
HEADLINE_SIMILARITY = 0.8


def headline_words(title: str) -> frozenset[str]:
    title = _PUBLISHER_SUFFIX.sub("", title or "")
    return frozenset(w.lower() for w in _HEADLINE_WORD.findall(title))


def similar_headlines(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether two headlines (as word sets) are almost identical."""
    if not a or not b:
        return False
    if a == b:
        return True
    shared = len(a & b)
    return shared / len(a | b) >= HEADLINE_SIMILARITY


class HeadlineIndex:
    """Headlines seen so far, for near-identical lookups."""

    def __init__(self, titles: list[str] = ()):
        self._sets: list[frozenset[str]] = []
        self._by_word: dict[str, list[int]] = {}
        for title in titles:
            self.add(title)

    def add(self, title: str) -> None:
        words = headline_words(title)
        if not words:
            return
        index = len(self._sets)
        self._sets.append(words)
        for word in words:
            self._by_word.setdefault(word, []).append(index)

    def contains_similar(self, title: str) -> bool:
        words = headline_words(title)
        candidates: set[int] = set()
        for word in words:
            candidates.update(self._by_word.get(word, ()))
        return any(similar_headlines(words, self._sets[i]) for i in candidates)
