import os
import sys
from logging.config import fileConfig

from sqlalchemy import create_engine, pool
from sqlalchemy.types import UserDefinedType

from alembic import context

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import app.models  # noqa: F401  registers all models; without it autogenerate drops their tables
from app.core.config import settings
from app.core.database import Base

# this is the Alembic Config object
config = context.config

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    # Keep the loggers that exist already, e.g. the app's migration step
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# add your model's MetaData object here for 'autogenerate' support
target_metadata = Base.metadata

# With pgvector the migrations make articles.title_embedding a vector(1536) column
# with an ivfflat index; without it the column is TEXT. The model says Text for both,
# so the comparison skips exactly this column's type and this index.
EMBEDDING_TABLE = "articles"
EMBEDDING_COLUMN = "title_embedding"
EMBEDDING_INDEX = "idx_articles_title_embedding"


class PgVector(UserDefinedType):
    """Reflection-only stand-in for pgvector's type, so it is not an unknown type."""

    cache_ok = True

    def __init__(self, dimensions=None):
        self.dimensions = dimensions

    def get_col_spec(self, **kw):
        return f"vector({self.dimensions})" if self.dimensions else "vector"


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "index" and name == EMBEDDING_INDEX and compare_to is None:
        return False
    return True


def compare_type(
    context, inspected_column, metadata_column, inspected_type, metadata_type
):
    if (
        metadata_column.table.name == EMBEDDING_TABLE
        and metadata_column.name == EMBEDDING_COLUMN
    ):
        return False
    return None  # the default comparison for every other column


COMPARE_OPTIONS = {
    "include_object": include_object,
    "compare_type": compare_type,
    "compare_server_default": True,
}


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    context.configure(
        url=settings.DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **COMPARE_OPTIONS,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = create_engine(
        settings.DATABASE_URL,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        if connection.dialect.name == "postgresql":
            # Only for this connection: reflect pgvector's type instead of warning
            connection.dialect.ischema_names = {
                **connection.dialect.ischema_names,
                "vector": PgVector,
            }
        context.configure(
            connection=connection, target_metadata=target_metadata, **COMPARE_OPTIONS
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
