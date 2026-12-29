"""Keep secret addresses out of every log line.

Some feed addresses carry a reader's personal token. Code that logs a feed
uses its shortened name, but a log call can still meet such an address (an
error's text, a redirect target, an article link with the token). This module
holds the secret addresses known to the server and masks them, and the parts
of them that look like tokens, in every log record, whatever logger made it.
"""

import logging
import re
import threading
from collections.abc import Iterable
from urllib.parse import parse_qsl, urlsplit

MASK = "[personal address]"
PART_MASK = "***"

# A query value this long is treated as a possible token
_MIN_QUERY_VALUE = 6
# A path segment is treated as a possible token when it is this long and has a
# digit, or when it is very long
_MIN_PATH_TOKEN = 8
_LONG_PATH_TOKEN = 20

_lock = threading.Lock()
_urls: frozenset[str] = frozenset()
_pattern: re.Pattern | None = None
_installed = False


def secret_parts(url: str) -> set[str]:
    """The parts of an address that may hold a token: its query, its query
    values, long path segments and a password."""
    parts: set[str] = set()
    try:
        split = urlsplit(url)
    except ValueError:
        return parts
    if split.password:
        parts.add(split.password)
    if len(split.query) >= _MIN_QUERY_VALUE:
        parts.add(split.query)
    for _, value in parse_qsl(split.query, keep_blank_values=False):
        if len(value) >= _MIN_QUERY_VALUE:
            parts.add(value)
    for segment in split.path.split("/"):
        if len(segment) >= _LONG_PATH_TOKEN or (
            len(segment) >= _MIN_PATH_TOKEN and any(c.isdigit() for c in segment)
        ):
            parts.add(segment)
    return parts


def _compile(urls: frozenset[str]) -> re.Pattern | None:
    words = set(urls)
    for url in urls:
        words |= secret_parts(url)
    words.discard("")
    if not words:
        return None
    # Longest first: a whole address is masked before its parts
    alternatives = sorted(words, key=len, reverse=True)
    return re.compile("|".join(re.escape(word) for word in alternatives))


def _replacement(match: re.Match) -> str:
    return MASK if match.group(0) in _urls else PART_MASK


def redact(text: str) -> str:
    """The text with every known secret address and token masked."""
    pattern = _pattern
    if pattern is None or not text:
        return text
    return pattern.sub(_replacement, text)


def set_secret_urls(urls: Iterable[str]) -> None:
    """Replace the known secret addresses (all of them, of every reader)."""
    global _urls, _pattern
    with _lock:
        _urls = frozenset(url for url in urls if url)
        _pattern = _compile(_urls)
    install()


def add_secret_url(url: str) -> None:
    """Add one secret address, for example a newly entered one."""
    global _urls, _pattern
    if not url:
        return
    with _lock:
        if url in _urls:
            return
        _urls = _urls | {url}
        _pattern = _compile(_urls)
    install()


_formatter = logging.Formatter()


def install() -> None:
    """Mask secrets in every log record from now on (once per process)."""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
        previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        if _pattern is None:
            return record
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        masked = redact(message)
        if masked != message:
            record.msg = masked
            record.args = None
        if record.exc_info and record.exc_info[0] is not None:
            text = _formatter.formatException(record.exc_info)
            masked = redact(text)
            if masked != text:
                record.exc_text = masked
        return record

    logging.setLogRecordFactory(factory)
