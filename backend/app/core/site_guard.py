"""Keeps other websites away from Curio in single-user mode.

Without sign-in, any page open in the same browser could send requests to
Curio, and a domain that resolves to the home network (DNS rebinding) could
even read the answers. So in single-user mode a request is refused when

- its Host is a public domain name that CORS_ORIGINS does not list,
- its Origin is another website than the address Curio is opened at, or
- the browser marks it as coming from another site (Sec-Fetch-Site).

Over plain HTTP browsers send no Sec-Fetch-Site, and a foreign page can still
load any address as an image, without Origin. Reading the answer is not
possible then, but a GET with a side effect would run. Such GETs (an AI call,
rebuilding the front page) need the header Curio's own page sends with every
API call, which another website cannot add, when a browser asks for them.

Requests without these browser headers (curl, scripts on the network) pass.
Host names are compared without their port: a proxy may pass Host without it.
"""

import ipaddress
import logging
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core import auth_mode
from app.core.config import settings

logger = logging.getLogger(__name__)

# Names that only resolve inside a home network, never on the internet
LOCAL_SUFFIXES = (
    ".local",
    ".lan",
    ".home",
    ".home.arpa",
    ".internal",
    ".intranet",
    ".localdomain",
    ".localhost",
)


def host_name(host: str) -> str:
    """The name of a Host header, without port, lower case."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else host[1:]
    if host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def is_home_network_name(name: str) -> bool:
    """An address that no website on the internet can make point here."""
    return (
        not name
        or _is_ip(name)
        or name == "localhost"
        or "." not in name
        or name.endswith(LOCAL_SUFFIXES)
    )


def _listed_origins() -> set[str]:
    return {origin.strip().rstrip("/").lower() for origin in settings.CORS_ORIGINS}


def _listed_hosts() -> set[str]:
    return {
        (urlsplit(origin).hostname or "").rstrip(".")
        for origin in _listed_origins()
        if origin
    }


# Curio's own page sends it with every API call (frontend/src/services/api.ts)
CLIENT_HEADER = "x-curio-client"


def _get_with_side_effect(method: str, path: str, query: dict) -> bool:
    if method not in ("GET", "HEAD"):
        return False
    if path.startswith("/api/articles/") and path.endswith("/explain-adjustment"):
        return True  # Asks the AI
    return path.rstrip("/") == "/api/newspapers/today" and (
        query.get("fresh", "").lower() in ("1", "true", "yes")
    )


def refusal(headers, method: str = "GET", path: str = "/", query=None) -> str | None:
    """Why a request must be refused, with the setting that allows it, or None."""
    host = host_name(headers.get("host", ""))
    if not is_home_network_name(host) and host not in _listed_hosts():
        return (
            f"Host {host} is a public name. If Curio is opened at this "
            f"address, add it to CORS_ORIGINS (e.g. https://{host})"
        )

    origin = headers.get("origin")
    listed_origin = (
        origin is not None and origin.strip().rstrip("/").lower() in _listed_origins()
    )
    if origin is not None and not listed_origin:
        origin_host = (urlsplit(origin.strip()).hostname or "").rstrip(".")
        if not origin_host or origin_host != host:
            return (
                f"it comes from another website ({origin}). If Curio is "
                "opened at that address, add it to CORS_ORIGINS"
            )

    fetch_site = headers.get("sec-fetch-site")
    if fetch_site in ("cross-site", "same-site") and not listed_origin:
        return (
            f"the browser marks it as {fetch_site}"
            + (f" from {origin}" if origin else "")
            + ". If Curio is opened at that address, add it to CORS_ORIGINS"
        )

    if (
        _get_with_side_effect(method, path, query or {})
        and headers.get("user-agent", "").startswith("Mozilla/")
        and CLIENT_HEADER not in headers
    ):
        return (
            "a browser asked for it without Curio's own page (another website "
            "may have loaded it as an image)"
        )
    return None


class SiteGuardMiddleware(BaseHTTPMiddleware):
    """Refuses requests of other websites while Curio has no sign-in."""

    async def dispatch(self, request: Request, call_next):
        if auth_mode.current.single_user:
            reason = refusal(
                request.headers,
                request.method,
                request.url.path,
                dict(request.query_params),
            )
            if reason:
                logger.warning(
                    f"Refused {request.method} {request.url.path} in single-user "
                    f"mode: {reason}"
                )
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "Refused: this request does not come from "
                        "Curio's own page"
                    },
                )
        return await call_next(request)
