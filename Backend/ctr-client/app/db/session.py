"SQLAlchemy 异步会话工厂与 FastAPI 会话依赖（惰性初始化）。"

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_SESSION_FACTORY_STATE_KEY = "model_route_session_factory"
_ENGINE_STATE_KEY = "model_route_engine"


def create_session_factory(
    database_url: str | None = None,
) -> async_sessionmaker[AsyncSession]:
    url = database_url or get_settings().database_url
    engine = create_async_engine(url, pool_pre_ping=True)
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
    async with factory() as session:
        yield session
