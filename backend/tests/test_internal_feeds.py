"""Feeds on internal networks: only hosts the operator lists in ALLOWED_INTERNAL_HOSTS."""

from unittest.mock import patch

import httpx
import pytest

from app.core.config import settings
from app.models.feed import Feed
from app.services.rss_fetcher import RSSFetcher
from app.services.source_discovery import discover_sources
from tests.discovery_web import requested_url

PUBLIC = "93.184.216.34"
INTERNAL = "192.168.1.20"

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Hub</title>
<item><title>One</title><link>https://rsshub.home/one</link></item>
</channel></rss>"""


@pytest.fixture
def network(fake_dns):
    fake_dns.update(
        {
            "rsshub.home": [INTERNAL],
            "news.example.com": [PUBLIC],
        }
    )
    routes: dict[str, httpx.Response] = {}
    requests: list[str] = []
    real_client = httpx.AsyncClient

    def handler(request):
        url = requested_url(request)
        requests.append(url)
        return routes.get(url, httpx.Response(404))

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("app.services.rss_fetcher.httpx.AsyncClient", side_effect=factory):
        yield routes, requests


@pytest.fixture
def internal_feed(db_session, test_user) -> Feed:
    feed = Feed(user_id=test_user.id, url="https://rsshub.home/feed", is_active=True)
    db_session.add(feed)
    db_session.commit()
    return feed


def assert_names_the_setting(error: str):
    assert "rsshub.home" in error
    assert "operator" in error
    assert "ALLOWED_INTERNAL_HOSTS" in error


class TestFetch:
    async def test_unlisted_internal_feed_fails_without_a_request(
        self, db_session, network, internal_feed
    ):
        routes, requests = network
        routes["https://rsshub.home/feed"] = httpx.Response(200, text=RSS)

        result = await RSSFetcher(db_session).fetch_single_feed(internal_feed)

        assert_names_the_setting(result.error)
        assert requests == []
        assert internal_feed.failing_since is not None
        assert_names_the_setting(internal_feed.last_error)

    async def test_scheduled_fetch_refuses_it_too(
        self, db_session, network, internal_feed
    ):
        _, requests = network
        assert await RSSFetcher(db_session).fetch_all_feeds() == 0
        assert requests == []
        assert_names_the_setting(internal_feed.last_error)

    async def test_redirect_to_an_internal_host_is_refused(
        self, db_session, test_user, network
    ):
        routes, requests = network
        routes["https://news.example.com/feed"] = httpx.Response(
            302, headers={"location": "https://rsshub.home/feed"}
        )
        routes["https://rsshub.home/feed"] = httpx.Response(200, text=RSS)
        feed = Feed(user_id=test_user.id, url="https://news.example.com/feed")
        db_session.add(feed)
        db_session.commit()

        result = await RSSFetcher(db_session).fetch_single_feed(feed)

        assert_names_the_setting(result.error)
        assert requests == ["https://news.example.com/feed"]

    async def test_listed_host_is_fetched(
        self, db_session, network, internal_feed, monkeypatch
    ):
        monkeypatch.setattr(settings, "ALLOWED_INTERNAL_HOSTS", "RSSHub.home")
        routes, _ = network
        routes["https://rsshub.home/feed"] = httpx.Response(200, text=RSS)

        result = await RSSFetcher(db_session).fetch_single_feed(internal_feed)

        assert result.error is None
        assert result.new_articles == 1


class TestAdd:
    def test_unlisted_internal_address_is_refused(
        self, authenticated_client, db_session, fake_dns
    ):
        fake_dns["rsshub.home"] = [INTERNAL]
        response = authenticated_client.post(
            "/api/feeds/", json={"url": "https://rsshub.home/feed"}
        )
        assert response.status_code == 400
        assert_names_the_setting(response.json()["detail"])
        assert db_session.query(Feed).count() == 0

    def test_ip_literal_is_refused(self, authenticated_client):
        response = authenticated_client.post(
            "/api/feeds/", json={"url": "http://10.0.0.5:1200/feed"}
        )
        assert response.status_code == 400
        assert "ALLOWED_INTERNAL_HOSTS" in response.json()["detail"]

    def test_listed_internal_host_is_added(
        self, authenticated_client, fake_dns, monkeypatch
    ):
        monkeypatch.setattr(settings, "ALLOWED_INTERNAL_HOSTS", "rsshub.home")
        fake_dns["rsshub.home"] = [INTERNAL]
        response = authenticated_client.post(
            "/api/feeds/", json={"url": "https://rsshub.home/feed"}
        )
        assert response.status_code == 200

    def test_changing_the_address_to_an_internal_one_is_refused(
        self, authenticated_client, test_feed, fake_dns
    ):
        fake_dns["rsshub.home"] = [INTERNAL]
        response = authenticated_client.put(
            f"/api/feeds/{test_feed.id}", json={"url": "https://rsshub.home/feed"}
        )
        assert response.status_code == 400
        assert_names_the_setting(response.json()["detail"])

    def test_public_address_is_added(self, authenticated_client):
        response = authenticated_client.post(
            "/api/feeds/", json={"url": "https://news.example.com/feed"}
        )
        assert response.status_code == 200


async def test_site_search_names_the_setting(fake_dns):
    fake_dns["rsshub.home"] = [INTERNAL]
    result = await discover_sources("https://rsshub.home/")
    assert result.status == "blocked"
    assert "operator" in result.message
    assert "ALLOWED_INTERNAL_HOSTS" in result.message
