from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    inspect,
    text,
)
from sqlalchemy.orm import Session, deferred, relationship, undefer

from app.core.clock import utcnow
from app.core.database import Base


class Article(Base):
    __tablename__ = "articles"
    __table_args__ = (
        Index("ix_articles_user_published", "user_id", "published_date"),
        Index("ix_articles_user_category", "user_id", "category_id"),
        # These indexes answer the newspaper's filters without reading the
        # rows of all kept articles: recent articles and the source
        # preferences (which read only the columns listed here) ...
        Index(
            "ix_articles_user_created",
            "user_id",
            "created_at",
            "feed_id",
            "opened_at",
            "user_vote",
            "vote_updated_at",
        ),
        # ... the articles placed in an edition lately (SQLite only: the
        # appearances are JSON, which PostgreSQL cannot put in such an index,
        # and Curio runs on SQLite; only the copy of 1.x data uses PostgreSQL)
        Index(
            "ix_articles_user_updated",
            "user_id",
            "updated_at",
            "newspaper_appearances",
        ).ddl_if(dialect="sqlite"),
        # ... the members of a story, and when they came ...
        Index(
            "ix_articles_user_duplicate_of", "user_id", "duplicate_of_id", "created_at"
        ),
        # ... and the reader's down-votes, with the time of their last change
        Index("ix_articles_user_vote", "user_id", "user_vote", "updated_at"),
        # Deleting an article makes SQLite look for the rows that point at it
        Index("ix_articles_duplicate_of", "duplicate_of_id"),
        Index("ix_articles_update_of", "update_of_id"),
        # Every user has their own copy of an article, once per link
        UniqueConstraint("user_id", "link", name="uq_articles_user_link"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    feed_id = Column(
        Integer, ForeignKey("feeds.id"), nullable=True, index=True
    )  # Nullable: articles remain when feed is deleted
    category_id = Column(
        Integer, ForeignKey("categories.id"), nullable=True, index=True
    )

    # Original article data from RSS
    title = Column(String, nullable=False)
    link = Column(String, nullable=False, index=True)
    description = Column(Text)
    author = Column(String)
    published_date = Column(DateTime, index=True)
    # The publisher's name, for an article a topic found on another site
    # (its feed is the topic, not the publisher)
    publisher = Column(String, nullable=True)

    # LLM enhanced data
    llm_title = Column(String)  # LLM-generated improved title
    llm_subtitle = Column(String)  # LLM-generated subtitle/tagline
    llm_summary = Column(Text)  # LLM-generated summary
    llm_category_suggestion = Column(String)  # LLM-suggested category name
    image_urls = Column(JSON)  # List of image URLs extracted by LLM
    # Language of the article (ISO 639-1 code, e.g. "en"), as the LLM saw it
    language = Column(String, nullable=True)
    # One neutral English line about the subject, so that articles in
    # different languages about the same subject can be matched into a story
    subject_en = Column(Text, nullable=True)

    # LLM analysis
    summary = Column(Text)  # Kept for backward compatibility
    relevance_score = Column(Float, default=0.0)  # >= 0.6 means "recommended"

    # User feedback and score adjustment
    user_vote = Column(
        Integer, default=0, nullable=False, server_default=text("0")
    )  # 0 = neutral, -1 = downvote
    vote_updated_at = Column(DateTime, nullable=True)
    adjusted_relevance_score = Column(
        Float, nullable=True
    )  # Final score after downvote adjustment
    score_adjustment_reason = Column(Text, nullable=True)  # Brief explanation for UI

    # Stories: articles about the same subject form one flat group per reader.
    # The root of a story has is_duplicate False; every other member points
    # straight at the root (never at another member). Which article leads the
    # story on the newspaper is chosen when the edition is built.
    is_duplicate = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )  # True if article is a member of another article's story
    duplicate_of_id = Column(
        Integer, ForeignKey("articles.id", ondelete="SET NULL"), nullable=True
    )  # Points to the root of the story
    # Set on an article that brought its story back as an update: a later
    # article with substantially new facts on a story the reader had already
    # opened or dismissed. Points to the newest article the story had when the
    # update came: the story's articles up to that id are its earlier part,
    # what the reader already saw.
    update_of_id = Column(
        Integer, ForeignKey("articles.id", ondelete="SET NULL"), nullable=True
    )
    # The source puts the article behind a paywall
    paywalled = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    # Whether the article's page has been read to find that out; until then
    # it counts as free. Failed reads are counted: after a few it stays free.
    paywall_checked = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    paywall_check_attempts = Column(
        Integer, default=0, nullable=False, server_default=text("0")
    )

    # Newspaper tracking
    # Format: {"2025-01-15": "today", "2025-01-16": "technology"}
    # Tracks which newspaper edition (date) and which section the article appeared in
    newspaper_appearances = Column(JSON, default=dict)

    # Metadata
    # Reading state: three separate facts per article
    is_read = Column(Boolean, default=False)  # Opened. False = "NEW" article
    # When the reader first clicked through to the source. Unlike is_read it is
    # never set by "mark all as read", so it tells which sources they choose.
    opened_at = Column(DateTime, nullable=True)
    # Removed from the front page by the reader, without voting on it
    is_dismissed = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    # Seen: was on screen on Today or a section for a moment, or was opened
    # (read implies seen). It leaves the next front page for its section.
    is_shown = Column(
        Boolean, default=False, nullable=False, server_default=text("false")
    )
    # When the article was first seen, opened or dismissed (UTC). A story the
    # reader dealt with on an earlier day than an edition's stays out of it.
    # Bringing a dismissed article back keeps the time.
    seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # The large texts come last in a row, so that reading the columns above
    # never reads them too. The ones marked deferred are loaded only when
    # used (use ``undefer`` in a query that needs them for many articles).
    # A newsletter issue that is one long text: its sanitised HTML, shown in
    # Curio's reading view (no page at a source; the link is internal)
    newsletter_html = Column(Text, nullable=True)
    content = deferred(Column(Text))
    # The main text of the article's page, plain text, when the feed sent only
    # a teaser. Only for the AI's rating: never part of an API response.
    full_text = deferred(Column(Text, nullable=True))
    # The embedding (JSON array) of the subject line, else title and summary,
    # for matching stories and down-votes; compared in Python
    title_embedding = deferred(Column(Text, nullable=True))

    # Relationships
    user = relationship("User", back_populates="articles")
    feed = relationship("Feed", back_populates="articles")
    category = relationship("Category", back_populates="articles")
    duplicate_of = relationship(
        "Article", remote_side=[id], foreign_keys=[duplicate_of_id]
    )

    @property
    def story_id(self) -> int:
        """The story this article belongs to: the id of the story's root."""
        return self.duplicate_of_id or self.id

    @property
    def feed_source_title(self):
        """The name of the article's source: its feed's source title, else its title."""
        if self.publisher:
            return self.publisher
        if self.feed:
            return self.feed.source_title or self.feed.title
        elif self.feed_id is None:
            return "Nonexistent feed"  # Feed was deleted
        return None

    @property
    def source_name(self) -> str | None:
        """The name of the article's source: its publisher, else the feed's name."""
        if self.publisher:
            return self.publisher
        if self.feed:
            return self.feed.source_title or self.feed.title
        return None

    @property
    def is_paywalled(self) -> bool:
        """Paywalled for this article's reader: not when they subscribe to the source."""
        if self.feed and self.feed.is_newsletter:
            return False  # A newsletter came to the reader: nothing to pay for
        if self.feed and self.feed.is_personal:
            return False  # It came through the reader's own paid address
        return bool(self.paywalled) and not (self.feed and self.feed.is_subscribed)

    @property
    def has_reading_view(self) -> bool:
        return self.newsletter_html is not None


# The large texts an API response with the whole article carries
RESPONSE_TEXTS = (Article.content, Article.title_embedding)


def with_texts(*columns) -> tuple:
    """Loader options that read these deferred columns with the articles
    (all of ``RESPONSE_TEXTS`` when none are named)."""
    return tuple(undefer(column) for column in columns or RESPONSE_TEXTS)


def load_texts(db: Session, articles, *columns) -> None:
    """Read deferred columns of articles already loaded, in one statement,
    instead of one statement per article when they are first used."""
    missing = [
        a
        for a in articles
        if a.id is not None
        and inspect(a).unloaded & {c.key for c in (columns or RESPONSE_TEXTS)}
    ]
    if missing:
        db.query(Article).options(*with_texts(*columns)).filter(
            Article.id.in_([a.id for a in missing])
        ).all()
