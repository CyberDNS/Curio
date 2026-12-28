"""Whether a publisher declares an article page to be behind a paywall.

Only the page's own schema.org structured data counts: publishers mark
subscription content with ``"isAccessibleForFree": false`` so that search
engines can tell a paywall from cloaking. In JSON-LD the value may sit on the
article itself, on any item of a list or an ``@graph``, or on a ``hasPart``
section of the article; in microdata it is a ``meta`` or ``link`` element with
``itemprop="isAccessibleForFree"``. CSS classes and the visible text are not
read, so a paywall that is not declared this way stays unknown.

A ``hasPart`` section that is not free may name the page elements it covers
(``cssSelector``); those are left out when the page's text is used.
"""

import json
import re

_JSON_LD = re.compile(
    rb"<script\b[^>]*\btype\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script\s*>",
    re.IGNORECASE | re.DOTALL,
)
_MICRODATA = re.compile(
    rb"<(?:meta|link)\b[^>]*\bitemprop\s*=\s*[\"']?isAccessibleForFree\b[^>]*>",
    re.IGNORECASE,
)
_MICRODATA_VALUE = re.compile(
    rb"\b(?:content|href)\s*=\s*[\"']?([^\"'\s>]+)", re.IGNORECASE
)
# Keys whose values hold further items of the same page
_NESTED = ("@graph", "hasPart", "mainEntity", "mainEntityOfPage")
# Deeper nesting than this is no article's structured data
_MAX_DEPTH = 8


def _flag(value) -> bool | None:
    """The truth value of isAccessibleForFree: True, "false", "https://schema.org/False"."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        word = value.strip().rsplit("/", 1)[-1].lower()
        if word in ("true", "false"):
            return word == "true"
    return None


def _flags(node, depth: int = 0):
    """Every isAccessibleForFree value in a JSON-LD item and its parts."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(node, list):
        for item in node:
            yield from _flags(item, depth + 1)
    elif isinstance(node, dict):
        flag = _flag(node.get("isAccessibleForFree"))
        if flag is not None:
            yield flag
        for key in _NESTED:
            if isinstance(node.get(key), dict | list):
                yield from _flags(node[key], depth + 1)


def json_ld_blocks(html: bytes):
    """The parsed JSON-LD blocks of a page; blocks that are no valid JSON are skipped."""
    for match in _JSON_LD.finditer(html):
        text = match.group(1).decode("utf-8", errors="replace").strip()
        # Some sites wrap the JSON in an HTML comment or CDATA section
        for wrapper in (("<!--", "-->"), ("<![CDATA[", "]]>")):
            if text.startswith(wrapper[0]) and text.endswith(wrapper[1]):
                text = text[len(wrapper[0]) : -len(wrapper[1])].strip()
        try:
            yield json.loads(text, strict=False)
        except ValueError:
            continue


def _microdata_flags(html: bytes):
    for match in _MICRODATA.finditer(html):
        value = _MICRODATA_VALUE.search(match.group(0))
        if value:
            flag = _flag(value.group(1).decode("ascii", errors="replace"))
            if flag is not None:
                yield flag


def declared_paywall(html: bytes) -> bool | None:
    """What the page's structured data says about a paywall.

    True: some part of the article is not free. False: it is declared free.
    None: the page declares nothing (no structured data, or no
    isAccessibleForFree).
    """
    flags = [flag for block in json_ld_blocks(html) for flag in _flags(block)]
    flags.extend(_microdata_flags(html))
    if not flags:
        return None
    return not all(flags)


def _walled_selectors(node, depth: int = 0):
    """The cssSelector of every part that is declared not free."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(node, list):
        for item in node:
            yield from _walled_selectors(item, depth + 1)
    elif isinstance(node, dict):
        if _flag(node.get("isAccessibleForFree")) is False:
            selectors = node.get("cssSelector")
            for selector in selectors if isinstance(selectors, list) else [selectors]:
                if isinstance(selector, str) and selector.strip():
                    yield selector.strip()
        for key in _NESTED:
            if isinstance(node.get(key), dict | list):
                yield from _walled_selectors(node[key], depth + 1)


def walled_parts(html: bytes) -> list[str]:
    """The CSS selectors of the page elements the publisher declares paywalled."""
    found = [s for block in json_ld_blocks(html) for s in _walled_selectors(block)]
    return list(dict.fromkeys(found))
