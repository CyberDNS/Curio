from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


def create_db_engine(url: URL | str) -> Engine:
    """The app's engine for PostgreSQL, with its sessions in UTC.

    The DateTime columns hold UTC without a timezone. With the session in UTC, a
    datetime with a timezone that reaches PostgreSQL is stored as UTC as well, and
    comparisons with such values do not shift by the server's timezone. Migrations
    use their own engine without this, to see the database's own timezone.
    """
    return create_engine(url, connect_args={"options": "-c timezone=UTC"})


engine = create_db_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
