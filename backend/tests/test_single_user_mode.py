"""Single-user mode: one reader without sign-in, and the way back to a provider."""

import logging
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.endpoints import auth
from app.core import auth_mode
from app.core.auth_mode import DEV, PROVIDER, SINGLE_USER, AuthMode, decide
from app.core.config import Settings
from app.core.site_guard import SiteGuardMiddleware
from app.models.ai_usage import AIUsage
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.feed import Feed
from app.models.saved_article import SavedArticle
from app.models.user import User, UserState
from app.services import single_user
from app.services.single_user import (
    READER_SUB,
    TooManyUsers,
    prepare_reader,
    prepare_sign_in,
)
from app.services.users import is_admin

PROVIDER_SETTINGS = {
    "OAUTH_CLIENT_ID": "curio",
    "OAUTH_CLIENT_SECRET": "secret",
    "OAUTH_SERVER_METADATA_URL": "https://id.example.org/.well-known/openid-configuration",
    "OAUTH_REDIRECT_URI": "https://curio.example.org/api/auth/callback",
}
EXAMPLE_FILE_PLACEHOLDERS = {
    "OAUTH_CLIENT_ID": "your-oauth-client-id",
    "OAUTH_CLIENT_SECRET": "your-oauth-client-secret",
    "OAUTH_SERVER_METADATA_URL": "https://your-pocket-id-server.com/.well-known/openid-configuration",
    "OAUTH_REDIRECT_URI": "http://localhost:8000/api/auth/callback",
}


def settings_with(**values) -> Settings:
    base = {
        "POSTGRES_PASSWORD": "pw",
        "OPENAI_API_KEY": "key",
        "SECRET_KEY": "s" * 32,
        "OAUTH_CLIENT_ID": "",
        "OAUTH_CLIENT_SECRET": "",
        "OAUTH_SERVER_METADATA_URL": "",
        "OAUTH_REDIRECT_URI": "",
        "DEV_MODE": False,
        "SINGLE_USER_MODE": False,
    }
    base.update(values)
    return Settings(_env_file=None, **base)


@pytest.fixture
def single_user_mode(monkeypatch):
    monkeypatch.setattr(auth_mode, "current", AuthMode(SINGLE_USER))


@pytest.fixture
def guarded_client(test_app, single_user_mode):
    test_app.add_middleware(SiteGuardMiddleware)
    return TestClient(test_app, raise_server_exceptions=False)


class TestDecision:
    def test_nothing_set_refuses_and_names_both_choices(self):
        mode = decide(settings_with())
        assert mode.mode is None
        reason = mode.refusal()
        assert "OAuth is not configured" in reason
        assert "OAUTH_SERVER_METADATA_URL" in reason
        assert "SINGLE_USER_MODE=true" in reason

    def test_placeholders_of_the_example_file_count_as_not_set(self):
        assert decide(settings_with(**EXAMPLE_FILE_PLACEHOLDERS)).mode is None
        mode = decide(settings_with(SINGLE_USER_MODE=True, **EXAMPLE_FILE_PLACEHOLDERS))
        assert mode.mode == SINGLE_USER

    def test_readme_example_values_count_as_a_provider(self):
        """The README's .env starts as before (its provider is only asked at sign-in)."""
        readme = {
            "OAUTH_CLIENT_ID": "your-client-id",
            "OAUTH_CLIENT_SECRET": "your-client-secret",
            "OAUTH_SERVER_METADATA_URL": "https://id.example.com/.well-known/openid-configuration",
            "OAUTH_REDIRECT_URI": "https://curio.example.com/api/auth/callback",
        }
        assert decide(settings_with(**readme)).mode == PROVIDER

    def test_single_user_mode_needs_no_provider(self):
        mode = decide(settings_with(SINGLE_USER_MODE=True))
        assert mode.mode == SINGLE_USER
        assert mode.refusal() is None

    def test_provider(self):
        mode = decide(settings_with(**PROVIDER_SETTINGS))
        assert mode.mode == PROVIDER
        assert not mode.single_user_ignored

    def test_provider_wins_over_single_user_mode(self):
        mode = decide(settings_with(SINGLE_USER_MODE=True, **PROVIDER_SETTINGS))
        assert mode.mode == PROVIDER
        assert mode.single_user_ignored

    def test_incomplete_provider_never_falls_back(self):
        incomplete = dict(PROVIDER_SETTINGS, OAUTH_CLIENT_SECRET="")
        for extra in ({}, {"SINGLE_USER_MODE": True}, {"DEV_MODE": True}):
            mode = decide(settings_with(**incomplete, **extra))
            assert mode.mode is None
            assert mode.missing_provider_settings == ("OAUTH_CLIENT_SECRET",)
            assert "OAUTH_CLIENT_SECRET" in mode.refusal()

    def test_dev_mode_stays_as_it_was(self):
        assert decide(settings_with(DEV_MODE=True)).mode == DEV
        assert decide(settings_with(DEV_MODE=True, **PROVIDER_SETTINGS)).mode == (
            PROVIDER
        )
        assert (
            decide(settings_with(DEV_MODE=True, SINGLE_USER_MODE=True)).mode
            == SINGLE_USER
        )


class TestStart:
    def test_refuses_without_provider_and_setting(self, db_session, caplog):
        with pytest.raises(RuntimeError, match="SINGLE_USER_MODE"):
            prepare_sign_in(AuthMode(None), db_session)
        assert "OAuth is not configured" in caplog.text

    def test_single_user_start_warns_and_creates_the_reader(self, db_session, caplog):
        caplog.set_level(logging.WARNING)
        prepare_sign_in(AuthMode(SINGLE_USER), db_session)
        reader = db_session.query(User).one()
        assert reader.sub == READER_SUB
        assert reader.state == UserState.ACTIVE
        assert is_admin(db_session, reader)
        assert "can read and change everything" in caplog.text
        assert "never directly on the internet" in caplog.text

    def test_provider_wins_is_logged(self, db_session, caplog):
        caplog.set_level(logging.WARNING)
        prepare_sign_in(AuthMode(PROVIDER, single_user_ignored=True), db_session)
        assert "SINGLE_USER_MODE is ignored" in caplog.text
        assert db_session.query(User).count() == 0

    def test_single_existing_user_becomes_the_reader(self, db_session, test_user):
        test_user.state = UserState.DEACTIVATED
        db_session.commit()
        reader = prepare_reader(db_session)
        assert reader.id == test_user.id
        assert reader.sub == "test_oauth_123"
        assert reader.state == UserState.ACTIVE
        assert reader.is_admin

    def test_several_users_refuse_to_start(self, db_session, test_user):
        db_session.add(
            User(sub="other", email="o@example.com", state=UserState.PENDING)
        )
        db_session.commit()
        with pytest.raises(TooManyUsers) as refused:
            prepare_reader(db_session)
        assert refused.value.count == 2
        assert "2 users" in str(refused.value)
        with pytest.raises(RuntimeError, match="delete the other users"):
            prepare_sign_in(AuthMode(SINGLE_USER), db_session)
        assert db_session.query(User).count() == 2


class TestWithoutSignIn:
    def test_me_without_cookie(self, client, db_session, single_user_mode):
        response = client.get("/api/auth/me")
        assert response.status_code == 200
        body = response.json()
        assert body["single_user"] is True
        assert body["is_admin"] is True
        assert db_session.query(User).one().id == body["id"]

    def test_me_in_normal_mode_needs_a_session(self, client):
        response = client.get("/api/auth/me")
        assert response.status_code == 401

    def test_write_without_cookie(self, client, db_session, single_user_mode):
        response = client.post(
            "/api/categories/", json={"name": "Science", "slug": "science"}
        )
        assert response.status_code in (200, 201), response.text
        reader = db_session.query(User).one()
        assert [c.user_id for c in reader.categories] == [reader.id]

    def test_login_leads_to_the_newspaper(self, client, single_user_mode):
        response = client.get("/api/auth/login", follow_redirects=False)
        assert response.status_code in (302, 307)
        assert response.headers["location"] == "/"

    def test_lan_address_over_plain_http(self, guarded_client):
        response = guarded_client.get(
            "http://192.168.1.10:8080/api/auth/me",
            headers={"Origin": "http://192.168.1.10:8080"},
        )
        assert response.status_code == 200
        for host in ("nas", "curio.local", "curio.home.arpa", "[fd00::5]:8080"):
            response = guarded_client.post(
                "/api/categories/",
                json={"name": f"S {host}", "slug": f"s-{len(host)}"},
                headers={"Host": host},
            )
            assert response.status_code in (200, 201), host

    def test_a_proxy_passes_the_host_without_port(self, guarded_client):
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Science", "slug": "science"},
            headers={"Host": "192.168.1.10", "Origin": "http://192.168.1.10:8080"},
        )
        assert response.status_code in (200, 201)


class TestOtherWebsites:
    def test_cross_site_post_is_refused(self, guarded_client, db_session, caplog):
        caplog.set_level(logging.WARNING)
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Evil", "slug": "evil"},
            headers={"Sec-Fetch-Site": "cross-site", "Host": "localhost:8080"},
        )
        assert response.status_code == 403
        assert "cross-site" in caplog.text
        assert "CORS_ORIGINS" in caplog.text

    def test_foreign_origin_is_refused(self, guarded_client, caplog):
        caplog.set_level(logging.WARNING)
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Evil", "slug": "evil"},
            headers={"Origin": "https://evil.example", "Host": "192.168.1.10:8080"},
        )
        assert response.status_code == 403
        assert "https://evil.example" in caplog.text

    def test_null_origin_is_refused(self, guarded_client):
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Evil", "slug": "evil"},
            headers={"Origin": "null"},
        )
        assert response.status_code == 403

    def test_rebinding_host_is_refused(self, guarded_client, caplog):
        """A public name that points to the home network reads nothing."""
        caplog.set_level(logging.WARNING)
        response = guarded_client.get(
            "/api/auth/me", headers={"Host": "rebind.attacker.example"}
        )
        assert response.status_code == 403
        assert "rebind.attacker.example" in caplog.text
        assert "CORS_ORIGINS" in caplog.text

    def test_listed_address_behind_a_proxy(self, guarded_client, monkeypatch):
        monkeypatch.setattr(
            "app.core.site_guard.settings.CORS_ORIGINS", ["https://news.example.org"]
        )
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Science", "slug": "science"},
            headers={
                "Host": "news.example.org",
                "Origin": "https://news.example.org",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        assert response.status_code in (200, 201)

    def test_curl_style_requests_pass(self, guarded_client):
        response = guarded_client.post(
            "/api/categories/",
            json={"name": "Science", "slug": "science"},
            headers={"Host": "192.168.1.10:8080", "User-Agent": "curl/8.0"},
        )
        assert response.status_code in (200, 201)

    def test_get_with_side_effect_needs_curio_page(self, guarded_client):
        browser = {"User-Agent": "Mozilla/5.0", "Host": "192.168.1.10:8080"}
        refused = guarded_client.get(
            "/api/newspapers/today", params={"fresh": "true"}, headers=browser
        )
        assert refused.status_code == 403
        own_page = guarded_client.get(
            "/api/newspapers/today",
            params={"fresh": "true"},
            headers={**browser, "X-Curio-Client": "web"},
        )
        assert own_page.status_code != 403
        plain_read = guarded_client.get("/api/auth/me", headers=browser)
        assert plain_read.status_code == 200

    def test_guard_is_off_with_a_provider(self, test_app, authenticated_client):
        test_app.add_middleware(SiteGuardMiddleware)
        guarded = TestClient(test_app, cookies=authenticated_client.cookies)
        response = guarded.get("/api/auth/me", headers={"Host": "curio.example.org"})
        assert response.status_code == 200


@pytest.fixture
def provider():
    with (
        patch.object(auth.oauth, "oidc") as oidc,
        patch.object(auth, "DEV_MODE_ENABLED", False),
    ):
        yield oidc


def callback(client, provider, sub, email):
    provider.authorize_access_token = AsyncMock(
        return_value={"userinfo": {"sub": sub, "email": email, "name": "N"}}
    )
    return client.get("/api/auth/callback", follow_redirects=False)


@pytest.fixture
def reader_with_data(db_session):
    """A reader of single-user mode with a feed, a saved article, an open and AI use."""
    reader = prepare_reader(db_session)
    feed = Feed(user_id=reader.id, url="https://example.com/feed.xml", title="F")
    db_session.add(feed)
    db_session.flush()
    article = Article(
        user_id=reader.id,
        feed_id=feed.id,
        title="Battery news",
        link="https://example.com/a",
        published_date=datetime.now(UTC),
    )
    db_session.add(article)
    db_session.flush()
    db_session.add(SavedArticle(user_id=reader.id, article_id=article.id))
    db_session.add(ArticleOpen(user_id=reader.id, article_id=article.id, title="B"))
    db_session.add(AIUsage(user_id=reader.id, day=datetime.now(UTC).date()))
    db_session.commit()
    return reader


def assert_kept_everything(db_session, user):
    for model in (Feed, Article, SavedArticle, ArticleOpen, AIUsage):
        assert db_session.query(model).filter(model.user_id == user.id).count() == 1


class TestTakeover:
    def test_listed_admin_takes_over(
        self, client, db_session, provider, reader_with_data, monkeypatch, caplog
    ):
        monkeypatch.setattr(
            "app.services.users.settings.OPERATOR_EMAILS", "boss@example.com"
        )
        caplog.set_level(logging.WARNING)
        # Somebody else signing in first gets their own account
        callback(client, provider, "guest-1", "guest@example.com")
        guest = db_session.query(User).filter(User.sub == "guest-1").one()
        assert guest.id != reader_with_data.id

        response = callback(client, provider, "boss-1", "boss@example.com")
        assert response.cookies.get("auth_token")
        db_session.expire_all()
        boss = db_session.query(User).filter(User.sub == "boss-1").one()
        assert boss.id == reader_with_data.id
        assert boss.email == "boss@example.com"
        assert is_admin(db_session, boss)
        assert not is_admin(db_session, guest)
        assert_kept_everything(db_session, boss)
        assert db_session.query(User).filter(User.sub == READER_SUB).count() == 0
        assert "took over the reader" in caplog.text

    def test_first_sign_in_takes_over_without_list(
        self, client, db_session, provider, reader_with_data
    ):
        callback(client, provider, "first-1", "first@example.com")
        callback(client, provider, "second-1", "second@example.com")
        db_session.expire_all()
        first = db_session.query(User).filter(User.sub == "first-1").one()
        second = db_session.query(User).filter(User.sub == "second-1").one()
        assert first.id == reader_with_data.id
        assert_kept_everything(db_session, first)
        assert is_admin(db_session, first)
        assert not is_admin(db_session, second)
        assert db_session.query(Feed).filter(Feed.user_id == second.id).count() == 0

    def test_known_user_is_not_a_takeover(
        self, client, db_session, provider, test_user
    ):
        """An adopted provider user keeps signing in as themselves."""
        prepare_reader(db_session)
        callback(client, provider, test_user.sub, test_user.email)
        assert db_session.query(User).count() == 1


def test_reader_is_found_without_start(db_session):
    """A request before the start check still acts as exactly one reader."""
    reader = single_user.current_reader(db_session)
    assert single_user.current_reader(db_session).id == reader.id
    assert db_session.query(User).count() == 1
