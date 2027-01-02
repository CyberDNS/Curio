"""Updating a Curio that already has readers: who gets the first steps.

The first steps add no table or column; where a reader is in them is a new
row in the per-user settings. So the update runs no new migration, and the
data an older version wrote is used as it is. These tests build a database
file with such data, run the step the image runs before the app, and check
what the readers see afterwards.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core import migrate, postgres_copy
from app.core.config import settings
from app.core.database import create_db_engine, database_url
from app.models.feed import Feed
from app.models.user import User
from app.services import first_steps

# Rows as the version before this one writes them: plain SQL, no models
OLDER_DATA = [
    "INSERT INTO users (id, sub, email, state) VALUES"
    " (1, 'reader', 'reader@example.com', 'active'),"
    " (2, 'empty', 'empty@example.com', 'active'),"
    " (3, 'paused', 'paused@example.com', 'active')",
    "INSERT INTO feeds (id, user_id, url, source_type, is_active) VALUES"
    " (1, 1, 'https://news.example/feed', 'rss', 1),"
    " (2, 3, 'https://quiet.example/feed', 'rss', 0)",
    "INSERT INTO articles (id, user_id, feed_id, title, link, summary) VALUES"
    " (1, 1, 1, 'Older article', 'https://news.example/1', 'Rated long ago')",
    "INSERT INTO user_settings (user_id, key, value) VALUES"
    " (1, 'llm_selection_prompt', 'Science'),"
    " (2, 'llm_selection_prompt', 'Football')",
]

TABLES = ["alembic_version", "users", "feeds", "articles", "user_settings"]


@pytest.fixture
def data_dir(tmp_path, monkeypatch, mocker):
    folder = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", str(folder))
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(
        postgres_copy.LegacySettings, "model_config", {"env_file": None}
    )
    mocker.patch.object(migrate, "data_dir_unmapped", return_value=False)
    return folder


def schema(engine) -> list[tuple]:
    """Every table and index as the database defines it."""
    with engine.connect() as connection:
        return [
            tuple(row)
            for row in connection.execute(
                text("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
            )
        ]


def rows(engine) -> dict[str, list]:
    with engine.connect() as connection:
        return {
            table: [
                tuple(row)
                for row in connection.execute(text(f"SELECT * FROM {table} ORDER BY 1"))
            ]
            for table in TABLES
        }


@pytest.fixture
def updated(data_dir):
    """A database of the version before, with readers, after the update ran."""
    assert migrate.main() == 0
    path = data_dir / "curio.db"
    engine = create_db_engine(database_url(path))
    with engine.begin() as connection:
        for statement in OLDER_DATA:
            connection.execute(text(statement))
    before = rows(engine)
    before_schema = schema(engine)
    engine.dispose()

    # The update: the image runs this before the new app starts
    assert migrate.main() == 0

    engine = create_db_engine(database_url(path))
    yield engine, before, before_schema
    engine.dispose()


def test_the_update_keeps_every_row(updated):
    engine, before, _ = updated
    assert rows(engine) == before


def test_the_update_keeps_the_schema_and_its_version(updated):
    """No table, no column and no migration: the schema is as before."""
    engine, before, before_schema = updated
    assert schema(engine) == before_schema
    assert rows(engine)["alembic_version"] == before["alembic_version"]
    assert before["alembic_version"]


def test_readers_with_sources_never_see_the_setup(updated):
    engine, before, _ = updated
    with sessionmaker(bind=engine)() as db:
        for reader_id in (1, 3):  # an inactive source is a source too
            reader = db.get(User, reader_id)
            assert first_steps.progress(db, reader).step == first_steps.NONE
    # Asking wrote nothing for them
    assert rows(engine) == before

    # Nor does a source they add now wait for a first newspaper; the app
    # asks after the new source is saved
    with sessionmaker(bind=engine)() as db:
        db.add(Feed(user_id=1, url="https://more.example/feed", source_type="rss"))
        db.commit()
        assert not first_steps.hold_back_fetch(db, 1, just_added=1)
        assert first_steps.get_state(db, 1) is None


def test_a_reader_without_sources_gets_the_setup_and_keeps_the_interests(updated):
    engine, _, _ = updated
    with sessionmaker(bind=engine)() as db:
        reader = db.get(User, 2)
        assert first_steps.progress(db, reader).step == first_steps.SETUP
        first_steps.set_state(db, 2, first_steps.SKIPPED)
        assert first_steps.progress(db, reader).step == first_steps.NONE

    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT key, value FROM user_settings WHERE user_id = 2 ORDER BY key")
        ).all() == [("first_steps", "skipped"), ("llm_selection_prompt", "Football")]
