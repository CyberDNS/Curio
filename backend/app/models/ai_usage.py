from sqlalchemy import BigInteger, Column, Date, ForeignKey, Integer

from app.core.database import Base


class AIUsage(Base):
    """What the AI did for one user on one day (UTC).

    ``articles`` counts the rating attempts that reached the provider; the
    daily limit is checked against it. ``tokens`` sums what the provider
    reported for all of the user's AI calls, where it reports usage.
    """

    __tablename__ = "ai_usage"

    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day = Column(Date, primary_key=True)
    articles = Column(Integer, nullable=False, default=0, server_default="0")
    tokens = Column(BigInteger, nullable=False, default=0, server_default="0")
