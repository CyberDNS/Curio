"""Without a way to sign in, Curio stays up only to say what is missing."""

import logging

import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import auth_mode
from app.core.auth_mode import DEV, PROVIDER, SINGLE_USER, AuthMode, decide
from app.core.config import Settings
from app.core.setup_guard import NOT_SET_UP, setup_status

SECRET = "very-secret-client-secret"


def settings_with(**values) -> Settings:
    base = {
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


class TestStatus:
    def test_nothing_chosen(self):
        assert setup_status(decide(settings_with())) == {
            "ready": False,
            "problem": "no_sign_in",
            "missing": [],
        }

    def test_nothing_chosen_even_with_single_user_mode_off_explicitly(self):
        status = setup_status(decide(settings_with(SINGLE_USER_MODE=False)))
        assert status["problem"] == "no_sign_in"

    def test_incomplete_provider_names_only_the_missing_settings(self):
        mode = decide(
            settings_with(OAUTH_CLIENT_ID="curio", OAUTH_CLIENT_SECRET=SECRET)
        )
        status = setup_status(mode)
        assert status == {
            "ready": False,
            "problem": "incomplete_provider",
            "missing": ["OAUTH_SERVER_METADATA_URL", "OAUTH_REDIRECT_URI"],
        }
        assert SECRET not in str(status)
        assert "curio" not in str(status)

    @pytest.mark.parametrize("mode", [PROVIDER, SINGLE_USER, DEV])
    def test_ready(self, mode):
        assert setup_status(AuthMode(mode)) == {
            "ready": True,
            "problem": None,
            "missing": [],
        }


@pytest.fixture
def scheduler_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(main.scheduler, "start", lambda: calls.append("start"))
    monkeypatch.setattr(main.scheduler, "shutdown", lambda: calls.append("stop"))
    return calls


class TestNotSetUp:
    @pytest.fixture
    def refused(self, monkeypatch):
        monkeypatch.setattr(auth_mode, "current", AuthMode(None))

    def test_stays_up_starts_nothing_and_logs_why(
        self, refused, scheduler_calls, caplog
    ):
        caplog.set_level(logging.CRITICAL)
        with TestClient(main.app) as client:
            response = client.get("/api/setup")
        assert response.status_code == 200
        assert response.json()["problem"] == "no_sign_in"
        assert scheduler_calls == []
        assert "Curio cannot start" in caplog.text
        assert "SINGLE_USER_MODE=true" in caplog.text

    @pytest.mark.parametrize(
        "method, path",
        [
            ("GET", "/api/auth/me"),
            ("GET", "/api/articles/"),
            ("GET", "/api/newspapers/today"),
            ("POST", "/api/actions/fetch-feeds"),
            ("GET", "/api/media/anything.jpg"),
            ("GET", "/health"),
        ],
    )
    def test_everything_else_is_not_set_up(
        self, refused, scheduler_calls, method, path
    ):
        with TestClient(main.app) as client:
            response = client.request(method, path)
        assert response.status_code == 503
        assert response.json()["code"] == NOT_SET_UP

    def test_incomplete_provider_reveals_no_values(self, monkeypatch, scheduler_calls):
        mode = decide(
            settings_with(OAUTH_CLIENT_ID="curio", OAUTH_CLIENT_SECRET=SECRET)
        )
        monkeypatch.setattr(auth_mode, "current", mode)
        with TestClient(main.app) as client:
            response = client.get("/api/setup")
        assert response.json()["problem"] == "incomplete_provider"
        assert SECRET not in response.text


def test_a_chosen_way_is_ready_and_not_guarded(monkeypatch):
    monkeypatch.setattr(auth_mode, "current", AuthMode(PROVIDER))
    # Without the start (no lifespan), as in the other endpoint tests
    client = TestClient(main.app)
    assert client.get("/api/setup").json()["ready"] is True
    assert client.get("/health").json() == {"status": "healthy"}
