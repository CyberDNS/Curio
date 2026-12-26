"""Feed health, AI provider and storage state, the operator flag and /api/status."""

import json
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import httpx
import openai
import pytest

from app.api.endpoints import auth
from app.core.auth import create_access_token
from app.core.clock import utcnow
from app.core.config import settings
from app.models.article import Article
from app.models.feed import Feed
from app.models.user import User
from app.services import system_status
from app.services.llm_processor import LLMProcessor
from app.services.rss_fetcher import RSSFetcher

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Feed</title>
<item><title>One</title><link>https://example.com/one</link></item>
</channel></rss>"""


def http_response(status=200, text="", headers=None):
    request = httpx.Request("GET", "https://example.com/feed.xml")
    return httpx.Response(status, text=text, headers=headers, request=request)


async def fetch(db_session, feed, outcome):
    """Fetch the feed with a mocked HTTP answer or error."""
    mock = AsyncMock(
        side_effect=outcome if isinstance(outcome, Exception) else None,
        return_value=None if isinstance(outcome, Exception) else outcome,
    )
    with patch("httpx.AsyncClient.get", mock):
        return await RSSFetcher(db_session).fetch_single_feed(feed)


class TestFeedHealth:
    @pytest.mark.parametrize(
        "outcome, reason",
        [
            (http_response(404), "HTTP 404"),
            (
                http_response(301, headers={"location": "https://new.example.com"}),
                "redirect (HTTP 301)",
            ),
            (
                httpx.ConnectError("[Errno 111] Connection refused"),
                "connection refused",
            ),
            (httpx.ReadTimeout("slow"), "timed out"),
            (http_response(200, "<html><body>Hello</body></html>"), "not a valid feed"),
        ],
    )
    async def test_failure_is_recorded(self, db_session, test_feed, outcome, reason):
        result = await fetch(db_session, test_feed, outcome)

        assert result.error == reason
        assert result.new_articles == 0
        db_session.refresh(test_feed)
        assert test_feed.last_error == reason
        assert test_feed.last_error_at is not None
        assert test_feed.failing_since == test_feed.last_error_at
        assert test_feed.last_fetched is None

    async def test_failing_since_stays_at_the_first_failure(
        self, db_session, test_feed
    ):
        earlier = utcnow() - timedelta(days=3)
        test_feed.failing_since = earlier
        db_session.commit()

        await fetch(db_session, test_feed, http_response(500))

        assert test_feed.failing_since == earlier
        assert test_feed.last_error == "HTTP 500"

    async def test_success_clears_the_error(self, db_session, test_feed):
        await fetch(db_session, test_feed, http_response(404))

        result = await fetch(db_session, test_feed, http_response(200, RSS))

        assert result.error is None
        assert result.new_articles == 1
        db_session.refresh(test_feed)
        assert test_feed.last_error is None
        assert test_feed.last_error_at is None
        assert test_feed.failing_since is None
        assert test_feed.last_fetched is not None

    async def test_an_empty_feed_is_not_a_failure(self, db_session, test_feed):
        empty = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
        result = await fetch(db_session, test_feed, http_response(200, empty))
        assert result.error is None
        assert test_feed.failing_since is None

    async def test_fetch_all_records_every_feed(self, db_session, test_user):
        good = Feed(user_id=test_user.id, url="https://good.example.com/rss")
        bad = Feed(user_id=test_user.id, url="https://bad.example.com/rss")
        db_session.add_all([good, bad])
        db_session.commit()

        async def get(self, url, *args, **kwargs):
            return http_response(404) if "bad" in url else http_response(200, RSS)

        with patch("httpx.AsyncClient.get", get):
            assert await RSSFetcher(db_session).fetch_all_feeds() == 1

        assert good.failing_since is None and good.last_fetched is not None
        assert bad.last_error == "HTTP 404"


def api_error(cls, status, message="error", body=None):
    response = httpx.Response(
        status, request=httpx.Request("POST", "https://llm.example.com")
    )
    return cls(message, response=response, body=body)


def connection_error():
    return openai.APIConnectionError(
        request=httpx.Request("POST", "https://llm.example.com")
    )


GOOD = {"title": "T", "summary": "S", "category_id": None, "relevance_score": 0.8}


def answer(content):
    return Mock(choices=[Mock(message=Mock(content=content))], usage=None)


@pytest.fixture
def unrated(db_session, test_article):
    test_article.summary = None
    test_article.llm_summary = None
    test_article.relevance_score = 0.0
    db_session.commit()
    return test_article


async def process(db_session, **create):
    processor = LLMProcessor(db_session)
    with (
        patch.object(processor.client.chat.completions, "create", AsyncMock(**create)),
        patch.object(
            processor.duplicate_detector,
            "process_article_for_duplicates",
            return_value=None,
        ),
    ):
        return await processor.process_articles()


class TestAIStatus:
    @pytest.mark.parametrize(
        "error, kind",
        [
            (api_error(openai.AuthenticationError, 401), "key_rejected"),
            (api_error(openai.NotFoundError, 404), "model_unavailable"),
            (
                api_error(openai.BadRequestError, 400, "x is not a valid model ID"),
                "model_unavailable",
            ),
            (api_error(openai.RateLimitError, 429), "rate_limited"),
            (connection_error(), "unreachable"),
            (api_error(openai.InternalServerError, 503), "unreachable"),
            (ValueError("not json"), "other"),
        ],
    )
    async def test_failure_leaves_article_unrated(
        self, db_session, unrated, error, kind
    ):
        assert await process(db_session, side_effect=error) == 0

        db_session.refresh(unrated)
        assert unrated.summary is None
        assert unrated.llm_summary is None
        assert unrated.relevance_score == 0.0  # untouched, not a made-up score
        status = system_status.get_status(db_session)
        assert status.ai_last_error_kind == kind
        assert status.ai_failing_since is not None
        assert status.ai_last_error_at is not None

    async def test_success_clears_the_failure(self, db_session, unrated):
        await process(db_session, side_effect=api_error(openai.NotFoundError, 404))
        first_failure = system_status.get_status(db_session).ai_failing_since

        await process(db_session, side_effect=api_error(openai.NotFoundError, 404))
        assert system_status.get_status(db_session).ai_failing_since == first_failure

        assert await process(db_session, return_value=answer(json.dumps(GOOD))) == 1
        status = system_status.get_status(db_session)
        assert status.ai_failing_since is None
        assert status.ai_last_success_at is not None
        assert unrated.summary == "S"

    async def test_state_is_persisted(self, db_engine, db_session, unrated):
        from sqlalchemy.orm import Session

        await process(db_session, side_effect=api_error(openai.NotFoundError, 404))
        with Session(db_engine) as other:
            status = system_status.get_status(other)
            assert status.ai_last_error_kind == "model_unavailable"


class TestStorageStatus:
    async def test_refusal_sets_and_success_clears(
        self, db_session, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
        jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01"
        (tmp_path / "images").mkdir()
        (tmp_path / "images" / "old.jpg").write_bytes(jpeg)

        def respond(request):
            return httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=jpeg
            )

        fetcher = RSSFetcher(db_session)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(settings, "MAX_TOTAL_STORAGE", 1)
            assert await fetcher._download_image("https://e.com/a.jpg", client) is None
            assert system_status.get_status(db_session).storage_full_since is not None

            monkeypatch.setattr(settings, "MAX_TOTAL_STORAGE", 10**9)
            assert await fetcher._download_image("https://e.com/a.jpg", client)
            assert system_status.get_status(db_session).storage_full_since is None


@pytest.fixture
def provider():
    with (
        patch.object(auth.oauth, "oidc") as oidc,
        patch.object(auth, "DEV_MODE_ENABLED", False),
    ):
        yield oidc


class TestOperatorFlag:
    def sign_in(self, client, provider, email):
        provider.authorize_access_token = AsyncMock(
            return_value={"userinfo": {"sub": "op-1", "email": email, "name": "Op"}}
        )
        client.get("/api/auth/callback", follow_redirects=False)

    def test_follows_the_configured_list(
        self, client, db_session, provider, monkeypatch
    ):
        monkeypatch.setattr(
            settings, "OPERATOR_EMAILS", "x@example.com, Op@Example.com"
        )
        self.sign_in(client, provider, "op@example.com")
        user = db_session.query(User).filter(User.sub == "op-1").one()
        assert user.is_operator is True

        monkeypatch.setattr(settings, "OPERATOR_EMAILS", "x@example.com")
        self.sign_in(client, provider, "op@example.com")
        db_session.refresh(user)
        assert user.is_operator is False

    def test_me_returns_the_flag(self, authenticated_client, test_user, db_session):
        assert authenticated_client.get("/api/auth/me").json()["is_operator"] is False
        test_user.is_operator = True
        db_session.commit()
        assert authenticated_client.get("/api/auth/me").json()["is_operator"] is True


class TestStatusEndpoint:
    @pytest.fixture
    def situation(self, db_session, test_user, test_feed):
        """Problems of the user, of another user and of the shared services."""
        other = User(email="other@example.com", sub="other", is_active=True)
        db_session.add(other)
        db_session.flush()
        now = utcnow()
        test_feed.failing_since = now
        test_feed.last_error = "HTTP 404"
        other_feed = Feed(user_id=other.id, url="https://o.com", failing_since=now)
        inactive = Feed(
            user_id=test_user.id,
            url="https://i.com",
            failing_since=now,
            is_active=False,
        )
        db_session.add_all([other_feed, inactive])
        db_session.flush()

        def article(user, link, **kwargs):
            return Article(user_id=user.id, title="A", link=link, **kwargs)

        db_session.add_all(
            [
                article(test_user, "https://a/1"),
                article(test_user, "https://a/2"),
                article(test_user, "https://a/old", created_at=now - timedelta(days=2)),
                article(test_user, "https://a/rated", summary="S"),
                article(other, "https://a/other"),
            ]
        )
        status = system_status.get_status(db_session)
        status.ai_failing_since = now
        status.ai_last_error_kind = "model_unavailable"
        status.storage_full_since = now
        db_session.commit()
        return other

    def test_user_sees_own_counts_without_details(
        self, authenticated_client, situation
    ):
        body = authenticated_client.get("/api/status").json()
        assert body == {
            "waiting_articles": 2,
            "failing_feeds": 1,
            "ratings_delayed": True,
            "operator": None,
        }

    def test_operator_gets_the_details(
        self, authenticated_client, test_user, db_session, situation
    ):
        test_user.is_operator = True
        db_session.commit()
        body = authenticated_client.get("/api/status").json()
        assert body["waiting_articles"] == 2
        assert body["operator"]["ai"]["failing"] is True
        assert body["operator"]["ai"]["error_kind"] == "model_unavailable"
        assert body["operator"]["storage"]["full"] is True

    def test_other_user_counts_only_their_own(self, client, situation):
        client.cookies.set(
            "auth_token", create_access_token(data={"sub": situation.id})
        )
        body = client.get("/api/status").json()
        assert body["waiting_articles"] == 1
        assert body["failing_feeds"] == 1

    def test_nothing_to_report(self, authenticated_client, test_user, db_session):
        test_user.is_operator = True
        db_session.commit()
        body = authenticated_client.get("/api/status").json()
        assert body["waiting_articles"] == 0
        assert body["failing_feeds"] == 0
        assert body["ratings_delayed"] is False
        assert body["operator"]["ai"]["failing"] is False
        assert body["operator"]["storage"]["full"] is False
