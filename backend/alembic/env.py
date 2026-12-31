import os
import sys
from logging.config import fileConfig

from sqlalchemy import pool, text

from alembic import context

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import app.models  # noqa: F401  registers all models; without it autogenerate drops their tables
from app.core.database import Base, create_db_engine, database_path, database_url

# this is the Alembic Config object
config = context.config

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    # Keep the loggers that exist already, e.g. the app's migration step
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# add your model's MetaData object here for 'autogenerate' support
target_metadata = Base.metadata

COMPARE_OPTIONS = {
    "compare_server_default": True,
    # SQLite cannot change a column in place: Alembic copies the table instead
    "render_as_batch": True,
}


def migration_url() -> str:
    """The database to migrate: given by the caller, else the app's file."""
    return config.get_main_option("sqlalchemy.url") or database_url(database_path())


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=migration_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **COMPARE_OPTIONS,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    Foreign keys are off while migrating: copying a table to change it would
    otherwise delete or change the rows that point at it. They are checked
    once all migrations ran.
    """
    connectable = config.attributes.get("connection")
    if connectable is not None:
        run_with(connectable)
        return

    engine = create_db_engine(
        migration_url(), foreign_keys=False, poolclass=pool.NullPool
    )
    try:
        with engine.connect() as connection:
            run_with(connection)
    finally:
        engine.dispose()


def run_with(connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, **COMPARE_OPTIONS
    )
    with context.begin_transaction():
        context.run_migrations()
        problems = connection.execute(text("PRAGMA foreign_key_check")).fetchall()
        if problems:
            tables = sorted({row[0] for row in problems})
            raise RuntimeError(
                "The migration left rows that point at missing rows in: "
                + ", ".join(tables)
            )


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
