"""Prepare the database file; the image runs this before the app.

    python -m app.core.migrate

- Warns when the data folder is not mapped, so the database would be lost with
  the next update.
- Without a database file but with the PostgreSQL settings of Curio 1.x, copies
  the 1.x data into a new file first (app.core.postgres_copy). Without such
  settings, a new database is created.
- Brings the database to the latest migration.
"""

import logging
import sys
import traceback
from pathlib import Path

from alembic.config import Config
from sqlalchemy import Engine

from alembic import command
from app.core import postgres_copy
from app.core.data_dir import UNMAPPED_WARNING, data_dir_unmapped
from app.core.database import database_path, ensure_data_dir, migration_engine

logger = logging.getLogger("app.migrate")

BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def migrate(engine: Engine, config: Config | None = None) -> None:
    """Bring the engine's database to the latest migration."""
    config = config or alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        try:
            command.upgrade(config, "head")
        finally:
            config.attributes.pop("connection", None)


def prepare_database() -> None:
    """Everything before the app opens; raises when it must not start."""
    ensure_data_dir()
    unmapped = data_dir_unmapped()
    target = database_path()
    legacy = postgres_copy.legacy_settings()

    if target.exists():
        if unmapped:
            logger.warning(UNMAPPED_WARNING)
        if legacy is not None:
            logger.info(postgres_copy.SETTINGS_UNUSED_NOTE)
    elif legacy is not None:
        if unmapped:
            postgres_copy.log_unmapped_before_copy()
        postgres_copy.copy_from_postgres(legacy, target, alembic_config())
    else:
        if unmapped:
            logger.warning(UNMAPPED_WARNING)
        logger.info("Creating a new database in %s", target)

    engine = migration_engine(target)
    try:
        migrate(engine)
    finally:
        engine.dispose()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    # Alembic's logging config sets the root logger to WARN; these lines stay INFO
    logger.setLevel(logging.INFO)
    try:
        prepare_database()
    except Exception as error:
        # Straight to stderr: Alembic reconfigures logging while it runs
        print("Preparing the database failed; not starting the app", file=sys.stderr)
        if isinstance(error, postgres_copy.CopyError):
            print(str(error), file=sys.stderr)
        else:
            traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
