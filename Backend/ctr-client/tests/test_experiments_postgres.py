"""FR-A13 实验台严格真库 PG 测试：权限触发器、并发幂等、租约回收、盲测仲裁与零副作用。"""

from __future__ import annotations

import asyncio
import json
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
from campusqa_platform.db import (
    TestDatabaseSuite,
    normalize_database_url,
)
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.llm.llm_types import LlmStreamEvent, LlmStreamEventType, LlmUsage
from campusqa_shared.rag.embeddings import LocalHashEmbedding
from campusqa_shared.rag.rerank import RerankUnavailableError
from campusqa_shared.rag.retrieve import (
    fulltext_search,
    fulltext_search_sa,
    tokenize_query,
    vector_search,
    vector_search_sa,
)
from conftest import run_alembic
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import create_session_factory, get_db_session
from app.main import create_app
from app.modules.experiments.errors import UnlockPreconditionError
from app.modules.experiments.repository import ExperimentExecutionStore, unlock_offline_run
from app.modules.experiments.runner import ActiveExperimentRegistry
from app.workers.experiment_worker import run_experiment_worker_once

_TEST_SECRET = secrets.token_hex(32)


class _FakeRouter:
    calls: list[dict[str, Any]] = []

    async def stream_events(self, **kwargs: Any) -> AsyncIterator[LlmStreamEvent]:
        _FakeRouter.calls.append(dict(kwargs))
        yield LlmStreamEvent(
            type=LlmStreamEventType.DELTA,
            delta="根据奖学金管理办法，符合条件的学生可以申请校级奖学金[1]。",
            model="fake-llm-2026",
        )
        yield LlmStreamEvent(
            type=LlmStreamEventType.FINISHED,
            delta="",
            model="fake-llm-2026",
            usage=LlmUsage(prompt_tokens=120, completion_tokens=28, total_tokens=148),
        )

    async def aclose(self) -> None:
        return None


class _FakeReranker:
    async def score_pairs(self, query: str, docs: list[str]) -> list[float]:
        return [3.0 for _ in docs]


class _FailingReranker:
    async def score_pairs(self, query: str, docs: list[str]) -> list[float]:
        raise RerankUnavailableError("injected reranker outage")


@pytest.fixture
async def exp_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
    port_owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_pg = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    runtime_factory = create_session_factory(suite.runtime_url)
    assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"

    suffix = uuid4().hex[:10]
    user_ids: list[int] = []
    dept_ids: list[int] = []
    topic_ids: list[int] = []
    doc_ids: list[int] = []
    tracked_run_ids: list[int] = []
    extra_cfg_ids: list[int] = []
    old_active_cfg_id: int | None = None
    test_app = None
    client: httpx.AsyncClient | None = None

    try:
        async with port_owner.transaction():
            # 前序测试可能显式插入固定 id（OVERRIDING SYSTEM VALUE）导致序列落后于 max(id)，
            # 每个夹具在事务内先按 max(id) 校准本批用到的 identity 序列，免疫跨文件顺序差异。
            for seq_tbl in (
                "users",
                "departments",
                "topics",
                "documents",
                "document_versions",
                "chunks",
            ):
                await port_owner.execute(
                    f"SELECT setval(pg_get_serial_sequence('public.{seq_tbl}', 'id'), "
                    f"GREATEST(1, (SELECT COALESCE(MAX(id), 0) FROM public.{seq_tbl})))"
                )
            u_admin_a = await port_owner.fetchval(
                "INSERT INTO public.users(username, password_hash, role, nickname) "
                "VALUES ($1, 'hash', 'admin', '实验甲') RETURNING id",
                f"exp_aa_{suffix}",
            )
            u_admin_b = await port_owner.fetchval(
                "INSERT INTO public.users(username, password_hash, role, nickname) "
                "VALUES ($1, 'hash', 'admin', '实验乙') RETURNING id",
                f"exp_bb_{suffix}",
            )
            u_admin_c = await port_owner.fetchval(
                "INSERT INTO public.users(username, password_hash, role, nickname) "
                "VALUES ($1, 'hash', 'admin', '实验丙') RETURNING id",
                f"exp_cc_{suffix}",
            )
            u_plain = await port_owner.fetchval(
                "INSERT INTO public.users(username, password_hash, role, nickname) "
                "VALUES ($1, 'hash', 'user', '普通生') RETURNING id",
                f"exp_uu_{suffix}",
            )
            user_ids.extend([u_admin_a, u_admin_b, u_admin_c, u_plain])

            dept_id = await port_owner.fetchval(
                "INSERT INTO public.departments(name, sort_order, enabled) "
                "VALUES ($1, 987, true) RETURNING id",
                f"实验部门_{suffix}",
            )
            dept_ids.append(dept_id)

            question = "学生奖学金申请条件是什么"
            from campusqa_shared.rag.frame import classify_topic_name

            from app.modules.experiments.freeze import resolve_topic_id

            topic_rows = await port_owner.fetch(
                "SELECT id, name FROM public.topics WHERE enabled = true"
            )
            tid = resolve_topic_id(
                topic_rows,
                question=question,
                topic_name_hint=classify_topic_name(question),
            )
            if tid is None:
                tid = await port_owner.fetchval(
                    "INSERT INTO public.topics(name, sort_order, enabled) "
                    "VALUES ($1, 986, true) RETURNING id",
                    f"实验主题_{suffix}",
                )
                topic_ids.append(int(tid))

            doc_id = await port_owner.fetchval(
                "INSERT INTO public.documents(title, dept_id, topic_id, uploaded_by, "
                "status, publish_status, current_version) "
                "VALUES ($1, $2, $3, $4, 'ready', 'published', 1) RETURNING id",
                f"奖学金管理办法_{suffix}",
                dept_id,
                tid,
                u_admin_a,
            )
            doc_ids.append(doc_id)
            await port_owner.fetchval(
                "INSERT INTO public.document_versions "
                "(document_id, version_no, created_by, title, dept_id, topic_id, file_name, "
                "file_type, file_size, file_hash, storage_path, status, stage, progress, "
                "chunk_count, embedding_model, valid_from, published_at) "
                "VALUES ($1, 1, $2, $3, $4, $5, 'exp.pdf', 'pdf', 100, repeat('a', 64), "
                "$6, 'ready', 'ready', 100, 3, $7, DATE '2026-01-01', now()) RETURNING id",
                doc_id,
                u_admin_a,
                f"奖学金管理办法_{suffix}",
                dept_id,
                tid,
                f"synthetic/{suffix}/exp.pdf",
                LocalHashEmbedding().model_id,
            )
            emb = LocalHashEmbedding()
            chunk_ids: list[int] = []
            for idx in range(3):
                content = (
                    f"学生奖学金申请基本条件第{idx + 1}条："
                    "遵纪守法、品学兼优且按时完成学业的学生可以申请校级奖学金。"
                )
                qv = await emb.embed_query(content)
                vec_literal = "[" + ",".join(f"{x:.6f}" for x in qv) + "]"
                search_text = " ".join(tokenize_query(content))
                cid = await port_owner.fetchval(
                    "INSERT INTO public.chunks "
                    "(document_id, version_no, chunk_index, page_no, page_end, char_start, "
                    "char_end, source_text, content, search_text, token_count, embedding, "
                    "embedding_model) "
                    "VALUES ($1, 1, $2, 1, 1, $3, $4, $5, $5, $6, 45, CAST($7 AS vector), $8) "
                    "RETURNING id",
                    doc_id,
                    idx + 1,
                    idx * 60,
                    idx * 60 + 45,
                    content,
                    search_text,
                    vec_literal,
                    emb.model_id,
                )
                chunk_ids.append(int(cid))

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        monkeypatch.setenv("EXPERIMENT_WORKER_ENABLED", "false")
        get_settings.cache_clear()

        test_app = create_app()
        test_app.state.experiment_registry = ActiveExperimentRegistry()
        store = AsyncMock(spec=AuthStore)
        role_map = {
            int(u_admin_a): "admin",
            int(u_admin_b): "admin",
            int(u_admin_c): "admin",
            int(u_plain): "user",
        }

        def _resolve(uid: Any, _jti: Any) -> User | None:
            r = role_map.get(int(uid))
            if r is None:
                return None
            return User(id=int(uid), username=f"u{uid}", role=r, nickname="实验员")

        store.resolve.side_effect = _resolve
        test_app.state.auth_store = store

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with runtime_factory() as session:
                yield session

        test_app.dependency_overrides[get_db_session] = _override_session
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app), base_url="http://test"
        )

        active_cfg = await port_owner.fetchrow(
            "SELECT id, version_no FROM public.rag_config_versions WHERE is_active = true LIMIT 1"
        )
        assert active_cfg is not None
        old_active_cfg_id = int(active_cfg["id"])

        ctx: dict[str, Any] = {
            "suite": suite,
            "owner": port_owner,
            "runtime_pg": runtime_pg,
            "runtime_factory": runtime_factory,
            "app": test_app,
            "client": client,
            "settings": get_settings(),
            "admin_a": int(u_admin_a),
            "admin_b": int(u_admin_b),
            "admin_c": int(u_admin_c),
            "plain_user": int(u_plain),
            "role_map": role_map,
            "doc_id": int(doc_id),
            "chunk_ids": chunk_ids,
            "topic_id": int(tid),
            "run_ids": tracked_run_ids,
            "cfg_ids": extra_cfg_ids,
            "old_active_cfg_id": old_active_cfg_id,
        }
        yield ctx
    finally:
        if client is not None:
            await client.aclose()
        if test_app is not None:
            test_app.dependency_overrides.clear()
        settings = get_settings()
        _ = settings

        # 先恢复 A07 原激活配置行，再删除测试新增配置版本（避免部分唯一索引冲突）
        try:
            async with port_owner.transaction():
                for cid in extra_cfg_ids:
                    await port_owner.execute(
                        "UPDATE public.rag_config_versions SET is_active = false WHERE id = $1",
                        cid,
                    )
                if old_active_cfg_id is not None:
                    await port_owner.execute(
                        "UPDATE public.rag_config_versions SET is_active = true WHERE id = $1",
                        old_active_cfg_id,
                    )
                if extra_cfg_ids:
                    await port_owner.execute(
                        "DELETE FROM public.rag_config_versions WHERE id = ANY($1::bigint[])",
                        extra_cfg_ids,
                    )
        except Exception:
            pass

        all_run_rows = await port_owner.fetch(
            "SELECT id FROM public.experiment_runs "
            "WHERE created_by = ANY($1::bigint[]) OR id = ANY($2::bigint[])",
            user_ids,
            tracked_run_ids,
        )
        remaining_ids = [int(r["id"]) for r in all_run_rows]
        original_run_ids = list(remaining_ids)
        all_item_ids: list[int] = []
        if remaining_ids:
            all_item_ids = [
                int(r["id"])
                for r in await port_owner.fetch(
                    "SELECT id FROM public.experiment_items WHERE run_id = ANY($1::bigint[])",
                    remaining_ids,
                )
            ]
        # 按叶子到根拓扑顺序删除（子批次先于父批次）
        for _round in range(20):
            if not remaining_ids:
                break
            leaf_rows = await port_owner.fetch(
                "SELECT id FROM public.experiment_runs WHERE id = ANY($1::bigint[]) "
                "AND id NOT IN ("
                "SELECT DISTINCT parent_run_id FROM public.experiment_runs "
                "WHERE parent_run_id = ANY($1::bigint[])"
                ")",
                remaining_ids,
            )
            leaf_ids = [int(r["id"]) for r in leaf_rows]
            if not leaf_ids:
                leaf_ids = list(remaining_ids)
            async with port_owner.transaction():
                await port_owner.execute(
                    "DELETE FROM public.experiment_ratings WHERE item_id IN "
                    "(SELECT id FROM public.experiment_items WHERE run_id = ANY($1::bigint[]))",
                    leaf_ids,
                )
                await port_owner.execute(
                    "DELETE FROM public.experiment_items WHERE run_id = ANY($1::bigint[])",
                    leaf_ids,
                )
                await port_owner.execute(
                    "DELETE FROM public.experiment_runs WHERE id = ANY($1::bigint[])",
                    leaf_ids,
                )
            leaf_set = set(leaf_ids)
            remaining_ids = [i for i in remaining_ids if i not in leaf_set]

        if all_item_ids:
            await port_owner.execute(
                "DELETE FROM public.audit_logs WHERE action = 'experiment.reap' "
                "AND target_id = ANY($1::bigint[])",
                all_item_ids,
            )
        if original_run_ids:
            await port_owner.execute(
                "DELETE FROM public.audit_logs WHERE action LIKE 'experiment.%' "
                "AND target_id = ANY($1::bigint[])",
                original_run_ids,
            )
        if user_ids:
            await port_owner.execute(
                "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])", user_ids
            )
            await port_owner.execute(
                "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])", user_ids
            )
        if doc_ids:
            await port_owner.execute(
                "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", doc_ids
            )
            # 外键 documents.current_version -> document_versions 要求先删 documents
            await port_owner.execute(
                "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
            )
            await port_owner.execute(
                "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])",
                doc_ids,
            )
        if topic_ids:
            await port_owner.execute(
                "DELETE FROM public.topics WHERE id = ANY($1::bigint[])", topic_ids
            )
        if dept_ids:
            await port_owner.execute(
                "DELETE FROM public.departments WHERE id = ANY($1::bigint[])", dept_ids
            )
        if user_ids:
            await port_owner.execute(
                "DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids
            )

        assert (
            await port_owner.fetchval(
                "SELECT count(*) FROM public.experiment_runs WHERE id = ANY($1::bigint[])",
                original_run_ids or [-1],
            )
            == 0
        )
        assert (
            await port_owner.fetchval(
                "SELECT count(*) FROM public.experiment_ratings WHERE item_id = ANY($1::bigint[])",
                all_item_ids or [-1],
            )
            == 0
        )
        assert (
            await port_owner.fetchval(
                "SELECT count(*) FROM public.users WHERE id = ANY($1::bigint[])", user_ids
            )
            == 0
        )
        assert (
            await port_owner.fetchval(
                "SELECT count(*) FROM public.documents WHERE id = ANY($1::bigint[])",
                doc_ids or [-1],
            )
            == 0
        )
        assert (
            await port_owner.fetchval("SELECT version_num FROM public.alembic_version")
            == "0020_experiment_custom_arms"
        )

        await runtime_factory.kw["bind"].dispose()
        await runtime_pg.close()
        await port_owner.close()
        get_settings.cache_clear()


def _token(ctx: dict[str, Any], uid: int) -> str:
    now = datetime.now(UTC).replace(microsecond=0)
    role = ctx["role_map"][uid]
    user = User(id=uid, username=f"u{uid}", role=role, nickname="实验员")
    return encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=get_settings().jwt_secret.get_secret_value(),
    )


def _h(ctx: dict[str, Any], uid: int, **extra: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {_token(ctx, uid)}"}
    headers.update(extra)
    return headers


async def _fresh_snapshot_id(ctx: dict[str, Any], uid: int) -> str:
    resp = await ctx["client"].get(
        "/api/v1/admin/experiments?page=1&pageSize=1", headers=_h(ctx, uid)
    )
    assert resp.status_code == 200
    return str(resp.json()["currentSnapshot"]["snapshotId"])


def _today_iso() -> str:
    from app.modules.experiments.constants import BEIJING

    return datetime.now(BEIJING).date().isoformat()


async def _post_run(
    ctx: dict[str, Any],
    uid: int,
    *,
    groups: list[str] | None = None,
    question: str = "学生奖学金申请条件是什么",
    snapshot_id: str | None = None,
    idem_key: str | None = None,
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    snap = snapshot_id or await _fresh_snapshot_id(ctx, uid)
    payload: dict[str, Any] = {
        "question": question,
        "groups": groups or ["B", "C"],
        "asOf": _today_iso(),
        "snapshotId": snap,
    }
    if extra:
        payload.update(extra)
    return await ctx["client"].post(
        "/api/v1/admin/experiments",
        json=payload,
        headers=_h(ctx, uid, **{"Idempotency-Key": idem_key or str(uuid4())}),
    )


async def _drive_worker(
    ctx: dict[str, Any], *, reranker: Any = None, limit_rounds: int = 30
) -> int:
    rounds = 0
    for _ in range(limit_rounds):
        n = await run_experiment_worker_once(
            ctx["runtime_factory"],
            get_settings(),
            router_factory=_FakeRouter,
            reranker=reranker or _FakeReranker(),
            concurrency=4,
            lease_seconds=60,
        )
        if n == 0:
            break
        rounds += n
    return rounds


async def _seed_offline_from_sandbox(
    ctx: dict[str, Any],
    sandbox_run_id: int,
    *,
    groups: list[str] | None = None,
    blind: bool = True,
    with_a: bool = False,
) -> int:
    owner = ctx["owner"]
    row = await owner.fetchrow(
        "SELECT question, as_of, frozen_spec FROM public.experiment_runs WHERE id = $1",
        sandbox_run_id,
    )
    frozen = (
        json.loads(row["frozen_spec"])
        if isinstance(row["frozen_spec"], str)
        else dict(row["frozen_spec"])
    )
    g_list = groups or (["A", "B", "C"] if with_a else ["B", "C"])
    frozen["blind"] = blind
    aliases = ["方案甲", "方案乙", "方案丙", "方案丁", "方案戊"]
    frozen["blindAliasMap"] = {g: aliases[i] for i, g in enumerate(g_list)}
    frozen["runOrder"] = list(g_list)
    est_calls = sum(1 for _ in g_list)
    off_id = await owner.fetchval(
        "INSERT INTO public.experiment_runs "
        "(kind, status, question, groups, as_of, frozen_spec, estimated_calls, created_by, "
        "revision, started_at, finished_at) "
        "VALUES ('offline', 'succeeded', $1, $2, $3, CAST($4 AS jsonb), $5, $6, 1, now(), now()) "
        "RETURNING id",
        row["question"],
        g_list,
        row["as_of"],
        json.dumps(frozen, ensure_ascii=False),
        est_calls,
        ctx["admin_b"],
    )
    ctx["run_ids"].append(int(off_id))
    for g in g_list:
        await owner.execute(
            "INSERT INTO public.experiment_items "
            "(run_id, group_code, status, outcome, visible_answer, citations_snapshot, "
            "stage_metrics, started_at, finished_at, attempt_count, revision) "
            "VALUES ($1, $2, 'succeeded', 'answered', $3, '{}', '{}', now(), now(), 1, 1)",
            off_id,
            g,
            f"{g} 组离线归档答案快照内容",
        )
    return int(off_id)


# PG-01 / PG-02 最小权限与约束负例
async def test_pg_schema_runtime_privileges_and_check_guards(exp_pg: dict[str, Any]) -> None:
    runtime = exp_pg["runtime_pg"]
    owner = exp_pg["owner"]
    uid = exp_pg["admin_a"]
    resp = await _post_run(exp_pg, uid, groups=["B", "C"])
    assert resp.status_code == 202
    run_id = int(resp.json()["runId"])
    exp_pg["run_ids"].append(run_id)

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute(
            "UPDATE public.experiment_runs SET created_at = now() WHERE id=$1", run_id
        )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("DELETE FROM public.experiment_runs WHERE id=$1", run_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("TRUNCATE public.experiment_items")
    tx = runtime.transaction()
    await tx.start()
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute("LOCK TABLE public.experiment_runs IN SHARE ROW EXCLUSIVE MODE")
    finally:
        await tx.rollback()

    assert await runtime.fetchval(
        "SELECT has_column_privilege($1, $2, $3, 'UPDATE')",
        "campusqa_app",
        "public.experiment_runs",
        "status",
    )
    assert await runtime.fetchval(
        "SELECT has_column_privilege($1, $2, $3, 'UPDATE')",
        "campusqa_app",
        "public.experiment_items",
        "final_verdict",
    )

    # CHECK 负例（owner 自动提交，失败不留半行）：question 首尾空白、revision=0
    frozen_text = await owner.fetchval(
        "SELECT frozen_spec::text FROM public.experiment_runs WHERE id=$1", run_id
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO public.experiment_runs "
            "(kind, status, question, groups, as_of, frozen_spec, estimated_calls, created_by) "
            "VALUES ('sandbox', 'queued', ' 首尾有空格 ', "
            "ARRAY['B','C'], CURRENT_DATE, $1::jsonb, 3, $2)",
            frozen_text,
            uid,
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO public.experiment_runs "
            "(kind, status, question, groups, as_of, "
            "frozen_spec, estimated_calls, created_by, revision) "
            "VALUES ('sandbox', 'queued', '合法题面', "
            "ARRAY['B','C'], CURRENT_DATE, $1::jsonb, 3, $2, 0)",
            frozen_text,
            uid,
        )


# TC54 鉴权与跨管理员隔离 + offline 共享只读
async def test_pg_tc54_auth_matrix_and_offline_shared_access(exp_pg: dict[str, Any]) -> None:
    client = exp_pg["client"]
    admin_a, admin_b, plain = exp_pg["admin_a"], exp_pg["admin_b"], exp_pg["plain_user"]
    anon_urls = [
        ("GET", "/api/v1/admin/experiments"),
        ("POST", "/api/v1/admin/experiments"),
        ("GET", "/api/v1/admin/experiments/1"),
        ("POST", "/api/v1/admin/experiments/1/cancel"),
        ("POST", "/api/v1/admin/experiments/1/ratings"),
    ]
    for method, url in anon_urls:
        r_anon = await client.request(method, url)
        assert r_anon.status_code == 401 and r_anon.json()["code"] == "AUTH_EXPIRED"
        r_plain = await client.request(method, url, headers=_h(exp_pg, plain))
        assert r_plain.status_code == 403 and r_plain.json()["code"] == "FORBIDDEN"

    r = await _post_run(exp_pg, admin_a, groups=["B", "C"])
    assert r.status_code == 202
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)

    r_other_detail = await client.get(
        f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, admin_b)
    )
    assert r_other_detail.status_code == 404 and r_other_detail.json()["code"] == "NOT_FOUND"
    r_other_cancel = await client.post(
        f"/api/v1/admin/experiments/{run_id}/cancel", json={}, headers=_h(exp_pg, admin_b)
    )
    assert r_other_cancel.status_code == 404
    item_id = (
        await exp_pg["owner"].fetchrow(
            "SELECT id FROM public.experiment_items WHERE run_id=$1 LIMIT 1", run_id
        )
    )["id"]
    r_other_rate = await client.post(
        f"/api/v1/admin/experiments/{run_id}/ratings",
        json={"itemId": str(item_id), "verdict": "correct", "reason": "越权评分"},
        headers=_h(exp_pg, admin_b),
    )
    assert r_other_rate.status_code == 404 and r_other_rate.json()["code"] == "NOT_FOUND"

    # offline 对所有管理员可读，含 A 组只读可见；取消 offline 不改写
    off_id = await _seed_offline_from_sandbox(exp_pg, run_id, with_a=True, blind=False)
    r_off_a = await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, admin_a))
    r_off_b = await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, admin_b))
    assert r_off_a.status_code == 200 and r_off_b.status_code == 200
    assert r_off_a.json()["groupMasked"] is False
    item_codes = sorted(it["groupCode"] for it in r_off_a.json()["items"])
    assert item_codes == ["A", "B", "C"]
    r_off_cancel = await client.post(
        f"/api/v1/admin/experiments/{off_id}/cancel", json={}, headers=_h(exp_pg, admin_a)
    )
    assert r_off_cancel.status_code == 200 and r_off_cancel.json()["changed"] is False
    assert r_off_cancel.json()["status"] == "succeeded"


# PG 创建参数 422 / 快照过期 429 预算
async def test_pg_create_validation_snapshot_stale_and_daily_budget(
    exp_pg: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = exp_pg["client"]
    uid = exp_pg["admin_a"]
    snap = await _fresh_snapshot_id(exp_pg, uid)
    for bad_payload in (
        {"question": "奖学金条件", "groups": ["A", "B"], "asOf": _today_iso(), "snapshotId": snap},
        {"question": "奖学金条件", "groups": ["B"], "asOf": _today_iso(), "snapshotId": snap},
        {
            "question": "我的电话13800138000",
            "groups": ["B", "C"],
            "asOf": _today_iso(),
            "snapshotId": snap,
        },
        {
            "question": "奖学金条件",
            "groups": ["B", "C"],
            "asOf": _today_iso(),
            "snapshotId": snap,
            "kind": "offline",
        },
        {"question": "奖学金条件", "groups": ["B", "C"], "asOf": _today_iso(), "snapshotId": "bad"},
    ):
        r = await client.post(
            "/api/v1/admin/experiments",
            json=bad_payload,
            headers=_h(exp_pg, uid, **{"Idempotency-Key": str(uuid4())}),
        )
        assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"
        assert r.headers.get("cache-control") == "no-store"

    stale_snap = "csnap_" + "f" * 64
    r_stale = await _post_run(exp_pg, uid, groups=["B", "C"], snapshot_id=stale_snap)
    assert r_stale.status_code == 409 and r_stale.json()["code"] == "VERSION_CHANGED"

    # 缺 Idempotency-Key / 非 UUID / 重复头全部 400
    body = {
        "question": "奖学金条件",
        "groups": ["B", "C"],
        "asOf": _today_iso(),
        "snapshotId": snap,
    }
    r_no_key = await client.post("/api/v1/admin/experiments", json=body, headers=_h(exp_pg, uid))
    assert r_no_key.status_code == 400 and r_no_key.json()["code"] == "BAD_REQUEST"
    r_bad_key = await client.post(
        "/api/v1/admin/experiments",
        json=body,
        headers=_h(exp_pg, uid, **{"Idempotency-Key": "not-uuid"}),
    )
    assert r_bad_key.status_code == 400

    # 日预算边界：把限额调到已有 used + 本批 max_llm_calls 恰好相等（通过），再加 1 拒绝 429
    settings = get_settings()
    monkeypatch.setattr(settings, "experiment_daily_llm_call_limit", 10)
    # 先造 8 明细配额占用：单次 groups 5 组 + 3 组 = 8 条明细
    r1 = await _post_run(exp_pg, uid, groups=["B", "C", "D", "E", "F"])
    assert r1.status_code == 202
    exp_pg["run_ids"].append(int(r1.json()["runId"]))
    r2 = await _post_run(exp_pg, uid, groups=["B", "C", "D"])
    assert r2.status_code == 202
    exp_pg["run_ids"].append(int(r2.json()["runId"]))
    # 现在当日已提交明细数 8，把限额设为 8 时新建 2 组（8+2>8）必 429 且带 Retry-After
    monkeypatch.setattr(settings, "experiment_daily_llm_call_limit", 8)
    r3 = await _post_run(exp_pg, uid, groups=["B", "C"])
    assert r3.status_code == 429 and r3.json()["code"] == "RATE_LIMITED"
    assert r3.headers.get("retry-after") is not None and int(r3.headers["retry-after"]) >= 1


# TC55 / TC56 全臂执行、阶段与配置冻结核对
async def test_pg_tc55_all_arms_execute_and_stage_fidelity(exp_pg: dict[str, Any]) -> None:
    uid = exp_pg["admin_a"]
    snap = await _fresh_snapshot_id(exp_pg, uid)
    r = await _post_run(exp_pg, uid, groups=["F", "D", "B", "E", "C"], snapshot_id=snap)
    assert r.status_code == 202
    body = r.json()
    run_id = int(body["runId"])
    exp_pg["run_ids"].append(run_id)
    assert body["groups"] == ["B", "C", "D", "E", "F"]
    assert body["estimatedCalls"] == 11 and body["status"] == "queued"

    done = await _drive_worker(exp_pg)
    assert done == 5

    detail_r = await exp_pg["client"].get(
        f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid)
    )
    assert detail_r.status_code == 200
    det = detail_r.json()
    assert det["status"] == "succeeded"
    assert det["progress"] == 100 and det["succeededItemCount"] == 5
    assert det["frozenSpec"]["snapshotId"] == snap
    assert det["frozenSpec"]["configSnapshot"]["topK"] >= 1
    assert det["notice"] and "不作办事依据" in det["notice"]
    assert [it["groupCode"] for it in det["items"]] == ["B", "C", "D", "E", "F"]
    by_group = {it["groupCode"]: it for it in det["items"]}
    for code, item in by_group.items():
        assert item["status"] == "succeeded"
        stages = {s["stage"]: s for s in item["stageMetrics"]["stages"]}
        assert set(stages) == {"scope", "rewrite", "retrieve", "rerank", "generate", "verify"}
        if code in ("B", "C", "D"):
            assert stages["rerank"]["status"] == "not_applicable"
            assert stages["rerank"]["ms"] is None
        if code in ("B", "C", "D", "E"):
            assert stages["verify"]["status"] == "not_applicable"
            assert item["citationsSnapshot"]["sentenceVerification"] == "not_applied"
        assert isinstance(item["visibleAnswer"], str) and item["visibleAnswer"].strip()
        assert item["stageMetrics"]["usage"]["totalTokens"] == 148
        assert item["stageMetrics"]["cost"]["amount"] is None
    # E/F 重排执行过且有真实 rerankScore
    assert by_group["E"]["stageMetrics"]["rerank"]["executed"] is True
    assert by_group["F"]["citationsSnapshot"]["sentenceVerification"] == "applied"


async def test_pg_custom_rerank_arms_isolated_budget_trace_and_rerun(
    exp_pg: dict[str, Any],
) -> None:
    uid, other = exp_pg["admin_a"], exp_pg["admin_b"]
    client = exp_pg["client"]
    owner = exp_pg["owner"]
    snap = await _fresh_snapshot_id(exp_pg, uid)
    custom_arms = [
        {
            "armKey": "bge_off",
            "label": "关闭重排",
            "scheme": {"retrieval": "rrf", "rerankEngine": "disabled", "topK": 2},
        },
        {
            "armKey": "bm25a03",
            "label": "BM25 α=0.3",
            "scheme": {
                "retrieval": "rrf",
                "rerankEngine": "bm25_rrf",
                "bm25Alpha": 0.3,
                "topK": 2,
            },
        },
    ]
    payload: dict[str, Any] = {
        "question": "学生奖学金申请条件是什么",
        "asOf": _today_iso(),
        "snapshotId": snap,
        "customArms": custom_arms,
    }
    r = await client.post(
        "/api/v1/admin/experiments",
        json=payload,
        headers=_h(exp_pg, uid, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r.status_code == 202, r.text
    accepted = r.json()
    run_id = int(accepted["runId"])
    exp_pg["run_ids"].append(run_id)
    assert accepted["mode"] == "custom" and accepted["groups"] == []
    assert accepted["targetGroups"] == ["bge_off", "bm25a03"]
    assert len(accepted["customArms"]) == 2
    assert accepted["estimatedCalls"] == 4

    stored_run = await owner.fetchrow(
        "SELECT groups FROM public.experiment_runs WHERE id=$1", run_id
    )
    assert list(stored_run["groups"]) == ["bge_off", "bm25a03"]
    stored_codes = [
        str(row["group_code"])
        for row in await owner.fetch(
            "SELECT group_code FROM public.experiment_items WHERE run_id=$1 ORDER BY group_code",
            run_id,
        )
    ]
    assert stored_codes == ["bge_off", "bm25a03"]

    assert await _drive_worker(exp_pg) == 2
    det_r = await client.get(
        f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid)
    )
    assert det_r.status_code == 200, det_r.text
    det = det_r.json()
    assert det["status"] == "succeeded" and det["mode"] == "custom"
    assert det["groups"] == [] and det["groupCount"] == 2
    assert det["frozenSpec"]["mode"] == "custom"
    assert det["frozenSpec"]["customSchemaVersion"] == "custom-arm-v1"
    assert det["frozenSpec"]["budget"]["estimatedCalls"] == 4
    assert len(det["frozenSpec"]["customArms"]) == 2
    assert any(ref["armKey"] == "E4" and ref["online"] is False for ref in det["offlineReferences"])
    by_key = {it["groupCode"]: it for it in det["items"]}
    assert set(by_key) == {"bge_off", "bm25a03"}
    assert by_key["bge_off"]["groupLabel"] == "关闭重排"
    assert by_key["bm25a03"]["groupLabel"] == "BM25 α=0.3"
    assert by_key["bm25a03"]["stageMetrics"]["rerank"]["executed"] is True
    assert by_key["bm25a03"]["stageMetrics"]["rerank"]["engine"] == "bm25_rrf"
    assert by_key["bm25a03"]["stageMetrics"]["rerank"]["threshold"] is None
    assert by_key["bm25a03"]["stageMetrics"]["rerank"]["bm25Alpha"] == 0.3
    assert by_key["bge_off"]["stageMetrics"]["rerank"]["executed"] is False
    assert by_key["bge_off"]["stageMetrics"]["rerank"]["engine"] == "disabled"
    bm_candidates = by_key["bm25a03"]["citationsSnapshot"]["candidates"]
    off_candidates = by_key["bge_off"]["citationsSnapshot"]["candidates"]
    assert bm_candidates and all(c["rerankEngine"] == "bm25_rrf" for c in bm_candidates)
    assert off_candidates and all(c["rerankEngine"] == "disabled" for c in off_candidates)
    assert all(c["rerankScore"] is None for c in off_candidates)
    assert det["frozenSpec"]["arms"][0]["groupCode"] in {"bm25a03", "bge_off"}

    other_r = await client.get(
        f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, other)
    )
    assert other_r.status_code == 404

    rerun_payload = {
        **payload,
        "parentRunId": str(run_id),
        "rerunGroups": ["bm25a03"],
    }
    child_r = await client.post(
        "/api/v1/admin/experiments",
        json=rerun_payload,
        headers=_h(exp_pg, uid, **{"Idempotency-Key": str(uuid4())}),
    )
    assert child_r.status_code == 202, child_r.text
    child = child_r.json()
    child_id = int(child["runId"])
    exp_pg["run_ids"].append(child_id)
    assert child["mode"] == "custom" and child["groups"] == []
    assert child["targetGroups"] == ["bm25a03"]
    child_det = (
        await client.get(f"/api/v1/admin/experiments/{child_id}", headers=_h(exp_pg, uid))
    ).json()
    assert len(child_det["items"]) == 1
    assert child_det["items"][0]["groupCode"] == "bm25a03"
    assert child_det["rerunInfo"]["targetGroups"] == ["bm25a03"]
    assert child_det["frozenSpec"]["mode"] == "custom"
    assert await _drive_worker(exp_pg) == 1
    child_done = (
        await client.get(f"/api/v1/admin/experiments/{child_id}", headers=_h(exp_pg, uid))
    ).json()
    assert child_done["status"] == "succeeded"
    assert child_done["items"][0]["stageMetrics"]["rerank"]["engine"] == "bm25_rrf"


# TC57 部分失败与取消幂等、终态不可改写
async def test_pg_tc57_partial_failed_and_cancel_idempotency(exp_pg: dict[str, Any]) -> None:
    uid = exp_pg["admin_a"]
    client = exp_pg["client"]
    r = await _post_run(exp_pg, uid, groups=["D", "E", "F"])
    assert r.status_code == 202
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)

    await _drive_worker(exp_pg, reranker=_FailingReranker())
    det = (await client.get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))).json()
    assert det["status"] == "partial_failed"
    by_g = {it["groupCode"]: it for it in det["items"]}
    assert by_g["D"]["status"] == "succeeded"
    assert by_g["E"]["status"] == "failed" and by_g["E"]["errorCode"] == "RERANK_UNAVAILABLE"
    assert by_g["F"]["status"] == "failed" and by_g["F"]["errorCode"] == "RERANK_UNAVAILABLE"
    assert by_g["E"]["finalVerdict"] is None

    # 终态后重复取消幂等不改写 revision/updated_at
    c1 = await client.post(
        f"/api/v1/admin/experiments/{run_id}/cancel", json={}, headers=_h(exp_pg, uid)
    )
    assert c1.status_code == 200 and c1.json()["changed"] is False
    det2 = (await client.get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))).json()
    assert det2["status"] == "partial_failed" and det2["revision"] == det["revision"]
    assert det2["updatedAt"] == det["updatedAt"]

    # 排队中取消：全部 queued 转 cancelled，状态为 cancelled
    r2 = await _post_run(exp_pg, uid, groups=["B", "D"])
    run2 = int(r2.json()["runId"])
    exp_pg["run_ids"].append(run2)
    ca = await client.post(
        f"/api/v1/admin/experiments/{run2}/cancel", json={}, headers=_h(exp_pg, uid)
    )
    cb = await client.post(
        f"/api/v1/admin/experiments/{run2}/cancel", json={}, headers=_h(exp_pg, uid)
    )
    assert (
        ca.status_code == 200
        and ca.json()["status"] == "cancelled"
        and ca.json()["changed"] is True
    )
    assert cb.status_code == 200 and cb.json()["changed"] is False
    assert cb.json()["revision"] == ca.json()["revision"]
    assert cb.json()["finishedAt"] == ca.json()["finishedAt"]


# 盲测遮蔽、双人分歧提示、第三人仲裁与受控解封幂等
async def test_pg_offline_blind_arbitration_and_unlock_guard(exp_pg: dict[str, Any]) -> None:
    uid_a, uid_b, uid_c = exp_pg["admin_a"], exp_pg["admin_b"], exp_pg["admin_c"]
    client = exp_pg["client"]
    # 先跑一个沙盒批次拿 frozen_spec 再建 offline 盲测
    r = await _post_run(exp_pg, uid_a, groups=["B", "C"])
    base_run = int(r.json()["runId"])
    exp_pg["run_ids"].append(base_run)
    off_id = await _seed_offline_from_sandbox(exp_pg, base_run, groups=["B", "C"], blind=True)

    det0 = (
        await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert det0["groupMasked"] is True and det0["groups"] == []
    assert det0["blindNotice"] is not None
    raw_text = json.dumps(det0, ensure_ascii=False)
    assert '"groupCode": "B"' not in raw_text and '"groupCode":"B"' not in raw_text
    assert all(it["groupCode"] is None for it in det0["items"])

    # 未完成双人评分前内部解封拒绝
    async with exp_pg["runtime_factory"]() as s:
        with pytest.raises(UnlockPreconditionError):
            await unlock_offline_run(
                s, run_id=off_id, actor_id=uid_a, reason="未评分解封测试", request_id="unl-early"
            )

    items_ids = [int(it["itemId"]) for it in det0["items"]]
    # 第一项由 B、C 两位评分人产生分歧
    i0 = str(items_ids[0])
    r_b = await client.post(
        f"/api/v1/admin/experiments/{off_id}/ratings",
        json={"itemId": i0, "verdict": "correct", "reason": "乙认为正确"},
        headers=_h(exp_pg, uid_b),
    )
    assert r_b.status_code == 201
    r_c = await client.post(
        f"/api/v1/admin/experiments/{off_id}/ratings",
        json={"itemId": i0, "verdict": "incorrect", "reason": "丙认为错误"},
        headers=_h(exp_pg, uid_c),
    )
    assert r_c.status_code == 201

    det_view_a = (
        await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, uid_a))
    ).json()
    view_item0 = next(it for it in det_view_a["items"] if int(it["itemId"]) == items_ids[0])
    assert view_item0["ratings"] == []  # 他人评分对未评过的甲仍屏蔽
    assert view_item0["ratingCount"] == 2
    assert view_item0["needsArbitration"] is True
    assert view_item0["finalVerdict"] is None
    # 甲看不到 B 的组名/结论值：序列化不含 verdict 值? 评分区自身结论仅在提交后可见
    assert "乙认为正确" not in json.dumps(det_view_a, ensure_ascii=False)

    # 甲作为第 3 位不同复核人仲裁 → 一次写入 final_verdict
    r_arb = await client.post(
        f"/api/v1/admin/experiments/{off_id}/ratings",
        json={"itemId": i0, "verdict": "partial", "reason": "甲仲裁部分正确"},
        headers=_h(exp_pg, uid_a),
    )
    assert r_arb.status_code == 201
    assert r_arb.json()["verdict"] == "partial"

    # 仍有其它明细双人未评齐 → 仍拒绝解封
    async with exp_pg["runtime_factory"]() as s:
        with pytest.raises(UnlockPreconditionError):
            await unlock_offline_run(
                s, run_id=off_id, actor_id=uid_a, reason="其余未评齐", request_id="unl-mid"
            )

    for iid in items_ids[1:]:
        for actor, rev_key in ((uid_b, "b"), (uid_c, "c")):
            rr = await client.post(
                f"/api/v1/admin/experiments/{off_id}/ratings",
                json={
                    "itemId": str(iid),
                    "verdict": "correct",
                    "reason": f"双人一致评分 {rev_key}",
                },
                headers=_h(exp_pg, actor),
            )
            assert rr.status_code == 201

    async with exp_pg["runtime_factory"]() as session:
        unlocked = await unlock_offline_run(
            session,
            run_id=off_id,
            actor_id=uid_a,
            reason="双人评分与仲裁完成",
            request_id="unl-ok-1",
        )
    assert unlocked["unlocked_at"] is not None
    async with exp_pg["runtime_factory"]() as session:
        unlocked_again = await unlock_offline_run(
            session, run_id=off_id, actor_id=uid_a, reason="重复解封幂等", request_id="unl-ok-2"
        )
    assert unlocked_again["unlocked_at"] == unlocked["unlocked_at"]
    assert unlocked_again["revision"] == unlocked["revision"]

    det_after = (
        await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert det_after["groupMasked"] is False
    assert sorted(it["groupCode"] for it in det_after["items"]) == ["B", "C"]
    first_item_after = next(it for it in det_after["items"] if int(it["itemId"]) == items_ids[0])
    assert first_item_after["finalVerdict"] == "partial"
    assert len(first_item_after["ratings"]) == 3


# TC59 评分幂等、If-Match 冲突、非 succeeded 拒评
async def test_pg_tc59_rating_idempotency_and_if_match(exp_pg: dict[str, Any]) -> None:
    uid = exp_pg["admin_a"]
    other_admin = exp_pg["admin_b"]
    client = exp_pg["client"]
    r = await _post_run(exp_pg, uid, groups=["B", "C"])
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)
    await _drive_worker(exp_pg)
    det = (await client.get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))).json()
    iid = det["items"][0]["itemId"]
    url = f"/api/v1/admin/experiments/{run_id}/ratings"
    body = {"itemId": iid, "verdict": "correct", "reason": "要点核对一致"}

    r1 = await client.post(url, json=body, headers=_h(exp_pg, uid, **{"If-Match": "1"}))
    assert r1.status_code == 201
    rat1 = r1.json()
    assert rat1["reviewerId"] == str(uid) and rat1["revision"] == 1

    r_dup = await client.post(url, json=body, headers=_h(exp_pg, uid))
    assert r_dup.status_code == 200 and r_dup.json()["id"] == rat1["id"]
    assert r_dup.json()["revision"] == 1 and r_dup.json()["updatedAt"] == rat1["updatedAt"]

    changed = {"itemId": iid, "verdict": "partial", "reason": "改判部分正确"}
    r_no_im = await client.post(url, json=changed, headers=_h(exp_pg, uid))
    assert r_no_im.status_code == 400 and r_no_im.json()["code"] == "BAD_REQUEST"
    r_bad_im = await client.post(url, json=changed, headers=_h(exp_pg, uid, **{"If-Match": "abc"}))
    assert r_bad_im.status_code == 400
    r_stale_im = await client.post(url, json=changed, headers=_h(exp_pg, uid, **{"If-Match": "99"}))
    assert r_stale_im.status_code == 409 and r_stale_im.json()["code"] == "REVISION_CONFLICT"
    r_ok_im = await client.post(url, json=changed, headers=_h(exp_pg, uid, **{"If-Match": "1"}))
    assert r_ok_im.status_code == 200 and r_ok_im.json()["revision"] == 2

    cnt = await exp_pg["owner"].fetchval(
        "SELECT count(*) FROM public.experiment_ratings WHERE item_id=$1 AND reviewer_id=$2",
        int(iid),
        uid,
    )
    assert cnt == 1

    # 失败明细不可评分 409 INVALID_TRANSITION；跨批次 itemId 404
    r_fail = await _post_run(exp_pg, other_admin, groups=["D", "E"])
    run_fail = int(r_fail.json()["runId"])
    exp_pg["run_ids"].append(run_fail)
    # 未执行 worker，明细为 queued → 不可评分
    det_f = (
        await client.get(f"/api/v1/admin/experiments/{run_fail}", headers=_h(exp_pg, other_admin))
    ).json()
    f_iid = det_f["items"][0]["itemId"]
    r_q_rate = await client.post(
        f"/api/v1/admin/experiments/{run_fail}/ratings",
        json={"itemId": f_iid, "verdict": "correct", "reason": "未完成明细评分"},
        headers=_h(exp_pg, other_admin),
    )
    assert r_q_rate.status_code == 409 and r_q_rate.json()["code"] == "INVALID_TRANSITION"

    # 把 A 的 itemId 拿到 B 的 run 下评 → 跨批次 404
    r_cross = await client.post(
        f"/api/v1/admin/experiments/{run_fail}/ratings",
        json={"itemId": iid, "verdict": "correct", "reason": "跨批次"},
        headers=_h(exp_pg, other_admin),
    )
    assert r_cross.status_code == 404


# TC58 实验全流程对线上业务表零副作用
async def test_pg_tc58_zero_side_effects_on_online_business_tables(exp_pg: dict[str, Any]) -> None:
    owner = exp_pg["owner"]
    watch_tables = (
        "chat_sessions",
        "chat_messages",
        "message_citations",
        "feedbacks",
        "knowledge_gaps",
        "notifications",
        "quality_marks",
        "corrections",
    )
    before = {t: await owner.fetchval(f"SELECT count(*) FROM public.{t}") for t in watch_tables}
    before_rag_versions = await owner.fetchval("SELECT count(*) FROM public.rag_config_versions")

    uid = exp_pg["admin_a"]
    client = exp_pg["client"]
    r = await _post_run(exp_pg, uid, groups=["B", "D"])
    assert r.status_code == 202
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)
    await _drive_worker(exp_pg)
    det = (await client.get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))).json()
    iid = det["items"][0]["itemId"]
    rr = await client.post(
        f"/api/v1/admin/experiments/{run_id}/ratings",
        json={"itemId": iid, "verdict": "correct", "reason": "无线上污染核对"},
        headers=_h(exp_pg, uid),
    )
    assert rr.status_code in (200, 201)
    await client.post(
        f"/api/v1/admin/experiments/{run_id}/cancel", json={}, headers=_h(exp_pg, uid)
    )
    # 列表检索过滤接口正常读取实验域
    lr = await client.get(
        "/api/v1/admin/experiments?kind=sandbox&status=succeeded", headers=_h(exp_pg, uid)
    )
    assert lr.status_code == 200

    after = {t: await owner.fetchval(f"SELECT count(*) FROM public.{t}") for t in watch_tables}
    assert before == after
    assert (
        await owner.fetchval("SELECT count(*) FROM public.rag_config_versions")
        == before_rag_versions
    )


# TC59 / PG-17 运行中改 A07 默认配置不影响已冻结批次参数与执行入参
async def test_pg_tc59_a07_update_does_not_change_frozen_run(
    exp_pg: dict[str, Any],
) -> None:
    uid = exp_pg["admin_a"]
    owner = exp_pg["owner"]
    r = await _post_run(exp_pg, uid, groups=["B", "D"])
    assert r.status_code == 202
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)
    det_before = (
        await exp_pg["client"].get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))
    ).json()
    old_temp = det_before["frozenSpec"]["configSnapshot"]["temperature"]
    old_top_k = det_before["frozenSpec"]["configSnapshot"]["topK"]
    old_vno = det_before["frozenSpec"]["configVersionNo"]

    new_temp = 0.9 if abs(old_temp - 0.9) > 1e-6 else 0.77
    new_top_k = 3 if old_top_k != 3 else 7
    old_row = await owner.fetchrow(
        "SELECT id, config_snapshot FROM public.rag_config_versions WHERE id=$1",
        exp_pg["old_active_cfg_id"],
    )
    old_snap = (
        json.loads(old_row["config_snapshot"])
        if isinstance(old_row["config_snapshot"], str)
        else dict(old_row["config_snapshot"])
    )
    old_snap["temperature"] = new_temp
    old_snap["topK"] = new_top_k
    max_vno = await owner.fetchval(
        "SELECT COALESCE(MAX(version_no), 0) + 1 FROM public.rag_config_versions"
    )
    async with owner.transaction():
        new_cfg_id = await owner.fetchval(
            "INSERT INTO public.rag_config_versions "
            "(version_no, config_snapshot, is_active, change_reason, created_by) "
            "VALUES ($1, CAST($2 AS jsonb), false, 'g4a13 冻结隔离测试', $3) RETURNING id",
            max_vno,
            json.dumps(old_snap, ensure_ascii=False),
            uid,
        )
        await owner.execute(
            "UPDATE public.rag_config_versions SET is_active=false WHERE is_active=true"
        )
        await owner.execute(
            "UPDATE public.rag_config_versions SET is_active=true WHERE id=$1", new_cfg_id
        )
    exp_pg["cfg_ids"].append(int(new_cfg_id))

    # 在 A07 已切新配置后执行旧批次：冻结温度仍须为旧值
    _FakeRouter.calls.clear()
    await _drive_worker(exp_pg)
    assert _FakeRouter.calls, "fake router should be invoked for B/D arms"
    temps_seen = {round(float(c["temperature"]), 6) for c in _FakeRouter.calls}
    assert temps_seen == {round(float(old_temp), 6)}

    det_after = (
        await exp_pg["client"].get(f"/api/v1/admin/experiments/{run_id}", headers=_h(exp_pg, uid))
    ).json()
    assert det_after["frozenSpec"]["configVersionNo"] == old_vno
    assert det_after["frozenSpec"]["configSnapshot"]["temperature"] == old_temp
    assert det_after["frozenSpec"]["configSnapshot"]["topK"] == old_top_k

    # 同题面新建批次则采用新配置版本与新温度
    r_new = await _post_run(exp_pg, uid, groups=["B", "D"])
    assert r_new.status_code == 202
    new_run_id = int(r_new.json()["runId"])
    exp_pg["run_ids"].append(new_run_id)
    det_new = (
        await exp_pg["client"].get(
            f"/api/v1/admin/experiments/{new_run_id}", headers=_h(exp_pg, uid)
        )
    ).json()
    assert det_new["frozenSpec"]["configVersionNo"] != old_vno
    assert det_new["frozenSpec"]["configSnapshot"]["topK"] == new_top_k


# PG-20 并发同 Idempotency-Key 全部回放同一 runId，异 hash 409，过期 reclaim 新建
async def test_pg_pg20_concurrent_idempotency_replay_and_expiry_reclaim(
    exp_pg: dict[str, Any],
) -> None:
    uid = exp_pg["admin_a"]
    client = exp_pg["client"]
    snap = await _fresh_snapshot_id(exp_pg, uid)
    key = str(uuid4())
    body = {
        "question": "奖学金并发幂等核对题面",
        "groups": ["B", "C"],
        "asOf": _today_iso(),
        "snapshotId": snap,
    }

    async def _one() -> httpx.Response:
        return await client.post(
            "/api/v1/admin/experiments",
            json=body,
            headers=_h(exp_pg, uid, **{"Idempotency-Key": key}),
        )

    resps = await asyncio.gather(*[_one() for _ in range(5)])
    codes = [r.status_code for r in resps]
    assert codes == [202] * 5, [r.text for r in resps]
    payloads = [r.json() for r in resps]
    run_ids_set = {p["runId"] for p in payloads}
    assert len(run_ids_set) == 1
    run_id = int(payloads[0]["runId"])
    exp_pg["run_ids"].append(run_id)
    assert sum(1 for p in payloads if p["replayed"] is False) == 1
    assert sum(1 for p in payloads if p["replayed"] is True) == 4

    cnt_runs = await exp_pg["owner"].fetchval(
        "SELECT count(*) FROM public.experiment_runs WHERE question=$1 AND created_by=$2",
        body["question"],
        uid,
    )
    assert cnt_runs == 1

    # 同键不同内容 → 409 IDEMPOTENCY_CONFLICT
    body2 = {**body, "question": "奖学金并发幂等核对不同题面"}
    r_conf = await client.post(
        "/api/v1/admin/experiments",
        json=body2,
        headers=_h(exp_pg, uid, **{"Idempotency-Key": key}),
    )
    assert r_conf.status_code == 409 and r_conf.json()["code"] == "IDEMPOTENCY_CONFLICT"

    # 过期后同键新内容允许 reclaim：预置一条已过期 24h 以上的 done 键行（不动 created_at）
    expired_key = str(uuid4())
    op_path = await exp_pg["owner"].fetchval(
        "SELECT path FROM public.operation_keys WHERE request_key = $1", key
    )
    old_hash = "0" * 64
    op_row_id = await exp_pg["owner"].fetchval(
        "INSERT INTO public.operation_keys "
        "(actor_id, method, path, request_key, request_hash, "
        "status, result_ref, expires_at, created_at) "
        "VALUES ($1, 'POST', $2, $3, $4, 'done', $5, "
        "now() - interval '1 day', now() - interval '2 days') RETURNING id",
        uid,
        op_path,
        expired_key,
        old_hash,
        str(run_id),
    )
    r_reclaim = await client.post(
        "/api/v1/admin/experiments",
        json=body2,
        headers=_h(exp_pg, uid, **{"Idempotency-Key": expired_key}),
    )
    assert r_reclaim.status_code == 202, r_reclaim.text
    new_run_id = int(r_reclaim.json()["runId"])
    exp_pg["run_ids"].append(new_run_id)
    assert new_run_id != run_id
    assert r_reclaim.json()["replayed"] is False
    same_op_id = await exp_pg["owner"].fetchval(
        "SELECT id FROM public.operation_keys WHERE request_key = $1", expired_key
    )
    assert same_op_id == op_row_id


# PG-14 / PG-15 租约领取、失联回收与迟到写回 CAS 拒收
async def test_pg_pg14_pg15_lease_reaper_and_stale_writeback(exp_pg: dict[str, Any]) -> None:
    uid = exp_pg["admin_a"]
    r = await _post_run(exp_pg, uid, groups=["B", "C"])
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)

    store = ExperimentExecutionStore(exp_pg["runtime_factory"])
    claimed = await store.claim_queued_items(limit=1, lease_seconds=60)
    assert len(claimed) == 1
    item = claimed[0]
    item_id = int(item["id"])
    lease_owner = str(item["lease_owner"])
    assert item["run_id"] == run_id or int(item["run_id"]) == run_id

    # 父批次应已 queued → running
    parent_st = await exp_pg["owner"].fetchval(
        "SELECT status FROM public.experiment_runs WHERE id=$1", run_id
    )
    assert parent_st == "running"

    # 错误 fencing token 迟到写回被拒收
    ok_wrong = await store.finalize_item(
        item_id=item_id,
        run_id=run_id,
        lease_owner=str(uuid4()),
        success=True,
        outcome="answered",
        visible_answer="不应写入的答案",
        error_code=None,
        citations_snapshot_json="{}",
        stage_metrics_json="{}",
        request_id="late-wrong-token",
    )
    assert ok_wrong is False

    # 模拟租约过期后失联回收标 failed/UNAVAILABLE，不自动重跑
    await exp_pg["owner"].execute(
        "UPDATE public.experiment_items "
        "SET lease_until = now() - interval '10 seconds' WHERE id=$1",
        item_id,
    )
    reaped = await store.reap_expired_items(limit=10)
    assert reaped >= 1
    row = await exp_pg["owner"].fetchrow(
        "SELECT status, error_code FROM public.experiment_items WHERE id=$1", item_id
    )
    assert row["status"] == "failed" and row["error_code"] == "UNAVAILABLE"

    # 原 lease_owner 迟到写回也不能覆盖回收终态
    ok_late = await store.finalize_item(
        item_id=item_id,
        run_id=run_id,
        lease_owner=lease_owner,
        success=True,
        outcome="answered",
        visible_answer="迟到覆盖尝试",
        error_code=None,
        citations_snapshot_json="{}",
        stage_metrics_json="{}",
        request_id="late-after-reap",
    )
    assert ok_late is False


# PG-22 单列派生重跑与父批次只读保留
async def test_pg_pg22_single_group_rerun_preserves_parent(exp_pg: dict[str, Any]) -> None:
    uid_a, uid_b = exp_pg["admin_a"], exp_pg["admin_b"]
    client = exp_pg["client"]
    r = await _post_run(exp_pg, uid_a, groups=["D", "E"])
    parent_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(parent_id)
    await _drive_worker(exp_pg, reranker=_FailingReranker())
    parent_before = (
        await client.get(f"/api/v1/admin/experiments/{parent_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert parent_before["status"] == "partial_failed"

    # 显式单列重跑 E：groups 必须传父完整组集 ['D','E']，单组长度 1 传 groups=['E'] 应 422
    snap_parent = parent_before["frozenSpec"]["snapshotId"]
    base_extra = {
        "asOf": parent_before["frozenSpec"]["asOf"],
        "snapshotId": snap_parent,
        "parentRunId": str(parent_id),
        "question": parent_before["question"],
    }
    r_bad_groups = await client.post(
        "/api/v1/admin/experiments",
        json={**base_extra, "groups": ["E"], "rerunGroups": ["E"]},
        headers=_h(exp_pg, uid_a, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r_bad_groups.status_code == 422
    r_bad_sub = await client.post(
        "/api/v1/admin/experiments",
        json={**base_extra, "groups": ["D", "E"], "rerunGroups": ["F"]},
        headers=_h(exp_pg, uid_a, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r_bad_sub.status_code == 422

    r_child = await client.post(
        "/api/v1/admin/experiments",
        json={**base_extra, "groups": ["D", "E"], "rerunGroups": ["E"]},
        headers=_h(exp_pg, uid_a, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r_child.status_code == 202, r_child.text
    child_id = int(r_child.json()["runId"])
    exp_pg["run_ids"].append(child_id)
    assert r_child.json()["targetGroups"] == ["E"] and r_child.json()["groups"] == ["D", "E"]

    child_det = (
        await client.get(f"/api/v1/admin/experiments/{child_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert len(child_det["items"]) == 1 and child_det["items"][0]["groupCode"] == "E"
    assert child_det["rerunInfo"]["parentRunId"] == str(parent_id)
    assert (
        child_det["frozenSpec"]["configSnapshot"] == parent_before["frozenSpec"]["configSnapshot"]
    )

    # 跨管理员他人父批次 404
    r_other_parent = await client.post(
        "/api/v1/admin/experiments",
        json={**base_extra, "groups": ["D", "E"], "rerunGroups": ["E"]},
        headers=_h(exp_pg, uid_b, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r_other_parent.status_code == 404

    # 子批次执行成功后父批次 revision/finishedAt/成功列原样不变
    await _drive_worker(exp_pg, reranker=_FakeReranker())
    child_after = (
        await client.get(f"/api/v1/admin/experiments/{child_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert child_after["status"] == "succeeded"
    parent_after = (
        await client.get(f"/api/v1/admin/experiments/{parent_id}", headers=_h(exp_pg, uid_a))
    ).json()
    assert parent_after["status"] == "partial_failed"
    assert parent_after["revision"] == parent_before["revision"]
    assert parent_after["finishedAt"] == parent_before["finishedAt"]
    assert len(parent_after["items"]) == 2


# PG-08 派生指向 offline 422 与取消并发安全
async def test_pg_rerun_offline_rejected_and_concurrent_complete_cancel(
    exp_pg: dict[str, Any],
) -> None:
    uid = exp_pg["admin_a"]
    client = exp_pg["client"]
    r = await _post_run(exp_pg, uid, groups=["B", "C"])
    run_id = int(r.json()["runId"])
    exp_pg["run_ids"].append(run_id)
    off_id = await _seed_offline_from_sandbox(exp_pg, run_id, groups=["B", "C"], blind=False)
    det = (await client.get(f"/api/v1/admin/experiments/{off_id}", headers=_h(exp_pg, uid))).json()
    r_rerun_off = await client.post(
        "/api/v1/admin/experiments",
        json={
            "question": det["question"],
            "groups": ["B", "C"],
            "asOf": det["frozenSpec"]["asOf"],
            "snapshotId": det["frozenSpec"]["snapshotId"],
            "parentRunId": str(off_id),
            "rerunGroups": ["B"],
        },
        headers=_h(exp_pg, uid, **{"Idempotency-Key": str(uuid4())}),
    )
    assert r_rerun_off.status_code == 422

    # 完成与取消并发执行：最终全部明细与批次均为合法终态且无部分撕裂
    r2 = await _post_run(exp_pg, uid, groups=["B", "C", "D"])
    run2 = int(r2.json()["runId"])
    exp_pg["run_ids"].append(run2)
    cancel_task = client.post(
        f"/api/v1/admin/experiments/{run2}/cancel", json={}, headers=_h(exp_pg, uid)
    )
    drive_task = _drive_worker(exp_pg, limit_rounds=20)
    await asyncio.gather(cancel_task, drive_task)
    det2 = (await client.get(f"/api/v1/admin/experiments/{run2}", headers=_h(exp_pg, uid))).json()
    assert det2["status"] in ("succeeded", "partial_failed", "failed", "cancelled")
    assert all(it["status"] in ("succeeded", "failed", "cancelled") for it in det2["items"])


# SH-03 共享检索双驱动（asyncpg 原生 vs SQLAlchemy AsyncSession）结果一致
async def test_sh03_dual_driver_retrieve_consistency(exp_pg: dict[str, Any]) -> None:
    emb = LocalHashEmbedding()
    qv = await emb.embed_query("学生奖学金申请条件是什么")
    threshold = 0.05
    vec_native = await vector_search(
        exp_pg["owner"],
        query_vector=qv,
        model_id=emb.model_id,
        similarity_threshold=threshold,
        effective_date=datetime.now(UTC).date(),
        explicit_topic_id=None,
        limit=10,
    )
    async with exp_pg["runtime_factory"]() as session:
        vec_sa = await vector_search_sa(
            session,
            query_vector=qv,
            model_id=emb.model_id,
            similarity_threshold=threshold,
            effective_date=datetime.now(UTC).date(),
            explicit_topic_id=None,
            limit=10,
        )
    assert [c.chunk_id for c in vec_native] == [c.chunk_id for c in vec_sa]
    assert len(vec_native) >= 1

    ft_native = await fulltext_search(
        exp_pg["owner"],
        query_text="学生奖学金申请条件",
        effective_date=datetime.now(UTC).date(),
        explicit_topic_id=None,
        limit=10,
    )
    async with exp_pg["runtime_factory"]() as session:
        ft_sa = await fulltext_search_sa(
            session,
            query_text="学生奖学金申请条件",
            effective_date=datetime.now(UTC).date(),
            explicit_topic_id=None,
            limit=10,
        )
    assert [c.chunk_id for c in ft_native] == [c.chunk_id for c in ft_sa]
