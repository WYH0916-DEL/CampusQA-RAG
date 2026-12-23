"用户端真实 PostgreSQL 测试基座。"

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from campusqa_platform.db import normalize_database_url
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture(scope="session")
def migrated_user_database() -> str:
    database_url = os.environ.get("A08_USER_DATABASE_URL")
    if not database_url:
        pytest.skip("A08_USER_DATABASE_URL requires an isolated PostgreSQL 16 test database")

    env = {**os.environ, "CAMPUSQA_MIGRATION_DATABASE_URL": database_url}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return normalize_database_url(database_url)


@pytest.fixture
async def session_factory(
    migrated_user_database: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    url = f"postgresql+asyncpg://{migrated_user_database.split('://', 1)[1]}"
    engine = create_async_engine(url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        await session.commit()
    try:
        yield factory
    finally:
        await engine.dispose()
