"""Topics: sources that are a news search instead of a site's feed.

A topic keeps only what the reader asked for: search words, a language, an
optional region and an optional site. The search service that answers it is
chosen once per instance (TOPIC_SEARCH_SERVICE, SEARXNG_URL); each service
turns a topic into its own query, so switching the service changes no stored
topic.

Every service gives back the same normalised items: headline, the publisher's
own address and name, date and short text where there is one. Only items that
contain the topic's words and are recent are kept, whichever service
answered, so a preview shows what following the topic brings.
"""

import asyncio
import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from lxml import etree

from app.core.clock import to_naive_utc, utcnow
from app.services.polite_fetch import user_agent

logger = logging.getLogger(__name__)

SEARCH_TIMEOUT = httpx.Timeout(30.0)
# Longest wait for a preview's turn, in seconds, while other searches run
PREVIEW_WAIT = 45.0
# Largest answer read from a search service
MAX_RESPONSE_SIZE = 5 * 1024 * 1024
# Results older than this never come in as new: as far back as the scheduled
# updates look for every other source
MAX_AGE = timedelta(days=7)

# Languages a topic can be searched in (ISO 639-1)
LANGUAGES: dict[str, str] = {
    "en": "English",
    "de": "German",
    "fr": "French",
    "nl": "Dutch",
    "it": "Italian",
    "es": "Spanish",
    "pt": "Portuguese",
    "da": "Danish",
    "sv": "Swedish",
    "no": "Norwegian",
    "fi": "Finnish",
    "pl": "Polish",
    "cs": "Czech",
    "hu": "Hungarian",
    "ro": "Romanian",
    "el": "Greek",
    "tr": "Turkish",
    "ru": "Russian",
    "uk": "Ukrainian",
    "ar": "Arabic",
    "ja": "Japanese",
    "zh": "Chinese",
}

# The scripts a language is written in, where it is not Latin
_LANGUAGE_SCRIPTS: dict[str, frozenset[str]] = {
    "el": frozenset({"greek"}),
    "ru": frozenset({"cyrillic"}),
    "uk": frozenset({"cyrillic"}),
    "ar": frozenset({"arabic"}),
    "ja": frozenset({"han", "kana"}),
    "zh": frozenset({"han"}),
}

# Regions a topic can be limited to (ISO 3166-1 alpha-2)
REGIONS: dict[str, str] = {
    "at": "Austria",
    "au": "Australia",
    "be": "Belgium",
    "ca": "Canada",
    "ch": "Switzerland",
    "cz": "Czechia",
    "de": "Germany",
    "dk": "Denmark",
    "es": "Spain",
    "fi": "Finland",
    "fr": "France",
    "gb": "United Kingdom",
    "gr": "Greece",
    "ie": "Ireland",
    "in": "India",
    "it": "Italy",
    "jp": "Japan",
    "lu": "Luxembourg",
    "nl": "Netherlands",
    "no": "Norway",
    "nz": "New Zealand",
    "pl": "Poland",
    "pt": "Portugal",
    "se": "Sweden",
    "us": "United States",
}

_TRACKING_PARAMS = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|ocid|cmpid|"
    r"ref|ref_src|ref_url|referrer|src|source|ito|xtor|at_medium|at_campaign|"
    r"__twitter_impression|smid|guccounter|_ga|_gl)$",
    re.IGNORECASE,
)
_SITE = re.compile(r"^(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")


class TopicSearchError(Exception):
    """A search failed; the message is a short reason for the reader."""

    # unreachable or failed
    kind = "failed"


class SearchUnreachableError(TopicSearchError):
    """The service cannot be reached or does not answer in time."""

    kind = "unreachable"

    def __init__(self, message: str, timed_out: bool = False):
        super().__init__(message)
        self.timed_out = timed_out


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
    # The service's short text about the article, until its page says better
    summary: str = ""

    def as_article(self) -> dict:
        """The item as the fetcher's article entry."""
        return {
            "title": self.title,
            "link": self.link,
            "description": self.summary,
            "content": "",
            "author": "",
            "published_date": self.published_date,
            "extracted_images": [self.image] if self.image else [],
            "publisher": self.publisher,
        }


# Longest short text kept from a search result
MAX_SUMMARY = 1000


def _item(title, link, publisher, published, image, summary=None) -> TopicItem | None:
    """A normalised item; None without a headline or a publisher address."""
    title = " ".join(str(title or "").split())
    link = str(link or "").strip()
    if not title or not link.lower().startswith(("http://", "https://")):
        return None
    link = clean_link(link)
    image = str(image).strip() if image else None
    if image and not image.lower().startswith(("http://", "https://")):
        image = None
    publisher = " ".join(str(publisher or "").split())[:80] or None
    return TopicItem(
        title=title,
        link=link,
        publisher=publisher or publisher_from_host(link),
        published_date=published,
        image=image,
        summary=" ".join(str(summary or "").split())[:MAX_SUMMARY],
    )


# --- Only what is about the topic -------------------------------------------

# A search word: a phrase in quotes (perhaps excluded with "-") or a word
_QUERY_TOKEN = re.compile(r'(-?)"([^"]*)"?|(\S+)')
_WORD = re.compile(r"\w+")


def _fold(text: str) -> str:
    """Text without case and accents: "Élan" and "elan" are the same."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").casefold()


def _term(text: str) -> re.Pattern | None:
    """A search word or phrase as a pattern: its words in this order, each at
    the start of a word; the last may go on ("Elektroauto", "Elektroautos")."""
    pieces = _WORD.findall(_fold(text))
    if not pieces:
        return None
    return re.compile(r"(?<!\w)" + r"\W+".join(re.escape(p) for p in pieces))


@dataclass(frozen=True)
class WordRule:
    """Which words a result must contain: one term of each group, and none
    of the excluded ones."""

    groups: tuple[tuple[re.Pattern, ...], ...]
    excluded: tuple[re.Pattern, ...] = ()

    def matches(self, text: str) -> bool:
        text = _fold(text)
        if any(term.search(text) for term in self.excluded):
            return False
        return all(any(term.search(text) for term in group) for group in self.groups)


def word_rule(words: str) -> WordRule:
    """The rule for a topic's search words. Every word counts; words in
    quotation marks count as one phrase; words joined by OR are
    alternatives; a word with a leading "-" must be missing; operators such
    as "site:" are not words of the article."""
    groups: list[list[re.Pattern]] = []
    excluded: list[re.Pattern] = []
    join_next = False
    for match in _QUERY_TOKEN.finditer(words or ""):
        negated, phrase, bare = match.groups()
        if bare is not None:
            token = bare.strip("()+")
            if token in ("OR", "|"):
                join_next = bool(groups)
                continue
            negated = token.startswith("-") and len(token) > 1
            token = token.lstrip("-")
            if ":" in token:
                join_next = False
                continue
        else:
            token = phrase
            negated = bool(negated)
        term = _term(token)
        if term is None:
            continue
        if negated:
            excluded.append(term)
        elif join_next:
            groups[-1].append(term)
        else:
            groups.append([term])
        join_next = False
    return WordRule(tuple(tuple(g) for g in groups), tuple(excluded))


def _script(char: str) -> str | None:
    """The script of a letter, as far as topics need to tell them apart."""
    if not char.isalpha():
        return None
    code = ord(char)
    if code < 0x0250 or 0x1E00 <= code <= 0x1EFF:
        return "latin"
    if 0x0370 <= code <= 0x03FF or 0x1F00 <= code <= 0x1FFF:
        return "greek"
    if 0x0400 <= code <= 0x052F:
        return "cyrillic"
    if 0x0590 <= code <= 0x05FF:
        return "hebrew"
    if 0x0600 <= code <= 0x08FF or 0xFB50 <= code <= 0xFEFF:
        return "arabic"
    if 0x3040 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF:
        return "kana"
    if 0x3400 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF:
        return "han"
    if 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
        return "hangul"
    return "other"


# Share of letters in another script that makes a text plainly foreign
FOREIGN_SCRIPT_SHARE = 1 / 3


def in_language_script(language: str | None, text: str) -> bool:
    """Whether a text is written in the script of a topic's language. Latin
    letters (names, brands) never count against a non-Latin language."""
    if not language:
        return True
    expected = _LANGUAGE_SCRIPTS.get(language, frozenset({"latin"}))
    allowed = expected | {"latin"}
    letters = foreign = 0
    for char in text or "":
        script = _script(char)
        if script is None:
            continue
        letters += 1
        if script not in allowed:
            foreign += 1
    return not letters or foreign / letters < FOREIGN_SCRIPT_SHARE


def relevant(
    topic: Topic, items: list[TopicItem], now: datetime | None = None
) -> list[TopicItem]:
    """The items that are about the topic: recent, with every search word in
    the headline or short text, in the topic's script. The same for every
    service and for the preview."""
    rule = word_rule(topic.words)
    cutoff = (now or utcnow()) - MAX_AGE
    kept = []
    for item in items:
        if item.published_date is not None and item.published_date < cutoff:
            continue
        text = f"{item.title}\n{item.summary}"
        if not rule.matches(text):
            continue
        if not in_language_script(topic.language, text):
            continue
        kept.append(item)
    if len(kept) < len(items):
        logger.debug(f"Topic {topic.words!r}: kept {len(kept)} of {len(items)} results")
    return kept


# --- Asking the services ----------------------------------------------------


class _Pacing:
    """Spaces the requests to one service across the whole server process:
    previews, scheduled runs and "fetch all" of every reader, whatever event
    loop or thread they run in.

    One request at a time; the next one starts at least `interval` seconds
    after the last one ended.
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

    async def wait(self, deadline: float | None = None) -> None:
        """Wait for this request's turn; raises TopicSearchError when the
        turn would come after the deadline (a clock() time)."""
        while True:
            with self._lock:
                now = self.clock()
                ready = now if self._last is None else self._last + self.interval
                if self._in_flight:
                    ready = max(ready, now + self.POLL)
                if deadline is not None and ready > deadline:
                    raise TopicSearchError("other searches were under way for too long")
                if not self._in_flight and ready <= now:
                    self._in_flight = True
                    self._last = now
                    return
                delay = ready - now
            await self.sleep(delay)

    def done(self) -> None:
        """A request ended: the next waits `interval` from now."""
        with self._lock:
            self._in_flight = False
            self._last = self.clock()


@dataclass
class _Answer:
    status: int
    body: bytes
    content_type: str


async def _get(client: httpx.AsyncClient, url: str, params: dict) -> _Answer:
    """The answer to a search: its body is at most MAX_RESPONSE_SIZE."""
    try:
        async with client.stream(
            "GET", url, params=params, headers={"User-Agent": user_agent()}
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


def _refuse_status(service: str, answer: _Answer) -> None:
    """Raises the reason for an answer that is an error."""
    if answer.status == 429:
        _log_unusable(service, answer)
        raise TopicSearchError(
            "the search service refuses searches from this server for now "
            "(HTTP 429, too many requests)"
        )
    if answer.status >= 400:
        _log_unusable(service, answer)
        raise TopicSearchError(f"the search service answered HTTP {answer.status}")


class SearchService:
    key: str = ""
    name: str = ""
    # Who runs the service, when its name does not say it
    provider: str | None = None
    # Seconds between two requests to the service
    interval: float = 0.0

    def __init__(self):
        self.pacing = _Pacing(self.interval)

    @property
    def url(self) -> str:
        """The address the search words are sent to, for the add form."""
        raise NotImplementedError

    async def search(
        self, topic: Topic, client: httpx.AsyncClient, wait: float | None = None
    ) -> list[TopicItem]:
        """Search once, after the service's turn has come; with `wait`,
        give up when the turn does not come within that many seconds. A
        failed search is not tried again: the next update does."""
        deadline = None if wait is None else self.pacing.clock() + wait
        await self.pacing.wait(deadline)
        try:
            return await self._search(topic, client)
        finally:
            self.pacing.done()

    async def _search(self, topic: Topic, client: httpx.AsyncClient) -> list[TopicItem]:
        raise NotImplementedError


_XML_PARSER_OPTIONS = dict(
    resolve_entities=False,
    no_network=True,
    load_dtd=False,
    dtd_validation=False,
    huge_tree=False,
    remove_comments=True,
    remove_pis=True,
)


def _rss_items(body: bytes) -> list[etree._Element] | None:
    """The items of an RSS answer; None when it is no RSS."""
    try:
        root = etree.fromstring(body, etree.XMLParser(**_XML_PARSER_OPTIONS))
    except (etree.XMLSyntaxError, ValueError):
        return None
    if root is None or etree.QName(root).localname != "rss":
        return None
    return list(root.iter("{*}item"))


def _child_text(element: etree._Element, name: str) -> str:
    """The text of a child element by its name, whatever its namespace."""
    for child in element:
        if isinstance(child.tag, str) and etree.QName(child).localname == name:
            return (child.text or "").strip()
    return ""


def _rss_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return to_naive_utc(parsedate_to_datetime(value))
    except (TypeError, ValueError):
        return None


def _bing_target(link: str) -> str | None:
    """The article's own address in Bing's redirecting link (its `url`
    parameter); None without one."""
    try:
        values = parse_qs(urlsplit(link).query).get("url")
    except ValueError:
        return None
    if not values:
        return None
    target = values[0].strip()
    try:
        host = (urlsplit(target).hostname or "").lower()
    except ValueError:
        return None
    if not host or host == "bing.com" or host.endswith(".bing.com"):
        return None
    return target


class BingNewsSearch(SearchService):
    """Bing News as RSS: free, no key. Its links lead through Bing; the
    article's own address is a parameter of them. Its pictures are on an
    address its robots.txt keeps from programs, so the article's page
    gives the picture."""

    key = "bing"
    name = "Bing News"
    provider = "Microsoft"
    interval = 2.0
    endpoint = "https://www.bing.com/news/search"

    @property
    def url(self) -> str:
        return "https://www.bing.com/news"

    @staticmethod
    def params(topic: Topic) -> dict:
        words = topic.words
        if topic.site:
            words = f"{words} site:{topic.site}"
        params = {"q": words, "format": "rss"}
        if topic.language:
            params["setlang"] = topic.language
        if topic.region:
            params["cc"] = topic.region
        if topic.language and topic.region:
            params["mkt"] = f"{topic.language}-{topic.region.upper()}"
        # Newest first; by relevance the results are clearly worse
        params["qft"] = 'sortbydate="1"+interval="7"'
        return params

    async def _search(self, topic: Topic, client: httpx.AsyncClient) -> list[TopicItem]:
        answer = await _get(client, self.endpoint, self.params(topic))
        _refuse_status(self.name, answer)
        entries = _rss_items(answer.body)
        if entries is None:
            _log_unusable(self.name, answer)
            raise TopicSearchError(
                "the search service gave an answer Curio cannot read"
            )
        items = []
        for entry in entries:
            target = _bing_target(_child_text(entry, "link"))
            if not target:
                continue
            item = _item(
                _child_text(entry, "title"),
                target,
                _child_text(entry, "Source"),
                _rss_date(_child_text(entry, "pubDate")),
                None,
                _child_text(entry, "description"),
            )
            if item:
                items.append(item)
        items.sort(key=lambda i: i.published_date or datetime.min, reverse=True)
        return items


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

    async def _search(self, topic: Topic, client: httpx.AsyncClient) -> list[TopicItem]:
        answer = await _get(client, f"{self.base_url}/search", self.params(topic))
        if answer.status == 403:
            raise TopicSearchError("SearXNG refuses JSON: switch on its json format")
        _refuse_status(self.name, answer)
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
                entry.get("content"),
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
# Services that are gone; their setting means the default now
_RETIRED = ("gdelt",)
_retired_noted: set[str] = set()


def search_service() -> SearchService | None:
    """The instance's search service; None when topics are switched off."""
    from app.core.config import settings

    choice = (settings.TOPIC_SEARCH_SERVICE or "").strip().lower()
    searxng = (settings.SEARXNG_URL or "").strip()
    if choice in ("off", "none"):
        return None
    if choice in _RETIRED:
        if choice not in _retired_noted:
            _retired_noted.add(choice)
            logger.warning(
                f"TOPIC_SEARCH_SERVICE={choice} is no longer offered: "
                "topics use the default search service"
            )
        choice = ""
    if not choice:
        choice = "searxng" if searxng else "bing"
    if choice == "searxng" and not searxng:
        logger.error("TOPIC_SEARCH_SERVICE is searxng, but SEARXNG_URL is empty")
        return None
    key = (choice, searxng)
    if key not in _services:
        if choice == "searxng":
            _services[key] = SearxngSearch(searxng)
        elif choice == "bing":
            _services[key] = BingNewsSearch()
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
    wait: float | None = None,
) -> list[TopicItem]:
    """The instance's results for a topic that are about it (see relevant),
    newest first; with `wait`, give up when the service has no turn within
    that many seconds. Raises TopicSearchError."""
    service = service or search_service()
    if service is None:
        raise TopicSearchError("topics are switched off on this server")
    if client is not None:
        items = await service.search(topic, client, wait)
    else:
        async with search_client() as own:
            items = await service.search(topic, own, wait)
    return relevant(topic, items)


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
