"""G4-UX 切片：对照实验不污染真实业务数据、运营看板/缺口视图与既有纠错回执（真 PG）。

验收对应 AC-A13-04 与 G4-UX 验收口径：在已有非空真实会话、引用、赞踩、已裁决纠错、
通知、知识缺口（含发生记录）和质量标记的前提下，完整跑通沙箱创建、Worker 执行、
评分、取消、失败列与派生重跑后，9 张业务表行内容与行数指纹完全不变，运营看板三接口
（API-072/073/074）、正式知识缺口（API-058）与问答审计记录（API-049）响应不变，
跨账号私有沙箱与既有学生纠错回执互不扰动；测试结束后全表状态复原为零残留。
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.llm.llm_types import LlmStreamEvent, LlmStreamEventType, LlmUsage
from campusqa_shared.rag.embeddings import LocalHashEmbedding
from campusqa_shared.rag.frame import classify_topic_name
from campusqa_shared.rag.rerank import RerankUnavailableError
from campusqa_shared.rag.retrieve import tokenize_query
from conftest import run_alembic
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import create_session_factory, get_db_session
from app.main import create_app
from app.modules.experiments.freeze import resolve_topic_id
from app.modules.experiments.runner import ActiveExperimentRegistry
from app.modules.governance.service import _ACCEPTED_SUMMARY, _REJECTED_SUMMARY
from app.workers.experiment_worker import run_experiment_worker_once

BEIJING = timezone(timedelta(hours=8))
_TEST_SECRET = secrets.token_hex(32)
_QUESTION = "学生奖学金申请条件是什么"
_GAP_MARKER = "G4UX基线缺口：奖学金材料开具细则待补充"

# 与基线 AC-A13-04 / 看板 L1195 口径对齐的 8 张业务表 + 缺口发生明细表 gap_occurrences。
_BUSINESS_TABLES = (
    "chat_sessions",
    "chat_messages",
    "message_citations",
    "feedbacks",
    "knowledge_gaps",
    "gap_occurrences",
    "notifications",
    "quality_marks",
    "corrections",
)

_STATS_ENDPOINTS = (
    ("overview", "/api/v1/admin/stats/overview"),
    ("trends", "/api/v1/admin/stats/trends"),
    ("satisfaction", "/api/v1/admin/stats/satisfaction"),
)


class _FakeRouter:
    async def stream_events(self, **kwargs: Any) -> AsyncIterator[LlmStreamEvent]:
        _ = kwargs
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
        _ = query
        return [3.0 for _ in docs]


class _FailingReranker:
    async def score_pairs(self, query: str, docs: list[str]) -> list[float]:
        _ = (query, docs)
        raise RerankUnavailableError("injected reranker outage for G4UX isolation")


@pytest.fixture
async def g4ux_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_pg = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    runtime_factory = create_session_factory(suite.runtime_url)
    assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"

    # 种子写入前记录 9 张业务表与 users/departments 的全表初始状态，供收尾做整表零残留证明。
    watched_global_tables = (*_BUSINESS_TABLES, "users", "departments")
    initial_global_fp = await _table_fingerprints(owner, watched_global_tables)

    suffix = uuid4().hex[:10]
    user_ids: list[int] = []
    session_ids: list[int] = []
    message_ids: list[int] = []
    dept_ids: list[int] = []
    topic_ids: list[int] = []
    doc_ids: list[int] = []
    gap_ids: list[int] = []
    run_ids: list[int] = []
    test_app = None
    client: httpx.AsyncClient | None = None

    try:
        async with owner.transaction():
            # 显式 setval 校准序列（事务内），免疫前序测试 OVERRIDING SYSTEM VALUE 留下的序列滞后。
            for seq_tbl in (
                "users",
                "departments",
                "topics",
                "documents",
                "document_versions",
                "chunks",
                "chat_sessions",
                "chat_messages",
                "message_citations",
                "feedbacks",
                "corrections",
                "notifications",
                "knowledge_gaps",
                "gap_occurrences",
                "quality_marks",
            ):
                await owner.execute(
                    f"SELECT setval(pg_get_serial_sequence('public.{seq_tbl}', 'id'), "
                    f"GREATEST(1, (SELECT COALESCE(MAX(id), 0) FROM public.{seq_tbl})))"
                )

            u_admin_a = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username, password_hash, role, nickname) "
                    "VALUES ($1, 'hash', 'admin', 'G4UX实验员甲') RETURNING id",
                    f"g4ux_aa_{suffix}",
                )
            )
            u_admin_b = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username, password_hash, role, nickname) "
                    "VALUES ($1, 'hash', 'admin', 'G4UX实验员乙') RETURNING id",
                    f"g4ux_bb_{suffix}",
                )
            )
            u_stu_a = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username, password_hash, role, nickname) "
                    "VALUES ($1, 'hash', 'user', 'G4UX学生甲') RETURNING id",
                    f"g4ux_sa_{suffix}",
                )
            )
            u_stu_b = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username, password_hash, role, nickname) "
                    "VALUES ($1, 'hash', 'user', 'G4UX学生乙') RETURNING id",
                    f"g4ux_sb_{suffix}",
                )
            )
            user_ids.extend([u_admin_a, u_admin_b, u_stu_a, u_stu_b])

            dept_id = int(
                await owner.fetchval(
                    "INSERT INTO public.departments(name, sort_order, enabled) "
                    "VALUES ($1, 975, true) RETURNING id",
                    f"G4UX部门_{suffix}",
                )
            )
            dept_ids.append(dept_id)

            topic_rows = await owner.fetch(
                "SELECT id, name FROM public.topics WHERE enabled = true"
            )
            tid = resolve_topic_id(
                topic_rows,
                question=_QUESTION,
                topic_name_hint=classify_topic_name(_QUESTION),
            )
            if tid is None:
                tid = await owner.fetchval(
                    "INSERT INTO public.topics(name, sort_order, enabled) "
                    "VALUES ($1, 974, true) RETURNING id",
                    f"G4UX主题_{suffix}",
                )
                topic_ids.append(int(tid))
            tid = int(tid)

            doc_id = int(
                await owner.fetchval(
                    "INSERT INTO public.documents(title, dept_id, topic_id, uploaded_by, "
                    "status, publish_status, current_version) "
                    "VALUES ($1, $2, $3, $4, 'ready', 'published', 1) RETURNING id",
                    f"G4UX奖学金管理办法_{suffix}",
                    dept_id,
                    tid,
                    u_admin_a,
                )
            )
            doc_ids.append(doc_id)
            await owner.fetchval(
                "INSERT INTO public.document_versions "
                "(document_id, version_no, created_by, title, dept_id, topic_id, file_name, "
                "file_type, file_size, file_hash, storage_path, status, stage, progress, "
                "chunk_count, embedding_model, valid_from, published_at) "
                "VALUES ($1, 1, $2, $3, $4, $5, 'g4ux.pdf', 'pdf', 100, repeat('c', 64), "
                "$6, 'ready', 'ready', 100, 3, $7, DATE '2026-01-01', now()) RETURNING id",
                doc_id,
                u_admin_a,
                f"G4UX奖学金管理办法_{suffix}",
                dept_id,
                tid,
                f"synthetic/{suffix}/g4ux.pdf",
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
                cid = await owner.fetchval(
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

            # 非空真实业务基线：固定在过去北京日期 2024-03-11（UTC 2024-03-10 16:00 起），
            # 两个学生各 1 个会话、3 轮问答，结局覆盖 answered / partial / refused。
            base_utc = datetime(2024, 3, 10, 16, 0, tzinfo=UTC)
            msg_by_tag: dict[str, int] = {}
            turn_outcomes = ["answered", "partial", "refused"]
            for s_idx, stu_id in enumerate((u_stu_a, u_stu_b)):
                session_id = int(
                    await owner.fetchval(
                        "INSERT INTO public.chat_sessions "
                        "(user_id, title, is_deleted, created_at, updated_at) "
                        "VALUES ($1, $2, false, $3, $3) RETURNING id",
                        stu_id,
                        f"G4UX基线会话_{s_idx}_{suffix}",
                        base_utc + timedelta(hours=s_idx),
                    )
                )
                session_ids.append(session_id)
                for t_idx, outcome in enumerate(turn_outcomes):
                    created_at = base_utc + timedelta(hours=s_idx, minutes=t_idx * 5)
                    seq = t_idx * 2 + 1
                    q_id = int(
                        await owner.fetchval(
                            "INSERT INTO public.chat_messages "
                            "(session_id, role, seq_no, client_request_id, content, status, "
                            "topic_id, created_at, updated_at) "
                            "VALUES ($1, 'user', $2, $3, $4, 'done', $5, $6, $6) RETURNING id",
                            session_id,
                            seq,
                            str(uuid4()),
                            f"G4UX基线提问_{outcome}_{t_idx}",
                            tid,
                            created_at,
                        )
                    )
                    message_ids.append(q_id)
                    content = (
                        "经核实奖学金条件以教务处公示文件为准。"
                        if outcome != "refused"
                        else "抱歉，未检索到足够政策依据，本次不予作答。"
                    )
                    a_id = int(
                        await owner.fetchval(
                            "INSERT INTO public.chat_messages "
                            "(session_id, role, seq_no, reply_to, content, status, outcome, "
                            "topic_id, trace, latency_ms, first_token_ms, finished_at, "
                            "created_at, updated_at) "
                            "VALUES ($1, 'assistant', $2, $3, $4, 'done', $5, $6, "
                            "CAST($7 AS jsonb), 850, 120, $8, $8, $8) RETURNING id",
                            session_id,
                            seq + 1,
                            q_id,
                            content,
                            outcome,
                            tid,
                            json.dumps({"model": "baseline-model", "citations": 1}),
                            created_at + timedelta(seconds=1),
                        )
                    )
                    message_ids.append(a_id)
                    msg_by_tag[f"s{s_idx}_{outcome}"] = a_id
                    if outcome != "refused":
                        await owner.execute(
                            "INSERT INTO public.message_citations "
                            "(message_id, chunk_id, document_id, version_no, doc_title, "
                            "section_title, page_no, page_end, excerpt, rank, score) "
                            "VALUES ($1, $2, $3, 1, $4, '第一条', 1, 1, '基线引用快照', 1, 0.91)",
                            a_id,
                            chunk_ids[0],
                            doc_id,
                            f"G4UX奖学金管理办法_{suffix}",
                        )

            stu_a_ans = msg_by_tag["s0_answered"]
            stu_b_part = msg_by_tag["s1_partial"]
            stu_b_refused = msg_by_tag["s1_refused"]

            # 赞踩反馈：甲赞 1、乙踩 1，均落在基线日窗口内。
            for msg_id, uid, ftype in (
                (stu_a_ans, u_stu_a, "up"),
                (stu_b_part, u_stu_b, "down"),
            ):
                await owner.execute(
                    "INSERT INTO public.feedbacks "
                    "(message_id, user_id, type, created_at, updated_at) "
                    "VALUES ($1, $2, $3, $4, $4)",
                    msg_id,
                    uid,
                    ftype,
                    base_utc + timedelta(hours=3),
                )

            # 两条已裁决纠错（采纳与驳回），其中甲被采纳与驳回的回执通知必须保持原文未读。
            c_acc = int(
                await owner.fetchval(
                    "INSERT INTO public.corrections "
                    "(message_id, user_id, kind, content, status, handled_by, handled_at, "
                    "resolution, created_at, updated_at) "
                    "VALUES ($1, $2, 'correction', $3, 'accepted', $4, $5, $6, $5, $5) "
                    "RETURNING id",
                    stu_a_ans,
                    u_stu_a,
                    "建议补充奖学金公示查询入口说明",
                    u_admin_a,
                    base_utc + timedelta(hours=4),
                    "已核对并补充公示入口说明",
                )
            )
            c_rej = int(
                await owner.fetchval(
                    "INSERT INTO public.corrections "
                    "(message_id, user_id, kind, content, status, handled_by, handled_at, "
                    "resolution, created_at, updated_at) "
                    "VALUES ($1, $2, 'supplement', $3, 'rejected', $4, $5, $6, $5, $5) "
                    "RETURNING id",
                    stu_a_ans,
                    u_stu_a,
                    "建议额外放宽奖学金名额限制",
                    u_admin_b,
                    base_utc + timedelta(hours=5),
                    "现行管理办法未调整名额上限，暂不采纳",
                )
            )
            await owner.execute(
                "INSERT INTO public.notifications "
                "(user_id, event_key, content, correction_id, created_at) VALUES "
                "($1, $2, $3, $4, $5), ($1, $6, $7, $8, $9)",
                u_stu_a,
                f"g4ux-acc-{suffix}",
                _ACCEPTED_SUMMARY,
                c_acc,
                base_utc + timedelta(hours=4),
                f"g4ux-rej-{suffix}",
                _REJECTED_SUMMARY,
                c_rej,
                base_utc + timedelta(hours=5),
            )

            # 正式知识缺口 + 只追加发生记录（refused 来源）。
            gap_id = int(
                await owner.fetchval(
                    "INSERT INTO public.knowledge_gaps "
                    "(topic_id, summary, normalized_key, status, last_seen_at, "
                    "created_at, updated_at) "
                    "VALUES ($1, $2, $3, 'open', $4, $4, $4) RETURNING id",
                    tid,
                    _GAP_MARKER,
                    f"g4ux-gap-{suffix}",
                    base_utc + timedelta(hours=6),
                )
            )
            gap_ids.append(gap_id)
            await owner.execute(
                "INSERT INTO public.gap_occurrences "
                "(gap_id, message_id, reason, created_at) VALUES ($1, $2, 'refused', $3)",
                gap_id,
                stu_b_refused,
                base_utc + timedelta(hours=6),
            )

            # 既有质量标记（open 状态）。
            await owner.execute(
                "INSERT INTO public.quality_marks "
                "(message_id, admin_id, reason, note, status, created_at, updated_at) "
                "VALUES ($1, $2, 'incomplete', 'G4UX基线质量标记', 'open', $3, $3)",
                stu_b_part,
                u_admin_b,
                base_utc + timedelta(hours=7),
            )

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        monkeypatch.setenv("EXPERIMENT_WORKER_ENABLED", "false")
        get_settings.cache_clear()

        test_app = create_app()
        test_app.state.experiment_registry = ActiveExperimentRegistry()
        store = AsyncMock(spec=AuthStore)
        role_map = {
            u_admin_a: "admin",
            u_admin_b: "admin",
            u_stu_a: "user",
            u_stu_b: "user",
        }

        def _resolve(uid: Any, _jti: Any) -> User | None:
            r = role_map.get(int(uid))
            if r is None:
                return None
            return User(id=int(uid), username=f"g4ux_{uid}", role=r, nickname="G4UX用户")

        store.resolve.side_effect = _resolve
        test_app.state.auth_store = store

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with runtime_factory() as session:
                yield session

        test_app.dependency_overrides[get_db_session] = _override_session
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app), base_url="http://test"
        )

        active_cfg = await owner.fetchrow(
            "SELECT id FROM public.rag_config_versions WHERE is_active = true LIMIT 1"
        )
        assert active_cfg is not None

        yield {
            "suite": suite,
            "owner": owner,
            "runtime_pg": runtime_pg,
            "runtime_factory": runtime_factory,
            "app": test_app,
            "client": client,
            "admin_a": u_admin_a,
            "admin_b": u_admin_b,
            "stu_a": u_stu_a,
            "stu_b": u_stu_b,
            "topic_id": tid,
            "chunk_ids": chunk_ids,
            "user_ids": user_ids,
            "run_ids": run_ids,
            "role_map": role_map,
        }
    finally:
        if client is not None:
            await client.aclose()
        if test_app is not None:
            test_app.dependency_overrides.clear()

        # 1) 先删实验子表与父表（叶子优先，兼容派生子批次）。
        all_run_rows = await owner.fetch(
            "SELECT id FROM public.experiment_runs "
            "WHERE created_by = ANY($1::bigint[]) OR id = ANY($2::bigint[])",
            user_ids,
            run_ids,
        )
        remaining_ids = [int(r["id"]) for r in all_run_rows]
        original_run_ids = list(remaining_ids)
        all_item_ids: list[int] = []
        if remaining_ids:
            all_item_ids = [
                int(r["id"])
                for r in await owner.fetch(
                    "SELECT id FROM public.experiment_items WHERE run_id = ANY($1::bigint[])",
                    remaining_ids,
                )
            ]
        for _ in range(20):
            if not remaining_ids:
                break
            leaf_rows = await owner.fetch(
                "SELECT id FROM public.experiment_runs WHERE id = ANY($1::bigint[]) "
                "AND id NOT IN ("
                "SELECT DISTINCT parent_run_id FROM public.experiment_runs "
                "WHERE parent_run_id = ANY($1::bigint[])"
                ")",
                remaining_ids,
            )
            leaf_ids = [int(r["id"]) for r in leaf_rows] or list(remaining_ids)
            async with owner.transaction():
                await owner.execute(
                    "DELETE FROM public.experiment_ratings WHERE item_id IN "
                    "(SELECT id FROM public.experiment_items WHERE run_id = ANY($1::bigint[]))",
                    leaf_ids,
                )
                await owner.execute(
                    "DELETE FROM public.experiment_items WHERE run_id = ANY($1::bigint[])",
                    leaf_ids,
                )
                await owner.execute(
                    "DELETE FROM public.experiment_runs WHERE id = ANY($1::bigint[])",
                    leaf_ids,
                )
            leaf_set = set(leaf_ids)
            remaining_ids = [i for i in remaining_ids if i not in leaf_set]

        # 2) 清理审计、幂等键与业务种子（先子后父，不 UPDATE 受不可变触发器保护的消息列）。
        if all_item_ids:
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE action = 'experiment.reap' "
                "AND target_id = ANY($1::bigint[])",
                all_item_ids,
            )
        if original_run_ids:
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE action LIKE 'experiment.%' "
                "AND target_id = ANY($1::bigint[])",
                original_run_ids,
            )
        if user_ids:
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])", user_ids
            )
            await owner.execute(
                "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])", user_ids
            )
        if message_ids:
            await owner.execute(
                "DELETE FROM public.message_citations WHERE message_id = ANY($1::bigint[])",
                message_ids,
            )
            await owner.execute(
                "DELETE FROM public.feedbacks WHERE message_id = ANY($1::bigint[])",
                message_ids,
            )
            await owner.execute(
                "DELETE FROM public.quality_marks WHERE message_id = ANY($1::bigint[])",
                message_ids,
            )
            await owner.execute(
                "DELETE FROM public.gap_occurrences WHERE message_id = ANY($1::bigint[]) "
                "OR gap_id = ANY($2::bigint[])",
                message_ids,
                gap_ids or [-1],
            )
        if gap_ids:
            await owner.execute(
                "DELETE FROM public.gap_occurrences WHERE gap_id = ANY($1::bigint[])",
                gap_ids,
            )
        if user_ids:
            await owner.execute(
                "DELETE FROM public.notifications WHERE user_id = ANY($1::bigint[])", user_ids
            )
            await owner.execute(
                "DELETE FROM public.corrections WHERE user_id = ANY($1::bigint[])", user_ids
            )
        if message_ids:
            await owner.execute(
                "DELETE FROM public.chat_messages WHERE id = ANY($1::bigint[])", message_ids
            )
        if session_ids:
            await owner.execute(
                "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])", session_ids
            )
        if gap_ids:
            await owner.execute(
                "DELETE FROM public.knowledge_gaps WHERE id = ANY($1::bigint[])", gap_ids
            )
        if doc_ids:
            await owner.execute(
                "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", doc_ids
            )
            # 外键 documents.current_version -> document_versions：必须先删 documents。
            await owner.execute(
                "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
            )
            await owner.execute(
                "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])",
                doc_ids,
            )
        if topic_ids:
            await owner.execute("DELETE FROM public.topics WHERE id = ANY($1::bigint[])", topic_ids)
        if dept_ids:
            await owner.execute(
                "DELETE FROM public.departments WHERE id = ANY($1::bigint[])", dept_ids
            )
        if user_ids:
            await owner.execute("DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids)

        # 3) 整表零残留断言：所有业务表与 users/departments 回到种子写入前的指纹。
        final_global_fp = await _table_fingerprints(owner, watched_global_tables)
        residual = {
            k: (initial_global_fp[k], final_global_fp[k])
            for k in final_global_fp
            if initial_global_fp[k] != final_global_fp[k]
        }
        assert final_global_fp == initial_global_fp, f"测试结束后业务表存在残留：{residual}"
        if user_ids:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                    user_ids,
                )
                == 0
            )
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                    user_ids,
                )
                == 0
            )
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.experiment_runs "
                    "WHERE created_by = ANY($1::bigint[])",
                    user_ids,
                )
                == 0
            )
        assert await owner.fetchval("SELECT version_num FROM public.alembic_version") == (
            "0013_embedding_space_switch"
        )

        await runtime_factory.kw["bind"].dispose()
        await runtime_pg.close()
        await owner.close()
        get_settings.cache_clear()


async def _table_fingerprints(
    owner: asyncpg.Connection, tables: tuple[str, ...]
) -> dict[str, tuple[int, str]]:
    """按主键排序聚合整行哈希：既能发现新增/删除，也能发现原地 UPDATE 改已有行。"""

    out: dict[str, tuple[int, str]] = {}
    for tbl in tables:
        row = await owner.fetchrow(
            f"SELECT count(*)::bigint AS n, "
            f"md5(COALESCE(string_agg(row_md5, ',' ORDER BY row_id), '')) AS digest "
            f"FROM (SELECT t.id AS row_id, md5(t::text) AS row_md5 "
            f"FROM public.{tbl} AS t ORDER BY t.id) AS s"
        )
        assert row is not None
        out[tbl] = (int(row["n"]), str(row["digest"]))
    return out


async def _business_fingerprints(ctx: dict[str, Any]) -> dict[str, tuple[int, str]]:
    return await _table_fingerprints(ctx["owner"], _BUSINESS_TABLES)


def _token(ctx: dict[str, Any], uid: int) -> str:
    now = datetime.now(UTC).replace(microsecond=0)
    user = User(
        id=uid,
        username=f"g4ux_{uid}",
        role=ctx["role_map"][uid],
        nickname="G4UX用户",
    )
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


def _today_iso() -> str:
    return datetime.now(BEIJING).date().isoformat()


async def _fresh_snapshot_id(ctx: dict[str, Any], uid: int) -> str:
    resp = await ctx["client"].get(
        "/api/v1/admin/experiments?page=1&pageSize=1", headers=_h(ctx, uid)
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["currentSnapshot"]["snapshotId"])


async def _post_sandbox(
    ctx: dict[str, Any],
    uid: int,
    *,
    groups: list[str],
    question: str = _QUESTION,
    snapshot_id: str | None = None,
    as_of: str | None = None,
    parent_run_id: int | None = None,
    rerun_groups: list[str] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {
        "question": question,
        "groups": groups,
        "asOf": as_of or _today_iso(),
        "snapshotId": snapshot_id or await _fresh_snapshot_id(ctx, uid),
    }
    if parent_run_id is not None:
        body["parentRunId"] = str(parent_run_id)
    if rerun_groups is not None:
        body["rerunGroups"] = rerun_groups
    return await ctx["client"].post(
        "/api/v1/admin/experiments",
        json=body,
        headers=_h(ctx, uid, **{"Idempotency-Key": str(uuid4())}),
    )


async def _create_tracked_run(
    ctx: dict[str, Any], uid: int, groups: list[str], **kwargs: Any
) -> int:
    resp = await _post_sandbox(ctx, uid, groups=groups, **kwargs)
    assert resp.status_code == 202, f"创建实验期望 202，实际 {resp.status_code}: {resp.text}"
    run_id = int(resp.json()["runId"])
    ctx["run_ids"].append(run_id)
    return run_id


async def _get_detail(ctx: dict[str, Any], uid: int, run_id: int) -> dict[str, Any]:
    resp = await ctx["client"].get(f"/api/v1/admin/experiments/{run_id}", headers=_h(ctx, uid))
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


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


def _strip_volatile(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(payload)
    cleaned.pop("generatedAt", None)
    return cleaned


async def _admin_views_snapshot(ctx: dict[str, Any], uid: int) -> dict[str, Any]:
    """通过 campusqa_app 运行时连接读取运营看板、正式缺口与问答审计真实响应。"""

    client: httpx.AsyncClient = ctx["client"]
    today = datetime.now(BEIJING).date()
    recent_params = {"from": (today - timedelta(days=14)).isoformat(), "to": today.isoformat()}
    day_params = {"from": "2024-03-11", "to": "2024-03-11"}
    views: dict[str, Any] = {}
    for label, params in (("recent", recent_params), ("baseline_day", day_params)):
        for name, url in _STATS_ENDPOINTS:
            resp = await client.get(url, params=params, headers=_h(ctx, uid))
            assert resp.status_code == 200, f"{name}-{label}: {resp.status_code} {resp.text}"
            views[f"{name}:{label}"] = _strip_volatile(resp.json())

    r_gaps = await client.get(
        "/api/v1/admin/gaps",
        params={"page": 1, "pageSize": 100},
        headers=_h(ctx, uid),
    )
    assert r_gaps.status_code == 200, r_gaps.text
    views["gaps"] = r_gaps.json()

    r_qa = await client.get(
        "/api/v1/admin/qa-records",
        params={"from": "2024-03-11", "to": "2024-03-11", "page": 1, "pageSize": 100},
        headers=_h(ctx, uid),
    )
    assert r_qa.status_code == 200, r_qa.text
    views["qa_records_baseline_day"] = r_qa.json()
    return views


def _assert_business_unchanged(
    before: dict[str, tuple[int, str]], after: dict[str, tuple[int, str]]
) -> None:
    diffs = {k: (before.get(k), after.get(k)) for k in before if before[k] != after.get(k)}
    assert not diffs, f"实验运行改写了真实业务表（行数, 内容MD5）：{diffs}"


def _assert_views_unchanged(before: dict[str, Any], after: dict[str, Any]) -> None:
    diffs = [k for k in before if before[k] != after.get(k)]
    assert not diffs, f"实验运行改变了运营/缺口/问答记录接口响应：{diffs}"


async def _assert_student_a_receipts_intact(ctx: dict[str, Any]) -> None:
    owner: asyncpg.Connection = ctx["owner"]
    rows = await owner.fetch(
        "SELECT status, resolution, revision FROM public.corrections "
        "WHERE user_id = $1 ORDER BY id",
        ctx["stu_a"],
    )
    assert [r["status"] for r in rows] == ["accepted", "rejected"]
    assert [r["resolution"] for r in rows] == [
        "已核对并补充公示入口说明",
        "现行管理办法未调整名额上限，暂不采纳",
    ]
    assert all(int(r["revision"]) == 1 for r in rows)

    notes = await owner.fetch(
        "SELECT content, read_at FROM public.notifications WHERE user_id = $1 ORDER BY id",
        ctx["stu_a"],
    )
    assert sorted(r["content"] for r in notes) == sorted([_ACCEPTED_SUMMARY, _REJECTED_SUMMARY])
    assert all(r["read_at"] is None for r in notes)


async def test_pg_g4ux_sandbox_full_lifecycle_preserves_nonempty_baseline(
    g4ux_pg: dict[str, Any],
) -> None:
    """方向1+2：非空基线下，沙箱执行/评分/取消全链路不改业务行内容、不改看板/缺口/历史视图。"""

    ctx = g4ux_pg
    admin = ctx["admin_a"]
    base_fp = await _business_fingerprints(ctx)
    base_views = await _admin_views_snapshot(ctx, admin)

    # 非空基线有效性校验：不是对着空表测“空不变”。
    assert all(base_fp[t][0] > 0 for t in _BUSINESS_TABLES)
    assert base_views["overview:baseline_day"]["questionCount"] >= 6
    assert base_views["satisfaction:baseline_day"]["up"] == 1
    assert base_views["satisfaction:baseline_day"]["down"] == 1
    assert _GAP_MARKER in str(base_views["gaps"])
    assert int(base_views["qa_records_baseline_day"]["total"]) >= 6

    # 沙箱创建 -> Worker 执行成功 -> 评分。
    run_ok = await _create_tracked_run(ctx, admin, ["B", "C"])
    await _drive_worker(ctx)
    det_ok = await _get_detail(ctx, admin, run_ok)
    assert det_ok["status"] == "succeeded", det_ok

    item_id = int(det_ok["items"][0]["itemId"])
    r_rate = await ctx["client"].post(
        f"/api/v1/admin/experiments/{run_ok}/ratings",
        json={"itemId": str(item_id), "verdict": "correct", "reason": "G4UX沙箱内评分"},
        headers=_h(ctx, admin),
    )
    assert r_rate.status_code in (200, 201), r_rate.text

    # 另建排队批次并在执行前取消（幂等取消两次，确认取消态不被 Worker 翻转）。
    run_cancel = await _create_tracked_run(ctx, admin, ["B", "D"])
    for expected_changed in (True, False):
        rc = await ctx["client"].post(
            f"/api/v1/admin/experiments/{run_cancel}/cancel",
            json={},
            headers=_h(ctx, admin),
        )
        assert rc.status_code == 200 and rc.json()["changed"] is expected_changed
        assert rc.json()["status"] == "cancelled"
    await _drive_worker(ctx)
    det_cancel = await _get_detail(ctx, admin, run_cancel)
    assert det_cancel["status"] == "cancelled"

    _assert_business_unchanged(base_fp, await _business_fingerprints(ctx))
    _assert_views_unchanged(base_views, await _admin_views_snapshot(ctx, admin))
    await _assert_student_a_receipts_intact(ctx)


async def test_pg_g4ux_failed_columns_and_derived_rerun_create_zero_gaps_or_feedback(
    g4ux_pg: dict[str, Any],
) -> None:
    """方向4：失败列、派生重跑与无命中实验问题均不触发知识缺口、反馈或纠错回流。"""

    ctx = g4ux_pg
    admin = ctx["admin_a"]
    base_fp = await _business_fingerprints(ctx)
    base_views = await _admin_views_snapshot(ctx, admin)

    # E 组依赖重排，注入重排不可用使批次 partial_failed（D 成功、E 失败）。
    parent_id = await _create_tracked_run(ctx, admin, ["D", "E"])
    await _drive_worker(ctx, reranker=_FailingReranker())
    parent_det = await _get_detail(ctx, admin, parent_id)
    assert parent_det["status"] == "partial_failed", parent_det
    by_g = {it["groupCode"]: it for it in parent_det["items"]}
    assert by_g["D"]["status"] == "succeeded" and by_g["E"]["status"] == "failed"

    # 按 PG 契约对失败列 E 派生重跑（groups 传父完整组集，rerunGroups 指定单列），这次恢复重排。
    r_child = await _post_sandbox(
        ctx,
        admin,
        groups=["D", "E"],
        question=parent_det["question"],
        snapshot_id=parent_det["frozenSpec"]["snapshotId"],
        as_of=parent_det["frozenSpec"]["asOf"],
        parent_run_id=parent_id,
        rerun_groups=["E"],
    )
    assert r_child.status_code == 202, r_child.text
    child_id = int(r_child.json()["runId"])
    ctx["run_ids"].append(child_id)
    assert r_child.json()["targetGroups"] == ["E"] and r_child.json()["groups"] == ["D", "E"]
    await _drive_worker(ctx, reranker=_FakeReranker())

    # 额外跑一个完全无匹配政策 chunk 的实验问题，覆盖检索空集/实验内拒答路径。
    no_hit_id = await _create_tracked_run(
        ctx,
        admin,
        ["B", "C"],
        question="星际港口观测站休眠仓校验编号未收录词xyz987654",
    )
    await _drive_worker(ctx)
    no_hit_det = await _get_detail(ctx, admin, no_hit_id)
    assert no_hit_det["status"] in ("succeeded", "partial_failed", "failed")

    _assert_business_unchanged(base_fp, await _business_fingerprints(ctx))
    _assert_views_unchanged(base_views, await _admin_views_snapshot(ctx, admin))


async def test_pg_g4ux_cross_account_private_sandbox_and_student_receipts_isolated(
    g4ux_pg: dict[str, Any],
) -> None:
    """方向3：管理员 A 私有沙箱对管理员 B 不可见不可改，普通学生 403，既有回执不受扰动。"""

    ctx = g4ux_pg
    client: httpx.AsyncClient = ctx["client"]
    admin_a, admin_b, stu_a = ctx["admin_a"], ctx["admin_b"], ctx["stu_a"]
    base_fp = await _business_fingerprints(ctx)

    run_a = await _create_tracked_run(ctx, admin_a, ["B", "C"])
    item_row = await ctx["owner"].fetchrow(
        "SELECT id FROM public.experiment_items WHERE run_id = $1 ORDER BY id LIMIT 1", run_a
    )
    assert item_row is not None
    item_a = int(item_row["id"])

    # B 的实验列表不含 A 的私有 sandbox，详情/取消/评分一律 404（不泄露存在性）。
    r_list_b = await client.get(
        "/api/v1/admin/experiments", params={"page": 1, "pageSize": 100}, headers=_h(ctx, admin_b)
    )
    assert r_list_b.status_code == 200
    listed_ids = {str(it.get("runId", it.get("id"))) for it in r_list_b.json()["items"]}
    assert str(run_a) not in listed_ids

    r_det_b = await client.get(f"/api/v1/admin/experiments/{run_a}", headers=_h(ctx, admin_b))
    assert r_det_b.status_code == 404 and r_det_b.json()["code"] == "NOT_FOUND"
    r_cancel_b = await client.post(
        f"/api/v1/admin/experiments/{run_a}/cancel", json={}, headers=_h(ctx, admin_b)
    )
    assert r_cancel_b.status_code == 404
    r_rate_b = await client.post(
        f"/api/v1/admin/experiments/{run_a}/ratings",
        json={"itemId": str(item_a), "verdict": "correct", "reason": "越权尝试"},
        headers=_h(ctx, admin_b),
    )
    assert r_rate_b.status_code == 404 and r_rate_b.json()["code"] == "NOT_FOUND"

    # 普通学生访问实验管理接口与治理看板/缺口/问答审计接口一律 403。
    forbidden_calls = [
        ("GET", "/api/v1/admin/experiments", None),
        (
            "POST",
            "/api/v1/admin/experiments",
            {
                "question": _QUESTION,
                "groups": ["B", "C"],
                "asOf": _today_iso(),
                "snapshotId": await _fresh_snapshot_id(ctx, admin_a),
            },
        ),
        ("POST", f"/api/v1/admin/experiments/{run_a}/cancel", {}),
        ("GET", "/api/v1/admin/stats/overview", None),
        ("GET", "/api/v1/admin/gaps", None),
        ("GET", "/api/v1/admin/qa-records", None),
    ]
    for method, url, body in forbidden_calls:
        r_stu = await client.request(
            method,
            url,
            json=body if method == "POST" else None,
            params=None if method == "POST" else ({"page": 1} if "experiments" in url else None),
            headers=_h(
                ctx,
                stu_a,
                **({"Idempotency-Key": str(uuid4())} if method == "POST" else {}),
            ),
        )
        assert r_stu.status_code == 403 and r_stu.json()["code"] == "FORBIDDEN", (
            method,
            url,
            r_stu.status_code,
        )

    # A 的沙箱照常执行并评分；全程学生甲既有采纳/驳回回执与 9 张业务表保持不变。
    await _drive_worker(ctx)
    det_a = await _get_detail(ctx, admin_a, run_a)
    assert det_a["status"] == "succeeded"
    await _assert_student_a_receipts_intact(ctx)
    _assert_business_unchanged(base_fp, await _business_fingerprints(ctx))


async def test_pg_g4ux_parallel_admin_sandboxes_do_not_cross_contaminate_business(
    g4ux_pg: dict[str, Any],
) -> None:
    """补强：两位管理员并发跑各自私有沙箱并各自评分时，数据只写实验三表，不碰业务表。"""

    ctx = g4ux_pg
    client: httpx.AsyncClient = ctx["client"]
    admin_a, admin_b = ctx["admin_a"], ctx["admin_b"]
    base_fp = await _business_fingerprints(ctx)
    base_views = await _admin_views_snapshot(ctx, admin_a)

    run_a, run_b = await asyncio.gather(
        _create_tracked_run(ctx, admin_a, ["B", "C"]),
        _create_tracked_run(ctx, admin_b, ["B", "C"]),
    )
    assert run_a != run_b

    # B 并发尝试取消 A 的批次仍 404，A 的批次不受影响跑完。
    r_b_cancel_a, drive_res = await asyncio.gather(
        client.post(f"/api/v1/admin/experiments/{run_a}/cancel", json={}, headers=_h(ctx, admin_b)),
        _drive_worker(ctx),
    )
    assert r_b_cancel_a.status_code == 404
    assert drive_res >= 2

    det_a = await _get_detail(ctx, admin_a, run_a)
    det_b = await _get_detail(ctx, admin_b, run_b)
    assert det_a["status"] == "succeeded" and det_b["status"] == "succeeded"
    assert {int(it["runId"]) for it in det_a["items"]} == {run_a}

    for uid, det in ((admin_a, det_a), (admin_b, det_b)):
        item_id = int(det["items"][0]["itemId"])
        rr = await client.post(
            f"/api/v1/admin/experiments/{int(det['runId'])}/ratings",
            json={"itemId": str(item_id), "verdict": "correct", "reason": "各自评分"},
            headers=_h(ctx, uid),
        )
        assert rr.status_code in (200, 201), rr.text

    _assert_business_unchanged(base_fp, await _business_fingerprints(ctx))
    _assert_views_unchanged(base_views, await _admin_views_snapshot(ctx, admin_a))
    await _assert_student_a_receipts_intact(ctx)
