"""Tests for a login provider that is slow or down."""

from unittest.mock import AsyncMock, patch

import httpx2
import pytest

from app.api.endpoints import auth

LOGIN_PAGE = "http://localhost:3000/login?error=provider_unavailable"


@pytest.fixture
def provider():
    with (
        patch.object(auth.oauth, "oidc") as oidc,
        patch.object(auth, "DEV_MODE_ENABLED", False),
    ):
        yield oidc


def test_timeout_is_longer_than_the_default():
    assert auth.oauth.oidc.client_kwargs["timeout"] == auth.OAUTH_TIMEOUT == 20


def test_login_returns_to_login_page(client, provider):
    provider.authorize_redirect = AsyncMock(side_effect=httpx2.ReadTimeout("slow"))
    response = client.get("/api/auth/login", follow_redirects=False)
    assert response.headers["location"] == LOGIN_PAGE


def test_callback_returns_to_login_page(client, provider):
    provider.authorize_access_token = AsyncMock(side_effect=httpx2.ConnectError("down"))
    response = client.get("/api/auth/callback", follow_redirects=False)
    assert response.headers["location"] == LOGIN_PAGE


def test_unreachable_provider_with_the_real_client(client, monkeypatch):
    """Not mocked, so that it fails if authlib raises another library's errors."""
    monkeypatch.setattr(auth, "DEV_MODE_ENABLED", False)
    monkeypatch.setattr(
        auth.oauth.oidc, "_server_metadata_url", "http://127.0.0.1:1/openid"
    )
    response = client.get("/api/auth/login", follow_redirects=False)
    assert response.headers["location"] == LOGIN_PAGE


async def test_preload_retries(provider):
    provider.load_server_metadata = AsyncMock(
        side_effect=[httpx2.ReadTimeout("slow"), {}]
    )
    await auth.preload_provider_metadata(pause=0)
    assert provider.load_server_metadata.call_count == 2
