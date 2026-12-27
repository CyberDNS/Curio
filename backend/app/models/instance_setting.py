from sqlalchemy import Column, DateTime, String, Text

from app.core.clock import utcnow
from app.core.database import Base


class InstanceSetting(Base):
    """A setting of the whole instance, decided by an administrator."""

    __tablename__ = "instance_settings"

    key = Column(String(100), primary_key=True)
    value = Column(Text)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
