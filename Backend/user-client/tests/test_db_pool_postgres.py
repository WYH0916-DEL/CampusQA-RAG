"""Issue #70 真实 PostgreSQL 连接池复用、上限、有界等待与状态隔离测试。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import pytest
from campusqa_platform.db import (
    Database,
    DatabasePoolConfig,
    DatabaseUnavailable,
    close_database_pools,
    configure_database_pool,
    get_database_pool_config,
    get_shared_pool,
    normalize_database_url,
    pool_config_from_settings,
)
from pydantic import SecretStr

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.chat import repository


@pytest.fixture
async def isolated_pools() -> AsyncIterator[None]:
    previous = get_database_pool_config()
    try:
        yield
    finally:
        await close_database_pools()
        configure_database_pool(previous)


def _chat_settings(suite, **updates: object) -> Settings:
    return Settings(
        jwt_secret="p" * 40,
        database_url=SecretStr(suite.runtime_url),
        db_pool_min_size=0,
        db_pool_max_size=6,
        db_pool_acquire_timeout_seconds=3.0,
        db_pool_connect_timeout_seconds=5.0,
        db_pool_command_timeout_seconds=10.0,
        db_pool_max_inactive_seconds=300.0,
        _env_file=None,
        **updates,
    )


async def test_pool_is_bounded_reused_and_releases_transactions(
    migrated_user_database,
    isolated_pools: None,
) -> None:
    suite = migrated_user_database
    cfg = DatabasePoolConfig(min_size=1, max_size=6, acquire_timeout=3.0)
    configure_database_pool(cfg)
    database = Database(suite.runtime_url)
    observer = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    started_at = await observer.fetchval("SELECT clock_timestamp()")
    stop = asyncio.Event()
    samples: list[int] = []

    async def sample_connections() -> None:
        while not stop.is_set():
            count = await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND usename = 'campusqa_app' "
                "AND backend_start >= $1",
                started_at,
            )
            samples.append(int(count))
            await asyncio.sleep(0.02)

    async def one(index: int) -> int:
        async with database.connection() as connection:
            await connection.fetchval("SELECT pg_sleep(0.04)")
            return int(await connection.fetchval("SELECT $1::int", index))

    sampler = asyncio.create_task(sample_connections())
    try:
        results = await asyncio.gather(*(one(index) for index in range(36)))
        await asyncio.sleep(0.08)
        stop.set()
        await sampler
    finally:
        stop.set()
        if not sampler.done():
            await sampler
        try:
            await observer.close()
        except Exception:
            pass

    assert results == list(range(36))
    assert samples, "未采到 pg_stat_activity 样本"
    assert max(samples) <= 6, f"应用连接数超过池上限 6：{samples}"
    pool = await get_shared_pool(normalize_database_url(suite.runtime_url), config=cfg)
    assert pool.get_max_size() == 6
    assert pool.get_size() <= 6
    assert pool.get_idle_size() >= 1

    check = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    try:
        hanging = await check.fetchval(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND usename = 'campusqa_app' "
            "AND state LIKE 'idle in transaction%' AND backend_start >= $1",
            started_at,
        )
        assert int(hanging) == 0
    finally:
        await check.close()

    assert await asyncio.gather(*(one(index) for index in range(12))) == list(range(12))
    assert pool.get_size() <= 6


async def test_bounded_wait_times_out_then_recovers(
    migrated_user_database,
    isolated_pools: None,
) -> None:
    suite = migrated_user_database
    cfg = DatabasePoolConfig(min_size=0, max_size=1, acquire_timeout=0.15)
    configure_database_pool(cfg)
    database = Database(suite.runtime_url)
    started = asyncio.Event()

    async def hold_connection() -> int:
        async with database.connection() as connection:
            started.set()
            await connection.fetchval("SELECT pg_sleep(0.5)")
            return int(await connection.fetchval("SELECT 7"))

    holder = asyncio.create_task(hold_connection())
    await started.wait()
    await asyncio.sleep(0.03)
    with pytest.raises(DatabaseUnavailable, match="connection limit reached"):
        async with database.connection():
            pass
    assert await holder == 7
    async with database.connection() as connection:
        assert await connection.fetchval("SELECT 1") == 1


async def test_chat_db_shares_pool_and_readonly_transaction_resets(
    migrated_user_database,
    isolated_pools: None,
) -> None:
    suite = migrated_user_database
    settings = _chat_settings(suite)
    cfg = pool_config_from_settings(settings)
    configure_database_pool(cfg)
    database = Database(suite.runtime_url)

    async with database.connection() as connection:
        assert await connection.fetchval("SHOW transaction_read_only") == "off"
    async with repository._chat_db(settings, readonly=True) as connection:
        assert await connection.fetchval("SHOW transaction_read_only") == "on"
    async with repository._chat_db(settings) as connection:
        assert await connection.fetchval("SHOW transaction_read_only") == "off"
    pool = await get_shared_pool(normalize_database_url(suite.runtime_url), config=cfg)
    assert pool.get_max_size() == 6
    assert pool.get_size() <= 6

    waiting_settings = settings.model_copy(
        update={
            "db_pool_min_size": 1,
            "db_pool_max_size": 1,
            "db_pool_acquire_timeout_seconds": 0.12,
        }
    )
    waiting_cfg = pool_config_from_settings(waiting_settings)
    holder_db = Database(suite.runtime_url, pool_config=waiting_cfg)
    started = asyncio.Event()

    async def hold() -> None:
        async with holder_db.connection() as connection:
            started.set()
            await connection.fetchval("SELECT pg_sleep(0.5)")

    holder = asyncio.create_task(hold())
    await asyncio.wait_for(started.wait(), timeout=8.0)
    await asyncio.sleep(0.03)
    with pytest.raises(AppError) as exc:
        async with repository._chat_db(waiting_settings):
            pass
    assert exc.value.status_code == 503 and exc.value.code == "UNAVAILABLE"
    await holder


async def test_real_pg_concurrent_cold_start_shares_one_create_pool(
    migrated_user_database,
    isolated_pools: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suite = migrated_user_database
    real_create_pool = asyncpg.create_pool
    calls = 0

    async def slow_create_pool(dsn: str, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return await real_create_pool(dsn, **kwargs)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", slow_create_pool)
    cfg = DatabasePoolConfig(
        min_size=1, max_size=4, acquire_timeout=3.0, connect_timeout=5.0
    )
    configure_database_pool(cfg)
    database = Database(suite.runtime_url)

    async def one(index: int) -> int:
        async with database.connection() as connection:
            return int(await connection.fetchval("SELECT $1::int", index))

    results = await asyncio.gather(*(one(index) for index in range(12)))
    assert results == list(range(12))
    assert calls == 1, f"并发冷启动应只创建一个真实池，实际调用 {calls} 次"
    pool = await get_shared_pool(normalize_database_url(suite.runtime_url), config=cfg)
    assert pool.get_max_size() == 4


async def test_real_pg_failed_cold_start_maps_unavailable_and_recovers(
    migrated_user_database,
    isolated_pools: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suite = migrated_user_database
    real_create_pool = asyncpg.create_pool
    calls = 0

    async def flaky_create_pool(dsn: str, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated cold start failure")
        return await real_create_pool(dsn, **kwargs)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", flaky_create_pool)
    cfg = DatabasePoolConfig(
        min_size=1, max_size=2, acquire_timeout=3.0, connect_timeout=5.0
    )
    database = Database(suite.runtime_url, pool_config=cfg)
    with pytest.raises(DatabaseUnavailable):
        async with database.connection():
            pass
    assert calls == 1
    async with database.connection() as connection:
        assert await connection.fetchval("SELECT 1") == 1
    assert calls == 2, "初始化失败记录必须清除，下一次连接可恢复"


async def test_real_pg_chat_failed_cold_start_maps_503_and_recovers(
    migrated_user_database,
    isolated_pools: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suite = migrated_user_database
    real_create_pool = asyncpg.create_pool
    calls = 0

    async def flaky_create_pool(dsn: str, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated chat cold start failure")
        return await real_create_pool(dsn, **kwargs)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", flaky_create_pool)
    settings = _chat_settings(suite)
    with pytest.raises(AppError) as exc:
        async with repository._chat_db(settings):
            pass
    assert exc.value.status_code == 503 and exc.value.code == "UNAVAILABLE"
    assert calls == 1
    async with repository._chat_db(settings) as connection:
        assert await connection.fetchval("SELECT 1") == 1
    assert calls == 2, "chat 冷启动失败后下一次请求必须能恢复"
