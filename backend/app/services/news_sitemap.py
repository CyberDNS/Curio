"""Read sitemaps as they stream in, and tell news lists from ordinary sitemaps.

A news sitemap (made for Google News) lists a site's latest articles with a
<news:news> block holding the title and publication date. An ordinary sitemap
lists every page of a site, often thousands of old ones; reading stops as soon
as it is clear a sitemap is not a news list.

The XML comes from other sites: documents with a DOCTYPE or entity
declarations are refused, so entity expansion and external entities never
happen.
"""

import xml.parsers.expat
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from app.core.clock import to_naive_utc

# Google News reads at most 1000 entries of a news sitemap
MAX_ENTRIES = 1000
# Children of a sitemap index that are kept (newsy ones are picked from these)
MAX_CHILDREN = 1000
# An urlset whose first entries carry no news block is an ordinary sitemap
ORDINARY_AFTER = 100


class SitemapParseError(Exception):
    """The document is not a readable sitemap."""


@dataclass
class NewsEntry:
    link: str
    title: str = ""
    published_date: datetime | None = None
    image_urls: list[str] = field(default_factory=list)
    language: str = ""
    publication: str = ""


@dataclass
class SitemapChild:
    url: str
    lastmod: datetime | None = None


@dataclass
class Sitemap:
    kind: str = ""  # "urlset", "sitemapindex", or the unknown root element
    url_count: int = 0
    entries: list[NewsEntry] = field(default_factory=list)
    children: list[SitemapChild] = field(default_factory=list)

    @property
    def news_entries(self) -> list[NewsEntry]:
        """Entries that are real news: a link, a title and a date."""
        return [e for e in self.entries if e.link and e.title and e.published_date]

    @property
    def is_news(self) -> bool:
        return self.kind == "urlset" and bool(self.news_entries)

    @property
    def publication(self) -> str:
        names = Counter(e.publication for e in self.entries if e.publication)
        return names.most_common(1)[0][0] if names else ""

    @property
    def language(self) -> str:
        languages = Counter(e.language for e in self.entries if e.language)
        return languages.most_common(1)[0][0] if languages else ""


def parse_sitemap_date(value: str) -> datetime | None:
    """W3C datetime (2026-12-26T22:54:58+01:00, 2026-12-26) as naive UTC."""
    value = value.strip()
    if not value:
        return None
    try:
        return to_naive_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _split(name: str) -> tuple[str, str]:
    namespace, _, local = name.rpartition(" ")
    return namespace, local


class SitemapParser:
    """Feed bytes in as they arrive; stop reading once `done` is true."""

    def __init__(self):
        self.sitemap = Sitemap()
        self.done = False
        self._parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
        self._parser.StartElementHandler = self._start
        self._parser.EndElementHandler = self._end
        self._parser.CharacterDataHandler = self._text
        self._parser.StartDoctypeDeclHandler = self._refuse
        self._parser.EntityDeclHandler = self._refuse
        self._path: list[str] = []
        self._text_parts: list[str] = []
        self._entry: NewsEntry | None = None
        self._child: SitemapChild | None = None
        self._news_seen = False

    def _refuse(self, *args) -> None:
        raise SitemapParseError("Document type declarations are not allowed")

    def feed(self, data: bytes) -> None:
        if self.done:
            return
        try:
            self._parser.Parse(data, False)
        except xml.parsers.expat.ExpatError as e:
            raise SitemapParseError(str(e)) from e

    def close(self) -> Sitemap:
        if not self.done:
            try:
                self._parser.Parse(b"", True)
            except xml.parsers.expat.ExpatError as e:
                raise SitemapParseError(str(e)) from e
        if not self.sitemap.kind:
            raise SitemapParseError("Empty document")
        return self.sitemap

    def _start(self, name: str, attrs: dict) -> None:
        if self.done:
            return
        namespace, local = _split(name)
        if not self._path:
            self.sitemap.kind = local
            if local not in ("urlset", "sitemapindex"):
                self.done = True
        elif local == "url" and len(self._path) == 1:
            self._entry = NewsEntry(link="")
        elif local == "sitemap" and len(self._path) == 1:
            self._child = SitemapChild(url="")
        elif local == "news" and "sitemap-news" in namespace:
            self._news_seen = True
        self._path.append(local)
        self._text_parts = []

    def _text(self, data: str) -> None:
        self._text_parts.append(data)

    def _end(self, name: str) -> None:
        if self.done:
            return
        namespace, local = _split(name)
        text = "".join(self._text_parts).strip()
        self._text_parts = []
        parent = self._path[-2] if len(self._path) > 1 else ""
        self._path.pop()

        entry, child = self._entry, self._child
        if entry is not None:
            if local == "loc" and parent == "url":
                entry.link = text
            elif local == "loc" and parent == "image" and text:
                entry.image_urls.append(text)
            elif local == "title" and "sitemap-news" in namespace:
                entry.title = text
            elif local == "publication_date" and "sitemap-news" in namespace:
                entry.published_date = parse_sitemap_date(text)
            elif local == "name" and parent == "publication":
                entry.publication = text
            elif local == "language" and parent == "publication":
                entry.language = text
            elif local == "url" and not self._path[1:]:
                self._finish_entry(entry)
        elif child is not None:
            if local == "loc":
                child.url = text
            elif local == "lastmod":
                child.lastmod = parse_sitemap_date(text)
            elif local == "sitemap" and not self._path[1:]:
                if child.url:
                    self.sitemap.children.append(child)
                self._child = None
                if len(self.sitemap.children) >= MAX_CHILDREN:
                    self.done = True

    def _finish_entry(self, entry: NewsEntry) -> None:
        self._entry = None
        self.sitemap.url_count += 1
        self.sitemap.entries.append(entry)
        if len(self.sitemap.entries) >= MAX_ENTRIES:
            self.done = True
        elif not self._news_seen and self.sitemap.url_count >= ORDINARY_AFTER:
            self.done = True


def parse_sitemap_bytes(data: bytes) -> Sitemap:
    parser = SitemapParser()
    parser.feed(data)
    return parser.close()
