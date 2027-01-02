from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.types import UTCDateTime

# "rss": an RSS or Atom feed; "news_sitemap": a site's news sitemap;
# "topic": a news search (words, language, region, site)
SourceType = Literal["rss", "news_sitemap", "topic"]
# Every source a reader has: also newsletters, which only arrive by email
AnySourceType = Literal["rss", "news_sitemap", "topic", "newsletter"]


class FeedBase(BaseModel):
    # For a topic: a key made of its fields, set by the server
    url: str = ""
    source_type: SourceType = "rss"
    topic_words: str | None = None
    topic_language: str | None = None
    topic_region: str | None = None
    topic_site: str | None = None
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool = True
    fetch_interval: int = 60
    # Read the page of an article whose feed text is short, for the AI
    load_full_text: bool = True


class FeedCreate(FeedBase):
    # The reader's own address for a source they pay for: a secret
    is_personal: bool = False


class FeedUpdate(BaseModel):
    url: str | None = None
    title: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_active: bool | None = None
    fetch_interval: int | None = None
    is_subscribed: bool | None = None
    load_full_text: bool | None = None
    # Only for a topic
    topic_words: str | None = None
    topic_language: str | None = None
    topic_region: str | None = None
    topic_site: str | None = None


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
    # The reader's personal address for a paid source: url is then only the
    # site's host with a marker, never the address itself
    is_personal: bool = False
    created_at: UTCDateTime
    updated_at: UTCDateTime
    # A topic whose search service asked to search less often: temporary,
    # not a failure
    search_busy: bool = False
    # When a topic that is busy or not searched yet is searched next
    next_search_at: UTCDateTime | None = None
    # Just added: being fetched (or searched) and rated right now
    fetching_now: bool = False

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _first_fetch(self):
        if self.last_fetched is None:
            from app.services.first_fetch import first_fetches

            self.fetching_now = first_fetches.is_queued(self.id)
        return self

    @model_validator(mode="after")
    def _topic_state(self):
        if self.source_type != "topic":
            return self
        from app.services.topic_search import BUSY

        self.search_busy = self.last_error == BUSY
        if self.search_busy or self.last_fetched is None:
            from app.services.scheduler import scheduler

            self.next_search_at = scheduler.next_fetch_at()
        return self

    @model_validator(mode="after")
    def _hide_personal_address(self):
        if self.is_personal:
            from app.services.personal_feeds import shortened

            self.url = shortened(self.url)
            self.suggested_url = None
            self.suggested_source_type = None
        return self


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


class TopicRequest(BaseModel):
    words: str
    language: str | None = None
    region: str | None = None
    site: str | None = None


class TopicPreviewArticle(BaseModel):
    title: str
    link: str
    publisher: str | None = None
    published_date: UTCDateTime | None = None


class TopicPreviewResponse(BaseModel):
    # found, nothing_found, failed
    status: str
    message: str
    articles: list[TopicPreviewArticle]
    # The reader already follows this topic
    already_added: bool = False


class Choice(BaseModel):
    code: str
    name: str


class SearchServiceInfo(BaseModel):
    name: str
    url: str


class TopicOptions(BaseModel):
    """What the add form needs: who receives the search words, and choices"""

    # None: topics are switched off on this server
    service: SearchServiceInfo | None
    languages: list[Choice]
    regions: list[Choice]
    # The reader's story language, the form's default
    default_language: str | None = None
    daily_articles: int


# A feed list (OPML) from another RSS reader

# "new": can be added; "already_added": the reader has it; "unusable": see reason
ListedStatus = Literal["new", "already_added", "unusable"]


class ListedSourceSchema(BaseModel):
    url: str
    name: str
    status: ListedStatus
    reason: str | None = None


class FeedListPreview(BaseModel):
    sources: list[ListedSourceSchema]
    # The reader's daily AI limit (articles per day), None without one
    daily_limit: int | None = None


class ChosenSource(BaseModel):
    url: str = Field(max_length=4000)
    name: str | None = Field(default=None, max_length=1000)


class FeedListImport(BaseModel):
    sources: list[ChosenSource] = Field(max_length=1000)


class FeedListImportResult(BaseModel):
    added: int
    # Chosen sources that were not added, with the reason
    not_added: list[ListedSourceSchema]


class FeedListSummary(BaseModel):
    """What an export holds, and what it leaves out because no other reader
    can use it."""

    exported: int
    personal: int
    newsletters: int
    topics: int
    news_sitemaps: int
