from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)

from app.core.clock import utcnow
from app.core.database import Base


class HeldEmail(Base):
    """An email from a sender the reader has not approved yet ("Waiting").

    Kept as it arrived, for the reader only, until they approve the sender
    (then it becomes articles), discard it, or it expires. Never rated.
    """

    __tablename__ = "held_emails"
    __table_args__ = (
        UniqueConstraint("user_id", "message_key", name="uq_held_emails_user_message"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender = Column(String, nullable=False, index=True)  # address, lower case
    sender_name = Column(String, nullable=True)
    subject = Column(String, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    # Hash of the Message-ID (or of the email): the same email is held once
    message_key = Column(String, nullable=False)
    raw = Column(LargeBinary, nullable=False)
    received_at = Column(DateTime, default=utcnow, nullable=False, index=True)
