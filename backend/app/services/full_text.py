"""The main text of an article's page, for the AI's rating.

Many feeds send only a teaser of a sentence or two. When they do, the fetch
run reads the article's page (article_page.py, politely and bounded) and this
module takes its main text, as plain text: no markup, comments, tables or
links. Parts of the page the publisher declares paywalled (paywall.py) are
removed first, so only what the page shows for free is used; when such a part
cannot be found reliably, the page gives no text at all.

The page is untrusted: its text is only ever given to the AI as data (see
llm_processor) and never shown, nor returned by the API.
"""

import logging
import re

from bs4 import BeautifulSoup
from lxml import etree

from app.services.paywall import walled_parts

logger = logging.getLogger(__name__)

# A text shorter than this is no article (a cookie notice, a caption)
MIN_USABLE_CHARS = 200
# More than the AI is given of an article (LLM_MAX_INPUT_TOKENS), with room
# for a raised limit; the rest of a long article is not kept
MAX_FULL_TEXT_CHARS = 12_000

_IDENT = r"-?[_a-zA-Z][\w-]*"
_COMPOUND = re.compile(rf"^(?P<tag>{_IDENT}|\*)?(?P<rest>(?:[.#]{_IDENT})*)$")
_PART = re.compile(rf"([.#])({_IDENT})")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def plain_text(value: str | None) -> str:
    """A feed text without HTML, its whitespace collapsed."""
    if not value:
        return ""
    if "<" in value or "&" in value:
        value = BeautifulSoup(value, "html.parser").get_text(" ")
    return " ".join(value.split())


def feed_text_length(article: dict) -> int:
    """How much text the feed sent for an article: its longer text field."""
    return max(
        len(plain_text(article.get("content"))),
        len(plain_text(article.get("description"))),
    )


def css_to_xpath(selector: str) -> str | None:
    """A simple CSS selector as XPath: tag, .class, #id, compounds of these,
    descendants and lists. None for anything else."""
    paths = []
    for alternative in selector.split(","):
        steps = []
        for compound in alternative.split():
            match = _COMPOUND.match(compound)
            if not match or not compound:
                return None
            step = match.group("tag") or "*"
            for kind, name in _PART.findall(match.group("rest")):
                if kind == ".":
                    step += (
                        "[contains(concat(' ', normalize-space(@class), ' '), "
                        f"' {name} ')]"
                    )
                else:
                    step += f"[@id='{name}']"
            steps.append(step)
        if not steps:
            return None
        paths.append("//" + "//".join(steps))
    return " | ".join(paths) if paths else None


def _clean(text: str) -> str:
    text = _CONTROL.sub("", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    if len(text) > MAX_FULL_TEXT_CHARS:
        cut = text[:MAX_FULL_TEXT_CHARS]
        space = max(cut.rfind(" "), cut.rfind("\n"))
        text = cut[:space] if space > MAX_FULL_TEXT_CHARS // 2 else cut
    return text.strip()


def extract_full_text(html: bytes, url: str) -> str | None:
    """The page's main text as plain text, or None when it has none.

    CPU-bound: call it in a worker thread.
    """
    import trafilatura
    from trafilatura.utils import load_html

    try:
        tree = load_html(html)
        if tree is None:
            return None
        for selector in walled_parts(html):
            xpath = css_to_xpath(selector)
            if xpath is None:
                # The paywalled part cannot be told apart from the free one
                logger.info(f"Paywalled part not understood on {url}: {selector!r}")
                return None
            for element in tree.xpath(xpath):
                if element.getparent() is None:
                    return None
                element.drop_tree()
        text = trafilatura.extract(
            tree,
            url=url,
            output_format="txt",
            include_comments=False,
            include_tables=False,
            include_images=False,
            include_links=False,
            include_formatting=False,
            # Not deduplicate: its cache is shared by all pages of the process
            deduplicate=False,
            favor_precision=True,
        )
    except (etree.LxmlError, ValueError, TypeError) as e:
        logger.info(f"Could not take the text of {url}: {e!r}")
        return None
    return _clean(text) if text else None


def usable_full_text(text: str | None, teaser_length: int) -> str | None:
    """The page's text when it says more than the feed did, else None."""
    if not text or len(text) < MIN_USABLE_CHARS or len(text) <= teaser_length:
        return None
    return text
