"""Publication times on a PostgreSQL database whose timezone is not UTC.

Needs a PostgreSQL server where the user may create databases; skipped without
TEST_POSTGRES_URL (e.g. postgresql+psycopg://curio:password@localhost:5432/curio).
Each test gets its own database with Europe/Berlin as its default timezone.
"""

import os
import uuid
from datetime import datetime, timedelta
from email.utils import format_datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.clock import utcnow
from app.core.config import settings
from app.core.database import Base, create_db_engine
from app.core.migrate import alembic_config
from app.models.article import Article
from app.models.user import User
from app.services.article_cleanup import ArticleCleanupService
from app.services.rss_fetcher import RSSFetcher

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL, reason="TEST_POSTGRES_URL is not set"
)

ZONE = "Europe/Berlin"
BERLIN = ZoneInfo(ZONE)
# The revisions before publication times were converted: the one before the
# per-user article links, and the one just before the conversion
BEFORE_PER_USER_LINKS = "b7d2e4a91c03"
BEFORE_CONVERSION = "c4a8e1f2b9d5"

# Summer (UTC+2) and winter (UTC+1) in Berlin, given by feeds in other zones
SUMMER = ("Sat, 15 Jun 2024 08:00:00 -0400", datetime(2024, 6, 15, 12, 0))
WINTER = ("Wed, 15 Jan 2025 14:00:00 +0100", datetime(2025, 1, 15, 13, 0))


@pytest.fixture
def berlin_db_url():
    """A new, empty database whose default timezone is Europe/Berlin."""
    name = f"curio_tz_{uuid.uuid4().hex[:12]}"
    admin = create_engine(TEST_POSTGRES_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
        connection.execute(text(f"ALTER DATABASE {name} SET timezone TO '{ZONE}'"))
    try:
        yield make_url(TEST_POSTGRES_URL).set(database=name)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        admin.dispose()


@pytest.fixture
def db_engine(berlin_db_url):
    """The app's engine on the Berlin database; replaces the SQLite one."""
    engine = create_db_engine(berlin_db_url)
    Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


def _add_article(db: Session, user: User, link: str, published: datetime) -> Article:
    article = Article(user_id=user.id, title=link, link=link, published_date=published)
    db.add(article)
    db.commit()
    return article


def test_database_runs_in_berlin_time(berlin_db_url):
    engine = create_engine(berlin_db_url)
    with engine.connect() as connection:
        assert connection.execute(text("SHOW timezone")).scalar() == ZONE
    engine.dispose()


@pytest.mark.parametrize("feed_date", [SUMMER, WINTER], ids=["summer", "winter"])
def test_feed_time_is_stored_and_returned_as_utc(
    feed_date, db_session, db_engine, berlin_db_url, test_user, authenticated_client
):
    raw, expected = feed_date
    published = RSSFetcher(db_session)._parse_date(raw)
    article = _add_article(db_session, test_user, "https://example.com/a", published)

    # In the database, as UTC
    with db_engine.connect() as connection:
        stored = connection.execute(
            text("SELECT published_date FROM articles WHERE id = :id"),
            {"id": article.id},
        ).scalar()
    assert stored == expected

    # Also without the app's UTC session, in the database's own timezone
    berlin = create_engine(berlin_db_url)
    with Session(berlin) as db:
        db.add(
            Article(
                user_id=test_user.id,
                title="b",
                link="https://example.com/b",
                published_date=RSSFetcher(db)._parse_date(raw),
            )
        )
        db.commit()
        again = db.execute(
            text("SELECT published_date FROM articles WHERE link = :link"),
            {"link": "https://example.com/b"},
        ).scalar()
    berlin.dispose()
    assert again == expected

    # Read back by the app and sent with a UTC marker
    db_session.expire_all()
    assert db_session.get(Article, article.id).published_date == expected
    response = authenticated_client.get(f"/api/articles/{article.id}")
    assert response.status_code == 200
    sent = response.json()["published_date"]
    assert sent.endswith("Z")
    assert datetime.fromisoformat(sent).replace(tzinfo=None) == expected


def test_windows_select_by_real_age(db_session, test_user, authenticated_client):
    now = utcnow()
    fetcher = RSSFetcher(db_session)

    def feed_time(hours_ago: float) -> datetime:
        # As a feed in Berlin time would give it
        moment = (now - timedelta(hours=hours_ago)).replace(tzinfo=ZoneInfo("UTC"))
        return fetcher._parse_date(format_datetime(moment.astimezone(BERLIN)))

    recent = _add_article(
        db_session, test_user, "https://example.com/new", feed_time(23)
    )
    # Shifted by the one or two hours of Berlin time, this one would look recent
    _add_article(db_session, test_user, "https://example.com/old", feed_time(24.5))

    response = authenticated_client.get("/api/articles/", params={"days_back": 1})
    assert response.status_code == 200
    assert [a["id"] for a in response.json()] == [recent.id]

    stats = ArticleCleanupService(db_session).get_cleanup_stats(days_to_keep=1)
    assert stats["articles_to_delete"] == 1


def test_migration_converts_berlin_times_to_utc(berlin_db_url, monkeypatch):
    url = make_url(berlin_db_url)
    monkeypatch.setattr(settings, "POSTGRES_HOST", url.host)
    monkeypatch.setattr(settings, "POSTGRES_PORT", url.port or 5432)
    monkeypatch.setattr(settings, "POSTGRES_USER", url.username)
    monkeypatch.setattr(settings, "POSTGRES_PASSWORD", url.password)
    monkeypatch.setattr(settings, "POSTGRES_DB", url.database)
    config = alembic_config()
    command.upgrade(config, BEFORE_PER_USER_LINKS)
    command.upgrade(config, BEFORE_CONVERSION)

    # As the app wrote them before: the feed's time with its timezone, in a
    # session that runs in the database's timezone. Both users follow the same
    # feed, so each has an own copy of its articles with the same links.
    old_app = create_engine(berlin_db_url)
    with Session(old_app) as db:
        # Plain SQL as well: the users table of that revision has no state yet.
        # User a is an operator, user b is deactivated.
        user_ids = [
            db.execute(
                text(
                    "INSERT INTO users (sub, email, is_active, is_operator, created_at)"
                    " VALUES (:sub, :email, :active, :operator, :now) RETURNING id"
                ),
                {
                    "sub": name,
                    "email": f"{name}@example.com",
                    "active": active,
                    "operator": operator,
                    "now": utcnow(),
                },
            ).scalar_one()
            for name, active, operator in [("a", True, True), ("b", False, False)]
        ]
        db.commit()
        # Plain SQL: the current model would send title_embedding as text, which
        # a pgvector column rejects
        insert = text(
            "INSERT INTO articles"
            " (user_id, title, link, published_date, created_at, updated_at)"
            " VALUES (:user_id, :title, :link, :published, :now, :now)"
        )
        now = utcnow()
        for user_id in user_ids:
            rows = [
                (str(index), f"https://example.com/{index}", expected)
                for index, (_, expected) in enumerate([SUMMER, WINTER])
            ]
            rows.append(("none", "https://example.com/n", None))
            for title, link, published in rows:
                db.execute(
                    insert,
                    {
                        "user_id": user_id,
                        "title": title,
                        "link": link,
                        # With its timezone, as the app sent it before
                        "published": published
                        and published.replace(tzinfo=ZoneInfo("UTC")),
                        "now": now,
                    },
                )
        db.commit()

    def stored() -> list[datetime | None]:
        with old_app.connect() as connection:
            return list(
                connection.execute(
                    text("SELECT published_date FROM articles ORDER BY user_id, link")
                ).scalars()
            )

    berlin_times = [
        datetime(2024, 6, 15, 14, 0),
        datetime(2025, 1, 15, 14, 0),
        None,
    ] * 2
    utc_times = [SUMMER[1], WINTER[1], None] * 2
    assert stored() == berlin_times

    def stored_users() -> list[tuple]:
        with old_app.connect() as connection:
            return [
                tuple(row)
                for row in connection.execute(
                    text("SELECT email, state, is_admin FROM users ORDER BY email")
                )
            ]

    users_at_head = [
        ("a@example.com", "active", True),
        ("b@example.com", "deactivated", False),
    ]

    command.upgrade(config, "head")
    assert stored() == utc_times
    assert stored_users() == users_at_head

    command.downgrade(config, BEFORE_CONVERSION)
    assert stored() == berlin_times

    command.upgrade(config, "head")
    assert stored() == utc_times
    assert stored_users() == users_at_head
    old_app.dispose()
