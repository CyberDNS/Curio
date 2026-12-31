"""Moving from Curio 1.x: copy the PostgreSQL data into the database file.

Curio 1.x kept its data in PostgreSQL. When Curio starts with the PostgreSQL
settings of 1.x (POSTGRES_PASSWORD set) and there is no database file yet, this
copies every table into a new file before the app opens.

- PostgreSQL is only read, in one read-only transaction, so the copy is one
  consistent state and the last 1.x image can start again on it as before.
- The copy is written to a temporary file next to the database file and renamed
  into place only after the row counts of every table match. A failed or
  interrupted copy leaves no database file, and the app does not start.
- Only the schema of the last 1.x release is copied; an older database has to be
  updated by starting that release once.

This is the only PostgreSQL code of Curio; it can go in a later version.
"""

import logging
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from alembic.config import Config
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import (
    JSON,
    URL,
    Column,
    Connection,
    MetaData,
    Table,
    Text,
    create_engine,
    insert,
    inspect,
    text,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.clock import to_naive_utc
from app.core.data_dir import UNMAPPED_WARNING
from app.core.database import migration_engine

logger = logging.getLogger("app.migrate")

# The PostgreSQL schema of the last 1.x release, the only one that is copied
LAST_1X_REVISION = "a7c3e5f9b1d2"
# Every earlier revision of 1.x: such a database is updated by 1.x first
EARLIER_1X_REVISIONS = frozenset(
    {
        "initial_schema",
        "add_tags_and_newspapers",
        "425f1b0ff751",
        "702e5406f54f",
        "739f10864c56",
        "3fa2ef5c5685",
        "38d5c1251330",
        "a78d6171b2f2",
        "6571de73a026",
        "fac1576058b2",
        "967986b3e76b",
        "d336a1a03551",
        "3bda1b05f6bf",
        "f6744f212bbe",
        "b7d2e4a91c03",
        "b7e2c4d91a3f",
        "c3a8f1d5e2b7",
        "c4a8e1f2b9d5",
        "d5b9e3a7c1f4",
        "d5b9f2a3c7e1",
        "e6c1a9d4b2f8",
        "f7d2b8e4a3c9",
        "a8c3e5f1d2b6",
        "a8e3c5d7f1b2",
        "a8e3c5f1d7b2",
        "b9d4f6a2c8e3",
        "b9d4f6a2e3c7",
        "c1e7a9b3d5f2",
        "c4e7a9b1d3f5",
        "d5f8b2c4e6a1",
        "e2a6c8d4f1b3",
        "e6a9c3d5f7b2",
        "f3b7d1a9c5e2",
        "a4c8e2f6b9d1",
    }
)
# The SQLite revision whose schema matches LAST_1X_REVISION
SQLITE_BASELINE_REVISION = "0a1b2c3d4e5f"

# Tables of the SQLite database that hold no data of their own
SKIPPED_TABLES = frozenset({"alembic_version"})

BATCH_ROWS = 500

LAST_1X_IMAGE = "ghcr.io/cyberdns/curio:1"

SETTINGS_UNUSED_NOTE = (
    "The PostgreSQL settings (POSTGRES_*) are not used: Curio keeps its data in "
    "the database file. They and the PostgreSQL container can be removed. Keep "
    "the PostgreSQL data only while you may want to go back to Curio 1.x."
)


class CopyError(RuntimeError):
    """The copy cannot be made; the message says why and what to do."""


class LegacySettings(BaseSettings):
    """The database settings of Curio 1.x, read only for the copy."""

    POSTGRES_USER: str = "curio"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "curio"

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=True, extra="ignore"
    )

    @property
    def url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        )

    @property
    def where(self) -> str:
        """The database for messages, without the password."""
        return f"'{self.POSTGRES_DB}' at {self.POSTGRES_HOST}:{self.POSTGRES_PORT}"


def legacy_settings() -> LegacySettings | None:
    """The PostgreSQL settings of 1.x, when they are there (a password is set)."""
    legacy = LegacySettings()
    return legacy if legacy.POSTGRES_PASSWORD else None


def log_unmapped_before_copy() -> None:
    line = "!" * 78
    logger.warning(line)
    logger.warning(UNMAPPED_WARNING)
    logger.warning(
        "Curio is about to copy the data of Curio 1.x from PostgreSQL into this "
        "folder. PostgreSQL stays unchanged, but everything done in Curio from "
        "now on is lost with the next update unless /app/data is mapped. Stop "
        "the container, map /app/data and start it again."
    )
    logger.warning(line)


def copy_from_postgres(
    legacy: LegacySettings, target: Path, config: Config
) -> dict[str, int]:
    """Copy the 1.x data into a new database file at ``target``.

    Returns the rows of every table. Raises CopyError (or the error that stopped
    the copy) and leaves no file behind when the copy did not succeed.
    """
    temporary = target.with_name(target.name + ".copying")
    _remove(temporary)
    logger.info(
        "No database file yet, and the PostgreSQL settings of Curio 1.x are set: "
        "copying the data from PostgreSQL %s into %s. PostgreSQL is only read.",
        legacy.where,
        target.resolve(),
    )
    try:
        with _stop_cleanly():
            counts = _copy(legacy, temporary, config)
            _move_into_place(temporary, target)
    except BaseException:
        _remove(temporary)
        raise

    total = sum(counts.values())
    logger.info(
        "Copied %d rows from PostgreSQL into %s; every table has as many rows as "
        "in PostgreSQL.",
        total,
        target.resolve(),
    )
    logger.info(
        "PostgreSQL was not changed. To go back to Curio 1.x, start the 1.x image "
        "(%s) again; it uses the PostgreSQL data as it was before this copy, "
        "without what changes in 2.0 from now on.",
        LAST_1X_IMAGE,
    )
    logger.info(SETTINGS_UNUSED_NOTE)
    return counts


def _copy(legacy: LegacySettings, temporary: Path, config: Config) -> dict[str, int]:
    source_engine = create_engine(
        legacy.url,
        poolclass=NullPool,
        connect_args={
            "connect_timeout": 10,
            # Times as UTC; and nothing in this connection can write
            "options": "-c timezone=UTC -c default_transaction_read_only=on",
        },
    )
    target_engine = migration_engine(temporary)
    try:
        try:
            source = source_engine.connect().execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
        except SQLAlchemyError as error:
            raise CopyError(
                f"Cannot connect to PostgreSQL {legacy.where}: {_reason(error)}. "
                "To move the data of Curio 1.x, start the PostgreSQL container "
                "with Curio as before (see 'Moving from 1.x' in the README). For "
                "a new installation, remove the POSTGRES_* settings."
            ) from error
        with source:
            with source.begin():
                _check_schema(source, legacy)
                _upgrade(config, target_engine, SQLITE_BASELINE_REVISION)
                counts = _copy_tables(source, target_engine)
            # Migrations after 2.0 run on the copied data like on any other
            _upgrade(config, target_engine, "head")
        with target_engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        return counts
    finally:
        target_engine.dispose()
        source_engine.dispose()


def _reason(error: SQLAlchemyError) -> str:
    original = getattr(error, "orig", None) or error
    lines = str(original).strip().splitlines()
    return lines[0] if lines else type(original).__name__


def _check_schema(source: Connection, legacy: LegacySettings) -> None:
    tables = set(inspect(source).get_table_names())
    revision = None
    if "alembic_version" in tables:
        revision = source.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar()
    if revision == LAST_1X_REVISION:
        return
    if revision is None and not tables - {"alembic_version"}:
        raise CopyError(
            f"The PostgreSQL database {legacy.where} has no tables of Curio. "
            "If it is the database of your Curio 1.x, check the POSTGRES_* "
            "settings. For a new installation, remove the POSTGRES_* settings."
        )
    if revision is None or revision in EARLIER_1X_REVISIONS:
        raise CopyError(
            f"The PostgreSQL database {legacy.where} is from an older Curio 1.x "
            f"(schema {revision or 'without a version'}). Curio 2.0 copies only "
            f"the data of the last 1.x release. Start the 1.x image "
            f"({LAST_1X_IMAGE}) once, so it updates the database, then start "
            "Curio 2.0 again."
        )
    raise CopyError(
        f"The PostgreSQL database {legacy.where} has the unknown schema "
        f"{revision}, which is not one of Curio 1.x. Nothing was copied."
    )


def _upgrade(config: Config, engine, revision: str) -> None:
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        try:
            command.upgrade(config, revision)
        finally:
            config.attributes.pop("connection", None)


def _copy_tables(source: Connection, target_engine) -> dict[str, int]:
    """Copy every table in the order of its foreign keys and compare the rows."""
    target_tables = MetaData()
    target_tables.reflect(bind=target_engine)
    counts: dict[str, int] = {}
    with target_engine.begin() as target:
        for table in target_tables.sorted_tables:
            if table.name in SKIPPED_TABLES:
                continue
            counts[table.name] = _copy_table(source, target, table)
        problems = target.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if problems:
            names = ", ".join(sorted({row[0] for row in problems}))
            raise CopyError(
                "The copied data has rows that point at missing rows in: "
                f"{names}. Nothing was copied."
            )

    mismatches = []
    for name, copied in counts.items():
        expected = source.execute(text(f'SELECT count(*) FROM "{name}"')).scalar()
        logger.info("%s: %d rows in PostgreSQL, %d copied", name, expected, copied)
        if copied != expected:
            mismatches.append(f"{name} ({expected} in PostgreSQL, {copied} copied)")
    if mismatches:
        raise CopyError(
            "The rows do not match after the copy: "
            + ", ".join(mismatches)
            + ". Nothing was copied."
        )
    return counts


def _copy_table(source: Connection, target: Connection, table: Table) -> int:
    source_types = dict(
        source.execute(
            text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :name"
            ),
            {"name": table.name},
        ).all()
    )
    if not source_types:
        raise CopyError(
            f"The PostgreSQL database has no table {table.name}. Nothing was copied."
        )
    missing = [c.name for c in table.columns if c.name not in source_types]
    if missing:
        raise CopyError(
            f"The table {table.name} in PostgreSQL lacks the columns "
            f"{', '.join(missing)}. Nothing was copied."
        )

    names = [c.name for c in table.columns]
    # JSON, vectors (embeddings) and enumerations come as their text, which the
    # database file stores as it is: a vector's text is the JSON list the app reads
    as_text = {
        c.name
        for c in table.columns
        if isinstance(c.type, JSON)
        or source_types[c.name] in ("USER-DEFINED", "json", "jsonb", "ARRAY")
    }
    selected = ", ".join(
        f'"{name}"::text' if name in as_text else f'"{name}"' for name in names
    )
    order = ", ".join(f'"{c.name}"' for c in table.primary_key.columns) or "1"
    rows = source.execution_options(stream_results=True).exec_driver_sql(
        f'SELECT {selected} FROM "{table.name}" ORDER BY {order}'
    )
    destination = Table(
        table.name,
        MetaData(),
        *(Column(c.name, Text() if c.name in as_text else c.type) for c in table.c),
    )

    copied = 0
    for batch in rows.partitions(BATCH_ROWS):
        values = [
            {name: _value(value) for name, value in zip(names, row, strict=True)}
            for row in batch
        ]
        target.execute(insert(destination), values)
        copied += len(values)
    return copied


def _value(value):
    if isinstance(value, datetime):
        return to_naive_utc(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    return value


def _move_into_place(temporary: Path, target: Path) -> None:
    if target.exists():
        raise CopyError(f"{target} appeared during the copy. Nothing was copied.")
    with temporary.open("rb") as file:
        os.fsync(file.fileno())
    os.replace(temporary, target)
    directory = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _remove(path: Path) -> None:
    for candidate in (
        path,
        *(Path(f"{path}{s}") for s in ("-wal", "-shm", "-journal")),
    ):
        candidate.unlink(missing_ok=True)


@contextmanager
def _stop_cleanly() -> Iterator[None]:
    """A stop of the container ends the copy like an error, so its file is removed."""

    def stop(signum, frame):
        raise SystemExit(f"Stopped by signal {signum} during the copy")

    try:
        previous = signal.signal(signal.SIGTERM, stop)
    except ValueError:  # not the main thread
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)
