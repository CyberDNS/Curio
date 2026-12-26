import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.auth import get_current_user
from app.models.user import User
from app.services.safe_image_fetch import ImageFetchError, fetch_image

router = APIRouter()
logger = logging.getLogger(__name__)
limiter = Limiter(key_func=get_remote_address)

# Maximum image size (5MB)
MAX_IMAGE_SIZE = 5 * 1024 * 1024

REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "image/avif,image/webp,image/apng,image/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# The proxied bytes come from a third party and are served from Curio's
# origin: never let the browser sniff them or run anything in them.
RESPONSE_HEADERS = {
    "Cache-Control": "private, max-age=86400",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30.0)


@router.get("/image")
@limiter.limit("60/minute")
async def proxy_image(
    request: Request,
    url: str,
    current_user: User = Depends(get_current_user),
):
    """
    Proxy an image URL to bypass CORS and referrer restrictions.

    Only for signed-in users. The fetch refuses internal addresses on every
    redirect hop, connects to the address it checked, and only returns raster
    images (see app.services.safe_image_fetch).
    """
    if not url:
        raise HTTPException(status_code=400, detail="URL parameter is required")

    try:
        async with _http_client() as client:
            image = await fetch_image(
                url, client, max_size=MAX_IMAGE_SIZE, headers=REQUEST_HEADERS
            )
    except ImageFetchError as e:
        logger.warning(f"Refused image proxy request for {url}: {e}")
        raise HTTPException(status_code=e.status_code, detail="Failed to fetch image")
    except httpx.TimeoutException:
        logger.error(f"Timeout fetching image: {url}")
        raise HTTPException(status_code=504, detail="Image request timed out")
    except httpx.RequestError as e:
        logger.error(f"Network error proxying image {url}: {e}")
        raise HTTPException(status_code=502, detail="Failed to fetch image")

    return Response(
        content=image.content,
        media_type=image.content_type,
        headers=RESPONSE_HEADERS,
    )
