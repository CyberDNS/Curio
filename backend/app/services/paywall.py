"""Whether a publisher declares an article page to be behind a paywall.

Only the page's own schema.org structured data (JSON-LD) counts: publishers
mark subscription content with ``"isAccessibleForFree": false`` so that
search engines can tell a paywall from cloaking. The value may sit on the
article itself, on any item of a list or an ``@graph``, or on a ``hasPart``
section of the article. Microdata, CSS classes and the visible text are not
read, so a paywall that is not declared this way stays unknown.
"""

import json
import re

_JSON_LD = re.compile(
    rb"<script\b[^>]*\btype\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script\s*>",
    re.IGNORECASE | re.DOTALL,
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


def declared_paywall(html: bytes) -> bool | None:
    """What the page's structured data says about a paywall.

    True: some part of the article is not free. False: it is declared free.
    None: the page declares nothing (no JSON-LD, or no isAccessibleForFree).
    """
    flags = [flag for block in json_ld_blocks(html) for flag in _flags(block)]
    if not flags:
        return None
    return not all(flags)
