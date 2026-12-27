"""A fake web for the site search and news sitemap tests.

Pages are served by (Host header, path), so the requests can go to the
checked address as the safe fetch makes them. The files in
fixtures/discovery are real responses, shrunk and renamed to example domains.
"""

import gzip
from pathlib import Path

import httpx
import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "discovery"
PUBLIC_IP = "93.184.216.34"


def requested_url(request) -> str:
    """The URL a pinned request was made for (it goes to the resolved address)."""
    host = request.headers.get("host", request.url.netloc.decode())
    return f"{request.url.scheme}://{host}{request.url.raw_path.decode()}"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeWeb:
    def __init__(self, dns: dict):
        self.dns = dns
        self.pages: dict[tuple[str, str], httpx.Response] = {}
        self.requests: list[httpx.Request] = []
        # Hosts that serve plain http only: https connections fail
        self.http_only: set[str] = set()

    def host(self, host: str, ip: str = PUBLIC_IP) -> None:
        self.dns[host] = [ip]

    def serve(
        self,
        host: str,
        path: str,
        body: bytes | str,
        content_type: str = "text/html; charset=utf-8",
        status: int = 200,
    ) -> None:
        self.dns.setdefault(host, [PUBLIC_IP])
        if isinstance(body, str):
            body = body.encode()
        self.pages[(host, path)] = httpx.Response(
            status, headers={"content-type": content_type}, content=body
        )

    def serve_fixture(self, host, path, name, content_type=None, gzipped=False):
        body = fixture(name)
        if gzipped:
            body = gzip.compress(body)
            content_type = "application/x-gzip"
        if content_type is None:
            content_type = {
                ".html": "text/html; charset=utf-8",
                ".rss": "application/rss+xml; charset=utf-8",
                ".xml": "application/xml; charset=utf-8",
                ".txt": "text/plain",
            }[Path(name).suffix]
        self.serve(host, path, body, content_type)

    def redirect(self, host, path, location, status=301):
        self.dns.setdefault(host, [PUBLIC_IP])
        self.pages[(host, path)] = httpx.Response(
            status, headers={"location": location}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.scheme == "https" and request.headers["host"] in self.http_only:
            raise httpx.ConnectError("TLS handshake failed", request=request)
        key = (request.headers["host"], request.url.raw_path.decode())
        if key not in self.pages:
            key = (request.headers["host"], request.url.path)
        return self.pages.get(key, httpx.Response(404, content=b"Not found"))

    def client(self, **kwargs) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    @property
    def fetched(self) -> list[str]:
        return [f"{r.headers['host']}{r.url.raw_path.decode()}" for r in self.requests]


@pytest.fixture(name="web")
def web_fixture(fake_dns, monkeypatch):
    from app.services import polite_fetch, sitemap_source, source_discovery

    fake = FakeWeb(fake_dns)
    for module in (polite_fetch, sitemap_source, source_discovery):
        monkeypatch.setattr(module, "http_client", fake.client)
    return fake
