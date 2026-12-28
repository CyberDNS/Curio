from sqlalchemy import Column, DateTime, ForeignKey, Integer, UniqueConstraint

from app.core.clock import utcnow
from app.core.database import Base


class SourcePreferenceReset(Base):
    """When a reader last reset what Curio learned about one of their sources.

    Only opens and down-votes after this time count for the source's preference.
    """

    __tablename__ = "source_preference_resets"
    __table_args__ = (
        UniqueConstraint("user_id", "feed_id", name="uq_source_preference_reset"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    feed_id = Column(
        Integer, ForeignKey("feeds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reset_at = Column(DateTime, nullable=False, default=utcnow)
