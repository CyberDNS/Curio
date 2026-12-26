from datetime import datetime

from pydantic import BaseModel


class AIStatus(BaseModel):
    failing: bool
    # key_rejected, model_unavailable, rate_limited, unreachable or other
    error_kind: str | None = None
    failing_since: datetime | None = None
    last_success_at: datetime | None = None


class StorageStatus(BaseModel):
    full: bool
    full_since: datetime | None = None


class OperatorStatus(BaseModel):
    ai: AIStatus
    storage: StorageStatus


class Status(BaseModel):
    waiting_articles: int
    failing_feeds: int
    # True while the AI provider keeps failing; the details only go to operators
    ratings_delayed: bool
    operator: OperatorStatus | None = None
