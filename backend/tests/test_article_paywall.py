"""Tests for recognising paywalled articles from their pages' structured data."""

import json
from datetime import UTC, timedelta
from email.utils import format_datetime

import pytest

from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed
from app.models.user import User
from app.services import polite_fetch, rss_fetcher
from app.services.article_page import (
    MAX_PAGE_CHECK_ATTEMPTS,
    PAGE_CHECK_WINDOW,
    read_article_page,
)
from app.services.duplicate_detector import lead_key
from app.services.paywall import declared_paywall
from app.services.polite_fetch import PoliteFetcher
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import web_fixture  # noqa: F401

SITE = "weekly.example"
FEED_URL = f"https://{SITE}/feed.xml"


def ld(data, attrs='type="application/ld+json"') -> str:
    return f"<script {attrs}>{json.dumps(data)}</script>"


def page(head_data=None, body_data=None, filler: int = 0) -> str:
    head = ld(head_data) if head_data is not None else ""
    body = ld(body_data) if body_data is not None else ""
    return (
        f'<html><head><meta property="og:description" content="From the page">'
        f"{head}</head><body><p>{'x' * filler}</p>{body}</body></html>"
    )


WALLED = page({"@type": "NewsArticle", "isAccessibleForFree": False})
FREE = page({"@type": "NewsArticle", "isAccessibleForFree": True})


# The structured data


@pytest.mark.parametrize(
    "data",
    [
        {"@type": "NewsArticle", "isAccessibleForFree": False},
        {"@type": "NewsArticle", "isAccessibleForFree": "false"},
        {"@type": "NewsArticle", "isAccessibleForFree": "False"},
        {"@type": "NewsArticle", "isAccessibleForFree": "https://schema.org/False"},
        {"@graph": [{"@type": "WebSite"}, {"isAccessibleForFree": False}]},
        [{"@type": "Organization"}, {"isAccessibleForFree": "False"}],
        {
            "@type": "NewsArticle",
            "isAccessibleForFree": True,
            "hasPart": {"@type": "WebPageElement", "isAccessibleForFree": False},
        },
        {
            "@type": "NewsArticle",
            "hasPart": [{"@type": "WebPageElement", "isAccessibleForFree": "false"}],
        },
    ],
)
def test_page_declared_paywalled(data):
    assert declared_paywall(page(data).encode()) is True


@pytest.mark.parametrize(
    "html",
    [
        page({"@type": "NewsArticle", "isAccessibleForFree": True}),
        page({"@type": "NewsArticle", "isAccessibleForFree": "True"}),
    ],
)
def test_page_declared_free(html):
    assert declared_paywall(html.encode()) is False


@pytest.mark.parametrize(
    "html",
    [
        "<html><head><title>Nothing</title></head><body></body></html>",
        page({"@type": "NewsArticle", "headline": "No word on a paywall"}),
        # Not the structured data of the page
        '<script type="text/javascript">{"isAccessibleForFree": false}</script>',
        '<div class="paywall">Subscribe to read on</div>',
        '<script type="application/ld+json">{"isAccessibleForFree": false,</script>',
        page({"author": {"isAccessibleForFree": False}}),
    ],
)
def test_page_declares_nothing(html):
    assert declared_paywall(html.encode()) is None


def test_broken_block_does_not_hide_a_good_one():
    html = (
        '<script type="application/ld+json">{ broken </script>'
        + ld({"isAccessibleForFree": False}, "type='application/ld+json' id=x")
        + "<script type=application/ld+json><!-- "
        + json.dumps({"@type": "WebSite"})
        + " --></script>"
    )
    assert declared_paywall(html.encode()) is True


# Reading a page


@pytest.fixture
async def fetcher_for():
    """A polite fetcher on the fake web (web must be set up first)."""
    clients = []

    def make():
        client = polite_fetch.http_client()
        clients.append(client)
        return PoliteFetcher(
            client, max_requests=10, max_bytes=10_000_000, allow_internal=True
        )

    yield make
    for client in clients:
        await client.aclose()


async def test_page_read_stops_at_the_head_when_it_answers(web, fetcher_for):
    web.serve(SITE, "/a", page({"isAccessibleForFree": False}, filler=100_000))

    result = await read_article_page(fetcher_for(), f"https://{SITE}/a")

    assert result.paywalled is True
    assert result.head.endswith(b"</head>")


async def test_page_read_goes_on_into_the_body(web, fetcher_for):
    web.serve(
        SITE, "/a", page(body_data={"isAccessibleForFree": "false"}, filler=10_000)
    )

    result = await read_article_page(fetcher_for(), f"https://{SITE}/a")

    assert result.paywalled is True
    assert b"<body>" not in result.head


# Fetching a feed


def feed_xml(*items: tuple[str, int]) -> bytes:
    """A feed of (path, hours ago) items."""
    now = utcnow().replace(tzinfo=UTC)
    entries = "".join(
        f"<item><title>{path}</title><link>https://{SITE}{path}</link>"
        f"<guid>https://{SITE}{path}</guid>"
        f"<pubDate>{format_datetime(now - timedelta(hours=hours), usegmt=True)}</pubDate>"
        f"<description>From the feed</description></item>"
        for path, hours in items
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Weekly</title>'
        f"{entries}</channel></rss>"
    ).encode()


@pytest.fixture
def feed_serves(monkeypatch):
    """The feed's items; the feed itself is not read through the fake web."""
    items: list[tuple[str, int]] = []

    async def get_feed(url, client):
        return feed_xml(*items), url, []

    async def keep_original(self, url, client):
        return None

    monkeypatch.setattr(RSSFetcher, "_get_feed", staticmethod(get_feed))
    monkeypatch.setattr(RSSFetcher, "_download_image", keep_original)
    return items


def add_feed(db_session, user, url=FEED_URL) -> Feed:
    feed = Feed(user_id=user.id, url=url, title="Weekly", is_active=True)
    db_session.add(feed)
    db_session.commit()
    return feed


def by_path(db_session, feed) -> dict[str, Article]:
    db_session.expire_all()
    return {
        a.link.removeprefix(f"https://{SITE}"): a
        for a in db_session.query(Article).filter(Article.feed_id == feed.id)
    }


def page_reads(web, path) -> int:
    return sum(1 for url in web.fetched if url == f"{SITE}{path}")


async def test_feed_articles_get_their_paywall_from_the_page(
    db_session, web, test_user, feed_serves
):
    feed = add_feed(db_session, test_user)
    feed_serves += [("/walled", 1), ("/free", 2), ("/silent", 3)]
    web.serve(SITE, "/walled", WALLED)
    web.serve(SITE, "/free", FREE)
    web.serve(SITE, "/silent", page())

    result = await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    assert result.new_articles == 3
    articles = by_path(db_session, feed)
    assert articles["/walled"].paywalled is True
    assert articles["/free"].paywalled is False
    assert articles["/silent"].paywalled is False
    assert all(a.paywall_checked for a in articles.values())
    # The feed's own description is kept for feeds
    assert articles["/walled"].description == "From the feed"


async def test_unreadable_page_is_free_and_tried_again_later(
    db_session, web, test_user, feed_serves
):
    feed = add_feed(db_session, test_user)
    feed_serves += [("/walled", 1), ("/forbidden", 2)]
    web.serve(
        SITE, "/robots.txt", "User-agent: *\nDisallow: /forbidden\n", "text/plain"
    )
    web.serve(SITE, "/walled", "Busy", status=503)

    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    articles = by_path(db_session, feed)
    for article in articles.values():
        assert (article.paywalled, article.paywall_checked) == (False, False)
        assert article.paywall_check_attempts == 1
    # Read once in the run, not again by the check of older articles
    assert page_reads(web, "/walled") == 1
    assert page_reads(web, "/forbidden") == 0

    web.serve(SITE, "/walled", WALLED)
    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    articles = by_path(db_session, feed)
    assert articles["/walled"].paywalled is True
    assert articles["/walled"].paywall_checked is True
    assert articles["/forbidden"].paywall_check_attempts == 2
    assert page_reads(web, "/forbidden") == 0


async def test_page_that_is_no_html_is_free(db_session, web, test_user, feed_serves):
    feed = add_feed(db_session, test_user)
    feed_serves.append(("/file", 1))
    web.serve(
        SITE,
        "/file",
        json.dumps({"isAccessibleForFree": False}),
        content_type="application/json",
    )

    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    article = by_path(db_session, feed)["/file"]
    assert (article.paywalled, article.paywall_checked) == (False, False)


async def test_one_page_read_serves_every_reader(
    db_session, web, test_user, feed_serves
):
    other = User(email="other@example.com", sub="other", name="Other")
    db_session.add(other)
    db_session.commit()
    feeds = [add_feed(db_session, test_user), add_feed(db_session, other)]
    feed_serves.append(("/walled", 1))
    web.serve(SITE, "/walled", WALLED)

    await RSSFetcher(db_session)._fetch_feeds(feeds, days_back=7)

    copies = db_session.query(Article).filter(Article.link.endswith("/walled")).all()
    assert len(copies) == 2
    assert all(a.paywalled and a.paywall_checked for a in copies)
    assert page_reads(web, "/walled") == 1


async def test_pages_over_the_limit_are_stored_and_checked_later(
    db_session, web, test_user, feed_serves, monkeypatch
):
    monkeypatch.setattr(rss_fetcher, "MAX_ARTICLE_PAGES_PER_RUN", 2)
    feed = add_feed(db_session, test_user)
    feed_serves += [("/a", 1), ("/b", 2), ("/c", 3)]
    for path in ("/a", "/b", "/c"):
        web.serve(SITE, path, WALLED)

    first = await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    assert first.new_articles == 3
    articles = by_path(db_session, feed)
    # Newest first; the third is stored unchecked, and not counted as tried
    assert [articles[p].paywall_checked for p in ("/a", "/b", "/c")] == [
        True,
        True,
        False,
    ]
    assert articles["/c"].paywall_check_attempts == 0

    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    assert by_path(db_session, feed)["/c"].paywalled is True
    assert [page_reads(web, p) for p in ("/a", "/b", "/c")] == [1, 1, 1]


# Articles stored before their page was checked


def stored_article(db_session, feed, path, hours=1, **values) -> Article:
    when = utcnow() - timedelta(hours=hours)
    article = Article(
        user_id=feed.user_id,
        feed_id=feed.id,
        title=path,
        link=f"https://{SITE}{path}",
        published_date=when,
        created_at=when,
        **values,
    )
    db_session.add(article)
    db_session.commit()
    return article


async def test_older_articles_are_checked_within_limits(
    db_session, web, test_user, feed_serves, monkeypatch
):
    monkeypatch.setattr(rss_fetcher, "MAX_ARTICLE_PAGES_PER_RUN", 2)
    feed = add_feed(db_session, test_user)
    for path in ("/new", "/older", "/oldest", "/old", "/given-up", "/done"):
        web.serve(SITE, path, WALLED)
    stored_article(db_session, feed, "/new", hours=1)
    stored_article(db_session, feed, "/older", hours=2)
    stored_article(db_session, feed, "/oldest", hours=3)
    too_old = PAGE_CHECK_WINDOW + timedelta(hours=1)
    stored_article(db_session, feed, "/old", hours=too_old.total_seconds() / 3600)
    stored_article(
        db_session,
        feed,
        "/given-up",
        paywall_check_attempts=MAX_PAGE_CHECK_ATTEMPTS,
    )
    stored_article(db_session, feed, "/done", paywall_checked=True)

    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    articles = by_path(db_session, feed)
    assert articles["/new"].paywalled and articles["/older"].paywalled
    assert not articles["/oldest"].paywall_checked
    assert page_reads(web, "/oldest") == 0

    await RSSFetcher(db_session).fetch_single_feed(feed, days_back=7)

    articles = by_path(db_session, feed)
    assert articles["/oldest"].paywalled is True
    for path in ("/old", "/given-up", "/done"):
        assert articles[path].paywalled is False
        assert page_reads(web, path) == 0


async def test_older_article_checked_once_for_every_reader(
    db_session, web, test_user, feed_serves
):
    other = User(email="other@example.com", sub="other", name="Other")
    db_session.add(other)
    db_session.commit()
    feeds = [add_feed(db_session, test_user), add_feed(db_session, other)]
    for feed in feeds:
        stored_article(db_session, feed, "/walled")
    web.serve(SITE, "/walled", WALLED)

    await RSSFetcher(db_session)._fetch_feeds(feeds, days_back=7)

    copies = db_session.query(Article).filter(Article.link.endswith("/walled")).all()
    assert len(copies) == 2
    assert all(a.paywalled and a.paywall_checked for a in copies)
    assert page_reads(web, "/walled") == 1


async def test_free_article_takes_the_lead_from_a_paywalled_one(
    db_session, web, test_user, feed_serves
):
    """A story led by an article whose page turns out to be paywalled is led
    by the free article of another source after the fetch."""
    walled_feed = add_feed(db_session, test_user)
    free_feed = add_feed(db_session, test_user, "https://post.example/feed.xml")
    walled = stored_article(db_session, walled_feed, "/battery", relevance_score=0.9)
    free = Article(
        user_id=test_user.id,
        feed_id=free_feed.id,
        title="Battery",
        link="https://post.example/battery",
        relevance_score=0.7,
        paywall_checked=True,
        is_duplicate=True,
        duplicate_of_id=walled.id,
        created_at=utcnow() - timedelta(hours=1),
    )
    db_session.add(free)
    db_session.commit()
    assert lead_key(walled) > lead_key(free)
    web.serve(SITE, "/battery", WALLED)

    await RSSFetcher(db_session).fetch_single_feed(walled_feed, days_back=7)

    db_session.expire_all()
    assert walled.paywalled is True
    assert free.is_duplicate is False
    assert (walled.is_duplicate, walled.duplicate_of_id) == (True, free.id)
