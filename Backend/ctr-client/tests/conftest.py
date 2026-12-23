"真实 PostgreSQL 测试基座（Docker postgres:16，Alembic 迁移建表）。"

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
CTR_DB_URL = os.environ.get(
    "A08_CTR_DATABASE_URL",
    "postgresql+asyncpg://campusqa:campusqa@localhost:55432/campusqa_ctr_test",
)


def run_alembic(database_url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": database_url}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    run_alembic(CTR_DB_URL, "upgrade", "head")


@pytest.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(CTR_DB_URL, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        await session.commit()
    try:
        yield factory
    finally:
        await engine.dispose()
