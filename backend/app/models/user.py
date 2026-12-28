from sqlalchemy import Boolean, Column, DateTime, Integer, String, false
from sqlalchemy.orm import relationship

from app.core.clock import utcnow
from app.core.database import Base


class UserState:
    """Whether a user may use Curio."""

    ACTIVE = "active"
    PENDING = "pending"  # Signed up, waits for an administrator's approval
    DEACTIVATED = "deactivated"

    ALL = (ACTIVE, PENDING, DEACTIVATED)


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
    state = Column(
        String(20),
        default=UserState.ACTIVE,
        nullable=False,
        server_default=UserState.ACTIVE,
        index=True,
    )
    # Listed as administrator by the deployment (OPERATOR_EMAILS), set at every
    # sign-in. Whether a user is an administrator: app.services.users.is_admin.
    is_admin = Column(Boolean, default=False, nullable=False, server_default=false())
    # How many articles per day the AI rates for this user: None uses the
    # instance's default, NO_DAILY_LIMIT means no limit (app.services.ai_usage)
    ai_daily_limit = Column(Integer, nullable=True)
    # Secret part of the reader's personal newsletter address; random, made
    # on first use, replaced when the reader renews the address
    newsletter_token = Column(String, nullable=True, unique=True, index=True)
    created_at = Column(DateTime, default=utcnow, index=True)
    last_login = Column(DateTime)  # Last sign-in that got a session
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    # Relationships
    feeds = relationship("Feed", back_populates="user")
    articles = relationship("Article", back_populates="user")
    categories = relationship("Category", back_populates="user")
    settings = relationship("UserSettings", back_populates="user")
    newspapers = relationship("Newspaper", back_populates="user")
    saved_articles = relationship("SavedArticle", back_populates="user")
    tags = relationship("Tag", back_populates="user")

    @property
    def is_active(self) -> bool:
        return self.state == UserState.ACTIVE

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self.state = UserState.ACTIVE if value else UserState.DEACTIVATED
