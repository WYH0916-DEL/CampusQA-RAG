"""API-070/071 真实 PostgreSQL 集成测试：迁移种子、最小权限、乐观锁并发、快照隔离与审计闭环。"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token
from conftest import run_alembic
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import create_session_factory, get_db_session
from app.main import app
from app.modules.rag_configs.schemas import RagConfig
from app.schemas.rag_config import RAG_CONFIG_KEYS

URL = "/api/v1/admin/rag-configs"
_TEST_SECRET = secrets.token_hex(32)
AUDIT_URL = "/api/v1/admin/audit-logs"

# 与 user-client app/modules/chat/ask_repository.py 完全一致的读取激活快照 SQL。
USER_ACTIVE_SQL = """
    SELECT version_no, CAST(config_snapshot AS text) AS config_snapshot
    FROM public.rag_config_versions
    WHERE is_active = true
    LIMIT 1
"""


def _defaults() -> dict[str, Any]:
    return RagConfig().model_dump(by_alias=True)


@pytest.fixture
async def rag_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")

    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_pg = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    runtime_factory = create_session_factory(suite.runtime_url)

    admin_id = 0
    plain_id = 0
    baseline_ids: list[int] = []
    baseline_max_version = 0
    baseline_active_id = 0
    baseline_audit_max_id = 0
    suffix = uuid4().hex[:8]

    try:
        assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"
        admin_id = int(
            await owner.fetchval(
                "INSERT INTO public.users(username,password_hash,role,nickname) "
                "VALUES ($1,'synthetic','admin',$2) RETURNING id",
                f"rag070_admin_{suffix}",
                "RAG070管理员",
            )
        )
        plain_id = int(
            await owner.fetchval(
                "INSERT INTO public.users(username,password_hash,role,nickname) "
                "VALUES ($1,'synthetic','user',$2) RETURNING id",
                f"rag070_user_{suffix}",
                "RAG070普通用户",
            )
        )
        baseline_rows = await owner.fetch(
            "SELECT id, version_no, is_active FROM public.rag_config_versions ORDER BY version_no"
        )
        baseline_ids = [int(r["id"]) for r in baseline_rows]
        assert baseline_ids, "迁移种子应至少预置一行初始配置快照"
        baseline_max_version = max(int(r["version_no"]) for r in baseline_rows)
        active_rows = [int(r["id"]) for r in baseline_rows if r["is_active"]]
        assert len(active_rows) == 1, "部分唯一索引保证恰好一行激活"
        baseline_active_id = active_rows[0]
        baseline_audit_max_id = int(
            await owner.fetchval("SELECT COALESCE(MAX(id), 0) FROM public.audit_logs")
        )

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        get_settings.cache_clear()
        original_store = getattr(app.state, "auth_store", None)
        store = AsyncMock(spec=AuthStore)

        def _resolve(uid: int, _jti: Any) -> User:
            is_admin = int(uid) == admin_id
            return User(
                id=int(uid),
                username=f"rag070_u{uid}",
                role="admin" if is_admin else "user",
                nickname="管理员" if is_admin else "普通用户",
            )

        store.resolve.side_effect = _resolve
        app.state.auth_store = store

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with runtime_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = _override_session

        yield {
            "admin_id": admin_id,
            "plain_id": plain_id,
            "owner": owner,
            "runtime_pg": runtime_pg,
            "baseline_version": baseline_max_version,
        }
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        if "original_store" in locals():
            app.state.auth_store = original_store
        get_settings.cache_clear()
        await runtime_factory.kw["bind"].dispose()

        # 精确恢复测试前初始快照与激活行（不碰任何外部预置数据），并删除本测试产生的审计。
        await owner.execute(
            "DELETE FROM public.audit_logs WHERE action = 'rag_config.update' AND id > $1",
            baseline_audit_max_id,
        )
        await owner.execute(
            "UPDATE public.rag_config_versions SET is_active = false WHERE is_active = true"
        )
        if baseline_ids:
            await owner.execute(
                "DELETE FROM public.rag_config_versions WHERE NOT (id = ANY($1::bigint[]))",
                baseline_ids,
            )
            await owner.execute(
                "UPDATE public.rag_config_versions SET is_active = true WHERE id = $1",
                baseline_active_id,
            )
        test_user_ids = [uid for uid in (admin_id, plain_id) if uid]
        if test_user_ids:
            await owner.execute(
                "DELETE FROM public.users WHERE id = ANY($1::bigint[])", test_user_ids
            )

        # 零残留断言
        assert await owner.fetchval("SELECT count(*) FROM public.rag_config_versions") == len(
            baseline_ids
        )
        assert (
            await owner.fetchval("SELECT max(version_no) FROM public.rag_config_versions")
            == baseline_max_version
        )
        assert (
            await owner.fetchval("SELECT id FROM public.rag_config_versions WHERE is_active = true")
            == baseline_active_id
        )
        if test_user_ids:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.users WHERE id = ANY($1::bigint[])", test_user_ids
                )
                == 0
            )

        await owner.close()
        await runtime_pg.close()


def _admin_headers(ctx: dict[str, Any]) -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=User(
            id=ctx["admin_id"],
            username=f"rag070_{ctx['admin_id']}",
            role="admin",
            nickname="管理员",
        ),
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


async def _put(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    values: dict[str, Any],
    reason: str,
    if_match: Any = None,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response:
    merged = dict(headers)
    if if_match is not None:
        merged["If-Match"] = str(if_match)
    if extra_headers:
        merged.update(extra_headers)
    return await client.put(URL, json={"values": values, "changeReason": reason}, headers=merged)


async def test_pg_01_seed_dictionary_defaults_and_runtime_get(rag_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    version = await owner.fetchval("SELECT version_num FROM public.alembic_version")
    assert version == "0013_embedding_space_switch"
    keys = await owner.fetch("SELECT config_key FROM public.rag_config_values ORDER BY sort_order")
    assert [r["config_key"] for r in keys] == list(RAG_CONFIG_KEYS)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = _admin_headers(rag_pg)
        resp = await client.get(URL, headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.headers["cache-control"] == "no-store"
        body = resp.json()
        assert body["versionNo"] == rag_pg["baseline_version"]
        assert body["values"] == _defaults() and body["createdBy"] is None


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE public.rag_config_versions SET change_reason = 'hack' WHERE false",
        "DELETE FROM public.rag_config_versions WHERE false",
        "TRUNCATE public.rag_config_versions",
        "UPDATE public.rag_config_values SET description = 'hack' WHERE false",
        "INSERT INTO public.rag_config_versions "
        "(version_no, config_snapshot, change_reason, created_at) "
        "VALUES (99999, '{}'::jsonb, 'x', now())",
    ],
)
async def test_pg_02_runtime_role_least_privilege_enforced(
    rag_pg: dict[str, Any], sql: str
) -> None:
    rt: asyncpg.Connection = rag_pg["runtime_pg"]
    assert await rt.fetchval("SELECT current_user") == "campusqa_app"
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await rt.execute(sql)


async def test_pg_03_valid_put_updates_snapshot_and_writes_audit_atomically(
    rag_pg: dict[str, Any],
) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    base_v = rag_pg["baseline_version"]
    vals = _defaults()
    vals["topK"] = 8
    vals["similarityThreshold"] = 0.5

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        h = _admin_headers(rag_pg)
        resp = await _put(client, h, vals, "提高 TopK 到 8 并调向量阈值", if_match=f'"{base_v}"')
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["versionNo"] == base_v + 1 and body["values"]["topK"] == 8
        assert body["createdBy"] == str(rag_pg["admin_id"])

    # 数据库内旧版本仍在但 is_active=false，新行激活且 created_by 正确；用户端同款 SQL 读到新行
    old_row = await owner.fetchrow(
        "SELECT is_active FROM public.rag_config_versions WHERE version_no = $1", base_v
    )
    assert old_row["is_active"] is False
    rt: asyncpg.Connection = rag_pg["runtime_pg"]
    active = await rt.fetchrow(USER_ACTIVE_SQL)
    assert int(active["version_no"]) == base_v + 1
    snap = json.loads(active["config_snapshot"])
    assert snap["topK"] == 8 and snap["similarityThreshold"] == 0.5

    # 审计详情包含变更前后值、变更键与原因
    audit = await owner.fetchrow(
        "SELECT actor_id, target_type, CAST(detail AS text) AS detail FROM public.audit_logs "
        "WHERE action = 'rag_config.update' ORDER BY id DESC LIMIT 1"
    )
    assert int(audit["actor_id"]) == rag_pg["admin_id"] and audit["target_type"] == "rag_config"
    detail = json.loads(audit["detail"])
    assert detail["before"]["topK"] != 8 and detail["after"]["topK"] == 8
    assert set(detail["changedKeys"]) == {"topK", "similarityThreshold"}
    assert detail["versionNo"] == base_v + 1 and detail["previousVersionNo"] == base_v


async def test_pg_04_tc39_invalid_submission_rejected_without_side_effect(
    rag_pg: dict[str, Any],
) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    count_before = await owner.fetchval("SELECT count(*) FROM public.rag_config_versions")
    audits_before = await owner.fetchval(
        "SELECT count(*) FROM public.audit_logs WHERE action = 'rag_config.update'"
    )
    active_before = await rag_pg["runtime_pg"].fetchval(
        "SELECT config_snapshot FROM public.rag_config_versions WHERE is_active = true"
    )

    bad_cases = [
        ({**_defaults(), "topK": 0}, "topK 为 0"),
        ({k: v for k, v in _defaults().items() if k != "topK"}, "缺 topK 键"),
        ({**_defaults(), "fulltextTopK": 50}, "夹带内部召回上限"),
        ({**_defaults(), "rerankEnabled": "true"}, "布尔传字符串"),
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        h = _admin_headers(rag_pg)
        for values, reason in bad_cases:
            r = await _put(client, h, values, reason, if_match=rag_pg["baseline_version"])
            assert r.status_code == 422, r.text
            assert r.json()["code"] == "VALIDATION_ERROR"

    assert await owner.fetchval("SELECT count(*) FROM public.rag_config_versions") == count_before
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.audit_logs WHERE action = 'rag_config.update'"
        )
        == audits_before
    )
    active_after = await rag_pg["runtime_pg"].fetchval(
        "SELECT config_snapshot FROM public.rag_config_versions WHERE is_active = true"
    )
    assert active_after == active_before


async def test_pg_05_if_match_errors_and_stale_version_rejected(rag_pg: dict[str, Any]) -> None:
    base_v = rag_pg["baseline_version"]
    vals = {**_defaults(), "topK": 7}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        h = _admin_headers(rag_pg)
        assert (await _put(client, h, vals, "缺版本", if_match=None)).status_code == 400
        assert (await _put(client, h, vals, "版本为0", if_match=0)).status_code == 400
        r409 = await _put(client, h, vals, "旧版本号", if_match=base_v + 99)
        assert r409.status_code == 409 and r409.json()["code"] == "REVISION_CONFLICT"
        # 用正确 If-Match 重试成功
        ok = await _put(client, h, vals, "正确版本号重试", if_match=base_v)
        assert ok.status_code == 200 and ok.json()["versionNo"] == base_v + 1


async def test_pg_06_in_flight_snapshot_unchanged_and_next_request_uses_new_version(
    rag_pg: dict[str, Any],
) -> None:
    """AC-A07-02/03：在途 REPEATABLE READ 事务快照不变，PUT 不阻塞读，新读见新版本。"""
    base_v = rag_pg["baseline_version"]
    rt_reader: asyncpg.Connection = await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_RUNTIME_DATABASE_URL"]), timeout=10
    )
    vals = {**_defaults(), "topK": 11}
    try:
        async with rt_reader.transaction(isolation="repeatable_read", readonly=True):
            v_in_tx_1 = await rt_reader.fetchrow(USER_ACTIVE_SQL)
            snap_in_tx_1 = int(v_in_tx_1["version_no"])
            in_flight_memory_cfg = json.loads(v_in_tx_1["config_snapshot"])
            assert snap_in_tx_1 == base_v

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                h = _admin_headers(rag_pg)
                resp = await asyncio.wait_for(
                    _put(client, h, vals, "在途事务期间调整 TopK", if_match=base_v), timeout=10.0
                )
                assert resp.status_code == 200, resp.text

            # 未结束的旧 REPEATABLE READ 事务内再次读：仍是旧版本（PG 快照隔离）
            v_in_tx_2 = await rt_reader.fetchrow(USER_ACTIVE_SQL)
            assert int(v_in_tx_2["version_no"]) == base_v

        # 事务结束后新请求读到新版本（AC-A07-03）
        v_after = await rt_reader.fetchrow(USER_ACTIVE_SQL)
        assert int(v_after["version_no"]) == base_v + 1
        assert json.loads(v_after["config_snapshot"])["topK"] == 11
        assert in_flight_memory_cfg["topK"] != 11  # 已受理轮次内存快照值不变（AC-A07-02）
    finally:
        await rt_reader.close()


async def test_pg_07_concurrent_put_same_if_match_exactly_one_wins(rag_pg: dict[str, Any]) -> None:
    base_v = rag_pg["baseline_version"]
    owner: asyncpg.Connection = rag_pg["owner"]
    h = _admin_headers(rag_pg)
    body_a = {**_defaults(), "topK": 6}
    body_b = {**_defaults(), "topK": 12}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r1, r2 = await asyncio.gather(
            _put(client, h, body_a, "并发A", if_match=base_v),
            _put(client, h, body_b, "并发B", if_match=base_v),
        )
    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 409], (r1.status_code, r2.text, r2.status_code)

    count_active = await owner.fetchval(
        "SELECT count(*) FROM public.rag_config_versions WHERE is_active = true"
    )
    assert count_active == 1
    max_v = await owner.fetchval("SELECT max(version_no) FROM public.rag_config_versions")
    assert max_v == base_v + 1  # 只新增了一个版本
    audits_count = await owner.fetchval(
        "SELECT count(*) FROM public.audit_logs WHERE action = 'rag_config.update' "
        "AND detail->>'versionNo' = $1",
        str(base_v + 1),
    )
    assert int(audits_count) == 1


async def test_pg_08_restore_default_and_repeat_all_write_audit(rag_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    base_v = rag_pg["baseline_version"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        h = _admin_headers(rag_pg)
        r1 = await _put(client, h, {**_defaults(), "topK": 14}, "先改成 14", if_match=base_v)
        assert r1.status_code == 200
        r2 = await _put(client, h, _defaults(), "恢复默认参数", if_match=base_v + 1)
        assert r2.status_code == 200 and r2.json()["versionNo"] == base_v + 2
        assert r2.json()["values"] == _defaults()
        # 相同默认值再提交一次：仍生成新版本并写审计（不做值去重）
        r3 = await _put(client, h, _defaults(), "再次确认恢复默认", if_match=base_v + 2)
        assert r3.status_code == 200 and r3.json()["versionNo"] == base_v + 3

    flags = await owner.fetch(
        "SELECT detail->>'resetToDefault' AS flag FROM public.audit_logs "
        "WHERE action = 'rag_config.update' AND detail->>'versionNo' IN ($1, $2) ORDER BY id",
        str(base_v + 2),
        str(base_v + 3),
    )
    assert [r["flag"] for r in flags] == ["true", "true"]


async def test_pg_09_db_check_rejects_bad_dict_and_snapshot_json(rag_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO public.rag_config_values (config_key, value_type, "
            "default_value, description, sort_order) "
            "VALUES ('chunkSize', 'integer', '500'::jsonb, '非白名单', 99)"
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "UPDATE public.rag_config_values SET default_value = '\"bad\"'::jsonb "
            "WHERE config_key = 'topK'"
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO public.rag_config_versions (version_no, config_snapshot, "
            "is_active, change_reason) "
            "VALUES ($1, '{\"topK\": 5}'::jsonb, false, '缺键脏快照')",
            rag_pg["baseline_version"] + 50,
        )


async def test_pg_10_immutable_trigger_blocks_content_update_even_for_owner(
    rag_pg: dict[str, Any],
) -> None:
    owner: asyncpg.Connection = rag_pg["owner"]
    active_id = await owner.fetchval(
        "SELECT id FROM public.rag_config_versions WHERE is_active = true"
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "UPDATE public.rag_config_versions SET change_reason = '篡改原因' WHERE id = $1",
            active_id,
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "UPDATE public.rag_config_versions SET config_snapshot = config_snapshot "
            "|| '{\"topK\": 2}'::jsonb "
            "WHERE id = $1",
            active_id,
        )


async def test_pg_11_audit_query_endpoint_can_find_rag_config_change(
    rag_pg: dict[str, Any],
) -> None:
    base_v = rag_pg["baseline_version"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        h = _admin_headers(rag_pg)
        put_r = await _put(
            client, h, {**_defaults(), "topK": 6}, "TC39审计可查验证", if_match=base_v
        )
        assert put_r.status_code == 200
        q = await client.get(
            AUDIT_URL, params={"action": "rag_config.update", "pageSize": 50}, headers=h
        )
        assert q.status_code == 200, q.text
        items = q.json()["items"]
        matched = [item for item in items if item["detail"].get("versionNo") == base_v + 1]
        assert matched and matched[0]["targetType"] == "rag_config"
        assert matched[0]["detail"]["after"]["topK"] == 6
