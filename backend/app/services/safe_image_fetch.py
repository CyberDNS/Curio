"""Fetch images whose address comes from outside (feed content, the browser).

The address checks (public addresses only, on every redirect hop, connecting to
the checked address) are those of app.services.safe_fetch. On top of them the
body must be one of the allowed raster image types, by its declared
Content-Type and by its magic bytes. SVG is never accepted: it can carry
script.
"""

import asyncio
from dataclasses import dataclass

import httpx
import magic

from app.core.config import settings
from app.services.safe_fetch import (
    MAX_REDIRECTS,
    BlockedAddressError,
    FetchError,
    InvalidURLError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    UpstreamStatusError,
    is_public_address,
    open_url,
    read_limited,
)

__all__ = [
    "MAX_REDIRECTS",
    "BlockedAddressError",
    "FetchedImage",
    "ImageFetchError",
    "ImageTooLargeError",
    "InvalidImageURLError",
    "NotAnImageError",
    "TooManyRedirectsError",
    "UpstreamStatusError",
    "fetch_image",
    "is_public_address",
]

# The only types that may ever be stored or served. settings.ALLOWED_IMAGE_TYPES
# can narrow this list, never widen it.
RASTER_IMAGE_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
)
_CONTENT_TYPE_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}

# The image fetch shares its errors with the general safe fetch
ImageFetchError = FetchError
InvalidImageURLError = InvalidURLError
ImageTooLargeError = ResponseTooLargeError


class NotAnImageError(FetchError):
    status_code = 400


@dataclass(frozen=True)
class FetchedImage:
    content: bytes
    content_type: str


def allowed_image_types() -> frozenset[str]:
    return RASTER_IMAGE_TYPES & frozenset(settings.ALLOWED_IMAGE_TYPES)


async def _read_image(response: httpx.Response, max_size: int) -> FetchedImage:
    allowed = allowed_image_types()

    declared = response.headers.get("content-type", "").split(";")[0].strip().lower()
    declared = _CONTENT_TYPE_ALIASES.get(declared, declared)
    if declared and declared not in allowed:
        raise NotAnImageError(f"Content-Type {declared!r} is not an allowed image type")

    content = await read_limited(response, max_size)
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
    async with open_url(url, client, headers=headers) as (response, _):
        if not response.is_success:
            raise UpstreamStatusError(response.status_code)
        return await _read_image(response, max_size)
