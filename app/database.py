"""Database engine and session handling.

Works on serverless (Vercel): the engine is created lazily, tables are created on
first use, and Postgres connections are not pooled across invocations.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app import config

log = logging.getLogger("erus.db")

LOCAL_SQLITE_URL = "sqlite+aiosqlite:///./data/erus.db"


class Base(DeclarativeBase):
    pass


class DatabaseNotConfigured(RuntimeError):
    pass


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_initialized = False
_init_lock = asyncio.Lock()


def _normalize_url(raw: str) -> tuple[str, dict]:
    """Return (sqlalchemy_url, connect_args) for a user-supplied DATABASE_URL.

    Accepts the plain postgres:// / postgresql:// URLs that Neon, Supabase and
    Vercel Postgres hand out and converts them for asyncpg, which does not
    understand libpq's sslmode/channel_binding query parameters.
    """
    connect_args: dict = {}
    scheme, _, rest = raw.partition("://")
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    if scheme == "postgresql+asyncpg":
        parts = urlsplit(f"{scheme}://{rest}")
        query = dict(parse_qsl(parts.query))
        sslmode = query.pop("sslmode", None)
        query.pop("channel_binding", None)
        if sslmode and sslmode != "disable":
            connect_args["ssl"] = "require" if sslmode in ("require", "prefer", "allow") else True
        return urlunsplit(parts._replace(query=urlencode(query))), connect_args
    return f"{scheme}://{rest}", connect_args


def _build_engine() -> AsyncEngine:
    settings = config.settings
    raw = settings.database_url
    if not raw:
        if settings.on_vercel:
            # /tmp on Vercel is per-instance and wiped: jobs would silently vanish.
            raise DatabaseNotConfigured("DATABASE_URL must be set when running on Vercel")
        Path("data").mkdir(exist_ok=True)
        raw = LOCAL_SQLITE_URL
        log.warning("DATABASE_URL not set; using local SQLite at ./data/erus.db (development only)")

    url, connect_args = _normalize_url(raw)
    kwargs: dict = {"connect_args": connect_args, "pool_pre_ping": True}
    if url.startswith("postgresql"):
        # Serverless instances are frozen between requests; don't hold pooled connections.
        kwargs["poolclass"] = NullPool
    log.info("Database backend: %s", url.split("://", 1)[0])
    return create_async_engine(url, **kwargs)


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine


def backend_name() -> str:
    url = config.settings.database_url or LOCAL_SQLITE_URL
    return _normalize_url(url)[0].split("://", 1)[0]


async def init_db() -> None:
    """Create tables once per process. Safe to call on every request."""
    global _initialized
    if _initialized:
        return
    async with _init_lock:
        if _initialized:
            return
        from app import models  # noqa: F401  (registers tables)

        async with get_engine().begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_add_missing_columns)
        _initialized = True


def _add_missing_columns(sync_conn) -> None:
    """Minimal forward migration: add columns that are missing from tables that already exist."""
    from sqlalchemy import inspect, text

    inspector = inspect(sync_conn)
    for table in Base.metadata.sorted_tables:
        existing = {col["name"] for col in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            # Added as nullable so existing rows stay valid; the app always sets required fields.
            ddl_type = column.type.compile(dialect=sync_conn.dialect)
            log.info("Adding column %s.%s", table.name, column.name)
            sync_conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {ddl_type}'))


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session with tables guaranteed to exist."""
    global _session_factory
    await init_db()
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with _session_factory() as session:
        yield session


async def reset_for_tests() -> None:
    global _engine, _session_factory, _initialized
    if _engine is not None:
        await _engine.dispose()
    _engine, _session_factory, _initialized = None, None, False
