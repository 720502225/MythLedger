"""Async engine/session management with MySQL 8.4 and SQLite WAL parity."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings, get_settings
from app.memory.models import Base

logger = logging.getLogger(__name__)


class Database:
    """Owns the async engine and session factory for one database URL."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        url = make_url(database_url)
        self._url = url
        self.backend = "mysql" if url.get_backend_name().startswith("mysql") else "sqlite"
        self._is_memory = self.backend == "sqlite" and (
            url.database in (None, "", ":memory:") or ":memory:" in database_url
        )

        if self.backend == "sqlite":
            self._prepare_sqlite_directory(url)
            self.engine: AsyncEngine = create_async_engine(
                database_url,
                echo=False,
                future=True,
            )
            self._install_sqlite_pragmas()
        else:
            # Bounded pool suited to the docker MySQL container (max 50 conns).
            self.engine = create_async_engine(
                database_url,
                echo=False,
                future=True,
                pool_pre_ping=True,
                pool_size=5,
                max_overflow=5,
                pool_recycle=1800,
                pool_timeout=30,
            )

        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _prepare_sqlite_directory(url) -> None:
        database = url.database
        if not database or database == ":memory:":
            return
        path = Path(database).expanduser()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - defensive
            logger.warning("Could not create sqlite directory %s: %s", path.parent, exc)

    def _install_sqlite_pragmas(self) -> None:
        """Enable WAL, foreign keys and a busy timeout on every connection."""

        sync_engine = self.engine.sync_engine

        @event.listens_for(sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, connection_record):  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
                if not self._is_memory:
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA synchronous=NORMAL")
            except Exception:  # pragma: no cover - old sqlite builds
                logger.debug("SQLite pragma setup skipped", exc_info=True)
            finally:
                cursor.close()

    # --------------------------------------------------------------- lifecycle
    async def init(self) -> None:
        """Create all tables (idempotent) and verify connectivity."""

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def ping(self) -> bool:
        """Return True when a trivial query succeeds."""

        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            logger.warning("Database ping failed", exc_info=True)
            return False

    async def dispose(self) -> None:
        await self.engine.dispose()

    async def close(self) -> None:
        await self.dispose()

    # ---------------------------------------------------------------- sessions
    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield an AsyncSession; roll back on error, caller commits explicitly."""

        async with self.session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    @property
    def is_sqlite(self) -> bool:
        return self.backend == "sqlite"

    @property
    def is_mysql(self) -> bool:
        return self.backend == "mysql"

    def __repr__(self) -> str:
        return f"<Database backend={self.backend!r} url={self._redacted_url()!r}>"

    def _redacted_url(self) -> str:
        try:
            return self._url.render_as_string(hide_password=True)
        except Exception:  # pragma: no cover
            return self.backend


# Optional process-wide helper used by ``app.main`` / tests.
_database: Database | None = None


def make_database(settings: Settings | None = None) -> Database:
    """Build (but do not initialise) a Database from settings."""

    cfg = settings or get_settings()
    return Database(cfg.effective_database_url)


async def get_database(settings: Settings | None = None) -> Database:
    """Return a lazily initialised process-wide Database."""

    global _database
    if _database is None:
        _database = make_database(settings)
        await _database.init()
    return _database


async def reset_database() -> None:
    """Test helper: dispose and forget the process-wide Database."""

    global _database
    if _database is not None:
        await _database.dispose()
        _database = None


__all__ = ["Database", "get_database", "make_database", "reset_database"]
