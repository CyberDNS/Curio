"""Read a site's robots.txt (RFC 9309, with the usual * and $ in paths).

Python's urllib.robotparser compares paths as plain prefixes, so rules such as
"Disallow: /*.json" would not apply; this one follows the matching rules of the
RFC: the group of the most specific matching user agent, the longest matching
rule wins, Allow wins a tie.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, path)
    crawl_delay: float | None = None


def _normalise_path(path: str) -> str:
    # Compare percent-encoded paths, with the same encoding on both sides
    return quote(unquote(path), safe="/*$?=&;:@!,+~%-._")


def _rule_regex(path: str) -> re.Pattern[str]:
    anchored = path.endswith("$")
    if anchored:
        path = path[:-1]
    pattern = ".*".join(re.escape(part) for part in path.split("*"))
    return re.compile(pattern + ("$" if anchored else ""))


class RobotsRules:
    """What one user agent may fetch from one site."""

    def __init__(self, rules: list[tuple[bool, str]], crawl_delay: float | None):
        self._rules = [
            (allow, len(path), _rule_regex(path))
            for allow, path in ((a, _normalise_path(p)) for a, p in rules)
        ]
        self.crawl_delay = crawl_delay

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        path = _normalise_path(parts.path or "/")
        if parts.query:
            path += "?" + parts.query
        if path == "/robots.txt":
            return True
        best: tuple[int, bool] | None = None
        for allow, length, regex in self._rules:
            if regex.match(path) and (
                best is None or length > best[0] or (length == best[0] and allow)
            ):
                best = (length, allow)
        return True if best is None else best[1]


ALLOW_ALL = RobotsRules([], None)
DISALLOW_ALL = RobotsRules([(False, "/")], None)


@dataclass
class Robots:
    rules: RobotsRules
    sitemaps: list[str]


def parse_robots(text: str, product: str) -> Robots:
    """Parse robots.txt for the user agent product token (e.g. "curio")."""
    product = product.lower()
    groups: list[_Group] = []
    sitemaps: list[str] = []
    current: _Group | None = None
    last_was_agent = False

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "sitemap":
            if value:
                sitemaps.append(value)
            continue
        if key == "user-agent":
            if current is None or not last_was_agent:
                current = _Group()
                groups.append(current)
            current.agents.append(value.lower())
            last_was_agent = True
            continue
        last_was_agent = False
        if current is None:
            continue
        if key in ("allow", "disallow"):
            if value:
                current.rules.append((key == "allow", value))
        elif key == "crawl-delay":
            try:
                current.crawl_delay = float(value)
            except ValueError:
                pass

    specific = [g for g in groups if any(a == product for a in g.agents)]
    chosen = specific or [g for g in groups if "*" in g.agents]
    rules = [rule for g in chosen for rule in g.rules]
    delays = [g.crawl_delay for g in chosen if g.crawl_delay is not None]
    return Robots(
        rules=RobotsRules(rules, max(delays) if delays else None),
        sitemaps=sitemaps,
    )
