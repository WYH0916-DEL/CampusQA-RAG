"真实 PostgreSQL 测试基座（Docker postgres:16，Alembic 迁移建表）。"

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def run_alembic(database_url: str, *args: str) -> None:
    env = {**os.environ, "CAMPUSQA_MIGRATION_DATABASE_URL": database_url}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="session")
def migrated_database() -> str:
    database_url = os.environ.get("A08_CTR_DATABASE_URL", "")
    if not database_url.strip():
        pytest.skip("A08_CTR_DATABASE_URL requires a dedicated model-route test database")
    run_alembic(database_url, "upgrade", "head")
    return database_url


@pytest.fixture
async def session_factory(
    migrated_database: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    factory = create_session_factory(migrated_database)
    engine = factory.kw["bind"]
    try:
        async with factory.begin() as session:
            await session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        yield factory
    finally:
        await engine.dispose()
