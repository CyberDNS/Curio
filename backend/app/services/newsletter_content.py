"""What a newsletter email holds, made safe: parsing, sanitising, splitting.

Every email is untrusted. Hidden text, comments and preheaders are removed
before anything else, so that neither the reading view nor the AI sees them.
The reading view's HTML is rebuilt from an allow-list of tags and attributes
(nothing of the email's markup is copied as it is): no scripts, styles,
forms or frames, no tracking pixels, images only as data-src for Curio's
image proxy, links only http(s) and mailto, without known tracking
parameters. Redirects of links are never followed.

An issue is either one long text (one article) or a collection of links
(one article per linked item). See classify().
"""

import email
import email.policy
import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

# How an issue becomes articles
MODE_AUTO = "auto"
MODE_SINGLE = "single"
MODE_LINKS = "links"
MODES = (MODE_AUTO, MODE_SINGLE, MODE_LINKS)

MAX_ITEMS = 20

# Removed with everything inside
DROPPED_TAGS = {
    "script",
    "style",
    "head",
    "title",
    "meta",
    "link",
    "base",
    "noscript",
    "template",
    "iframe",
    "frame",
    "frameset",
    "object",
    "embed",
    "applet",
    "form",
    "input",
    "button",
    "select",
    "option",
    "textarea",
    "svg",
    "math",
    "audio",
    "video",
    "source",
    "track",
    "canvas",
    "map",
    "area",
    "xml",
}

# Kept (with the attributes below); every other tag is replaced by its content
ALLOWED_TAGS = {
    "a",
    "abbr",
    "b",
    "blockquote",
    "br",
    "caption",
    "cite",
    "code",
    "dd",
    "del",
    "div",
    "dl",
    "dt",
    "em",
    "figcaption",
    "figure",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "img",
    "ins",
    "li",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "s",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
}
VOID_TAGS = {"br", "hr", "img"}
BLOCK_TAGS = {
    "p",
    "div",
    "li",
    "td",
    "th",
    "tr",
    "table",
    "blockquote",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "dd",
    "dt",
    "figcaption",
    "pre",
    "br",
    "hr",
    "center",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
ITEM_BLOCKS = {"p", "li", "td", "th", "blockquote", "dd", "div"} | HEADINGS

HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all"
    r"|(?:^|;|\s)font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$|!)"
    r"|(?:^|;|\s)max-height\s*:\s*0(?:px)?\s*(?:;|$|!)"
    r"|(?:^|;|\s)opacity\s*:\s*0(?:\.0*)?\s*(?:;|$|!)",
    re.IGNORECASE,
)
HIDDEN_CLASS = re.compile(r"preheader|preview-?text|hidden", re.IGNORECASE)

# Query parameters that only track the reader
TRACKING_PARAM = re.compile(
    r"^(utm_[a-z_]+|fbclid|gclid|dclid|gbraid|wbraid|msclkid|yclid|twclid|igshid"
    r"|mc_cid|mc_eid|_hsenc|_hsmi|__hssc|__hstc|__hsfp|hsctatracking|mkt_tok"
    r"|oly_anon_id|oly_enc_id|vero_id|vero_conv|_ke|ck_subscriber_id|sc_cid"
    r"|ml_subscriber|ml_subscriber_hash|rb_clickid|s_cid|trk|trkCampaign"
    r"|ss_source|ss_campaign_id|elqTrackId|elqTrack|cmpid|wt_mc|wt_zmc)$",
    re.IGNORECASE,
)

SOCIAL_HOSTS = {
    "twitter.com",
    "x.com",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "linkedin.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "pinterest.com",
    "threads.net",
    "bsky.app",
    "t.me",
    "telegram.me",
    "whatsapp.com",
    "wa.me",
    "reddit.com",
    "mastodon.social",
    "flipboard.com",
}
# A link with one of these in its address or text is no article
SERVICE_LINK = re.compile(
    r"unsubscribe|abmelden|d[ée]sabonner|opt-?out|optout|manage[-_ ]?(your[-_ ]?)?"
    r"(subscription|preferences|email)|preferences|email[-_ ]?settings"
    r"|view[-_ ]?(it[-_ ]?)?(in[-_ ]?(your[-_ ]?)?browser|online|as[-_ ]?web)"
    r"|web[-_ ]?version|webversion|forward[-_ ]?to[-_ ]?a[-_ ]?friend|refer[-_ ]?a"
    r"|\bprivacy\b|datenschutz|imprint|impressum|\bterms\b|update[-_ ]?profile"
    r"|advertis|sponsor|subscribe|sign[-_ ]?up|donate|app[-_ ]?store|play\.google",
    re.IGNORECASE,
)
SPONSOR_TEXT = re.compile(
    r"\b(sponsor(ed)?|advertisement|anzeige|werbung|presented by|in partnership"
    r"|partner content|paid post)\b",
    re.IGNORECASE,
)

PIXEL_SIZE = 3  # Images this small (in px) are tracking pixels


@dataclass
class ParsedEmail:
    sender: str  # address, lower case
    sender_name: str | None
    subject: str
    sent_at: datetime | None  # UTC, without timezone
    message_key: str
    html: str  # The body as HTML (a text body is turned into HTML)
    unsubscribe: str | None  # https or mailto link, from List-Unsubscribe


@dataclass
class Item:
    """One linked item of a link collection."""

    url: str
    title: str
    description: str
    image: str | None = None


@dataclass
class Issue:
    """An issue, made safe: what the articles are made from."""

    title: str
    text: str  # visible text, for the AI
    reading_html: str  # sanitised HTML for the reading view
    image: str | None
    items: list[Item] = field(default_factory=list)
    kind: str = MODE_SINGLE  # what the content looks like: single or links


def message_from_bytes(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=email.policy.default)


def recipient_addresses(message: EmailMessage) -> tuple[list[str], list[str]]:
    """The addresses the email was delivered to: delivery headers, To/Cc."""
    delivery = []
    for name in ("Delivered-To", "X-Original-To", "Envelope-To", "X-Delivered-To"):
        delivery.extend(str(value) for value in message.get_all(name, []))
    visible = []
    for name in ("To", "Cc"):
        visible.extend(str(value) for value in message.get_all(name, []))
    return (
        [address.lower() for _, address in getaddresses(delivery) if address],
        [address.lower() for _, address in getaddresses(visible) if address],
    )


def message_key(message: EmailMessage, raw: bytes) -> str:
    message_id = str(message.get("Message-ID", "") or "").strip()
    basis = message_id.encode() if message_id else raw
    return hashlib.sha256(basis).hexdigest()[:40]


def _header(message: EmailMessage, name: str) -> str:
    try:
        return str(message.get(name, "") or "")
    except Exception:
        return ""


def _date(message: EmailMessage) -> datetime | None:
    value = _header(message, "Date")
    if not value:
        return None
    try:
        sent = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if sent.tzinfo is None:
        return sent
    return sent.astimezone(UTC).replace(tzinfo=None)


def unsubscribe_link(value: str) -> str | None:
    """The sender's unsubscribe link from List-Unsubscribe: https first."""
    links = re.findall(r"<([^>]+)>", value or "")
    web = [link for link in links if link.lower().startswith("https://")]
    mail = [link for link in links if link.lower().startswith("mailto:")]
    for link in web + mail:
        link = link.strip()
        if link and len(link) < 2000 and not re.search(r"\s", link):
            return link
    return None


def _body(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("html",))
    if part is not None:
        try:
            return part.get_content()
        except (LookupError, ValueError):
            return part.get_payload(decode=True).decode("utf-8", "replace")
    part = message.get_body(preferencelist=("plain",))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        text = part.get_payload(decode=True).decode("utf-8", "replace")
    return text_to_html(text)


def text_to_html(text: str) -> str:
    """A plain text body as paragraphs, with its addresses as links."""
    paragraphs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        escaped = html.escape(block.strip())
        escaped = re.sub(
            r"https?://[^\s<>&\"']+(?:&amp;[^\s<>&\"']+)*",
            lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>',
            escaped,
        )
        paragraphs.append("<p>" + escaped.replace("\n", "<br>") + "</p>")
    return "\n".join(paragraphs)


def parse_email(raw: bytes) -> ParsedEmail:
    message = message_from_bytes(raw)
    name, address = parseaddr(_header(message, "From"))
    subject = re.sub(r"\s+", " ", _header(message, "Subject")).strip()
    return ParsedEmail(
        sender=address.strip().lower(),
        sender_name=name.strip() or None,
        subject=subject[:300] or "(no subject)",
        sent_at=_date(message),
        message_key=message_key(message, raw),
        html=_body(message),
        unsubscribe=unsubscribe_link(_header(message, "List-Unsubscribe")),
    )


def clean_link(url: str | None) -> str | None:
    """An http(s) link without known tracking parameters; None for others.

    Only the address is changed: redirects are never followed.
    """
    if not url:
        return None
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(key, value) for key, value in pairs if not TRACKING_PARAM.match(key)]
    # Untouched when nothing is removed, so that signed links stay intact
    query = parts.query if len(kept) == len(pairs) else urlencode(kept, doseq=True)
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc, parts.path, query, parts.fragment)
    )


def _mailto(url: str) -> str | None:
    url = url.strip()
    if url.lower().startswith("mailto:") and not re.search(r"[\s<>\"]", url):
        return url
    return None


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden") or tag.get("aria-hidden") == "true":
        return True
    style = tag.get("style") or ""
    if isinstance(style, str) and HIDDEN_STYLE.search(style):
        return True
    classes = " ".join(tag.get("class") or []) + " " + str(tag.get("id") or "")
    return bool(HIDDEN_CLASS.search(classes))


def _size(tag: Tag, name: str) -> int | None:
    value = str(tag.get(name) or "")
    match = re.match(r"\s*(\d+)", value)
    if not match:
        style = str(tag.get("style") or "")
        match = re.search(rf"(?:^|;)\s*{name}\s*:\s*(\d+)\s*px", style, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _is_pixel(img: Tag) -> bool:
    width, height = _size(img, "width"), _size(img, "height")
    if (width is not None and width <= PIXEL_SIZE) or (
        height is not None and height <= PIXEL_SIZE
    ):
        return True
    src = str(img.get("src") or "").lower()
    return bool(
        re.search(r"(pixel|track|beacon|open)\w*\.(gif|png)|/o\.gif|/open/", src)
    )


def prepare(body: str) -> BeautifulSoup:
    """The body without what no reader sees: hidden text, comments, pixels."""
    soup = BeautifulSoup(body or "", "html.parser")
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup.find_all(DROPPED_TAGS):
        tag.decompose()
    for tag in soup.find_all(True):
        if tag.decomposed:
            continue
        if _is_hidden(tag) or (tag.name == "img" and _is_pixel(tag)):
            tag.decompose()
    return soup


def _text(node) -> str:
    """Visible text of a node, blocks on their own lines."""
    parts: list[str] = []

    def walk(current):
        for child in current.children:
            if isinstance(child, NavigableString):
                if not isinstance(child, Comment):
                    parts.append(str(child))
            elif isinstance(child, Tag):
                block = child.name in BLOCK_TAGS
                if block:
                    parts.append("\n")
                if child.name == "img":
                    continue
                walk(child)
                if block:
                    parts.append("\n")

    if isinstance(node, Tag):
        walk(node)
    lines = [
        re.sub(r"[ \t\r\f\v ​‌͏]+", " ", line).strip()
        for line in "".join(parts).split("\n")
    ]
    return "\n".join(line for line in lines if line)


def _inline_text(node) -> str:
    return re.sub(r"\s+", " ", _text(node)).strip()


def reading_html(soup: BeautifulSoup) -> str:
    """The body rebuilt from the allow-list, for the sandboxed reading view."""
    out: list[str] = []

    def attr(name: str, value: str) -> str:
        return f' {name}="{html.escape(value, quote=True)}"'

    def walk(current):
        for child in current.children:
            if isinstance(child, NavigableString):
                if not isinstance(child, Comment):
                    out.append(html.escape(str(child), quote=False))
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name == "center":
                name = "div"
            if name not in ALLOWED_TAGS:
                walk(child)
                continue
            attrs = ""
            if name == "a":
                href = str(child.get("href") or "")
                link = clean_link(href) or _mailto(href)
                if link:
                    attrs = (
                        attr("href", link)
                        + attr("target", "_blank")
                        + attr("rel", "noopener noreferrer nofollow")
                    )
            elif name == "img":
                src = str(child.get("src") or "").strip()
                if urlsplit(src).scheme.lower() not in ("http", "https"):
                    continue  # cid:, data: and relative images are left out
                attrs = attr("data-src", src)
                alt = str(child.get("alt") or "")
                if alt:
                    attrs += attr("alt", alt[:300])
                for size in ("width", "height"):
                    value = _size(child, size)
                    if value:
                        attrs += attr(size, str(min(value, 2000)))
            elif name in ("td", "th"):
                for span in ("colspan", "rowspan"):
                    value = str(child.get(span) or "")
                    if value.isdigit() and 0 < int(value) < 100:
                        attrs += attr(span, value)
            out.append(f"<{name}{attrs}>")
            if name in VOID_TAGS:
                continue
            walk(child)
            out.append(f"</{name}>")

    walk(soup)
    return "".join(out).strip()


def _is_service_link(a: Tag, url: str, sender_domain: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if host in SOCIAL_HOSTS or any(host.endswith("." + h) for h in SOCIAL_HOSTS):
        return True
    text = _inline_text(a)
    if SERVICE_LINK.search(url) or SERVICE_LINK.search(text):
        return True
    path = urlsplit(url).path
    if path in ("", "/") and (not sender_domain or host.endswith(sender_domain)):
        return True  # The sender's home page or logo
    return False


def _block_of(a: Tag) -> Tag | None:
    for parent in a.parents:
        if parent.name in ITEM_BLOCKS:
            return parent
    return None


def _next_block(tag: Tag) -> Tag | None:
    for sibling in tag.find_next_siblings():
        if isinstance(sibling, Tag) and _inline_text(sibling):
            return sibling
    return None


def _image_in(tag: Tag | None) -> str | None:
    if tag is None:
        return None
    for img in tag.find_all("img"):
        src = str(img.get("src") or "")
        if src.lower().startswith(("http://", "https://")):
            return src
    return None


def _sponsored(block: Tag) -> bool:
    if SPONSOR_TEXT.search(_inline_text(block)):
        return True
    heading = block.find_previous(HEADINGS)
    return bool(heading and SPONSOR_TEXT.search(_inline_text(heading)))


def extract_items(soup: BeautifulSoup, sender_domain: str = "") -> list[Item]:
    """The linked items: a link that leads its own short block of text.

    A link counts when it is a heading, or starts its block, or is the only
    text of its block with a blurb right after it. A link in the middle of
    a sentence is part of a text, not an item.
    """
    items: list[Item] = []
    seen: set[str] = set()
    for a in soup.find_all("a"):
        url = clean_link(str(a.get("href") or ""))
        title = _inline_text(a)
        if not url or url in seen or len(title) < 12:
            continue
        if _is_service_link(a, url, sender_domain):
            continue
        block = _block_of(a)
        if block is None:
            continue
        block_text = _inline_text(block)
        heading = a.find_parent(HEADINGS)
        if heading is not None or block_text == title:
            following = _next_block(heading if heading is not None else block)
            description = _inline_text(following) if following is not None else ""
            if following is not None and following.find("a") and len(description) < 40:
                description = ""
        elif block_text.startswith(title):
            description = block_text[len(title) :].strip(" :–—-|·")
            following = block
        else:
            continue  # A link inside a sentence
        if len(description) < 30 or len(description) > 700:
            continue
        if _sponsored(block):
            continue
        seen.add(url)
        items.append(
            Item(
                url=url,
                title=title[:300],
                description=description[:1000],
                image=_image_in(block) or _image_in(following),
            )
        )
    return items


def classify(soup: BeautifulSoup, items: list[Item]) -> str:
    """Whether an issue is a collection of links or one text.

    A collection has at least three items, and their titles and blurbs make
    up at least half of the issue's text. Everything else, and every case in
    between, stays one article.
    """
    if len(items) < 3:
        return MODE_SINGLE
    total = len(_inline_text(soup))
    in_items = sum(len(item.title) + len(item.description) for item in items)
    if total and in_items / total >= 0.5:
        return MODE_LINKS
    return MODE_SINGLE


def main_image(soup: BeautifulSoup) -> str | None:
    """The issue's picture: its widest image, a large first one, or none."""
    best, best_width = None, 0
    for img in soup.find_all("img"):
        src = str(img.get("src") or "")
        if not src.lower().startswith(("http://", "https://")):
            continue
        width = _size(img, "width")
        if width is None:
            width = 300 if best is None else 0
        if width >= 200 and width > best_width:
            best, best_width = src, width
    return best


def make_issue(parsed: ParsedEmail) -> Issue:
    soup = prepare(parsed.html)
    domain = parsed.sender.rsplit("@", 1)[-1] if "@" in parsed.sender else ""
    domain = ".".join(domain.split(".")[-2:])
    items = extract_items(soup, domain)
    return Issue(
        title=parsed.subject,
        text=_text(soup),
        reading_html=reading_html(soup),
        image=main_image(soup),
        items=items,
        kind=classify(soup, items),
    )


def safe_reading_html(raw: bytes) -> tuple[ParsedEmail, str]:
    """An email as it is shown in the reading view (for held emails)."""
    parsed = parse_email(raw)
    return parsed, reading_html(prepare(parsed.html))
