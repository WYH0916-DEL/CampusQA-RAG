"用户端真实 PostgreSQL 测试基座。"

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
USER_DB_URL = os.environ.get(
    "A08_USER_DATABASE_URL",
    "postgresql+asyncpg://campusqa:campusqa@localhost:55432/campusqa_user_test",
)


@pytest.fixture(scope="session", autouse=True)
def migrated_user_database() -> None:
    env = {**os.environ, "DATABASE_URL": USER_DB_URL}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(USER_DB_URL, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        await session.commit()
    try:
        yield factory
    finally:
        await engine.dispose()
