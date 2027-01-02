"""Curio without a way to sign in: up, but closed.

When no sign-in was chosen, or the login provider settings are incomplete,
Curio must not run. It still answers, so that the browser can say what is
missing instead of waiting for ever: one status answer, and "not set up" for
every other request. No reader data, no fetching, no AI.
"""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core import auth_mode

SETUP_PATH = "/api/setup"
NOT_SET_UP = "sign_in_not_set_up"


def setup_status(mode: auth_mode.AuthMode) -> dict:
    """What the browser may know: the kind of problem and the names of the
    missing settings, never a value."""
    if mode.missing_provider_settings:
        problem = "incomplete_provider"
    elif mode.mode is None:
        problem = "no_sign_in"
    else:
        problem = None
    return {
        "ready": problem is None,
        "problem": problem,
        "missing": list(mode.missing_provider_settings),
    }


class SetupGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or auth_mode.current.refusal() is None
            or scope["path"] == SETUP_PATH
        ):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {
                "detail": "Curio is not set up: no way to sign in was chosen.",
                "code": NOT_SET_UP,
            },
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
        await response(scope, receive, send)
