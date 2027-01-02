from pydantic import BaseModel

from app.schemas.types import UTCDateTime


class AIStatus(BaseModel):
    failing: bool
    # key_rejected, model_unavailable, rate_limited, unreachable or other
    error_kind: str | None = None
    failing_since: UTCDateTime | None = None
    last_success_at: UTCDateTime | None = None


class StorageStatus(BaseModel):
    full: bool
    full_since: UTCDateTime | None = None
    # The data folder is not mapped, so the database is lost with the next update
    data_unmapped: bool = False


class MailboxStatus(BaseModel):
    failing: bool
    # login_refused, unreachable, folder_missing, encryption_failed or other
    error_kind: str | None = None
    failing_since: UTCDateTime | None = None
    last_success_at: UTCDateTime | None = None


class OperatorStatus(BaseModel):
    ai: AIStatus
    storage: StorageStatus
    # Only when the server has a newsletter mailbox
    mailbox: MailboxStatus | None = None


class OwnAIUsage(BaseModel):
    """The signed-in user's AI use today (UTC)."""

    articles_today: int
    tokens_today: int
    # Articles per day; None for no limit
    daily_limit: int | None = None
    limit_reached: bool = False
    # When the next day begins and rating continues
    resets_at: UTCDateTime


class Status(BaseModel):
    waiting_articles: int
    failing_feeds: int
    # True while the AI provider keeps failing; the details only go to operators
    ratings_delayed: bool
    operator: OperatorStatus | None = None
    ai_usage: OwnAIUsage | None = None
    # New sources of the user are being fetched and rated right now
    fetching_new_sources: bool = False
    # The server reads a newsletter mailbox: readers can receive newsletters
    newsletters: bool = False
    # The version of the running backend, e.g. 1.10.0 or 1.10.1-dev.20261226153012
    version: str
