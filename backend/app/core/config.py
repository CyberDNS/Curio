from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    # Database
    POSTGRES_USER: str = "curio"
    POSTGRES_PASSWORD: str
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "curio"

    @property
    def DATABASE_URL(self) -> URL:
        """The database URL; URL.create escapes special characters in the password."""
        return URL.create(
            "postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        )

    # LLM
    OPENAI_API_KEY: str
    OPENAI_BASE_URL: str | None = None  # OpenAI-compatible API (default: OpenAI)
    LLM_MODEL: str = "gpt-6-luna"

    # LLM Rate Limiting & Parallelization
    LLM_MAX_CONCURRENT: int = 5  # Max concurrent LLM API calls
    LLM_TPM_LIMIT: int = 90000  # Tokens per minute limit (adjust per your tier)
    LLM_MAX_INPUT_TOKENS: int = 2000  # Max tokens to send per request
    # Articles whose feed text is shorter than this (characters, without HTML)
    # get their page's main text for the AI, when their source allows it
    FULL_TEXT_SHORT_FEED_CHARS: int = 500

    # Embeddings for duplicate detection
    # An empty EMBEDDING_MODEL turns off duplicate detection and downvote filtering
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_BASE_URL: str | None = None  # Default: same as OPENAI_BASE_URL
    EMBEDDING_API_KEY: str | None = None  # Default: same as OPENAI_API_KEY
    DUPLICATE_SIMILARITY_THRESHOLD: float = 0.85

    # Downvote filtering
    DOWNVOTE_SIMILARITY_THRESHOLD: float = (
        0.80  # Similarity threshold to trigger penalty
    )
    DOWNVOTE_MAX_PENALTY: float = 0.4  # Maximum score reduction (0.0 to 1.0)

    # Learning subjects from opened articles (per reader)
    # How similar an opened article must be to count for a new one. Below
    # DUPLICATE_SIMILARITY_THRESHOLD, so separate stories on a subject count
    OPEN_SIMILARITY_THRESHOLD: float = 0.70
    # Opens of similar stories needed before a new article gets any boost
    OPEN_MIN_OPENS: int = 2
    # Opens of similar stories at which the boost reaches its maximum
    OPEN_FULL_BOOST_OPENS: int = 6
    OPEN_MAX_BOOST: float = 0.1  # Maximum score increase (0.0 to 1.0)
    # How long opens count; down-voted articles are kept as long
    OPEN_SIGNAL_RETENTION_DAYS: int = 90
    OPEN_SIGNAL_MAX_PER_USER: int = 1000  # Older opens beyond this are dropped

    # Application
    SECRET_KEY: str
    DEBUG: bool = False
    DEV_MODE: bool = False  # Enables development authentication bypass (INSECURE)
    # One reader without sign-in: everybody who can reach Curio can read and
    # change everything and cause AI costs. Only for a home network or behind
    # a proxy with its own sign-in. A configured login provider wins.
    SINGLE_USER_MODE: bool = False
    CORS_ORIGINS: list[str] | str = ["http://localhost:3000"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v):
        if isinstance(v, str):
            # Split by comma or keep as single item
            return [origin.strip() for origin in v.split(",")]
        return v

    # Operators: comma-separated emails of the users who see the problems only the
    # deployment can fix (AI provider, image storage). Applied at every sign-in.
    OPERATOR_EMAILS: str = ""

    @property
    def operator_emails(self) -> set[str]:
        return {
            email.strip().lower()
            for email in self.OPERATOR_EMAILS.split(",")
            if email.strip()
        }

    # RSS
    RSS_FETCH_INTERVAL: int = 60  # minutes
    FEED_FETCH_CONCURRENCY: int = 5  # Feeds fetched at the same time

    # Topics: sources that are a news search. The service that receives the
    # search words: "gdelt" (default, no key), "searxng" (needs SEARXNG_URL) or
    # "off". Empty: SearXNG when SEARXNG_URL is set, else GDELT.
    TOPIC_SEARCH_SERVICE: str = ""
    # Address of a SearXNG instance with JSON output switched on
    SEARXNG_URL: str = ""
    # New articles each topic stores per day (UTC), before the AI rates them
    TOPIC_DAILY_ARTICLES: int = 20

    # Hosts that may resolve to internal addresses when Curio fetches a feed or
    # news sitemap or searches a site (comma-separated host names, e.g. feeds
    # that run inside the operator's own network). All other internal
    # addresses are refused.
    ALLOWED_INTERNAL_HOSTS: str = ""

    @property
    def allowed_internal_hosts(self) -> set[str]:
        return {
            host.strip().lower().rstrip(".")
            for host in self.ALLOWED_INTERNAL_HOSTS.split(",")
            if host.strip()
        }

    # Newsletters: one mailbox for the whole instance, read over IMAP with
    # TLS. Readers subscribe with a personal address made from
    # NEWSLETTER_ADDRESS, whose {token} is replaced by the reader's secret
    # token: "curio+{token}@example.org" (plus addressing) or
    # "{token}@news.example.org" (catch-all domain). Without host and address
    # the feature is off.
    NEWSLETTER_IMAP_HOST: str = ""
    # 993: TLS from the start; 143: STARTTLS, required
    NEWSLETTER_IMAP_PORT: int = 993
    NEWSLETTER_IMAP_USER: str = ""
    NEWSLETTER_IMAP_PASSWORD: str = ""
    NEWSLETTER_IMAP_FOLDER: str = "INBOX"
    NEWSLETTER_ADDRESS: str = ""
    NEWSLETTER_CHECK_INTERVAL: int = 5  # minutes

    @property
    def newsletters_enabled(self) -> bool:
        address = self.NEWSLETTER_ADDRESS.strip()
        return bool(
            self.NEWSLETTER_IMAP_HOST.strip()
            and address.count("{token}") == 1
            and "@" in address
        )

    # Storage
    MEDIA_ROOT: str = (
        "./media"  # Path for media storage (use /app/media in production container)
    )

    # File Upload Security
    MAX_IMAGE_SIZE: int = 10 * 1024 * 1024  # 10MB per image
    # Total size of the image folder (1GB); old images make room for new ones
    MAX_TOTAL_STORAGE: int = 1024 * 1024 * 1024
    ALLOWED_IMAGE_TYPES: list[str] = [
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
        "image/avif",
    ]  # Raster types only; SVG is never accepted (see safe_image_fetch)

    # OAuth2 / OpenID Connect; all four, or none in single-user mode
    OAUTH_CLIENT_ID: str = ""
    OAUTH_CLIENT_SECRET: str = ""
    OAUTH_SERVER_METADATA_URL: str = ""
    OAUTH_REDIRECT_URI: str = ""

    # Cookie Security
    COOKIE_SECURE: bool = True  # Set to False for local development without HTTPS
    COOKIE_SAMESITE: str = "lax"  # Options: "strict", "lax", "none"
    COOKIE_DOMAIN: str | None = None  # Optional: restrict cookies to specific domain
    ENABLE_HSTS: bool = True  # HTTP Strict Transport Security
    HSTS_MAX_AGE: int = 31536000  # 1 year in seconds
    HSTS_INCLUDE_SUBDOMAINS: bool = True  # Apply HSTS to all subdomains
    HSTS_PRELOAD: bool = False  # Submit to browser HSTS preload lists

    @property
    def is_production(self) -> bool:
        """Detect if running in production environment."""
        # Production indicators:
        # 1. COOKIE_SECURE is True (requires HTTPS)
        # 2. Not in DEBUG mode
        # 3. Not in DEV_MODE
        # 4. OAUTH is properly configured
        return self.COOKIE_SECURE and not self.DEBUG and not self.DEV_MODE

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="ignore",  # Ignore extra fields in .env
    )


settings = Settings()
