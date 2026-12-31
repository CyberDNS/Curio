from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    false,
    true,
)
from sqlalchemy.orm import relationship

from app.core.clock import utcnow
from app.core.database import Base

NEWSLETTER = "newsletter"
TOPIC = "topic"


class Feed(Base):
    __tablename__ = "feeds"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    url = Column(String, nullable=False, index=True)
    # What the address is: "rss" (RSS/Atom feed), "news_sitemap", "topic" (a
    # news search; url is then a key made of the topic's fields below), or
    # "newsletter": emails from one sender, approved by this reader, with the
    # address "mailto:<sender>". Newsletters are never fetched over the web.
    source_type = Column(String, nullable=False, default="rss", server_default="rss")
    title = Column(String)
    # A topic's search: words, language (ISO 639-1), region (ISO 3166-1
    # alpha-2) and site. Only these are kept, whichever service searches.
    topic_words = Column(String, nullable=True)
    topic_language = Column(String, nullable=True)
    topic_region = Column(String, nullable=True)
    topic_site = Column(String, nullable=True)
    source_title = Column(String)  # User-friendly source name for display
    description = Column(String)
    is_active = Column(Boolean, default=True)
    last_fetched = Column(DateTime, nullable=True)  # Last successful fetch
    # Health of the last fetches: why the last one failed and since when
    # the feed has been failing without a success. Cleared by a success.
    last_error = Column(String, nullable=True)
    last_error_at = Column(DateTime, nullable=True)
    failing_since = Column(DateTime, nullable=True)
    # A working address Curio found on the feed's site while it was failing;
    # the user decides whether to switch to it. rediscovered_at: last search.
    suggested_url = Column(String, nullable=True)
    suggested_source_type = Column(String, nullable=True)
    rediscovered_at = Column(DateTime, nullable=True)
    fetch_interval = Column(Integer, default=60)  # minutes
    # The reader pays for this source: its paywalled articles are not marked
    # as locked for them and rank like free ones. Personal, like the feed row.
    is_subscribed = Column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # When the source sends only a short text, Curio reads the article's page
    # and gives its main text to the AI
    load_full_text = Column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Newsletters only: how an issue becomes articles ("auto", "single": one
    # article, "links": one article per linked item) and the sender's
    # unsubscribe link (https or mailto) from its last issue
    newsletter_mode = Column(String, nullable=True)
    # The reader's own address for a source they pay for, holding their token:
    # a secret. Fetched for this reader alone, never shown again in full and
    # never logged (see services/personal_feeds.py). Its articles are free.
    is_personal = Column(Boolean, nullable=False, default=False, server_default=false())
    # An ordinary feed that was already subscribed when its site's personal
    # address was added: it stays subscribed when that address is removed.
    subscribed_before_personal = Column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    unsubscribe_url = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # Relationships
    user = relationship("User", back_populates="feeds")
    articles = relationship(
        "Article", back_populates="feed"
    )  # No cascade delete: articles remain when feed is deleted

    @property
    def is_newsletter(self) -> bool:
        return self.source_type == NEWSLETTER

    @property
    def safe_url(self) -> str:
        """The address as it may be shown or logged: shortened when personal."""
        if self.is_personal:
            from app.services.personal_feeds import shortened

            return shortened(self.url)
        return self.url

    @property
    def display_name(self) -> str:
        """The source's name for the reader, never a personal address."""
        return self.source_title or self.title or self.safe_url
