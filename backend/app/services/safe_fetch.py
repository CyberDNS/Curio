"""Fetch from addresses that come from outside (feed content, users, the browser).

The address is untrusted, so every hop of the fetch is checked:

- only http and https,
- the host is resolved once and every address it resolves to must be publicly
  routable; the request then goes to that checked address (the original host
  name stays in the Host header and is used for TLS SNI and certificate
  checks), so a second DNS answer cannot redirect the connection,
- redirects are followed by hand, each target gets the same check before
  anything connects to it, and their number is limited.

The operator can name hosts that may resolve to internal addresses
(ALLOWED_INTERNAL_HOSTS), for feeds that run inside their own network. Only
callers that pass allow_internal=True honour that list.
"""

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx

from app.core.config import settings

MAX_REDIRECTS = 5
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# NAT64 prefix: the last 32 bits are an IPv4 address the gateway connects to.
_NAT64_NETWORK = ipaddress.ip_network("64:ff9b::/96")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class FetchError(Exception):
    """The address could not be fetched; status_code is the HTTP status for a client."""

    status_code = 502


class InvalidURLError(FetchError):
    status_code = 400


class BlockedAddressError(FetchError):
    status_code = 403

    def __init__(self, message: str = "", host: str | None = None):
        super().__init__(message)
        self.host = host


def internal_address_refusal(host: str | None) -> str:
    """Why a feed on an internal address is refused, with the one-line fix."""
    address = host or "this internal address"
    return (
        f"{address} is on an internal network, and the operator of this Curio "
        "has not allowed it (add the host to ALLOWED_INTERNAL_HOSTS)"
    )


class TooManyRedirectsError(FetchError):
    status_code = 400


class ResponseTooLargeError(FetchError):
    status_code = 413


class UpstreamStatusError(FetchError):
    def __init__(self, upstream_status: int):
        super().__init__(f"Upstream answered with status {upstream_status}")
        self.upstream_status = upstream_status
        self.status_code = upstream_status if 400 <= upstream_status < 600 else 502


def is_public_address(address: IPAddress) -> bool:
    """True if the address is globally routable, including addresses embedded in IPv6."""
    candidates = [address]
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            candidates.append(address.ipv4_mapped)
        if address.sixtofour is not None:
            candidates.append(address.sixtofour)
        if address.teredo is not None:
            candidates.extend(address.teredo)
        if address in _NAT64_NETWORK:
            candidates.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return all(c.is_global and not c.is_multicast for c in candidates)


def is_allowed_internal_host(host: str) -> bool:
    """True if the operator allows this host to resolve to internal addresses."""
    return host.lower().rstrip(".") in settings.allowed_internal_hosts


async def resolve_host(host: str, port: int) -> list[IPAddress]:
    """Resolve a host name (or IP literal) to its addresses."""
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )
    addresses: list[IPAddress] = []
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address not in addresses:
            addresses.append(address)
    return addresses


async def checked_address(url: httpx.URL, *, allow_internal: bool = False) -> IPAddress:
    """Check the URL and return the address to connect to, or raise."""
    if url.scheme not in ("http", "https"):
        raise InvalidURLError("Only HTTP and HTTPS URLs are allowed")
    host = url.raw_host.decode("ascii")
    if not host:
        raise InvalidURLError("URL must have a valid hostname")
    port = url.port or (443 if url.scheme == "https" else 80)

    try:
        addresses = await resolve_host(host, port)
    except (OSError, UnicodeError, ValueError) as e:
        raise InvalidURLError(f"Could not resolve hostname {host}") from e
    if not addresses:
        raise InvalidURLError(f"Could not resolve hostname {host}")

    if allow_internal and is_allowed_internal_host(host):
        return addresses[0]
    blocked = [a for a in addresses if not is_public_address(a)]
    if blocked:
        raise BlockedAddressError(
            f"{host} resolves to non-public address {blocked[0]}", host=host
        )
    return addresses[0]


def _pinned_request(
    client: httpx.AsyncClient,
    url: httpx.URL,
    address: IPAddress,
    headers: dict[str, str] | None,
) -> httpx.Request:
    """Build a request that connects to `address` but is otherwise for `url`."""
    host = url.raw_host.decode("ascii")
    request_headers = dict(headers or {})
    request_headers["Host"] = url.netloc.decode("ascii")
    # The connection pool is keyed by the IP address. Without this, a TLS
    # connection verified for one host name could be reused for another host
    # on the same address without checking its certificate.
    request_headers["Connection"] = "close"
    extensions = {"sni_hostname": host} if url.scheme == "https" else None
    return client.build_request(
        "GET",
        url.copy_with(host=str(address)),
        headers=request_headers,
        extensions=extensions,
    )


def parse_url(url: str) -> httpx.URL:
    try:
        return httpx.URL(url)
    except (httpx.InvalidURL, TypeError) as e:
        raise InvalidURLError("Invalid URL format") from e


@asynccontextmanager
async def open_url(
    url: str,
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str] | None = None,
    allow_internal: bool = False,
    before_hop: Callable[[httpx.URL], Awaitable[None]] | None = None,
    redirects: list[int] | None = None,
) -> AsyncIterator[tuple[httpx.Response, httpx.URL]]:
    """Open an untrusted URL with the checks described above.

    Yields the streamed final response (any status) and its real address.
    before_hop is awaited before every request, also for redirect targets;
    it may raise to refuse the hop (a page budget, robots.txt). Raises
    FetchError subclasses for refused fetches; network errors from httpx
    (httpx.RequestError) pass through. The status of every redirect followed
    is appended to redirects, if given.
    """
    current = parse_url(url)

    for _ in range(MAX_REDIRECTS + 1):
        if before_hop is not None:
            await before_hop(current)
        address = await checked_address(current, allow_internal=allow_internal)
        request = _pinned_request(client, current, address, headers)
        response = await client.send(request, stream=True, follow_redirects=False)
        try:
            location = response.headers.get("location")
            if response.status_code in REDIRECT_STATUSES and location:
                try:
                    current = current.join(location)
                except httpx.InvalidURL as e:
                    raise InvalidURLError("Invalid redirect target") from e
                if redirects is not None:
                    redirects.append(response.status_code)
                continue
            yield response, current
            return
        finally:
            await response.aclose()

    raise TooManyRedirectsError(f"More than {MAX_REDIRECTS} redirects")


async def read_limited(response: httpx.Response, max_size: int) -> bytes:
    """The body, or ResponseTooLargeError when it is larger than max_size."""
    content_length = response.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > max_size:
        raise ResponseTooLargeError(f"Response is larger than {max_size} bytes")
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content.extend(chunk)
        if len(content) > max_size:
            raise ResponseTooLargeError(f"Response is larger than {max_size} bytes")
    return bytes(content)
