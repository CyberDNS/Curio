"""Fetch images whose address comes from outside (feed content, the browser).

The address is untrusted, so every hop of the fetch is checked:

- only http and https,
- the host is resolved once and every address it resolves to must be publicly
  routable; the request then goes to that checked address (the original host
  name stays in the Host header and is used for TLS SNI and certificate
  checks), so a second DNS answer cannot redirect the connection,
- redirects are followed by hand, each target gets the same check before
  anything connects to it, and their number is limited,
- the body must be one of the allowed raster image types, by its declared
  Content-Type and by its magic bytes. SVG is never accepted: it can carry
  script.
"""

import asyncio
import ipaddress
import socket
from dataclasses import dataclass

import httpx
import magic

from app.core.config import settings

MAX_REDIRECTS = 5
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# The only types that may ever be stored or served. settings.ALLOWED_IMAGE_TYPES
# can narrow this list, never widen it.
RASTER_IMAGE_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
)
_CONTENT_TYPE_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}

# NAT64 prefix: the last 32 bits are an IPv4 address the gateway connects to.
_NAT64_NETWORK = ipaddress.ip_network("64:ff9b::/96")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class ImageFetchError(Exception):
    """The image could not be fetched; status_code is the HTTP status for a client."""

    status_code = 502


class InvalidImageURLError(ImageFetchError):
    status_code = 400


class BlockedAddressError(ImageFetchError):
    status_code = 403


class TooManyRedirectsError(ImageFetchError):
    status_code = 400


class NotAnImageError(ImageFetchError):
    status_code = 400


class ImageTooLargeError(ImageFetchError):
    status_code = 413


class UpstreamStatusError(ImageFetchError):
    def __init__(self, upstream_status: int):
        super().__init__(f"Upstream answered with status {upstream_status}")
        self.upstream_status = upstream_status
        self.status_code = upstream_status if 400 <= upstream_status < 600 else 502


@dataclass(frozen=True)
class FetchedImage:
    content: bytes
    content_type: str


def allowed_image_types() -> frozenset[str]:
    return RASTER_IMAGE_TYPES & frozenset(settings.ALLOWED_IMAGE_TYPES)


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


async def _checked_address(url: httpx.URL) -> IPAddress:
    """Check the URL and return the address to connect to, or raise."""
    if url.scheme not in ("http", "https"):
        raise InvalidImageURLError("Only HTTP and HTTPS URLs are allowed")
    host = url.raw_host.decode("ascii")
    if not host:
        raise InvalidImageURLError("URL must have a valid hostname")
    port = url.port or (443 if url.scheme == "https" else 80)

    try:
        addresses = await resolve_host(host, port)
    except (OSError, UnicodeError, ValueError) as e:
        raise InvalidImageURLError(f"Could not resolve hostname {host}") from e
    if not addresses:
        raise InvalidImageURLError(f"Could not resolve hostname {host}")

    blocked = [a for a in addresses if not is_public_address(a)]
    if blocked:
        raise BlockedAddressError(f"{host} resolves to non-public address {blocked[0]}")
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


async def _read_image(response: httpx.Response, max_size: int) -> FetchedImage:
    allowed = allowed_image_types()

    declared = response.headers.get("content-type", "").split(";")[0].strip().lower()
    declared = _CONTENT_TYPE_ALIASES.get(declared, declared)
    if declared and declared not in allowed:
        raise NotAnImageError(f"Content-Type {declared!r} is not an allowed image type")

    content_length = response.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > max_size:
        raise ImageTooLargeError(f"Image is larger than {max_size} bytes")

    content = bytearray()
    async for chunk in response.aiter_bytes():
        content.extend(chunk)
        if len(content) > max_size:
            raise ImageTooLargeError(f"Image is larger than {max_size} bytes")
    if not content:
        raise NotAnImageError("Empty response")

    # libmagic is blocking: identify the type in a worker thread
    detected = await asyncio.to_thread(magic.from_buffer, bytes(content), mime=True)
    if detected not in allowed:
        raise NotAnImageError(f"Content is {detected!r}, not an allowed image type")
    return FetchedImage(content=bytes(content), content_type=detected)


async def fetch_image(
    url: str,
    client: httpx.AsyncClient,
    *,
    max_size: int,
    headers: dict[str, str] | None = None,
) -> FetchedImage:
    """Fetch an image from an untrusted URL with the checks described above.

    Raises ImageFetchError subclasses for refused or failed fetches; network
    errors from httpx (httpx.RequestError) pass through.
    """
    try:
        current = httpx.URL(url)
    except (httpx.InvalidURL, TypeError) as e:
        raise InvalidImageURLError("Invalid URL format") from e

    for _ in range(MAX_REDIRECTS + 1):
        address = await _checked_address(current)
        request = _pinned_request(client, current, address, headers)
        response = await client.send(request, stream=True, follow_redirects=False)
        try:
            location = response.headers.get("location")
            if response.status_code in REDIRECT_STATUSES and location:
                try:
                    current = current.join(location)
                except httpx.InvalidURL as e:
                    raise InvalidImageURLError("Invalid redirect target") from e
                continue
            if not response.is_success:
                raise UpstreamStatusError(response.status_code)
            return await _read_image(response, max_size)
        finally:
            await response.aclose()

    raise TooManyRedirectsError(f"More than {MAX_REDIRECTS} redirects")
