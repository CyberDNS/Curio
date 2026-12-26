"""Bring the database to the latest migration; both images run this before the app.

    python -m app.core.migrate

Up to 1.9 the app also created missing tables itself on startup, so a database can
hold the app's tables without Alembic knowing about them. Such a database is marked
as being at the 1.9 revision first and then upgraded like any other.
"""

import logging
import sys
import traceback
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, inspect
from sqlalchemy.engine import Connection

from alembic import command

logger = logging.getLogger("app.migrate")

BACKEND_DIR = Path(__file__).resolve().parents[2]

# The head revision of 1.9 and the tables its models created
V1_9_REVISION = "f6744f212bbe"
V1_9_TABLES = frozenset(
    {
        "users",
        "categories",
        "feeds",
        "user_settings",
        "articles",
        "newspapers",
        "tags",
        "saved_articles",
        "saved_article_tags",
    }
)


class MigrationError(RuntimeError):
    pass


def alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def needs_stamp(connection: Connection) -> bool:
    """True for a database with the app's tables but without a migration revision."""
    if MigrationContext.configure(connection).get_current_revision() is not None:
        return False
    tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
    found = tables & V1_9_TABLES
    if not found:
        return False
    if found != V1_9_TABLES:
        missing = ", ".join(sorted(V1_9_TABLES - found))
        raise MigrationError(
            "The database has some of Curio's tables but no migration revision, "
            f"and these tables are missing: {missing}. Not upgrading it automatically."
        )
    return True


def migrate(engine: Engine, config: Config | None = None) -> None:
    config = config or alembic_config()
    with engine.connect() as connection:
        stamp = needs_stamp(connection)
    if stamp:
        logger.info(
            "Tables without migration revision found; marking them as %s",
            V1_9_REVISION,
        )
        command.stamp(config, V1_9_REVISION)
    command.upgrade(config, "head")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    from app.core.database import engine

    try:
        migrate(engine)
    except Exception:
        # Straight to stderr: Alembic reconfigures logging while it runs
        print("Database migration failed; not starting the app", file=sys.stderr)
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
