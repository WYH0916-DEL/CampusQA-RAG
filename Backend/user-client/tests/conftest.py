"用户端真实 PostgreSQL 测试基座。"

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
    normalize_database_url,
    validate_test_database_url,
    verify_current_database_sync,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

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


def _create_engine(database_url: str):
    dsn = normalize_database_url(database_url)
    if dsn.startswith("postgresql://"):
        sqlalchemy_url = "postgresql+asyncpg://" + dsn[len("postgresql://") :]
    elif dsn.startswith("postgres://"):
        sqlalchemy_url = "postgresql+asyncpg://" + dsn[len("postgres://") :]
    else:
        sqlalchemy_url = dsn
    return create_async_engine(sqlalchemy_url, pool_pre_ping=True)


@pytest.fixture(scope="session")
def migrated_user_database() -> TestDatabaseSuite:
    suite = _load_suite_or_skip("user")
    validate_test_database_url(
        suite.migration_url,
        environment_name="A08_USER_DATABASE_URL",
    )
    verify_current_database_sync(
        suite.migration_url,
        environment_name="A08_USER_DATABASE_URL",
    )
    env = {**os.environ, "CAMPUSQA_MIGRATION_DATABASE_URL": suite.migration_url}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return suite


@pytest.fixture
async def session_factory(
    migrated_user_database: TestDatabaseSuite,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    suite = migrated_user_database
    cleanup_engine = _create_engine(suite.migration_url)
    cleanup_factory = async_sessionmaker(cleanup_engine, expire_on_commit=False)
    runtime_engine = None
    try:
        async with cleanup_factory.begin() as cleanup_session:
            actual_database = await cleanup_session.scalar(text("SELECT current_database()"))
            ensure_current_database_matches(actual_database, suite.migration_target)
            actual_user = await cleanup_session.scalar(text("SELECT current_user"))
            ensure_current_user_matches(actual_user, suite.migration_target.username)
            await cleanup_session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))

        runtime_engine = _create_engine(suite.runtime_url)
        runtime_factory = async_sessionmaker(runtime_engine, expire_on_commit=False)
        async with runtime_factory() as runtime_session:
            actual_user = await runtime_session.scalar(text("SELECT current_user"))
            ensure_current_user_matches(actual_user, "campusqa_app")
            actual_database = await runtime_session.scalar(text("SELECT current_database()"))
            ensure_current_database_matches(actual_database, suite.target)
        yield runtime_factory
    finally:
        if runtime_engine is not None:
            await runtime_engine.dispose()
        await cleanup_engine.dispose()
