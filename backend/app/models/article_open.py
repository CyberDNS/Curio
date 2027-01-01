from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, Text

from app.core.clock import utcnow
from app.core.database import Base


class ArticleOpen(Base):
    """A reader opened an article: a signal for the article's subject.

    It keeps what the subject needs (embedding, title, source) so it outlives
    the article, which the cleanup removes after a few days. One row per story:
    opening the same story through another source refreshes it.
    """

    __tablename__ = "article_opens"
    __table_args__ = (
        Index("ix_article_opens_user_opened", "user_id", "opened_at"),
        # Deleting an article makes SQLite look for the opens that point at it
        Index("ix_article_opens_article", "article_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # The opened article while it exists; the cleanup leaves the open behind
    article_id = Column(
        Integer, ForeignKey("articles.id", ondelete="SET NULL"), nullable=True
    )
    # The story the article belonged to when it was opened
    story_id = Column(Integer, nullable=True)
    title = Column(Text, nullable=False)
    source_name = Column(Text, nullable=True)
    # The article's embedding (JSON array), copied when it was opened
    embedding = Column(Text, nullable=True)
    opened_at = Column(DateTime, default=utcnow, nullable=False)
