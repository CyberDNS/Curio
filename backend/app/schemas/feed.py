from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.types import UTCDateTime

# "rss": an RSS or Atom feed; "news_sitemap": a site's news sitemap
SourceType = Literal["rss", "news_sitemap"]
# Every source a reader has: also newsletters, which only arrive by email
AnySourceType = Literal["rss", "news_sitemap", "newsletter"]


class FeedBase(BaseModel):
    url: str
    source_type: SourceType = "rss"
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool = True
    fetch_interval: int = 60
    # Read the page of an article whose feed text is short, for the AI
    load_full_text: bool = True


class FeedCreate(FeedBase):
    pass


class FeedUpdate(BaseModel):
    url: str | None = None
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool | None = None
    fetch_interval: int | None = None
    is_subscribed: bool | None = None
    load_full_text: bool | None = None


class Feed(FeedBase):
    id: int
    source_type: AnySourceType = "rss"
    source_title: str | None = None
    last_fetched: UTCDateTime | None = None
    last_error: str | None = None
    last_error_at: UTCDateTime | None = None
    failing_since: UTCDateTime | None = None
    # A working address found on the site while the feed was failing
    suggested_url: str | None = None
    suggested_source_type: SourceType | None = None
    rediscovered_at: UTCDateTime | None = None
    # The reader pays for this source
    is_subscribed: bool = False
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)


class DiscoverRequest(BaseModel):
    # A site's address ("example.org") or a feed's or news sitemap's address
    url: str


class PreviewArticle(BaseModel):
    title: str
    link: str
    published_date: UTCDateTime | None = None


class SourceOffer(BaseModel):
    kind: SourceType
    url: str
    title: str
    article_count: int
    latest: list[PreviewArticle]
    # The user already has a feed with this address
    already_added: bool = False

    model_config = ConfigDict(from_attributes=True)


class DiscoverResponse(BaseModel):
    # found, nothing_found, unreachable, timeout, refused, robots, blocked, invalid
    status: str
    message: str
    offers: list[SourceOffer]


class WorthSubscribing(BaseModel):
    """The paid source the reader ran into most often lately"""

    feed_id: int
    source: str
    article_count: int
    days: int
