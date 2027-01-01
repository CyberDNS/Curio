"""Moving from Curio 1.x: copying a PostgreSQL database into the database file.

These tests need a PostgreSQL server whose user may create databases, given as
TEST_POSTGRES_URL (CI starts one, with pgvector); without it they are skipped.
The 1.x schema is made from the models, which matched the last 1.x migration.
"""

import json
import os
import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, make_url, select, text
from sqlalchemy.orm import Session

from app.core import migrate, postgres_copy
from app.core.config import settings
from app.core.database import Base, create_db_engine, database_url
from app.models.ai_usage import AIUsage
from app.models.article import Article
from app.models.article_open import ArticleOpen
from app.models.category import Category
from app.models.feed import Feed
from app.models.held_email import HeldEmail
from app.models.instance_setting import InstanceSetting
from app.models.newspaper import Newspaper
from app.models.saved_article import SavedArticle, Tag
from app.models.settings import UserSettings
from app.models.source_preference_reset import SourcePreferenceReset
from app.models.system_status import SystemStatus
from app.models.user import User

SERVER = os.environ.get("TEST_POSTGRES_URL")
needs_postgres = pytest.mark.skipif(
    not SERVER, reason="needs a PostgreSQL server in TEST_POSTGRES_URL"
)

EMBEDDING_DIMENSIONS = 4
EMBEDDING_COLUMNS = {("articles", "title_embedding"), ("article_opens", "embedding")}


@pytest.fixture
def no_env_file(monkeypatch):
    for name in ("POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(postgres_copy.LegacySettings.model_config, "env_file", None)


@pytest.fixture
def source(no_env_file):
    """A new, empty PostgreSQL database; yields its engine and settings."""
    server = make_url(SERVER)
    name = f"curio_copy_{uuid.uuid4().hex[:10]}"
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    engine = create_engine(server.set(database=name))
    legacy = postgres_copy.LegacySettings(
        POSTGRES_USER=server.username,
        POSTGRES_PASSWORD=server.password,
        POSTGRES_HOST=server.host,
        POSTGRES_PORT=server.port or 5432,
        POSTGRES_DB=name,
    )
    yield engine, legacy
    engine.dispose()
    with admin.connect() as connection:
        connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.dispose()


def make_1x_schema(engine, revision=postgres_copy.LAST_1X_REVISION) -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
        )
        connection.execute(
            text("INSERT INTO alembic_version VALUES (:r)"), {"r": revision}
        )


def embedding(i: int) -> str:
    return json.dumps([round(0.1 * i + d * 0.01, 4) for d in range(4)])


def fill(engine) -> None:
    """A small but realistic Curio: every table, odd text, stories, nulls."""
    now = datetime(2026, 12, 30, 21, 15, 7, 123456)
    with Session(engine) as db:
        db.add(SystemStatus(id=1, ai_last_success_at=now, storage_full_since=None))
        db.add(InstanceSetting(key="ai_daily_limit", value="40", updated_at=now))
        readers = []
        for n, name in enumerate(("Zoë", "O'Brien")):
            user = User(
                email=f"user{n}@example.org",
                sub=f"sub-{n}",
                name=name,
                state="active",
                is_admin=n == 0,
                ai_daily_limit=None if n == 0 else 25,
                newsletter_token=f"tok{n}" if n == 0 else None,
                created_at=now - timedelta(days=200),
                last_login=now,
            )
            db.add(user)
            db.flush()
            readers.append(user)
            category = Category(
                user_id=user.id,
                name="Wissenschaft & Technik",
                slug=f"science-{n}",
                description="Raumfahrt, «Batterien» 🔋",
                display_order=1,
            )
            deleted = Category(
                user_id=user.id,
                name="Old",
                slug=f"old-{n}",
                is_deleted=True,
                deleted_at=now,
            )
            db.add_all([category, deleted])
            feeds = [
                Feed(
                    user_id=user.id,
                    url=f"https://site{n}.example/feed.xml",
                    title="Site",
                    is_active=True,
                    is_subscribed=n == 1,
                    failing_since=now if n == 1 else None,
                    last_error="HTTP 503" if n == 1 else None,
                ),
                Feed(
                    user_id=user.id,
                    url=f"topic:{n}",
                    source_type="topic",
                    topic_words="Batterie Fabrik",
                    topic_language="de",
                    is_active=True,
                ),
            ]
            db.add_all(feeds)
            db.flush()
            articles = []
            for i in range(30):
                article = Article(
                    user_id=user.id,
                    feed_id=feeds[i % 2].id if i != 7 else None,
                    category_id=category.id if i % 3 else None,
                    title=f'Artikel {i}: "Quotes", \\ and \n newlines',
                    link=f"https://site{n}.example/a/{i}",
                    description="<p>HTML &amp; more</p>" * (i % 4),
                    content="x" * (i * 50),
                    author=None,
                    published_date=now - timedelta(hours=i),
                    image_urls=[f"/media/images/{n}-{i}.jpg"] if i % 2 else None,
                    summary=None if i % 10 == 9 else "Zusammenfassung",
                    llm_title="Titel",
                    relevance_score=i / 30,
                    adjusted_relevance_score=i / 31,
                    user_vote=-1 if i == 3 else 0,
                    is_read=i % 4 == 0,
                    is_shown=i % 2 == 0,
                    is_dismissed=i == 5,
                    is_duplicate=False,
                    title_embedding=embedding(i),
                    newspaper_appearances={"2026-12-30": "today"} if i < 5 else None,
                    paywalled=i == 11,
                    language="de",
                    subject_en=f"Subject {i % 6}",
                )
                db.add(article)
                db.flush()
                articles.append(article)
            # Stories and updates point at other articles, also at later ones
            articles[2].duplicate_of_id = articles[20].id
            articles[2].is_duplicate = True
            articles[4].update_of_id = articles[1].id
            tag = Tag(user_id=user.id, name="später")
            saved = SavedArticle(user_id=user.id, article_id=articles[1].id)
            saved.tags.append(tag)
            db.add_all(
                [
                    saved,
                    ArticleOpen(
                        user_id=user.id,
                        article_id=articles[0].id,
                        title="Opened",
                        source_name="Site",
                        embedding=embedding(0),
                    ),
                    ArticleOpen(
                        user_id=user.id, article_id=None, title="Deleted since"
                    ),
                    Newspaper(
                        user_id=user.id,
                        date=date(2026, 12, 30),
                        structure={"today": [articles[0].id], "categories": {}},
                    ),
                    UserSettings(
                        user_id=user.id,
                        key="llm_selection_prompt",
                        value="Ich mag Raumfahrt.",
                    ),
                    SourcePreferenceReset(user_id=user.id, feed_id=feeds[0].id),
                    AIUsage(
                        user_id=user.id,
                        day=date(2026, 12, 30),
                        articles=12,
                        tokens=2**40,
                    ),
                    HeldEmail(
                        user_id=user.id,
                        sender="news@letter.example",
                        sender_name="Letter",
                        subject="Ausgabe 1",
                        message_key=f"key-{n}",
                        raw=b"From: news\r\n\r\n\x00\xff binary",
                        received_at=now,
                    ),
                ]
            )
        db.commit()


def as_vectors(engine) -> None:
    """The embeddings as pgvector columns, as 1.x made them where it could."""
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        for table, column in EMBEDDING_COLUMNS:
            connection.exec_driver_sql(
                f"ALTER TABLE {table} ALTER COLUMN {column} "
                f"TYPE vector({EMBEDDING_DIMENSIONS}) USING {column}::vector"
            )


def has_pgvector(engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.exec_driver_sql(
                "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"
            ).scalar()
        )


def contents(engine, vector_columns: bool = False) -> dict[str, list[dict]]:
    """Every row of every table, as Python values."""
    result = {}
    with engine.connect() as connection:
        for table in Base.metadata.sorted_tables:
            columns = []
            for column in table.columns:
                if vector_columns and (table.name, column.name) in EMBEDDING_COLUMNS:
                    columns.append(text(f"{column.name}::text AS {column.name}"))
                else:
                    columns.append(column)
            order = list(table.primary_key.columns)
            rows = connection.execute(
                select(*columns).select_from(table).order_by(*order)
            )
            result[table.name] = [
                _normal(table.name, dict(row._mapping)) for row in rows
            ]
    return result


def _normal(table: str, row: dict) -> dict:
    for name, value in row.items():
        if (table, name) in EMBEDDING_COLUMNS and value is not None:
            row[name] = [round(v, 4) for v in json.loads(value)]
    return row


def without_seen_at(tables: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """The contents without the articles' seen times, which a migration fills."""
    return {
        name: [
            {k: v for k, v in row.items() if name != "articles" or k != "seen_at"}
            for row in rows
        ]
        for name, rows in tables.items()
    }


def copy_into(tmp_path, legacy) -> dict[str, int]:
    target = tmp_path / "data" / "curio.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    return postgres_copy.copy_from_postgres(legacy, target, migrate.alembic_config())


def leftover_files(tmp_path) -> list[str]:
    folder = tmp_path / "data"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@needs_postgres
@pytest.mark.parametrize("vectors", [False, True], ids=["text", "vector"])
def test_copy_has_every_row_and_field_of_postgres(tmp_path, source, vectors):
    engine, legacy = source
    make_1x_schema(engine)
    fill(engine)
    if vectors:
        if not has_pgvector(engine):
            pytest.skip("the PostgreSQL server has no pgvector")
        as_vectors(engine)
    before = contents(engine, vector_columns=vectors)

    counts = copy_into(tmp_path, legacy)

    target = tmp_path / "data" / "curio.db"
    copy = create_db_engine(database_url(target))
    try:
        copied = contents(copy)
        with copy.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            revision = connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).scalar()
    finally:
        copy.dispose()
    # A migration after 2.0 gives articles already seen, opened or dismissed
    # the time of their last change; every other field is copied as it is
    for row in copied["articles"]:
        dealt_with = row["is_shown"] or row["is_read"] or row["is_dismissed"]
        assert row["seen_at"] == (row["updated_at"] if dealt_with else None)
    assert any(row["seen_at"] for row in copied["articles"])
    assert without_seen_at(copied) == without_seen_at(before)
    assert counts == {name: len(rows) for name, rows in before.items()}
    assert counts["articles"] == 60
    assert revision == migrate_head()
    assert leftover_files(tmp_path) == ["curio.db"]
    # PostgreSQL is unchanged
    assert contents(engine, vector_columns=vectors) == before


def migrate_head() -> str:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(migrate.alembic_config()).get_current_head()


@needs_postgres
def test_a_copy_that_breaks_off_halfway_leaves_no_file(tmp_path, source, mocker):
    engine, legacy = source
    make_1x_schema(engine)
    fill(engine)
    real = postgres_copy._copy_table
    copied = []

    def copy_then_stop(source_connection, target, table):
        if table.name == "articles":
            real(source_connection, target, table)
            raise SystemExit("container stopped")
        copied.append(table.name)
        return real(source_connection, target, table)

    mocker.patch.object(postgres_copy, "_copy_table", side_effect=copy_then_stop)

    with pytest.raises(SystemExit):
        copy_into(tmp_path, legacy)

    assert copied
    assert leftover_files(tmp_path) == []


@needs_postgres
def test_a_count_that_differs_stops_the_copy(tmp_path, source, mocker):
    engine, legacy = source
    make_1x_schema(engine)
    fill(engine)
    real = postgres_copy._copy_table

    def lose_rows(source_connection, target, table):
        if table.name == "ai_usage":
            return 0
        return real(source_connection, target, table)

    mocker.patch.object(postgres_copy, "_copy_table", side_effect=lose_rows)

    with pytest.raises(postgres_copy.CopyError, match="ai_usage"):
        copy_into(tmp_path, legacy)

    assert leftover_files(tmp_path) == []


@needs_postgres
def test_an_older_schema_asks_to_update_with_1x_first(tmp_path, source):
    engine, legacy = source
    make_1x_schema(engine, revision="f3b7d1a9c5e2")

    with pytest.raises(postgres_copy.CopyError, match="older Curio 1.x") as error:
        copy_into(tmp_path, legacy)

    assert "ghcr.io/cyberdns/curio:1" in str(error.value)
    assert leftover_files(tmp_path) == []


@needs_postgres
def test_tables_without_a_version_count_as_older(tmp_path, source):
    engine, legacy = source
    Base.metadata.create_all(engine)

    with pytest.raises(postgres_copy.CopyError, match="older Curio 1.x"):
        copy_into(tmp_path, legacy)


@needs_postgres
def test_an_empty_postgres_is_not_copied(tmp_path, source):
    _engine, legacy = source

    with pytest.raises(postgres_copy.CopyError, match="no tables of Curio"):
        copy_into(tmp_path, legacy)

    assert leftover_files(tmp_path) == []


def test_an_unreachable_postgres_stops_the_start(tmp_path, no_env_file):
    legacy = postgres_copy.LegacySettings(
        POSTGRES_PASSWORD="not-shown", POSTGRES_HOST="127.0.0.1", POSTGRES_PORT=9
    )

    with pytest.raises(postgres_copy.CopyError, match="Cannot connect") as error:
        copy_into(tmp_path, legacy)

    assert "not-shown" not in str(error.value)
    assert leftover_files(tmp_path) == []


@needs_postgres
def test_a_second_start_uses_the_copy(tmp_path, source, monkeypatch, mocker):
    engine, legacy = source
    make_1x_schema(engine)
    fill(engine)
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path / "data"))
    mocker.patch.object(migrate, "data_dir_unmapped", return_value=False)
    for name, value in legacy.model_dump().items():
        monkeypatch.setenv(name, str(value))

    assert migrate.main() == 0
    target = tmp_path / "data" / "curio.db"
    copied = create_db_engine(database_url(target))
    with copied.begin() as connection:
        connection.exec_driver_sql("UPDATE users SET name = 'Changed in 2.0'")
    copied.dispose()

    copy = mocker.spy(postgres_copy, "copy_from_postgres")
    assert migrate.main() == 0

    copy.assert_not_called()
    copied = create_db_engine(database_url(target))
    with copied.connect() as connection:
        names = connection.exec_driver_sql("SELECT DISTINCT name FROM users").all()
        articles = connection.exec_driver_sql("SELECT count(*) FROM articles").scalar()
    copied.dispose()
    assert names == [("Changed in 2.0",)]
    assert articles == 60
