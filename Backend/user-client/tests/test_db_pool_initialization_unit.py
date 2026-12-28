"""Issue #70 复核补充：共享冷启动任务、有限等待、失败恢复与多 DSN 隔离（无真库单测）。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from campusqa_platform.db import (
    Database,
    DatabasePoolConfig,
    DatabaseUnavailable,
    close_database_pools,
    configure_database_pool,
    get_database_pool_config,
    get_shared_pool,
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


class FakePool:
    def __init__(self, dsn: str = "") -> None:
        self.dsn = dsn
        self.closed = False
        self.acquire_timeouts: list[float | None] = []

    def is_closing(self) -> bool:
        return self.closed

    def terminate(self) -> None:
        self.closed = True

    async def close(self) -> None:
        self.closed = True

    def acquire(self, *, timeout: float | None = None) -> Any:
        self.acquire_timeouts.append(timeout)

        class _Acquire:
            async def __aenter__(self) -> Any:
                if timeout is not None and timeout < 0.5:
                    await asyncio.sleep(timeout)
                    raise TimeoutError("acquire timeout")
                return object()

            async def __aexit__(self, *args: Any) -> bool:
                return False

        return _Acquire()


async def test_concurrent_cold_start_shares_one_initialization_task(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    created: list[str] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        created.append(dsn)
        started.set()
        await release.wait()
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", fake_create_pool)
    cfg = DatabasePoolConfig(min_size=2, max_size=6, connect_timeout=1.0, acquire_timeout=1.0)
    dsn = "postgresql://u:p@127.0.0.1:55432/db"
    waiters = [
        asyncio.create_task(get_shared_pool(dsn, config=cfg, wait_timeout=1.0))
        for _ in range(12)
    ]
    await asyncio.wait_for(started.wait(), timeout=1.0)
    await asyncio.sleep(0.03)
    assert created == [dsn], "并发冷启动只能创建一个底层池初始化任务"
    release.set()
    pools = await asyncio.wait_for(asyncio.gather(*waiters), timeout=1.0)
    assert len({id(pool) for pool in pools}) == 1
    assert created == [dsn]
    assert pools[0].dsn == dsn
    assert await get_shared_pool(dsn, config=cfg) is pools[0]
    assert created == [dsn], "热池不应重新初始化"


async def test_failed_initialization_is_shared_then_cleared_and_recovers(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    calls = 0
    started = asyncio.Event()
    fail = asyncio.Event()

    async def fake_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await fail.wait()
            raise OSError("cold start failed detail")
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", fake_create_pool)
    cfg = DatabasePoolConfig(min_size=0, max_size=2, connect_timeout=1.0, acquire_timeout=1.0)
    dsn = "postgresql://u:p@127.0.0.1:55432/db"
    waiters = [
        asyncio.create_task(get_shared_pool(dsn, config=cfg, wait_timeout=1.0))
        for _ in range(6)
    ]
    await asyncio.wait_for(started.wait(), timeout=1.0)
    await asyncio.sleep(0.02)
    assert calls == 1
    fail.set()
    results = await asyncio.gather(*waiters, return_exceptions=True)
    assert len(results) == 6 and all(isinstance(item, OSError) for item in results)
    assert calls == 1, "冷启动失败批次共享同一失败任务，不逐个重试放大延迟"

    recovered = await get_shared_pool(dsn, config=cfg, wait_timeout=1.0)
    assert isinstance(recovered, FakePool) and calls == 2, "失败记录清除后下一次调用可恢复"


async def test_waiter_timeout_and_cancel_do_not_cancel_shared_initialization(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    created: list[str] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        created.append(dsn)
        started.set()
        await release.wait()
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", fake_create_pool)
    cfg = DatabasePoolConfig(min_size=0, max_size=2, connect_timeout=1.0, acquire_timeout=1.0)
    dsn = "postgresql://u:p@127.0.0.1:55432/db"
    timed_out = asyncio.create_task(get_shared_pool(dsn, config=cfg, wait_timeout=0.03))
    await asyncio.wait_for(started.wait(), timeout=1.0)
    with pytest.raises(TimeoutError):
        await timed_out
    cancelled = asyncio.create_task(get_shared_pool(dsn, config=cfg, wait_timeout=1.0))
    await asyncio.sleep(0.01)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    assert created == [dsn]

    survivor = asyncio.create_task(get_shared_pool(dsn, config=cfg, wait_timeout=1.0))
    await asyncio.sleep(0.01)
    release.set()
    pool = await asyncio.wait_for(survivor, timeout=1.0)
    assert pool.dsn == dsn and created == [dsn], (
        "单个调用超时/取消不得取消共享初始化或被其他 DSN 重建"
    )


async def test_different_dsn_initialization_is_independent(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    started_a = asyncio.Event()
    release_a = asyncio.Event()

    async def fake_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        if dsn.endswith("/a"):
            started_a.set()
            await release_a.wait()
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", fake_create_pool)
    cfg = DatabasePoolConfig(min_size=0, max_size=2, connect_timeout=1.0, acquire_timeout=1.0)
    dsn_a = "postgresql://u:p@127.0.0.1:55432/a"
    dsn_b = "postgresql://u:p@127.0.0.1:55432/b"
    task_a = asyncio.create_task(get_shared_pool(dsn_a, config=cfg, wait_timeout=1.0))
    await asyncio.wait_for(started_a.wait(), timeout=1.0)
    pool_b = await asyncio.wait_for(
        get_shared_pool(dsn_b, config=cfg, wait_timeout=0.2), timeout=0.2
    )
    assert pool_b.dsn == dsn_b and not task_a.done(), "DSN A 初始化阻塞不得串行阻塞 DSN B"
    release_a.set()
    pool_a = await asyncio.wait_for(task_a, timeout=1.0)
    assert pool_a.dsn == dsn_a and pool_a is not pool_b


async def test_database_connection_maps_init_timeout_to_unavailable_and_bounds_total_wait(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    async def slow_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        await asyncio.sleep(10)
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", slow_create_pool)
    cfg = DatabasePoolConfig(min_size=0, max_size=2, connect_timeout=0.05, acquire_timeout=0.05)
    database = Database("postgresql://u:p@127.0.0.1:55432/db", pool_config=cfg)
    started = time.monotonic()
    with pytest.raises(DatabaseUnavailable, match="Database unavailable"):
        async with database.connection():
            pass
    assert time.monotonic() - started < 0.5


async def test_chat_db_maps_init_timeout_to_503_and_bounds_total_wait(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    async def slow_create_pool(dsn: str, **kwargs: Any) -> FakePool:
        await asyncio.sleep(10)
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", slow_create_pool)
    settings = Settings(
        jwt_secret="p" * 40,
        database_url=SecretStr("postgresql://u:p@127.0.0.1:55432/chatdb"),
        db_pool_min_size=0,
        db_pool_max_size=2,
        db_pool_acquire_timeout_seconds=0.05,
        db_pool_connect_timeout_seconds=0.05,
        db_pool_command_timeout_seconds=1.0,
        db_pool_max_inactive_seconds=300.0,
        _env_file=None,
    )
    started = time.monotonic()
    with pytest.raises(AppError) as exc:
        async with repository._chat_db(settings):
            pass
    assert exc.value.status_code == 503 and exc.value.code == "UNAVAILABLE"
    assert time.monotonic() - started < 0.5


async def test_connection_budget_covers_both_initialization_and_acquire(
    monkeypatch: pytest.MonkeyPatch, isolated_pools: None
) -> None:
    async def slow_init(dsn: str, **kwargs: Any) -> FakePool:
        await asyncio.sleep(0.06)
        return FakePool(dsn)

    monkeypatch.setattr("campusqa_platform.db.asyncpg.create_pool", slow_init)
    cfg = DatabasePoolConfig(min_size=0, max_size=1, connect_timeout=0.08, acquire_timeout=0.08)
    database = Database("postgresql://u:p@127.0.0.1:55432/db", pool_config=cfg)
    started = time.monotonic()
    with pytest.raises(DatabaseUnavailable, match="connection limit reached"):
        async with database.connection():
            pass
    elapsed = time.monotonic() - started
    assert elapsed < 0.5, f"初始化+借出等待应有界，实际 {elapsed:.3f}s"
