"真实 PostgreSQL 测试基座（Docker postgres:16，Alembic 迁移建表）。"

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from campusqa_platform.db import (
    TestDatabaseSuite,
    ensure_current_database_matches,
    ensure_current_user_matches,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
    validate_test_database_url,
    verify_current_database_sync,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _load_suite_or_skip(suite_name: str) -> TestDatabaseSuite:
    missing = missing_test_database_environments(suite_name)
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 {suite_name} 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return load_test_database_suite(suite_name)


def run_alembic(database_url: str, *args: str) -> None:
    validate_test_database_url(database_url, environment_name="Alembic migration URL")
    verify_current_database_sync(database_url, environment_name="Alembic migration URL")
    env = {**os.environ, "CAMPUSQA_MIGRATION_DATABASE_URL": database_url}
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Alembic {args!r} failed rc={completed.returncode}: "
            f"stdout={completed.stdout[-1500:]!r} stderr={completed.stderr[-1500:]!r}"
        )


@pytest.fixture(scope="session")
def migrated_database() -> TestDatabaseSuite:
    suite = _load_suite_or_skip("ctr")
    run_alembic(suite.migration_url, "upgrade", "head")
    return suite


@pytest.fixture
async def session_factory(
    migrated_database: TestDatabaseSuite,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    suite = migrated_database
    owner_factory = create_session_factory(suite.migration_url)
    cleanup_factory = create_session_factory(suite.migration_url)
    owner_engine = owner_factory.kw["bind"]
    cleanup_engine = cleanup_factory.kw["bind"]
    try:
        async with cleanup_factory.begin() as cleanup_session:
            actual_database = await cleanup_session.scalar(text("SELECT current_database()"))
            ensure_current_database_matches(actual_database, suite.migration_target)
            actual_user = await cleanup_session.scalar(text("SELECT current_user"))
            ensure_current_user_matches(actual_user, suite.migration_target.username)
            await cleanup_session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        yield owner_factory
    finally:
        await cleanup_engine.dispose()
        await owner_engine.dispose()
