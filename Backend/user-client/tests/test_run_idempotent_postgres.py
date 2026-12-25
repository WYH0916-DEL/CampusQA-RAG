"""共享 ``run_idempotent`` 收尾失败释放与恢复的真实 PostgreSQL 回归测试。

背景（#39 评审另案）：``operation()`` 已提交副作用，但写 ``idempotency.result`` 审计并置
``done`` 的回执事务若发生故障，旧代码只给 ``operation()`` 包 ``try``，导致 ``operation_keys``
残留 ``processing`` 直到 24h 过期，同键重试持续 ``409 IN_PROGRESS``。

本文件全部走 ``campusqa_app`` 运行角色（``suite.runtime_url``），通过包装 ``_database()``
仅在收尾 ``SET status='done'`` 或释放 ``SET status='failed'`` 语句注入 ``DatabaseUnavailable``，
其余 SQL 原样打向真实 PG，不 mock 数据库状态；断言键状态、审计回滚、重试恢复与文件零残留。
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import (
    Database,
    DatabaseUnavailable,
    TestDatabaseSuite,
    normalize_database_url,
)
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import create_app
from app.modules.feedback import idempotency as idem

API = "/api/v1"
_PREFIX = "idem_fin_test_"


@dataclass
class FaultControl:
    fail_finalize: bool = False
    fail_cleanup: bool = False
    before_finalize_error: Callable[[], Awaitable[None]] | None = None


class _ConnProxy:
    """只拦截幂等收尾 ``done`` 更新与失败释放 ``failed`` 更新，其余操作透传真实连接。"""

    def __init__(self, real_conn: asyncpg.Connection, control: FaultControl) -> None:
        self._conn = real_conn
        self._control = control

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def fetchval(self, query: str, *args: Any) -> Any:
        if self._control.fail_finalize and "SET status='done'" in query:
            hook = self._control.before_finalize_error
            self._control.before_finalize_error = None
            if hook is not None:
                await hook()
            raise DatabaseUnavailable("simulated finalize failure")
        return await self._conn.fetchval(query, *args)

    async def execute(self, query: str, *args: Any) -> Any:
        if self._control.fail_cleanup and "SET status='failed'" in query:
            raise DatabaseUnavailable("simulated cleanup failure")
        return await self._conn.execute(query, *args)


class _DatabaseProxy:
    def __init__(self, real_db: Database, control: FaultControl) -> None:
        self._real_db = real_db
        self._control = control

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[_ConnProxy]:
        async with self._real_db.connection() as real_conn:
            yield _ConnProxy(real_conn, self._control)


@dataclass
class IdemContext:
    client: TestClient
    conn: asyncpg.Connection
    suite: TestDatabaseSuite
    control: FaultControl
    jia_id: int
    yi_id: int
    jia_username: str
    jia_password: str
    avatar_dir: Path

    def login_jia(self) -> dict[str, str]:
        resp = self.client.post(
            f"{API}/auth/login",
            json={"username": self.jia_username, "password": self.jia_password},
        )
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['accessToken']}"}

    async def key_row(self, actor_id: int, key: str) -> asyncpg.Record | None:
        return await self.conn.fetchrow(
            "SELECT id, status, request_hash, result_ref FROM public.operation_keys "
            "WHERE actor_id=$1 AND method='POST' AND request_key=$2",
            actor_id,
            key,
        )


@pytest.fixture
async def idem_pg(
    migrated_user_database: TestDatabaseSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[IdemContext]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path))
    get_settings.cache_clear()

    real_db = Database(suite.runtime_url)
    control = FaultControl()
    monkeypatch.setattr(idem, "_database", lambda: _DatabaseProxy(real_db, control))

    conn = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_check = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    try:
        assert await runtime_check.fetchval("SELECT current_user") == "campusqa_app"
    finally:
        await runtime_check.close()

    suffix = uuid4().hex[:8]
    jia_username = f"{_PREFIX}jia_{suffix}"
    yi_username = f"{_PREFIX}yi_{suffix}"
    jia_pw = f"pw-{uuid4().hex}"
    user_ids: list[int] = []
    try:
        async with conn.transaction():
            jia_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname) "
                    "VALUES ($1, $2, 'user', 'undergraduate', '幂等甲初始') RETURNING id",
                    jia_username,
                    hash_password(jia_pw),
                )
            )
            yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname) "
                    "VALUES ($1, $2, 'user', 'graduate', '幂等乙') RETURNING id",
                    yi_username,
                    hash_password(f"pw-{uuid4().hex}"),
                )
            )
            user_ids = [jia_id, yi_id]

        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            ctx = IdemContext(
                client=client,
                conn=conn,
                suite=suite,
                control=control,
                jia_id=jia_id,
                yi_id=yi_id,
                jia_username=jia_username,
                jia_password=jia_pw,
                avatar_dir=tmp_path / "avatars",
            )
            try:
                yield ctx
            finally:
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids
                    )
                if ctx.avatar_dir.exists():
                    for item in ctx.avatar_dir.iterdir():
                        if item.is_file():
                            item.unlink()
                residuals = {
                    "users": await conn.fetchval(
                        "SELECT count(*) FROM public.users WHERE username LIKE $1", f"{_PREFIX}%"
                    ),
                    "operation_keys": await conn.fetchval(
                        "SELECT count(*) FROM public.operation_keys "
                        "WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                    "audit_logs": await conn.fetchval(
                        "SELECT count(*) FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                }
                assert all(v == 0 for v in residuals.values()), residuals
                assert not ctx.avatar_dir.exists() or not any(ctx.avatar_dir.iterdir())
    finally:
        await conn.close()
        get_settings.cache_clear()


def _side_effect_operation(counter: dict[str, int], dsn: str, user_id: int):
    async def operation() -> tuple[int, dict[str, Any]]:
        counter["calls"] += 1
        nickname = f"幂等副作用-{counter['calls']}"
        runtime_conn = await asyncpg.connect(normalize_database_url(dsn), timeout=10)
        try:
            assert await runtime_conn.fetchval("SELECT current_user") == "campusqa_app"
            await runtime_conn.execute(
                "UPDATE public.users SET nickname=$2 WHERE id=$1", user_id, nickname
            )
        finally:
            await runtime_conn.close()
        return 200, {"nickname": nickname}
    return operation


async def test_finalize_failure_releases_failed_and_same_key_retry_recovers(
    idem_pg: IdemContext,
) -> None:
    """收尾置 done 前故障：回执事务整体回滚且键标 failed，同键同体立即重试成功并可回放。"""
    key = str(uuid4())
    path = f"/test/idem/{uuid4()}"
    payload = {"value": "avatar-or-vote"}
    counter = {"calls": 0}
    operation = _side_effect_operation(counter, idem_pg.suite.runtime_url, idem_pg.jia_id)

    idem_pg.control.fail_finalize = True
    with pytest.raises(DatabaseUnavailable, match="simulated finalize failure"):
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
        )

    # 业务副作用已提交，但坑位不是卡死的 processing，而是 failed。
    row = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row is not None and row["status"] == "failed" and row["result_ref"] is None
    assert counter["calls"] == 1
    nickname = await idem_pg.conn.fetchval(
        "SELECT nickname FROM public.users WHERE id=$1", idem_pg.jia_id
    )
    assert nickname == "幂等副作用-1"
    # 收尾事务回滚，不留半截 idempotency.result 审计记录。
    orphan_audits = await idem_pg.conn.fetchval(
        "SELECT count(*) FROM public.audit_logs WHERE actor_id=$1 AND action='idempotency.result'",
        idem_pg.jia_id,
    )
    assert orphan_audits == 0

    # 故障恢复后同键同体立即重试：重新执行成功并落 done + 回执。
    idem_pg.control.fail_finalize = False
    status_code, body = await idem.run_idempotent(
        actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
    )
    assert status_code == 200 and body == {"nickname": "幂等副作用-2"}
    assert counter["calls"] == 2
    row_done = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row_done is not None and row_done["status"] == "done"
    assert row_done["result_ref"] is not None

    # 再次同键同体：走缓存回放，不再执行 operation。
    replay_code, replay_body = await idem.run_idempotent(
        actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
    )
    assert replay_code == 200 and replay_body == body
    assert counter["calls"] == 2


async def test_failed_key_rejects_different_payload_with_409(idem_pg: IdemContext) -> None:
    """失败释放后的键对同键异体请求仍返回 409 IDEMPOTENCY_CONFLICT，不会被错误重跑覆盖。"""
    key = str(uuid4())
    path = f"/test/idem/{uuid4()}"
    counter = {"calls": 0}
    operation = _side_effect_operation(counter, idem_pg.suite.runtime_url, idem_pg.jia_id)

    idem_pg.control.fail_finalize = True
    with pytest.raises(DatabaseUnavailable):
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id,
            path=path,
            key=key,
            payload={"value": "first"},
            operation=operation,
        )

    idem_pg.control.fail_finalize = False
    with pytest.raises(AppError) as exc_info:
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id,
            path=path,
            key=key,
            payload={"value": "changed"},
            operation=operation,
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "IDEMPOTENCY_CONFLICT"
    assert counter["calls"] == 1


async def test_cleanup_failure_does_not_mask_original_exception_and_expired_lease_recovers(
    idem_pg: IdemContext,
) -> None:
    """收尾失败且连 failed 回写也失败时：原异常不被覆盖；租约到期后同键可重新预留成功。"""
    key = str(uuid4())
    path = f"/test/idem/{uuid4()}"
    payload = {"value": "recoverable"}
    counter = {"calls": 0}
    operation = _side_effect_operation(counter, idem_pg.suite.runtime_url, idem_pg.jia_id)

    idem_pg.control.fail_finalize = True
    idem_pg.control.fail_cleanup = True
    with pytest.raises(DatabaseUnavailable) as exc_info:
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
        )
    # 抛出的必须是收尾原异常，而不是清理失败的 simulated cleanup failure。
    assert str(exc_info.value) == "simulated finalize failure"
    row = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row is not None and row["status"] == "processing"

    # 故障未消除前租约未过期仍保守返回 409 IN_PROGRESS（不双跑正在执行的业务）。
    idem_pg.control.fail_finalize = False
    with pytest.raises(AppError) as in_progress_exc:
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
        )
    assert in_progress_exc.value.status_code == 409 and in_progress_exc.value.code == "IN_PROGRESS"
    assert counter["calls"] == 1

    # 数据库恢复后原请求租约到期：_RESERVE 按过期规则回收并执行成功。
    idem_pg.control.fail_cleanup = False
    await idem_pg.conn.execute(
        "UPDATE public.operation_keys "
        "SET expires_at = created_at + interval '1 millisecond' "
        "WHERE actor_id=$1 AND request_key=$2",
        idem_pg.jia_id,
        key,
    )
    code, body = await idem.run_idempotent(
        actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
    )
    assert code == 200 and body == {"nickname": "幂等副作用-2"} and counter["calls"] == 2
    row_done = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row_done is not None and row_done["status"] == "done"


async def test_stale_finalize_failure_cannot_clobber_newer_reclaimed_reservation(
    idem_pg: IdemContext,
) -> None:
    """旧请求收尾失败时若坑位已被新请求接管（xmin 变化），CAS 守卫不得把新请求坑位误标 failed。"""
    key = str(uuid4())
    path = f"/test/idem/{uuid4()}"
    payload = {"value": "cas-guard"}
    counter = {"calls": 0}
    operation = _side_effect_operation(counter, idem_pg.suite.runtime_url, idem_pg.jia_id)

    async def simulate_new_owner_reclaim() -> None:
        await idem_pg.conn.execute(
            "UPDATE public.operation_keys SET status='processing', result_ref=NULL, "
            "expires_at = now() + interval '24 hours' WHERE actor_id=$1 AND request_key=$2",
            idem_pg.jia_id,
            key,
        )

    idem_pg.control.fail_finalize = True
    idem_pg.control.before_finalize_error = simulate_new_owner_reclaim
    with pytest.raises(DatabaseUnavailable):
        await idem.run_idempotent(
            actor_id=idem_pg.jia_id, path=path, key=key, payload=payload, operation=operation
        )

    # 新持有者的 processing 行未被旧请求的失败释放覆盖。
    row = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row is not None and row["status"] == "processing"


async def test_http_avatar_upload_recovers_immediately_after_finalize_503(
    idem_pg: IdemContext,
) -> None:
    """API-021 真实 HTTP：头像已生效但回执 503 时，同幂等键重传立即 200 而非 24h 卡 409。"""
    png = _make_png()
    headers = idem_pg.login_jia()
    key = str(uuid4())

    idem_pg.control.fail_finalize = True
    first = idem_pg.client.post(
        f"{API}/profile/avatar",
        files={"file": ("avatar.png", png, "image/png")},
        headers={**headers, "Idempotency-Key": key},
    )
    assert first.status_code == 503, first.text
    assert first.json()["code"] == "UNAVAILABLE"

    # 业务副作用已提交到 DB，但幂等键被正确释放为 failed（不再残留 processing）。
    avatar_url = await idem_pg.conn.fetchval(
        "SELECT avatar_url FROM public.users WHERE id=$1", idem_pg.jia_id
    )
    assert avatar_url and avatar_url.startswith(f"{API}/media/avatars/")
    row = await idem_pg.key_row(idem_pg.jia_id, key)
    assert row is not None and row["status"] == "failed"

    # 用户用同一文件同一幂等键重传：立即 200 成功。
    idem_pg.control.fail_finalize = False
    retry = idem_pg.client.post(
        f"{API}/profile/avatar",
        files={"file": ("avatar.png", png, "image/png")},
        headers={**headers, "Idempotency-Key": key},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["avatarUrl"] == avatar_url

    replay = idem_pg.client.post(
        f"{API}/profile/avatar",
        files={"file": ("avatar.png", png, "image/png")},
        headers={**headers, "Idempotency-Key": key},
    )
    assert replay.status_code == 200 and replay.json()["avatarUrl"] == avatar_url


async def test_same_key_string_isolated_across_accounts(idem_pg: IdemContext) -> None:
    """不同账号使用相同 Idempotency-Key 与 path 时互不抢占、互不回放对方结果。"""
    key = str(uuid4())
    path = f"/test/idem/{uuid4()}"

    async def run_for(user_id: int, tag: str) -> tuple[int, dict[str, Any]]:
        async def operation() -> tuple[int, dict[str, Any]]:
            return 200, {"owner": tag}

        return await idem.run_idempotent(
            actor_id=user_id, path=path, key=key, payload={"tag": tag}, operation=operation
        )

    code_jia, body_jia = await run_for(idem_pg.jia_id, "jia")
    code_yi, body_yi = await run_for(idem_pg.yi_id, "yi")
    assert (code_jia, body_jia) == (200, {"owner": "jia"})
    assert (code_yi, body_yi) == (200, {"owner": "yi"})
    row_jia = await idem_pg.key_row(idem_pg.jia_id, key)
    row_yi = await idem_pg.key_row(idem_pg.yi_id, key)
    assert row_jia is not None and row_yi is not None and row_jia["id"] != row_yi["id"]


def _make_png() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), (12, 34, 56)).save(buf, format="PNG")
    return buf.getvalue()
