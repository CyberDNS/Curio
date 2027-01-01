from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.types import UTCDateTime


class ArticleBase(BaseModel):
    title: str
    link: str
    description: str | None = None
    content: str | None = None
    author: str | None = None
    published_date: UTCDateTime | None = None
    image_url: str | None = None
    image_urls: list[str] | None = None


class ArticleCreate(ArticleBase):
    feed_id: int
    category_id: int | None = None


class ArticleUpdate(BaseModel):
    is_read: bool | None = None
    is_dismissed: bool | None = None


class ArticleIds(BaseModel):
    """A batch of article ids, e.g. the articles that were on screen"""

    article_ids: list[int] = Field(max_length=500)


class StorySource(BaseModel):
    """Another article of the same story, listed under its lead"""

    id: int
    title: str
    llm_title: str | None = None
    link: str
    feed_source_title: str | None = None
    source_name: str | None = None  # source title, else the feed's title
    language: str | None = None
    is_paywalled: bool = False
    is_read: bool = False
    is_dismissed: bool = False
    # Before the story's newest update: what the reader already saw of it
    earlier: bool = False
    # The source's main picture, so the lead's picture can show it in turn
    image_url: str | None = None
    image_urls: list[str] | None = Field(default=None, exclude=True)

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _main_picture(self):
        if self.image_url is None:
            self.image_url = next((url for url in self.image_urls or [] if url), None)
        return self


class Article(ArticleBase):
    id: int
    feed_id: int | None = None
    category_id: int | None = None
    image_url: str | None = None

    # LLM-enhanced fields
    llm_title: str | None = None
    llm_subtitle: str | None = None
    llm_summary: str | None = None
    llm_category_suggestion: str | None = None
    image_urls: list[str] | None = None

    # Analysis fields
    summary: str | None = None
    relevance_score: float = 0.0  # >= 0.6 means "recommended"
    tags: list[str] | None = None

    # User feedback and score adjustment
    user_vote: int = 0  # 0 = neutral, -1 = downvote
    vote_updated_at: UTCDateTime | None = None
    adjusted_relevance_score: float | None = (
        None  # Final score after downvote adjustment
    )
    score_adjustment_reason: str | None = None  # Brief explanation for UI

    # Language of the article (ISO 639-1), when the AI named it
    language: str | None = None

    # Newspaper tracking
    newspaper_appearances: dict[str, str] | None = {}  # {date: section}

    # Feed source information
    feed_source_title: str | None = None  # From feed.source_title
    # Behind a paywall the reader does not subscribe to
    is_paywalled: bool = False

    # Duplicate detection
    is_duplicate: bool = False
    duplicate_of_id: int | None = None
    title_embedding: str | None = None  # JSON string of embedding vector
    # Only in the related articles of a story: this article leads it
    leads_story: bool = False
    # Only in the related articles of a story: before the story's newest
    # update, what the reader already saw of it
    earlier: bool = False
    # Brought its story back as an update: the newest article the story had
    # when the update came
    update_of_id: int | None = None
    # On the newspaper, the lead of a story that came back as an update: the
    # article the reader had seen
    update_of: StorySource | None = None
    # The story's other articles (only on the newspaper, under the lead)
    story_sources: list[StorySource] = []
    # How many distinct sources cover the story (only on the newspaper)
    source_count: int = 1
    # On Today only: a loosely related story (score band 0.4-0.6), with the
    # name of its section if it has one
    widens_view: bool = False
    widens_view_section: str | None = None

    # Metadata
    is_read: bool = False  # False = "NEW" article, True = opened
    opened_at: UTCDateTime | None = None  # First click through to the source
    is_dismissed: bool = False
    is_shown: bool = False
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)


class ArticleList(BaseModel):
    """
    Lightweight article schema for list views.
    Excludes heavy fields like content, description, and title_embedding
    to improve API response times when fetching many articles.
    """

    id: int
    feed_id: int | None = None
    category_id: int | None = None

    # Essential display fields
    title: str
    link: str
    author: str | None = None
    published_date: UTCDateTime | None = None
    image_url: str | None = None
    image_urls: list[str] | None = None

    # LLM-enhanced fields (used for display)
    llm_title: str | None = None
    llm_subtitle: str | None = None
    llm_summary: str | None = None

    # Analysis fields
    summary: str | None = None
    relevance_score: float = 0.0

    # User feedback
    user_vote: int = 0
    adjusted_relevance_score: float | None = None
    score_adjustment_reason: str | None = None

    # Feed source information
    feed_source_title: str | None = None
    # Behind a paywall the reader does not subscribe to
    is_paywalled: bool = False
    language: str | None = None

    # Duplicate detection (without embedding)
    is_duplicate: bool = False
    duplicate_of_id: int | None = None
    # Brought its story back as an update
    update_of_id: int | None = None

    # Metadata
    is_read: bool = False
    is_dismissed: bool = False
    is_shown: bool = False
    created_at: UTCDateTime
    updated_at: UTCDateTime

    model_config = ConfigDict(from_attributes=True)


class LearnedSubject(BaseModel):
    """A subject learned from the articles the reader opened"""

    opens: int  # Opened stories on this subject
    last_opened_at: UTCDateTime
    example_titles: list[str]  # Newest first
    sources: list[str]


class NewspaperArticle(Article):
    """An article as the newspaper pages show it: without what the cards
    never read (the embedding, the full text, the edition history), and with
    whether the reader saved it, so no card has to ask on its own."""

    # Never read from the article: the alias names no attribute of it, so
    # the large texts (loaded only when used) stay unread
    content: str | None = Field(default=None, exclude=True, validation_alias="_unread")
    title_embedding: str | None = Field(
        default=None, exclude=True, validation_alias="_unread"
    )
    newspaper_appearances: dict[str, str] | None = Field(default=None, exclude=True)
    is_saved: bool = False
    saved_article_id: int | None = None
