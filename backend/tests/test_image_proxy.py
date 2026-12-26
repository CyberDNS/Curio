"""Tests for the image proxy and the safe image fetch behind it."""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import proxy
from app.core.auth import create_access_token
from app.core.database import get_db

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

PUBLIC_IP = "93.184.216.34"
OTHER_PUBLIC_IP = "93.184.216.35"


class FakeWeb:
    """A mock transport serving pages by (Host header, path)."""

    def __init__(self):
        self.pages: dict[tuple[str, str], httpx.Response] = {}
        self.requests: list[httpx.Request] = []

    def image(self, host, path, content=JPEG, content_type="image/jpeg"):
        self.pages[(host, path)] = httpx.Response(
            200, headers={"content-type": content_type}, content=content
        )

    def redirect(self, host, path, location, status=302):
        self.pages[(host, path)] = httpx.Response(
            status, headers={"location": location}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.headers["host"], request.url.path)
        return self.pages.get(key, httpx.Response(404))

    def client(self, **kwargs) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler), **kwargs)


@pytest.fixture
def web(monkeypatch):
    fake = FakeWeb()
    monkeypatch.setattr(proxy, "_http_client", fake.client)
    return fake


@pytest.fixture
def proxy_client(db_session, monkeypatch):
    monkeypatch.setattr(proxy.limiter, "enabled", False)
    app = FastAPI()
    app.state.limiter = proxy.limiter
    app.include_router(proxy.router, prefix="/api/proxy")
    app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def signed_in(proxy_client, test_user):
    proxy_client.cookies.set(
        "auth_token", create_access_token(data={"sub": test_user.id})
    )
    return proxy_client


def get_image(client, url):
    return client.get("/api/proxy/image", params={"url": url})


def test_requires_login_and_makes_no_request(proxy_client, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    web.image("img.example", "/a.jpg")

    response = get_image(proxy_client, "https://img.example/a.jpg")

    assert response.status_code == 401
    assert web.requests == []


def test_invalid_token_is_refused(proxy_client, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    proxy_client.cookies.set("auth_token", "not-a-token")

    assert get_image(proxy_client, "https://img.example/a.jpg").status_code == 401
    assert web.requests == []


def test_returns_public_image_with_safe_headers(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    web.image("img.example", "/a.jpg")

    response = get_image(signed_in, "https://img.example/a.jpg")

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cache-control"].startswith("private")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.1.1",
        "240.0.0.1",
        "198.18.0.1",
        "::1",
        "::",
        "fd00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",
    ],
)
def test_refuses_internal_address(signed_in, web, fake_dns, address):
    fake_dns["internal.example"] = [address]

    response = get_image(signed_in, "http://internal.example/a.jpg")

    assert response.status_code == 403
    assert web.requests == []


def test_refuses_internal_ip_literal(signed_in, web, fake_dns):
    for url in (
        "http://127.0.0.1/a.jpg",
        "http://[::1]/a.jpg",
        "http://[::ffff:7f00:1]/",
    ):
        assert get_image(signed_in, url).status_code == 403
    assert web.requests == []


def test_refuses_host_with_any_internal_address(signed_in, web, fake_dns):
    fake_dns["mixed.example"] = [PUBLIC_IP, "10.0.0.1"]

    assert get_image(signed_in, "http://mixed.example/a.jpg").status_code == 403
    assert web.requests == []


@pytest.mark.parametrize("url", ["ftp://img.example/a.jpg", "file:///etc/passwd", "x"])
def test_refuses_other_schemes(signed_in, web, fake_dns, url):
    fake_dns["img.example"] = [PUBLIC_IP]

    assert get_image(signed_in, url).status_code == 400
    assert web.requests == []


def test_refuses_redirect_to_internal_address(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    fake_dns["metadata.internal"] = ["169.254.169.254"]
    web.redirect("img.example", "/a.jpg", "http://metadata.internal/latest/meta-data")

    response = get_image(signed_in, "https://img.example/a.jpg")

    assert response.status_code == 403
    assert [r.headers["host"] for r in web.requests] == ["img.example"]


def test_refuses_internal_address_after_several_redirects(signed_in, web, fake_dns):
    fake_dns["a.example"] = [PUBLIC_IP]
    fake_dns["b.example"] = [OTHER_PUBLIC_IP]
    web.redirect("a.example", "/1", "https://b.example/2")
    web.redirect("b.example", "/2", "/3", status=301)
    web.redirect("b.example", "/3", "http://127.0.0.1:8000/admin", status=307)

    response = get_image(signed_in, "https://a.example/1")

    assert response.status_code == 403
    assert [r.url.host for r in web.requests] == [
        PUBLIC_IP,
        OTHER_PUBLIC_IP,
        OTHER_PUBLIC_IP,
    ]


def test_follows_up_to_five_redirects(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    for i in range(5):
        web.redirect("img.example", f"/{i}", f"/{i + 1}")
    web.image("img.example", "/5")

    response = get_image(signed_in, "https://img.example/0")

    assert response.status_code == 200
    assert response.content == JPEG


def test_refuses_more_than_five_redirects(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    for i in range(6):
        web.redirect("img.example", f"/{i}", f"/{i + 1}")
    web.image("img.example", "/6")

    response = get_image(signed_in, "https://img.example/0")

    assert response.status_code == 400
    assert len(web.requests) == 6


def test_normal_redirect_to_public_image(signed_in, web, fake_dns):
    fake_dns["news.example"] = [PUBLIC_IP]
    fake_dns["cdn.example"] = [OTHER_PUBLIC_IP]
    web.redirect("news.example", "/img", "https://cdn.example/photo.jpg", status=301)
    web.image("cdn.example", "/photo.jpg")

    response = get_image(signed_in, "https://news.example/img")

    assert response.status_code == 200
    assert response.content == JPEG


def test_connects_to_the_checked_address(signed_in, web, fake_dns):
    # The first lookup is public, any later one would be internal.
    fake_dns["rebind.example"] = [[PUBLIC_IP], ["127.0.0.1"]]
    web.image("rebind.example:8443", "/a.jpg")

    response = get_image(signed_in, "https://rebind.example:8443/a.jpg")

    assert response.status_code == 200
    [request] = web.requests
    assert request.url.host == PUBLIC_IP
    assert request.url.port == 8443
    assert request.headers["host"] == "rebind.example:8443"
    assert request.extensions["sni_hostname"] == "rebind.example"
    assert request.headers["connection"] == "close"


@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (SVG, "image/svg+xml"),
        (SVG, "image/png"),
        (SVG, ""),
        (b"<html><body>hi</body></html>", "text/html"),
        (b"<html><body>hi</body></html>", "image/jpeg"),
        (b"", "image/jpeg"),
    ],
)
def test_refuses_svg_and_non_images(signed_in, web, fake_dns, content, content_type):
    fake_dns["img.example"] = [PUBLIC_IP]
    web.image("img.example", "/a", content=content, content_type=content_type)

    assert get_image(signed_in, "https://img.example/a").status_code == 400


def test_refuses_too_large_image(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]
    web.image("img.example", "/big.jpg", content=JPEG + b"x" * proxy.MAX_IMAGE_SIZE)

    assert get_image(signed_in, "https://img.example/big.jpg").status_code == 413


def test_passes_upstream_error_status(signed_in, web, fake_dns):
    fake_dns["img.example"] = [PUBLIC_IP]

    assert get_image(signed_in, "https://img.example/missing.jpg").status_code == 404
