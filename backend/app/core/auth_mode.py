"""How this Curio signs readers in, decided once at start.

In this order: a configured login provider, then single-user mode, then the
development bypass. Without any of them Curio refuses to start. Single-user
mode is never a fallback: provider settings that are filled in but incomplete
stop the start too.
"""

from dataclasses import dataclass

from app.core.config import Settings, settings

PROVIDER = "provider"
SINGLE_USER = "single_user"
DEV = "dev"

OAUTH_SETTINGS = (
    "OAUTH_CLIENT_ID",
    "OAUTH_CLIENT_SECRET",
    "OAUTH_SERVER_METADATA_URL",
    "OAUTH_REDIRECT_URI",
)

# The values of the example file (.env.example), which a copied .env may still hold
EXAMPLE_FILE_PLACEHOLDERS = {
    "OAUTH_CLIENT_ID": "your-oauth-client-id",
    "OAUTH_CLIENT_SECRET": "your-oauth-client-secret",
    "OAUTH_SERVER_METADATA_URL": (
        "https://your-pocket-id-server.com/.well-known/openid-configuration"
    ),
    "OAUTH_REDIRECT_URI": "http://localhost:8000/api/auth/callback",
}


def _filled(name: str, value: str) -> bool:
    """Set to something other than the example file's placeholder."""
    value = value.strip()
    return bool(value) and value != EXAMPLE_FILE_PLACEHOLDERS[name]


def _missing(name: str, value: str) -> bool:
    """Not usable for a provider. The example's callback address is a real
    one for a backend on this computer, so only an empty value lacks it."""
    if name == "OAUTH_REDIRECT_URI":
        return not value.strip()
    return not _filled(name, value)


@dataclass(frozen=True)
class AuthMode:
    # PROVIDER, SINGLE_USER, DEV, or None when Curio must not start
    mode: str | None
    # Provider settings that are filled in, when some are missing
    missing_provider_settings: tuple[str, ...] = ()
    # Single-user mode was switched on, but the provider wins
    single_user_ignored: bool = False

    @property
    def provider(self) -> bool:
        return self.mode == PROVIDER

    @property
    def single_user(self) -> bool:
        return self.mode == SINGLE_USER

    @property
    def dev(self) -> bool:
        return self.mode == DEV

    def refusal(self) -> str | None:
        """Why Curio cannot start, or None."""
        if self.missing_provider_settings:
            return (
                "The login provider settings are incomplete: set "
                + ", ".join(self.missing_provider_settings)
                + ". Curio does not start without sign-in when a provider is "
                "partly configured, also not in single-user mode."
            )
        if self.mode is None:
            return (
                "OAuth is not configured, so nobody could sign in. Choose one:\n"
                "   1. Configure a login provider: OAUTH_CLIENT_ID, "
                "OAUTH_CLIENT_SECRET, OAUTH_SERVER_METADATA_URL and "
                "OAUTH_REDIRECT_URI (needed for several readers).\n"
                "   2. Set SINGLE_USER_MODE=true for one reader without sign-in. "
                "Then everybody who can reach Curio can read and change "
                "everything and cause AI costs: only for a home network or "
                "behind a proxy with its own sign-in, never directly on the "
                "internet."
            )
        return None


def decide(config: Settings = settings) -> AuthMode:
    values = {name: getattr(config, name) or "" for name in OAUTH_SETTINGS}
    if any(_filled(name, value) for name, value in values.items()):
        missing = tuple(name for name, value in values.items() if _missing(name, value))
        if missing:
            return AuthMode(None, missing_provider_settings=missing)
        return AuthMode(PROVIDER, single_user_ignored=config.SINGLE_USER_MODE)
    if config.SINGLE_USER_MODE:
        return AuthMode(SINGLE_USER)
    if config.DEV_MODE:
        return AuthMode(DEV)
    return AuthMode(None)


# Read it as auth_mode.current, so that tests can replace it
current = decide()
