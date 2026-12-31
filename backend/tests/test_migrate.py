"""
Tests for the step that prepares the database before the app, and for the app's startup.
"""

import logging
import shutil
from logging.config import fileConfig
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import inspect, text

from app.core import migrate, postgres_copy
from app.core.config import settings
from app.core.database import Base, create_db_engine, database_url

BASELINE = postgres_copy.SQLITE_BASELINE_REVISION


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", str(folder))
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(
        postgres_copy.LegacySettings, "model_config", {"env_file": None}
    )
    return folder


@pytest.fixture
def unmapped(mocker):
    return mocker.patch.object(migrate, "data_dir_unmapped", return_value=False)


def open_file(path: Path):
    return create_db_engine(database_url(path))


def revision_of(path: Path) -> str:
    engine = open_file(path)
    try:
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar()
    finally:
        engine.dispose()


def head() -> str:
    return ScriptDirectory.from_config(migrate.alembic_config()).get_current_head()


@pytest.mark.usefixtures("unmapped")
def test_fresh_start_creates_the_database_file_from_the_migrations(data_dir):
    assert migrate.main() == 0

    path = data_dir / "curio.db"
    assert path.exists()
    assert revision_of(path) == head()
    engine = open_file(path)
    try:
        tables = set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
    finally:
        engine.dispose()
    assert tables == set(Base.metadata.tables) | {"alembic_version"}
    assert mode == "wal"


@pytest.mark.usefixtures("unmapped")
def test_the_migrations_create_what_the_models_describe(data_dir):
    """The models and the migrations agree; a changed model needs a migration."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    assert migrate.main() == 0
    engine = open_file(data_dir / "curio.db")
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"compare_server_default": True}
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()


@pytest.mark.usefixtures("unmapped")
def test_restart_keeps_the_data(data_dir):
    assert migrate.main() == 0
    engine = open_file(data_dir / "curio.db")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (sub, email, state) VALUES ('s', 'a@b.c', 'active')"
            )
        )
    engine.dispose()

    assert migrate.main() == 0

    engine = open_file(data_dir / "curio.db")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT email FROM users")).scalars().all() == [
            "a@b.c"
        ]
    engine.dispose()


LATER_MIGRATION = '''"""A later migration, written for SQLite"""
from alembic import op
import sqlalchemy as sa

revision = "later0000001"
down_revision = "{down}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("nickname", sa.String(), nullable=True))
        batch_op.alter_column("name", existing_type=sa.String(), nullable=True)
    op.execute("UPDATE users SET nickname = 'n-' || email")


def downgrade() -> None:
    pass
'''


@pytest.mark.usefixtures("unmapped")
def test_an_update_runs_later_migrations_on_the_file(data_dir, tmp_path, mocker):
    assert migrate.main() == 0
    engine = open_file(data_dir / "curio.db")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (sub, email, state) VALUES ('s', 'a@b.c', 'active')"
            )
        )
        user_id = connection.execute(text("SELECT id FROM users")).scalar()
        connection.execute(
            text(
                "INSERT INTO feeds (user_id, url, source_type, is_subscribed, "
                "load_full_text, is_personal, subscribed_before_personal) "
                "VALUES (:u, 'https://x.test/feed', 'rss', 0, 1, 0, 0)"
            ),
            {"u": user_id},
        )
    engine.dispose()

    # The next image brings a migration that copies the users table
    scripts = tmp_path / "alembic"
    shutil.copytree(migrate.BACKEND_DIR / "alembic", scripts)
    (scripts / "versions" / "29990101_0000-later0000001_later.py").write_text(
        LATER_MIGRATION.format(down=head())
    )
    config = migrate.alembic_config()
    config.set_main_option("script_location", str(scripts))
    mocker.patch.object(migrate, "alembic_config", return_value=config)

    assert migrate.main() == 0

    engine = open_file(data_dir / "curio.db")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT nickname FROM users")).scalar() == (
            "n-a@b.c"
        )
        # The feed pointing at the copied table is still there
        assert connection.execute(text("SELECT count(*) FROM feeds")).scalar() == 1
        version = connection.execute(text("SELECT version_num FROM alembic_version"))
        assert version.scalar() == "later0000001"
    engine.dispose()


def test_main_fails_when_the_migration_fails(data_dir, unmapped, mocker):
    mocker.patch.object(migrate, "migrate", side_effect=RuntimeError("broken file"))

    assert migrate.main() == 1


@pytest.fixture
def restore_logging():
    """fileConfig changes logging for the whole process; undo that afterwards."""
    root = logging.getLogger()
    root_state = (root.level, root.handlers[:])
    loggers = {
        name: (lg.disabled, lg.level, lg.handlers[:])
        for name, lg in logging.Logger.manager.loggerDict.items()
        if isinstance(lg, logging.Logger)
    }
    yield
    root.setLevel(root_state[0])
    root.handlers[:] = root_state[1]
    for name, (disabled, level, handlers) in loggers.items():
        lg = logging.getLogger(name)
        lg.disabled, lg.level, lg.handlers[:] = disabled, level, handlers


@pytest.mark.usefixtures("restore_logging", "unmapped")
def test_main_shows_the_error_after_alembic_configured_logging(
    data_dir, mocker, capsys
):
    def failing_upgrade(config, revision):
        # What alembic/env.py does before the migrations run
        fileConfig(str(migrate.BACKEND_DIR / "alembic.ini"))
        raise RuntimeError("disk I/O error in a migration")

    mocker.patch.object(migrate.command, "upgrade", side_effect=failing_upgrade)

    assert migrate.main() == 1

    err = capsys.readouterr().err
    assert "Preparing the database failed" in err
    assert "disk I/O error in a migration" in err


@pytest.mark.usefixtures("restore_logging", "unmapped")
def test_the_log_still_reports_after_alembic_configured_logging(data_dir):
    """The copy's row counts are logged after the first migration has run."""
    assert migrate.main() == 0

    assert logging.getLogger("app.migrate").isEnabledFor(logging.INFO)


# --- PostgreSQL settings of 1.x ------------------------------------------------


@pytest.mark.usefixtures("unmapped")
def test_postgres_settings_without_a_file_copy_before_the_migration(
    data_dir, monkeypatch, mocker
):
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
    copy = mocker.patch.object(postgres_copy, "copy_from_postgres")

    assert migrate.main() == 0

    copy.assert_called_once()
    legacy, target, _config = copy.call_args.args
    assert legacy.POSTGRES_PASSWORD == "secret"
    assert target == data_dir / "curio.db"


@pytest.mark.usefixtures("unmapped")
def test_a_failed_copy_stops_the_start_without_a_file(
    data_dir, monkeypatch, mocker, capsys
):
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
    mocker.patch.object(
        postgres_copy,
        "copy_from_postgres",
        side_effect=postgres_copy.CopyError("Cannot connect to PostgreSQL"),
    )

    assert migrate.main() == 1

    assert not (data_dir / "curio.db").exists()
    err = capsys.readouterr().err
    assert "not starting the app" in err
    assert "Cannot connect to PostgreSQL" in err
    assert "secret" not in err


@pytest.mark.usefixtures("unmapped")
def test_with_a_file_the_postgres_settings_are_ignored(data_dir, monkeypatch, mocker):
    assert migrate.main() == 0
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
    copy = mocker.patch.object(postgres_copy, "copy_from_postgres")
    note = mocker.spy(migrate.logger, "info")

    assert migrate.main() == 0

    copy.assert_not_called()
    note.assert_any_call(postgres_copy.SETTINGS_UNUSED_NOTE)
    assert "PostgreSQL container can be removed" in postgres_copy.SETTINGS_UNUSED_NOTE


def test_an_unmapped_data_folder_is_warned_about(data_dir, unmapped, caplog):
    unmapped.return_value = True

    with caplog.at_level(logging.INFO, logger="app.migrate"):
        assert migrate.main() == 0

    assert "lost with the" in caplog.text


def test_an_unmapped_data_folder_is_warned_about_before_a_copy(
    data_dir, unmapped, monkeypatch, mocker, caplog
):
    unmapped.return_value = True
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
    order = []
    mocker.patch.object(
        postgres_copy,
        "log_unmapped_before_copy",
        side_effect=lambda: order.append("warned"),
    )
    mocker.patch.object(
        postgres_copy,
        "copy_from_postgres",
        side_effect=lambda *a: order.append("copied"),
    )

    assert migrate.main() == 0

    assert order == ["warned", "copied"]


def test_the_baseline_is_the_root_of_the_single_head():
    scripts = ScriptDirectory.from_config(migrate.alembic_config())

    heads = scripts.get_heads()
    assert len(heads) == 1
    revisions = list(scripts.walk_revisions("base", heads[0]))
    assert revisions[-1].revision == BASELINE
    assert revisions[-1].down_revision is None


async def test_startup_does_not_create_tables(mocker):
    from app import main

    create_all = mocker.patch.object(Base.metadata, "create_all")
    mocker.patch.object(main, "scheduler")
    mocker.patch("app.api.endpoints.auth.preload_provider_metadata", new=AsyncMock())

    async with main.lifespan(FastAPI()):
        pass

    create_all.assert_not_called()
