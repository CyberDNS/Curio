"""The database: one SQLite file in the data folder.

SQLite allows one writer at a time. Curio rates and fetches several articles at
once while people read, so every connection is set up for that:

- Write-ahead logging: readers never wait for the writer, nor the writer for them.
- A busy timeout: a writer waits for the one before it instead of failing.
- No transaction for reads: each read sees the latest committed data, as with
  PostgreSQL's default isolation, and holds nothing while the app awaits a
  website or the AI.
- A transaction starts with the first write, as ``BEGIN IMMEDIATE``. It takes the
  write lock at once, waiting with the busy timeout. A deferred transaction that
  read before it writes would fail at once with "database is locked" when another
  writer committed in between; the busy timeout does not help there.
- Foreign keys are enforced.

The write lock is held from the first write to the commit, so a session must
commit before it awaits something slow.
"""

import logging
import sqlite3
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings

logger = logging.getLogger(__name__)

# The database file in the data folder
DATABASE_FILE = "curio.db"

# How long a writer waits for the one before it, in seconds
BUSY_TIMEOUT_SECONDS = 30

# Statements that only read; everything else starts a write transaction first
_READ_PREFIXES = ("SELECT", "PRAGMA", "EXPLAIN")


def _is_read(statement: str) -> bool:
    return statement.lstrip().upper().startswith(_READ_PREFIXES)


def database_path() -> Path:
    return Path(settings.DATA_DIR) / DATABASE_FILE


def database_url(path: Path | str) -> str:
    return f"sqlite:///{path}"


def configure_sqlite_connection(
    dbapi_connection: sqlite3.Connection, foreign_keys: bool = True
) -> None:
    """Settings every connection needs; see the module's description."""
    # The driver starts no transactions of its own; the engine's events do
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_SECONDS * 1000}")
        cursor.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
        journal_mode = cursor.execute("PRAGMA journal_mode").fetchone()[0]
        if journal_mode.lower() not in ("wal", "memory"):
            cursor.execute("PRAGMA journal_mode = WAL")
        # Safe with write-ahead logging; a power cut loses at most the last commits
        cursor.execute("PRAGMA synchronous = NORMAL")
    finally:
        cursor.close()


def install_sqlite_transactions(engine: Engine, foreign_keys: bool = True) -> Engine:
    """Set up an SQLite engine's connections and transactions as described above."""

    @event.listens_for(engine, "connect")
    def on_connect(dbapi_connection, connection_record):
        configure_sqlite_connection(dbapi_connection, foreign_keys=foreign_keys)

    @event.listens_for(engine, "begin")
    def on_begin(connection):
        # Nothing yet: reads run without a transaction, the first write starts one
        pass

    @event.listens_for(engine, "before_cursor_execute")
    def before_execute(connection, cursor, statement, parameters, context, many):
        dbapi_connection = connection.connection.dbapi_connection
        if dbapi_connection.in_transaction or _is_read(statement):
            return
        dbapi_connection.execute("BEGIN IMMEDIATE")

    return engine


def create_db_engine(url: str, foreign_keys: bool = True, **kwargs) -> Engine:
    """An engine for an SQLite file, set up as described above.

    Stored times are UTC without a timezone (see app.core.clock).
    """
    connect_args = {"check_same_thread": False, "timeout": BUSY_TIMEOUT_SECONDS}
    connect_args.update(kwargs.pop("connect_args", {}))
    if "poolclass" not in kwargs:
        # FastAPI runs sync dependencies and routes in its threadpool (40 workers
        # by default). Keep more connections than workers: otherwise a page-load
        # burst (one saved-article check per card) fills the pool, the next
        # checkout blocks the event loop, and the requests holding the connections
        # can never finish to release them.
        kwargs.setdefault("pool_size", 10)
        kwargs.setdefault("max_overflow", 40)
    engine = create_engine(url, connect_args=connect_args, **kwargs)
    return install_sqlite_transactions(engine, foreign_keys=foreign_keys)


def migration_engine(path: Path | str) -> Engine:
    """An engine for migrating or filling a database file: foreign keys are off,
    so that copying a table to change it leaves the rows pointing at it alone.
    The migration checks them at its end."""
    return create_db_engine(database_url(path), foreign_keys=False, poolclass=NullPool)


def ensure_data_dir() -> None:
    Path(settings.DATA_DIR).mkdir(parents=True, exist_ok=True)


engine = create_db_engine(database_url(database_path()))
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
