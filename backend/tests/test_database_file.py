"""The database file: its connections, writers waiting for each other, and
deleting a user or a feed with the foreign keys enforced."""

import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.clock import utcnow
from app.core.database import Base, create_db_engine, database_url
from app.models.ai_usage import AIUsage
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.category import Category
from app.models.feed import Feed
from app.models.held_email import HeldEmail
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle, Tag
from app.models.settings import UserSettings
from app.models.source_preference_reset import SourcePreferenceReset
from app.models.user import User
from app.services.users import delete_user


@pytest.fixture
def engine(tmp_path):
    engine = create_db_engine(database_url(tmp_path / "curio.db"))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def sessions(engine):
    return sessionmaker(bind=engine, autoflush=False)


def test_connections_use_wal_a_busy_timeout_and_foreign_keys(engine):
    with engine.connect() as connection:
        pragma = connection.exec_driver_sql
        assert pragma("PRAGMA journal_mode").scalar() == "wal"
        assert pragma("PRAGMA foreign_keys").scalar() == 1
        assert pragma("PRAGMA busy_timeout").scalar() >= 10_000


def test_a_missing_user_is_refused(sessions):
    with sessions() as db:
        db.add(Feed(user_id=999, url="https://x.test/feed"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_reads_hold_no_transaction(sessions):
    """A session that only read keeps nothing open, e.g. while awaiting the AI."""
    with sessions() as db:
        db.query(User).all()
        connection = db.connection().connection.dbapi_connection
        assert not connection.in_transaction


def test_a_read_that_turns_into_a_write_after_another_write_succeeds(sessions):
    """The trap of deferred transactions: reading, another writer commits, then
    writing failed at once with "database is locked"."""
    with sessions() as setup:
        setup.add(User(email="a@x.test", sub="a"))
        setup.commit()

    with sessions() as reader, sessions() as other:
        user = reader.query(User).one()
        other.query(User).update({"name": "Other"})
        other.commit()

        user.name = "Reader"
        reader.commit()

    with sessions() as check:
        assert check.query(User).one().name == "Reader"


def test_a_writer_waits_for_the_one_before_it(sessions):
    with sessions() as setup:
        setup.add(User(email="a@x.test", sub="a"))
        setup.commit()
    holding = threading.Event()

    def slow_writer():
        with sessions() as db:
            db.query(User).update({"name": "First"})
            db.flush()
            holding.set()
            time.sleep(0.5)
            db.commit()

    thread = threading.Thread(target=slow_writer)
    thread.start()
    holding.wait(5)
    started = time.monotonic()
    with sessions() as db:
        db.query(User).update({"name": "Second"})
        db.commit()
    waited = time.monotonic() - started
    thread.join()

    assert waited >= 0.3
    with sessions() as check:
        assert check.query(User).one().name == "Second"


def test_times_are_stored_as_utc_without_a_timezone(sessions):
    with sessions() as db:
        db.add(User(email="a@x.test", sub="a", last_login=datetime(2026, 6, 1, 12)))
        db.commit()
    with sessions() as db:
        stored = db.execute(text("SELECT last_login FROM users")).scalar()
        loaded = db.query(User).one().last_login
    assert stored.startswith("2026-06-01 12:00:00")
    assert loaded == datetime(2026, 6, 1, 12)
    assert loaded.tzinfo is None
    assert abs(utcnow() - datetime.now(UTC).replace(tzinfo=None)).total_seconds() < 5


def make_reader(db, name: str) -> User:
    """A reader with something in every table that belongs to a user."""
    user = User(email=f"{name}@x.test", sub=name, name=name)
    db.add(user)
    db.flush()
    category = Category(user_id=user.id, name="Tech", slug=f"{name}-tech")
    feed = Feed(user_id=user.id, url=f"https://{name}.test/feed")
    db.add_all([category, feed])
    db.flush()
    lead = Article(
        user_id=user.id,
        feed_id=feed.id,
        category_id=category.id,
        title="Lead",
        link=f"https://{name}.test/1",
        summary="S",
    )
    db.add(lead)
    db.flush()
    member = Article(
        user_id=user.id,
        feed_id=feed.id,
        title="Member",
        link=f"https://{name}.test/2",
        duplicate_of_id=lead.id,
        update_of_id=lead.id,
    )
    db.add(member)
    db.flush()
    tag = Tag(user_id=user.id, name="later")
    saved = SavedArticle(user_id=user.id, article_id=lead.id)
    saved.tags.append(tag)
    db.add_all(
        [
            saved,
            ArticleOpen(user_id=user.id, article_id=lead.id, title="Lead"),
            Newspaper(user_id=user.id, date=date(2026, 6, 1), structure={}),
            UserSettings(user_id=user.id, key="llm_selection_prompt", value="x"),
            SourcePreferenceReset(user_id=user.id, feed_id=feed.id),
            AIUsage(user_id=user.id, day=date(2026, 6, 1), articles=1, tokens=2),
            HeldEmail(
                user_id=user.id,
                sender="news@x.test",
                message_key=f"{name}-1",
                raw=b"mail",
            ),
        ]
    )
    db.commit()
    return user


def rows_per_table(engine) -> dict[str, int]:
    with engine.connect() as connection:
        return {
            name: connection.execute(text(f'SELECT count(*) FROM "{name}"')).scalar()
            for name in inspect(connection).get_table_names()
        }


def test_deleting_a_user_removes_all_their_data_and_nothing_else(engine, sessions):
    with sessions() as db:
        gone = make_reader(db, "gone")
        make_reader(db, "stays")
        gone_id = gone.id
    before = rows_per_table(engine)

    with sessions() as db:
        delete_user(db, gone_id)

    after = rows_per_table(engine)
    for table, count in before.items():
        if count:
            # Exactly the deleted reader's half of every table is gone
            assert after[table] == count // 2, table
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_deleting_a_feed_keeps_its_articles(engine, sessions, mocker):
    from app.api.endpoints.feeds import delete_feed

    with sessions() as db:
        user = make_reader(db, "reader")
        user_id = user.id
    with sessions() as db:
        user = db.get(User, user_id)
        feed = db.query(Feed).one()
        delete_feed(feed.id, db=db, current_user=user)

    with sessions() as db:
        assert db.query(Feed).count() == 0
        assert db.query(SourcePreferenceReset).count() == 0
        assert {a.feed_id for a in db.query(Article)} == {None}
        assert db.query(Article).count() == 2
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_a_mapped_data_folder_is_a_mount_point(tmp_path):
    from app.core.data_dir import is_mapped

    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(
        "36 35 0:30 / / rw - overlay overlay rw\n"
        "41 36 8:1 /appdata/curio /app/data rw - ext4 /dev/sda1 rw\n"
        "42 36 8:1 /x /app/my\\040media rw - ext4 /dev/sda1 rw\n"
    )
    assert is_mapped(Path("/app/data"), mountinfo)
    assert is_mapped(Path("/app/my media"), mountinfo)
    assert not is_mapped(Path("/app/other"), mountinfo)


def test_only_the_container_data_folder_is_checked(tmp_path, monkeypatch):
    from app.core import data_dir
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    assert data_dir.data_dir_unmapped() is False

    monkeypatch.setattr(settings, "DATA_DIR", "/app/data")
    monkeypatch.setattr(data_dir, "is_mapped", lambda path: False)
    data_dir._data_dir_unmapped.cache_clear()
    try:
        assert data_dir.data_dir_unmapped() is True
    finally:
        data_dir._data_dir_unmapped.cache_clear()
