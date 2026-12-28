from sqlalchemy import Column, DateTime, Integer, String

from app.core.database import Base


class SystemStatus(Base):
    """State of the shared services, in a single row (id 1).

    Kept in the database so that it survives a restart.
    """

    __tablename__ = "system_status"

    id = Column(Integer, primary_key=True)

    # AI provider: last success, last failure and since when it keeps failing
    ai_last_success_at = Column(DateTime, nullable=True)
    ai_last_error_kind = Column(String, nullable=True)
    ai_last_error_at = Column(DateTime, nullable=True)
    ai_failing_since = Column(DateTime, nullable=True)

    # Image storage: since when downloads are refused because the limit is reached
    storage_full_since = Column(DateTime, nullable=True)

    # Newsletter mailbox: last good check, kind of the last problem, since when
    mailbox_last_success_at = Column(DateTime, nullable=True)
    mailbox_last_error_kind = Column(String, nullable=True)
    mailbox_last_error_at = Column(DateTime, nullable=True)
    mailbox_failing_since = Column(DateTime, nullable=True)
