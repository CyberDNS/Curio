"""A reader's feed list as an OPML file, the format RSS readers use to move
their sources: read one from another reader, write one for another reader.

The file comes from outside, so reading it is strict: no DOCTYPE, no
entities, no network, a size limit and a limit on the number of sources.
Folders (outlines without an address) are read through; they carry no
meaning in Curio, where the AI sorts articles into categories.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
from lxml import etree

# Aims, not exact needs: a feed list of a thousand sources is about 200 KB
MAX_FILE_BYTES = 1024 * 1024
MAX_SOURCES = 1000
MAX_NAME_LENGTH = 300

_DOCTYPE = re.compile(rb"<!\s*(doctype|entity)", re.IGNORECASE)


class FeedListError(ValueError):
    """The file cannot be read as a feed list; the message says why."""


@dataclass
class ListedSource:
    url: str
    name: str


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _attribute(element, name: str) -> str:
    """An attribute whatever its case (xmlUrl, xmlurl, XMLURL)."""
    for key, value in element.attrib.items():
        if _local(key) == name:
            return (value or "").strip()
    return ""


def host_of(url: str) -> str:
    try:
        return httpx.URL(url).host or ""
    except (httpx.InvalidURL, ValueError, TypeError):
        return ""


def is_web_address(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError, TypeError):
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.host)


def clean_name(name: str | None, url: str) -> str:
    name = " ".join((name or "").split())[:MAX_NAME_LENGTH]
    return name or host_of(url) or url[:MAX_NAME_LENGTH]


def read_feed_list(data: bytes) -> list[ListedSource]:
    """The sources of an OPML file, in file order, or FeedListError."""
    if len(data) > MAX_FILE_BYTES:
        raise FeedListError(too_big_message())
    if not data.strip():
        raise FeedListError("The file is empty.")
    if _DOCTYPE.search(data):
        raise FeedListError(
            "The file contains a DOCTYPE or entities, which Curio does not read. "
            "Export the feed list again from your RSS reader."
        )
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        remove_comments=True,
        remove_pis=True,
    )
    try:
        root = etree.fromstring(data, parser)
    except (etree.XMLSyntaxError, ValueError):
        raise FeedListError(
            "The file is not a readable OPML file: its XML is broken."
        ) from None
    # Another encoding (UTF-16) could hide a DOCTYPE from the check above
    tree = root.getroottree()
    if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
        raise FeedListError(
            "The file contains a DOCTYPE or entities, which Curio does not read. "
            "Export the feed list again from your RSS reader."
        )
    if _local(root.tag) != "opml":
        raise FeedListError(
            "The file is not an OPML file. Export the feed list (OPML) "
            "from your RSS reader and choose that file."
        )
    for element in root.iter():
        if isinstance(element, etree._Entity):
            raise FeedListError(
                "The file contains entities, which Curio does not read. "
                "Export the feed list again from your RSS reader."
            )

    sources: list[ListedSource] = []
    for outline in root.iter():
        if _local(outline.tag) != "outline":
            continue
        url = _attribute(outline, "xmlurl")
        if not url:
            continue  # A folder: its sources are read on their own
        if len(sources) >= MAX_SOURCES:
            raise FeedListError(
                f"The file lists more than {MAX_SOURCES} sources, more than "
                "Curio imports at once. Split it into smaller files."
            )
        name = _attribute(outline, "title") or _attribute(outline, "text")
        sources.append(ListedSource(url=url, name=clean_name(name, url)))
    if not sources:
        raise FeedListError("The file lists no feeds.")
    return sources


def too_big_message() -> str:
    return (
        f"The file is larger than {MAX_FILE_BYTES // 1024} KB, more than a "
        "feed list needs. Choose the OPML file your RSS reader exported."
    )


def write_feed_list(sources: list[ListedSource], title: str) -> bytes:
    """An OPML 2.0 file with one outline per source."""
    opml = etree.Element("opml", version="2.0")
    head = etree.SubElement(opml, "head")
    etree.SubElement(head, "title").text = title
    etree.SubElement(head, "dateCreated").text = format_datetime(
        datetime.now(UTC), usegmt=True
    )
    body = etree.SubElement(opml, "body")
    for source in sources:
        etree.SubElement(
            body,
            "outline",
            type="rss",
            text=source.name,
            title=source.name,
            xmlUrl=source.url,
        )
    return etree.tostring(
        opml, xml_declaration=True, encoding="UTF-8", pretty_print=True
    )
