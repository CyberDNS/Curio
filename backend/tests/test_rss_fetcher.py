"""Tests for RSS fetcher service."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import httpx
import pytest

from app.core.config import settings
from app.models.article import Article
from app.services.rss_fetcher import RSSFetcher

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@pytest.mark.unit
class TestRSSFetcher:
    """Test RSSFetcher class."""

    def test_init(self, db_session):
        """Test RSSFetcher initialization."""
        fetcher = RSSFetcher(db_session)
        assert fetcher.db == db_session

    @pytest.mark.asyncio
    async def test_fetch_feed_success(self, db_session, test_feed, mock_rss_feed_data):
        """Test successful feed fetching."""
        fetcher = RSSFetcher(db_session)

        with patch("httpx.AsyncClient.get") as mock_get:
            mock_response = Mock()
            mock_response.text = mock_rss_feed_data
            mock_response.raise_for_status = Mock()
            mock_get.return_value = mock_response

            articles = await fetcher.fetch_feed(test_feed)

            assert len(articles) == 2
            assert articles[0]["title"] == "Test Article 1"
            assert articles[1]["title"] == "Test Article 2"
            assert test_feed.last_fetched is not None

    @pytest.mark.asyncio
    async def test_fetch_feed_with_days_back_filter(
        self, db_session, test_feed, mock_rss_feed_data
    ):
        """Test feed fetching with date filtering."""
        fetcher = RSSFetcher(db_session)

        with patch("httpx.AsyncClient.get") as mock_get:
            mock_response = Mock()
            mock_response.text = mock_rss_feed_data
            mock_response.raise_for_status = Mock()
            mock_get.return_value = mock_response

            # Fetch only articles from last 1 day (should filter out old articles)
            articles = await fetcher.fetch_feed(test_feed, days_back=1)

            # The mock data has old dates, so might be filtered
            assert isinstance(articles, list)

    @pytest.mark.asyncio
    async def test_fetch_feed_http_error(self, db_session, test_feed):
        """Test feed fetching with HTTP error."""
        fetcher = RSSFetcher(db_session)

        with patch("httpx.AsyncClient.get") as mock_get:
            mock_get.side_effect = Exception("HTTP Error")

            articles = await fetcher.fetch_feed(test_feed)

            assert articles == []

    @pytest.mark.asyncio
    async def test_fetch_single_feed(self, db_session, test_feed, mock_rss_feed_data):
        """Test fetching and storing articles from a single feed."""
        fetcher = RSSFetcher(db_session)

        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value.__aenter__.return_value = mock_client

            # Mock feed fetch
            mock_response = Mock()
            mock_response.text = mock_rss_feed_data
            mock_response.raise_for_status = Mock()
            mock_client.get.return_value = mock_response

            count = await fetcher.fetch_single_feed(test_feed)

            assert count.new_articles >= 0 and count.error is None

    def test_parse_date_valid(self, db_session):
        """Test date parsing with valid dates."""
        fetcher = RSSFetcher(db_session)

        # RFC 2822 format
        date_str = "Mon, 01 Jan 2024 12:00:00 GMT"
        result = fetcher._parse_date(date_str)
        assert isinstance(result, datetime)

        # ISO format
        date_str = "2024-01-01T12:00:00Z"
        result = fetcher._parse_date(date_str)
        assert isinstance(result, datetime)

    def test_parse_date_invalid(self, db_session):
        """Test date parsing with invalid dates."""
        fetcher = RSSFetcher(db_session)

        result = fetcher._parse_date("invalid date")
        assert result is None

        result = fetcher._parse_date(None)
        assert result is None

    def test_extract_images_from_content(self, db_session):
        """Test image extraction from HTML content."""
        fetcher = RSSFetcher(db_session)

        html = """
        <html>
            <img src="https://example.com/image1.jpg" />
            <img src="https://example.com/image2.png" width="500" height="400" />
            <img src="https://example.com/pixel.gif" width="1" height="1" />
        </html>
        """

        # Create a proper mock that supports both attribute and dict-like access
        entry = MagicMock()
        entry.summary = html
        entry.media_content = []
        entry.media_thumbnail = []
        entry.enclosures = []
        # Make it dict-like for .get() calls
        entry.get = MagicMock(
            side_effect=lambda key, default=None: {"summary": html}.get(key, default)
        )

        images = fetcher._extract_images(entry)
        assert len(images) >= 1
        assert any("image1.jpg" in img for img in images)

    def test_is_valid_image(self, db_session):
        """Test image validation logic."""
        fetcher = RSSFetcher(db_session)

        # Valid image
        img_tag = Mock()
        img_tag.get = Mock(side_effect=lambda x: None)
        assert fetcher._is_valid_image("https://example.com/photo.jpg", img_tag)

        # Tracking pixel
        assert not fetcher._is_valid_image("https://example.com/pixel.gif", img_tag)

        # Small image (tracking pixel by size)
        img_tag.get = Mock(
            side_effect=lambda x: "1" if x in ["width", "height"] else None
        )
        assert not fetcher._is_valid_image("https://example.com/small.jpg", img_tag)

    @pytest.mark.asyncio
    async def test_download_image_security_validation(
        self, db_session, tmp_path, monkeypatch, fake_dns
    ):
        """Test image download with security validation."""
        fetcher = RSSFetcher(db_session)
        fake_dns["example.com"] = ["93.184.216.34"]

        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01"
        pages = {
            "/ok.jpg": ("image/jpeg", jpeg),
            "/huge.jpg": ("image/jpeg", jpeg + b"x" * settings.MAX_IMAGE_SIZE),
            "/page.jpg": ("text/html", b"<html></html>"),
            "/fake.jpg": ("image/jpeg", b"<html>not an image</html>"),
            "/logo.svg": ("image/svg+xml", SVG),
            "/disguised.png": ("image/png", SVG),
        }

        def respond(request: httpx.Request) -> httpx.Response:
            content_type, content = pages[request.url.path]
            return httpx.Response(
                200, headers={"content-type": content_type}, content=content
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            results = {
                path: await fetcher._download_image(
                    f"https://example.com{path}", client
                )
                for path in pages
            }

        assert results.pop("/ok.jpg").startswith("/media/images/")
        assert results == {
            "/huge.jpg": None,
            "/page.jpg": None,
            "/fake.jpg": None,
            "/logo.svg": None,
            "/disguised.png": None,
        }
        assert sorted(p.suffix for p in (tmp_path / "images").iterdir()) == [
            ".jpg",
            ".meta",
        ]

    @staticmethod
    def _redirecting_web(requests):
        jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01"

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            host, path = request.headers["host"], request.url.path
            if (host, path) == ("feed.example", "/to-internal.jpg"):
                return httpx.Response(
                    302, headers={"location": "http://router.internal/admin"}
                )
            if (host, path) == ("feed.example", "/to-cdn.jpg"):
                return httpx.Response(
                    301, headers={"location": "https://cdn.example/photo.jpg"}
                )
            if (host, path) == ("cdn.example", "/photo.jpg"):
                return httpx.Response(
                    200, headers={"content-type": "image/jpeg"}, content=jpeg
                )
            return httpx.Response(404)

        return httpx.MockTransport(respond)

    @pytest.mark.asyncio
    async def test_download_image_refuses_redirect_to_internal_address(
        self, db_session, tmp_path, monkeypatch, fake_dns, caplog
    ):
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        fake_dns["feed.example"] = ["93.184.216.34"]
        fake_dns["router.internal"] = ["192.168.1.1"]
        requests = []

        async with httpx.AsyncClient(transport=self._redirecting_web(requests)) as c:
            result = await RSSFetcher(db_session)._download_image(
                "https://feed.example/to-internal.jpg", c
            )

        assert result is None
        assert [r.headers["host"] for r in requests] == ["feed.example"]
        assert list((tmp_path / "images").iterdir()) == []
        assert "192.168.1.1" in caplog.text

    @pytest.mark.asyncio
    async def test_download_image_follows_public_redirect(
        self, db_session, tmp_path, monkeypatch, fake_dns
    ):
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        fake_dns["feed.example"] = ["93.184.216.34"]
        fake_dns["cdn.example"] = ["93.184.216.35"]
        requests = []

        async with httpx.AsyncClient(transport=self._redirecting_web(requests)) as c:
            result = await RSSFetcher(db_session)._download_image(
                "https://feed.example/to-cdn.jpg", c
            )

        assert result.startswith("/media/images/")
        assert (tmp_path / "images" / result.rsplit("/", 1)[1]).read_bytes()[:3] == (
            b"\xff\xd8\xff"
        )
        assert [r.url.host for r in requests] == ["93.184.216.34", "93.184.216.35"]


FEED_OLD = "https://example.com/feed.xml"
FEED_NEW = "https://example.org/new-feed.xml"


def _serve(routes, calls=None):
    """Patch AsyncClient so requests are answered by `routes` (url -> (status, headers))."""
    real_client = httpx.AsyncClient

    def handler(request):
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        status, headers, body = routes[url]
        return httpx.Response(status, headers=headers, text=body)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    return patch("app.services.rss_fetcher.httpx.AsyncClient", side_effect=factory)


def _redirect(status, location):
    return (status, {"Location": location}, "")


@pytest.mark.unit
class TestFeedRedirects:
    """Redirect handling when fetching feeds."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [302, 303, 307])
    async def test_temporary_redirect_keeps_url(
        self, db_session, test_feed, mock_rss_feed_data, status
    ):
        routes = {
            FEED_OLD: _redirect(status, FEED_NEW),
            FEED_NEW: (200, {}, mock_rss_feed_data),
        }
        with _serve(routes):
            count = (
                await RSSFetcher(db_session).fetch_single_feed(test_feed)
            ).new_articles

        db_session.refresh(test_feed)
        assert count == 2
        assert test_feed.url == FEED_OLD

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [301, 308])
    async def test_permanent_redirect_updates_url(
        self, db_session, test_feed, mock_rss_feed_data, status, caplog
    ):
        routes = {
            FEED_OLD: _redirect(status, FEED_NEW),
            FEED_NEW: (200, {}, mock_rss_feed_data),
        }
        with caplog.at_level("INFO"), _serve(routes):
            count = (
                await RSSFetcher(db_session).fetch_single_feed(test_feed)
            ).new_articles

        db_session.refresh(test_feed)
        assert count == 2
        assert test_feed.url == FEED_NEW
        assert FEED_OLD in caplog.text and FEED_NEW in caplog.text

    @pytest.mark.asyncio
    async def test_mixed_chain_keeps_url(
        self, db_session, test_feed, mock_rss_feed_data
    ):
        mid = "https://example.org/mid"
        routes = {
            FEED_OLD: _redirect(301, mid),
            mid: _redirect(302, FEED_NEW),
            FEED_NEW: (200, {}, mock_rss_feed_data),
        }
        with _serve(routes):
            count = (
                await RSSFetcher(db_session).fetch_single_feed(test_feed)
            ).new_articles

        db_session.refresh(test_feed)
        assert count == 2
        assert test_feed.url == FEED_OLD

    @pytest.mark.asyncio
    async def test_permanent_redirect_to_http_keeps_url(
        self, db_session, test_feed, mock_rss_feed_data
    ):
        target = "http://example.org/feed.xml"
        routes = {
            FEED_OLD: _redirect(301, target),
            target: (200, {}, mock_rss_feed_data),
        }
        with _serve(routes):
            count = (
                await RSSFetcher(db_session).fetch_single_feed(test_feed)
            ).new_articles

        db_session.refresh(test_feed)
        assert count == 2
        assert test_feed.url == FEED_OLD

    @pytest.mark.asyncio
    async def test_permanent_redirect_to_existing_feed_keeps_url(
        self, db_session, test_user, test_feed, mock_rss_feed_data
    ):
        from app.models.feed import Feed

        db_session.add(Feed(user_id=test_user.id, url=FEED_NEW, title="Other"))
        db_session.commit()
        routes = {
            FEED_OLD: _redirect(301, FEED_NEW),
            FEED_NEW: (200, {}, mock_rss_feed_data),
        }
        with _serve(routes):
            count = (
                await RSSFetcher(db_session).fetch_single_feed(test_feed)
            ).new_articles

        db_session.refresh(test_feed)
        assert count == 2
        assert test_feed.url == FEED_OLD

    @pytest.mark.asyncio
    async def test_redirect_loop_fails_cleanly(
        self, db_session, test_user, test_feed, mock_rss_feed_data
    ):
        from app.models.feed import Feed

        loop_a = "https://loop.example.com/a"
        loop_b = "https://loop.example.com/b"
        good = "https://good.example.com/feed.xml"
        second = Feed(user_id=test_user.id, url=good, title="Good", is_active=True)
        test_feed.url = loop_a
        db_session.add(second)
        db_session.commit()
        routes = {
            loop_a: _redirect(301, loop_b),
            loop_b: _redirect(301, loop_a),
            good: (200, {}, mock_rss_feed_data),
        }
        calls = []
        with _serve(routes, calls):
            count = await RSSFetcher(db_session).fetch_all_feeds()

        db_session.refresh(test_feed)
        assert test_feed.url == loop_a
        assert count == 2  # only the good feed's articles
        assert len(calls) <= 7  # first request + at most 5 redirects, plus good feed
        assert (
            db_session.query(Article).filter(Article.feed_id == test_feed.id).count()
            == 0
        )
        assert (
            db_session.query(Article).filter(Article.feed_id == second.id).count() == 2
        )
