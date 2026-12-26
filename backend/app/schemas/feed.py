from pydantic import BaseModel, ConfigDict

from app.schemas.types import UTCDateTime


class FeedBase(BaseModel):
    url: str
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool = True
    fetch_interval: int = 60


class FeedCreate(FeedBase):
    pass


class FeedUpdate(BaseModel):
    url: str | None = None
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool | None = None
    fetch_interval: int | None = None


class Feed(FeedBase):
    id: int
    source_title: str | None = None
    last_fetched: UTCDateTime | None = None
    last_error: str | None = None
    last_error_at: UTCDateTime | None = None
    failing_since: UTCDateTime | None = None
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)
