"""Tests for news sitemaps as sources, and for repairing feeds that died."""

from datetime import datetime, timedelta

import httpx
import pytest

from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.models.article import Article
from app.models.feed import Feed
from app.services import feed_repair, rss_fetcher, sitemap_source
from app.services.article_page import MAX_PAGE_SIZE
from app.services.rss_fetcher import RSSFetcher
from tests.discovery_web import web_fixture  # noqa: F401

NOW = datetime(2026, 12, 27, 2, 0, 0)
SITEMAP = "https://gazette.example/sitemaps/fr/news.xml"


@pytest.fixture
def no_image_downloads(monkeypatch):
    async def keep_original(self, url, client):
        return None

    monkeypatch.setattr(RSSFetcher, "_download_image", keep_original)


@pytest.fixture
def at_now(monkeypatch):
    monkeypatch.setattr(sitemap_source, "utcnow", lambda: NOW)


@pytest.fixture
def sitemap_feed(db_session, test_user) -> Feed:
    feed = Feed(user_id=test_user.id, url=SITEMAP, source_type="news_sitemap")
    db_session.add(feed)
    db_session.commit()
    return feed


def gazette(web, robots="User-agent: *\nDisallow: /*deuxieme*\n"):
    web.serve("gazette.example", "/robots.txt", robots, "text/plain")
    web.serve_fixture("gazette.example", "/sitemaps/fr/news.xml", "news_fr.xml")
    web.serve_fixture(
        "gazette.example", "/fr/story/premier-article-103692116", "article.html"
    )


def stored(db_session, feed) -> dict[str, Article]:
    return {
        a.link.rsplit("/", 1)[1]: a
        for a in db_session.query(Article).filter(Article.feed_id == feed.id)
    }


async def test_sitemap_source_produces_articles_with_page_metadata(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    gazette(web)

    result = await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    assert result.new_articles == 2
    articles = stored(db_session, sitemap_feed)
    # The 2023 entry is older than the days asked for
    assert set(articles) == {"premier-article-103692116", "deuxieme-article-103692115"}
    first = articles["premier-article-103692116"]
    assert first.title == "Article un"
    assert first.description == "Le résumé que la page donne d'elle-même."
    assert first.published_date == datetime(2026, 12, 26, 21, 54, 58)
    # The sitemap's image comes first
    assert first.image_urls == [
        "https://img.gazette.example/2026/12/26/e64d38ae.jpg?auto=format%2Ccompress&fit=crop&w=1200"
    ]
    # robots.txt disallows the second page: it keeps what the sitemap says
    second = articles["deuxieme-article-103692115"]
    assert second.description == ""
    assert not any("deuxieme" in url for url in web.fetched)
    assert sitemap_feed.title == "Example Gazette (fr)"
    assert sitemap_feed.last_error is None


async def test_sitemap_articles_get_their_paywall_from_the_page(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    gazette(web, robots="")
    web.serve(
        "gazette.example",
        "/fr/story/premier-article-103692116",
        '<html><head><meta property="og:description" content="Payant">'
        '<script type="application/ld+json">{"@type": "NewsArticle", '
        '"isAccessibleForFree": "False"}</script></head><body></body></html>',
    )
    web.serve_fixture(
        "gazette.example", "/fr/story/deuxieme-article-103692115", "article.html"
    )

    await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    articles = stored(db_session, sitemap_feed)
    first = articles["premier-article-103692116"]
    second = articles["deuxieme-article-103692115"]
    assert (first.paywalled, first.paywall_checked) == (True, True)
    assert first.description == "Payant"
    # The page says nothing about a paywall: free
    assert (second.paywalled, second.paywall_checked) == (False, True)


async def test_sitemap_page_forbidden_by_robots_is_free_and_unchecked(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    gazette(web)

    await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    second = stored(db_session, sitemap_feed)["deuxieme-article-103692115"]
    assert (second.paywalled, second.paywall_checked) == (False, False)
    assert second.paywall_check_attempts == 1


async def test_page_larger_than_the_cap_counts_with_its_head(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    """Reading stops at the size cap; the head read before it still counts."""
    gazette(web, robots="")
    head = (
        b'<html><head><meta property="og:description" content="Long page"></head><body>'
    )
    filler = b"<p>" + b"x" * (64 * 1024) + b"</p>"

    async def chunks():
        yield head
        for _ in range(MAX_PAGE_SIZE // len(filler) + 2):
            yield filler

    web.pages[("gazette.example", "/fr/story/premier-article-103692116")] = (
        httpx.Response(200, headers={"content-type": "text/html"}, content=chunks())
    )

    await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    first = stored(db_session, sitemap_feed)["premier-article-103692116"]
    assert first.description == "Long page"
    assert (first.paywalled, first.paywall_checked) == (False, True)


async def test_page_metadata_gives_the_image_when_the_sitemap_has_none(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    gazette(web, robots="")
    web.serve_fixture(
        "gazette.example", "/fr/story/deuxieme-article-103692115", "article.html"
    )

    await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    second = stored(db_session, sitemap_feed)["deuxieme-article-103692115"]
    assert second.image_urls == [
        "https://img.gazette.example/2026/12/26/e64d38ae.jpg?auto=format%2Ccompress&fit=max&w=1200"
    ]


async def test_pages_per_run_are_limited(
    db_session, web, sitemap_feed, no_image_downloads, at_now, monkeypatch
):
    monkeypatch.setattr(rss_fetcher, "MAX_ARTICLE_PAGES_PER_RUN", 1)
    gazette(web, robots="")

    first = await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)
    second = await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    # Newest first; the other one follows in the next run
    assert (first.new_articles, second.new_articles) == (1, 1)
    pages = [u for u in web.fetched if "/story/" in u]
    assert len(pages) == 2


async def test_sitemap_source_refuses_internal_addresses(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    gazette(web)
    web.host("gazette.example", "192.168.1.10")

    result = await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    assert "gazette.example" in result.error
    assert "ALLOWED_INTERNAL_HOSTS" in result.error
    assert web.requests == []
    assert sitemap_feed.failing_since is not None


async def test_ordinary_sitemap_as_source_fails_plainly(
    db_session, web, sitemap_feed, no_image_downloads, at_now
):
    web.serve_fixture(
        "gazette.example", "/sitemaps/fr/news.xml", "sitemap_ordinary.xml"
    )

    result = await RSSFetcher(db_session).fetch_single_feed(sitemap_feed, days_back=7)

    assert result.error == "not a news sitemap"


# Repairing a feed that died


@pytest.fixture
def dead_feed(db_session, test_user) -> Feed:
    feed = Feed(
        user_id=test_user.id,
        url="https://daily.example/rss.xml",
        title="Example Daily",
        source_title="Daily",
        fetch_interval=30,
        last_error="HTTP 404",
        failing_since=utcnow() - timedelta(days=2),
    )
    db_session.add(feed)
    db_session.commit()
    db_session.add(
        Article(
            user_id=test_user.id,
            feed_id=feed.id,
            title="Old article",
            link="https://daily.example/old",
        )
    )
    db_session.commit()
    return feed


def rebuilt_daily(web):
    web.serve_fixture("daily.example", "/", "home_with_feed.html")
    web.serve_fixture("daily.example", "/news.rss", "news.rss")


async def test_dead_feed_gets_a_suggestion(db_session, web, dead_feed):
    rebuilt_daily(web)

    assert await feed_repair.repair_failing_feeds(db_session) == 1

    assert dead_feed.suggested_url == "https://daily.example/news.rss"
    assert dead_feed.suggested_source_type == "rss"
    assert dead_feed.rediscovered_at is not None
    # Nothing changes until the user confirms
    assert dead_feed.url == "https://daily.example/rss.xml"

    # At most one search a day
    requests = len(web.requests)
    assert await feed_repair.repair_failing_feeds(db_session) == 0
    assert len(web.requests) == requests


async def test_feed_failing_for_less_than_a_day_is_left_alone(
    db_session, web, dead_feed
):
    rebuilt_daily(web)
    dead_feed.failing_since = utcnow() - timedelta(hours=3)
    db_session.commit()

    assert await feed_repair.repair_failing_feeds(db_session) == 0
    assert web.requests == []


async def test_no_suggestion_of_an_address_the_user_has(
    db_session, web, dead_feed, test_user
):
    rebuilt_daily(web)
    db_session.add(Feed(user_id=test_user.id, url="https://daily.example/news.rss"))
    db_session.commit()

    await feed_repair.repair_failing_feeds(db_session)

    assert dead_feed.suggested_url is None


@pytest.fixture
def api(authenticated_client, monkeypatch):
    from app.api.endpoints import feeds

    monkeypatch.setattr(feeds.limiter, "enabled", False)
    return authenticated_client


def test_user_confirms_the_new_address(db_session, web, dead_feed, api):
    rebuilt_daily(web)

    feed = api.post(f"/api/feeds/{dead_feed.id}/rediscover").json()
    assert feed["suggested_url"] == "https://daily.example/news.rss"
    assert feed["url"] == "https://daily.example/rss.xml"

    response = api.post(f"/api/feeds/{dead_feed.id}/accept-suggestion")

    assert response.status_code == 200
    feed = response.json()
    assert feed["url"] == "https://daily.example/news.rss"
    assert feed["source_type"] == "rss"
    assert feed["suggested_url"] is None
    assert feed["failing_since"] is None
    # Settings and articles stay with the feed
    assert (feed["source_title"], feed["fetch_interval"]) == ("Daily", 30)
    assert (
        db_session.query(Article).filter(Article.feed_id == dead_feed.id).count() == 1
    )


def test_accept_without_suggestion(dead_feed, api):
    response = api.post(f"/api/feeds/{dead_feed.id}/accept-suggestion")

    assert response.status_code == 400


def test_accept_is_only_for_the_feeds_owner(db_session, dead_feed, client):
    from app.models.user import User

    other = User(email="other@example.com", sub="other", name="Other")
    db_session.add(other)
    db_session.commit()
    dead_feed.suggested_url = "https://daily.example/news.rss"
    db_session.commit()
    client.cookies.set("auth_token", create_access_token(data={"sub": other.id}))

    response = client.post(f"/api/feeds/{dead_feed.id}/accept-suggestion")

    assert response.status_code == 404


def test_discover_marks_offers_the_user_has(db_session, web, test_user, api):
    rebuilt_daily(web)
    db_session.add(Feed(user_id=test_user.id, url="https://daily.example/news.rss"))
    db_session.commit()

    body = api.post("/api/feeds/discover", json={"url": "daily.example"}).json()

    assert body["status"] == "found"
    assert body["offers"][0]["already_added"] is True
    assert body["offers"][0]["latest"][0]["published_date"].endswith("Z")


def test_discover_nothing_found(web, api):
    web.serve_fixture("plain.example", "/", "home_without_feed.html")

    body = api.post("/api/feeds/discover", json={"url": "plain.example"}).json()

    assert body == {
        "status": "nothing_found",
        "message": body["message"],
        "offers": [],
    }
    assert "No feed or news list was found" in body["message"]


def test_add_news_sitemap_offer(api):
    response = api.post(
        "/api/feeds/", json={"url": SITEMAP, "source_type": "news_sitemap"}
    )

    assert response.status_code == 200
    assert response.json()["source_type"] == "news_sitemap"
    assert api.post("/api/feeds/", json={"url": SITEMAP}).status_code == 400
