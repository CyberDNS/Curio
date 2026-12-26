from sqlalchemy import Boolean, Column, DateTime, Integer, String, false
from sqlalchemy.orm import relationship

from app.core.clock import utcnow
from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)

    # OAuth/OpenID fields
    sub = Column(
        String, unique=True, nullable=False, index=True
    )  # Subject identifier from OAuth provider
    email = Column(String, unique=True, nullable=False, index=True)
    name = Column(String)
    picture = Column(String)  # Profile picture URL

    # Additional user info
    preferred_username = Column(String)

    # Metadata
    is_active = Column(Boolean, default=True)
    # Operators see problems only the deployment can fix (AI provider, storage).
    # Set from OPERATOR_EMAILS at every sign-in.
    is_operator = Column(Boolean, default=False, nullable=False, server_default=false())
    created_at = Column(DateTime, default=utcnow, index=True)
    last_login = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # Relationships
    feeds = relationship("Feed", back_populates="user")
    articles = relationship("Article", back_populates="user")
    categories = relationship("Category", back_populates="user")
    settings = relationship("UserSettings", back_populates="user")
    newspapers = relationship("Newspaper", back_populates="user")
    saved_articles = relationship("SavedArticle", back_populates="user")
    tags = relationship("Tag", back_populates="user")
