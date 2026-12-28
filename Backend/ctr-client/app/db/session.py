"SQLAlchemy 异步会话工厂与 FastAPI 会话依赖（惰性初始化）。"

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import partial

import asyncpg
from campusqa_platform.db import DatabaseUnavailable, normalize_database_url
from fastapi import Request
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_SESSION_FACTORY_STATE_KEY = "model_route_session_factory"
_ENGINE_STATE_KEY = "model_route_engine"
_DB_TIMEOUT_SECONDS = 5.0


async def _connect(database_url: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(
            database_url,
            timeout=_DB_TIMEOUT_SECONDS,
            command_timeout=_DB_TIMEOUT_SECONDS,
            server_settings={"search_path": "public, pg_temp"},
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
        raise DatabaseUnavailable("Model route database unavailable") from None


def create_session_factory(
    database_url: str | None = None,
) -> async_sessionmaker[AsyncSession]:
    if database_url is None:
        database_url = get_settings().database_url.get_secret_value()
    dsn = normalize_database_url(database_url)

    try:
        url = make_url(dsn)
        if url.drivername not in {"postgres", "postgresql"}:
            raise DatabaseUnavailable("Model route database unavailable")
        engine = create_async_engine(
            url.set(drivername="postgresql+asyncpg"),
            async_creator=partial(_connect, dsn),
            isolation_level="READ COMMITTED",
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=2,
            pool_timeout=_DB_TIMEOUT_SECONDS,
            pool_recycle=300,
            hide_parameters=True,
        )
    except (ArgumentError, ImportError, ValueError):
        raise DatabaseUnavailable("Model route database unavailable") from None
    return async_sessionmaker(engine, expire_on_commit=False)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    existing = getattr(request.app.state, _SESSION_FACTORY_STATE_KEY, None)
    if existing is not None:
        return existing
    factory = create_session_factory()
    engine: AsyncEngine = factory.kw["bind"]  # type: ignore[assignment]
    setattr(request.app.state, _ENGINE_STATE_KEY, engine)
    setattr(request.app.state, _SESSION_FACTORY_STATE_KEY, factory)
    return factory


async def get_db_session(
    request: Request,
) -> AsyncIterator[AsyncSession]:
    factory = get_session_factory(request)
    try:
        async with factory() as session:
            yield session
    except (SQLAlchemyError, asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
        raise DatabaseUnavailable("Model route database unavailable") from None
