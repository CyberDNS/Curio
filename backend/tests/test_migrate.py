"""
Tests for the migration step that runs before the app, and for the app's startup.
"""

import logging
from logging.config import fileConfig
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, text

from app.core import migrate
from app.core.database import Base


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'curio.db'}")
    yield engine
    engine.dispose()


@pytest.fixture
def alembic_command(mocker):
    """The Alembic commands, recorded instead of run (the migrations need PostgreSQL)."""
    commands = MagicMock()
    mocker.patch.object(migrate.command, "stamp", commands.stamp)
    mocker.patch.object(migrate.command, "upgrade", commands.upgrade)
    return commands


def test_empty_database_is_upgraded_without_stamp(engine, alembic_command):
    config = object()
    migrate.migrate(engine, config)

    assert alembic_command.mock_calls == [call.upgrade(config, "head")]


def test_tables_without_revision_are_stamped_at_1_9_then_upgraded(
    engine, alembic_command
):
    Base.metadata.create_all(engine)
    config = object()

    migrate.migrate(engine, config)

    assert alembic_command.mock_calls == [
        call.stamp(config, migrate.V1_9_REVISION),
        call.upgrade(config, "head"),
    ]


def test_migrated_database_is_only_upgraded(engine, alembic_command):
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        connection.execute(
            text("INSERT INTO alembic_version VALUES (:rev)"),
            {"rev": migrate.V1_9_REVISION},
        )
    config = object()

    migrate.migrate(engine, config)

    assert alembic_command.mock_calls == [call.upgrade(config, "head")]


def test_some_tables_without_revision_stop_the_migration(engine, alembic_command):
    metadata = MetaData()
    Table("users", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)

    with pytest.raises(migrate.MigrationError, match="articles"):
        migrate.migrate(engine, object())

    assert alembic_command.mock_calls == []


def test_main_fails_when_the_migration_fails(mocker):
    mocker.patch.object(migrate, "migrate", side_effect=RuntimeError("no database"))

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


@pytest.mark.usefixtures("restore_logging")
def test_main_shows_the_error_after_alembic_configured_logging(mocker, capsys):
    def failing_upgrade(config, revision):
        # What alembic/env.py does before the migrations run
        fileConfig(str(migrate.BACKEND_DIR / "alembic.ini"))
        raise RuntimeError("lock timeout in a migration")

    mocker.patch.object(migrate, "needs_stamp", return_value=False)
    mocker.patch.object(migrate.command, "upgrade", side_effect=failing_upgrade)
    mocker.patch("app.core.database.engine", MagicMock())

    assert migrate.main() == 1

    err = capsys.readouterr().err
    assert "Database migration failed" in err
    assert "lock timeout in a migration" in err


def test_1_9_revision_is_an_ancestor_of_the_single_head():
    scripts = ScriptDirectory.from_config(migrate.alembic_config())

    heads = scripts.get_heads()
    assert len(heads) == 1
    ancestors = {rev.revision for rev in scripts.walk_revisions("base", heads[0])}
    assert migrate.V1_9_REVISION in ancestors


async def test_startup_does_not_create_tables(mocker):
    from app import main

    create_all = mocker.patch.object(Base.metadata, "create_all")
    mocker.patch.object(main, "scheduler")
    mocker.patch("app.api.endpoints.auth.preload_provider_metadata", new=AsyncMock())

    async with main.lifespan(FastAPI()):
        pass

    create_all.assert_not_called()
