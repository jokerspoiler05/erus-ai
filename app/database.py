from __future__ import annotations
import logging
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from app.config import TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, DB_PATH

log = logging.getLogger("erus.db")

class Base(DeclarativeBase):
    pass

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker | None = None
_backend: str = "sqlite"

def _build_engine() -> AsyncEngine:
    global _backend
    if TURSO_DATABASE_URL and TURSO_AUTH_TOKEN:
        url = TURSO_DATABASE_URL.replace("libsql://", "sqlite+libsql://")
        _backend = "turso"
        log.info("DB backend: Turso")
        return create_async_engine(url, connect_args={"auth_token": TURSO_AUTH_TOKEN})
    
    _backend = "sqlite"
    log.info("DB backend: Local SQLite")
    return create_async_engine(f"sqlite+aiosqlite:///{DB_PATH}")

def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine

def get_session_factory() -> async_sessionmaker:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory

def backend_name() -> str:
    return _backend

async def init_db() -> None:
    from app import models
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
