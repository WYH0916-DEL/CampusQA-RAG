"""API-072～074 与 API-052 真实 PostgreSQL 集成测试：口径复算、最小权限与审计闭环。"""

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
from conftest import run_alembic
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import create_session_factory, get_db_session
from app.main import create_app

BEIJING = timezone(timedelta(hours=8))
OVERVIEW_URL = "/api/v1/admin/stats/overview"
TRENDS_URL = "/api/v1/admin/stats/trends"
SAT_URL = "/api/v1/admin/stats/satisfaction"
TRACE_BASE = "/api/v1/admin/qa-records"
_TEST_SECRET = secrets.token_hex(32)
_DOC_TITLE = "统计与诊断测试政策"


@pytest.fixture
async def pg_ctx(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")

    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_pg = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    runtime_factory = create_session_factory(suite.runtime_url)
    assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"

    suffix = uuid4().hex[:10]
    ctx: dict[str, Any] = {
        "suffix": suffix,
        "user_ids": [],
        "dept_ids": [],
        "topic_ids": [],
        "doc_ids": [],
        "faq_ids": [],
        "session_ids": [],
        "message_ids": [],
        "owner": owner,
        "runtime_pg": runtime_pg,
        "suite": suite,
    }

    test_app = None
    try:
        async with owner.transaction():
            # 显式 MAX(id)+偏移 + OVERRIDING SYSTEM VALUE，免疫历史显式种子导致的序列落后撞键。
            u_base = int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.users")) + 1
            admin_id, user_a, user_b = u_base, u_base + 1, u_base + 2
            await owner.execute(
                "INSERT INTO public.users(id,username,password_hash,role,nickname) "
                "OVERRIDING SYSTEM VALUE VALUES "
                "($1,$2,'synthetic-hash','admin','统计管理员'),"
                "($3,$4,'synthetic-hash','user','统计用户甲'),"
                "($5,$6,'synthetic-hash','user','统计用户乙')",
                admin_id,
                f"st_admin_{suffix}",
                user_a,
                f"st_user_a_{suffix}",
                user_b,
                f"st_user_b_{suffix}",
            )
            ctx.update(admin_id=admin_id, user_a=user_a, user_b=user_b)
            ctx["user_ids"] = [admin_id, user_a, user_b]

            dept_id = (
                int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.departments")) + 1
            )
            await owner.execute(
                "INSERT INTO public.departments(id,name,sort_order,enabled) "
                "OVERRIDING SYSTEM VALUE VALUES ($1,$2,777,true)",
                dept_id,
                f"统计部门_{suffix}",
            )
            t_base = int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.topics")) + 1
            topic_a, topic_b = t_base, t_base + 1
            await owner.execute(
                "INSERT INTO public.topics(id,name,sort_order,enabled) "
                "OVERRIDING SYSTEM VALUE VALUES ($1,$2,777,true),($3,$4,778,true)",
                topic_a,
                f"统计主题甲_{suffix}",
                topic_b,
                f"统计主题乙_{suffix}",
            )
            ctx.update(dept_id=dept_id, topic_a=topic_a, topic_b=topic_b)
            ctx["dept_ids"] = [dept_id]
            ctx["topic_ids"] = [topic_a, topic_b]

            doc_id = (
                int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.documents")) + 1
            )
            await owner.execute(
                "INSERT INTO public.documents (id,title,dept_id,topic_id,uploaded_by,"
                "status,publish_status) OVERRIDING SYSTEM VALUE "
                "VALUES ($1,$2,$3,$4,$5,'ready','published')",
                doc_id,
                f"{_DOC_TITLE}_{suffix}",
                dept_id,
                topic_a,
                admin_id,
            )
            ctx["doc_ids"] = [doc_id]
            ctx["doc"] = doc_id
            ctx["doc_title"] = f"{_DOC_TITLE}_{suffix}"

            dv_id = (
                int(
                    await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.document_versions")
                )
                + 1
            )
            await owner.execute(
                """
                INSERT INTO public.document_versions (
                    id,document_id,version_no,change_type,created_by,title,dept_id,topic_id,
                    file_name,file_type,file_size,file_hash,storage_path,status,stage,
                    progress,chunk_count,issued_on,source_url,valid_to,grades,campuses,
                    published_at
                ) OVERRIDING SYSTEM VALUE VALUES (
                    $1,$2,1,'upload',$3,$4,$5,$6,'stats.pdf','pdf',100,
                    repeat('b',64),$7,'ready','ready',100,2,
                    '2026-01-01','https://www.dgut.edu.cn/stats-test',NULL,'{2026}','{松山湖}',now()
                )
                """,
                dv_id,
                doc_id,
                admin_id,
                ctx["doc_title"],
                dept_id,
                topic_a,
                f"synthetic/{suffix}/stats.pdf",
            )
            c_base = int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.chunks")) + 1
            chunk_a, chunk_b = c_base, c_base + 1
            await owner.execute(
                """
                INSERT INTO public.chunks (
                    id,document_id,version_no,chunk_index,section_title,page_no,page_end,
                    char_start,char_end,content,source_text,search_text,token_count
                ) OVERRIDING SYSTEM VALUE VALUES
                    ($1,$3,1,1,'第一条',1,1,0,20,'缓考申请条件内容甲。',
                     '缓考申请条件内容甲。','缓考 申请 条件 内容 甲',6),
                    ($2,$3,1,2,'第二条',1,1,21,40,'缓考申请条件内容乙。',
                     '缓考申请条件内容乙。','缓考 申请 条件 内容 乙',6)
                """,
                chunk_a,
                chunk_b,
                doc_id,
            )
            ctx.update(chunk_a=chunk_a, chunk_b=chunk_b)

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        get_settings.cache_clear()
        test_app = create_app()
        store = AsyncMock(spec=AuthStore)
        role_map = {admin_id: "admin", user_a: "user", user_b: "user"}

        def _resolve(uid: int, _jti: Any) -> User | None:
            role = role_map.get(int(uid))
            if role is None:
                return None
            return User(id=int(uid), username=f"st_u{uid}", role=role, nickname="测试用户")

        store.resolve.side_effect = _resolve
        test_app.state.auth_store = store

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with runtime_factory() as session:
                yield session

        test_app.dependency_overrides[get_db_session] = _override_session
        ctx["app"] = test_app
        ctx["role_map"] = role_map
        yield ctx
    finally:
        app_inst = ctx.get("app")
        if app_inst is not None:
            app_inst.dependency_overrides.clear()
        get_settings.cache_clear()

        # 精确清理本测试全部自有行（先子后父，仅迁移/owner 连接执行删除）。
        if ctx["session_ids"]:
            await owner.execute(
                "DELETE FROM public.message_citations WHERE message_id = ANY($1::bigint[])",
                ctx["message_ids"],
            )
            await owner.execute(
                "DELETE FROM public.feedbacks WHERE message_id = ANY($1::bigint[])",
                ctx["message_ids"],
            )
            await owner.execute(
                "DELETE FROM public.chat_messages WHERE id = ANY($1::bigint[])",
                ctx["message_ids"],
            )
            await owner.execute(
                "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])",
                ctx["session_ids"],
            )
        if ctx.get("faq_ids"):
            await owner.execute(
                "DELETE FROM public.faqs WHERE id = ANY($1::bigint[])", ctx["faq_ids"]
            )
        if ctx.get("admin_id"):
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE actor_id = $1 AND action = 'qa_record.trace'",
                ctx["admin_id"],
            )
        if ctx["doc_ids"]:
            await owner.execute(
                "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", ctx["doc_ids"]
            )
            await owner.execute(
                "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])",
                ctx["doc_ids"],
            )
            await owner.execute(
                "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", ctx["doc_ids"]
            )
        if ctx["topic_ids"]:
            await owner.execute(
                "DELETE FROM public.topics WHERE id = ANY($1::bigint[])", ctx["topic_ids"]
            )
        if ctx["dept_ids"]:
            await owner.execute(
                "DELETE FROM public.departments WHERE id = ANY($1::bigint[])", ctx["dept_ids"]
            )
        if ctx["user_ids"]:
            await owner.execute(
                "DELETE FROM public.users WHERE id = ANY($1::bigint[])", ctx["user_ids"]
            )

        # 零残留断言。
        if ctx["message_ids"]:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.chat_messages WHERE id = ANY($1::bigint[])",
                    ctx["message_ids"],
                )
                == 0
            )
        if ctx["session_ids"]:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.chat_sessions WHERE id = ANY($1::bigint[])",
                    ctx["session_ids"],
                )
                == 0
            )
        if ctx.get("admin_id"):
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.audit_logs WHERE actor_id = $1", ctx["admin_id"]
                )
                == 0
            )
        if ctx["doc_ids"]:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.documents WHERE id = ANY($1::bigint[])",
                    ctx["doc_ids"],
                )
                == 0
            )
        if ctx["topic_ids"]:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.topics WHERE id = ANY($1::bigint[])",
                    ctx["topic_ids"],
                )
                == 0
            )
        if ctx["user_ids"]:
            assert (
                await owner.fetchval(
                    "SELECT count(*) FROM public.users WHERE id = ANY($1::bigint[])",
                    ctx["user_ids"],
                )
                == 0
            )

        await runtime_factory.kw["bind"].dispose()
        await runtime_pg.close()
        await owner.close()


def _headers(ctx: dict[str, Any], user_key: str = "admin") -> dict[str, str]:
    uid = ctx["admin_id"] if user_key == "admin" else ctx[user_key]
    role = ctx["role_map"][uid]
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=User(id=uid, username=f"st_u{uid}", role=role, nickname="测试用户"),
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def _client(ctx: dict[str, Any]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=ctx["app"]), base_url="http://test")


async def _seed_turns(
    ctx: dict[str, Any], specs: list[dict[str, Any]], base_utc: datetime
) -> dict[str, int]:
    owner: asyncpg.Connection = ctx["owner"]
    out: dict[str, int] = {}
    async with owner.transaction():
        s_base = (
            int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.chat_sessions")) + 1
        )
        m_base = (
            int(await owner.fetchval("SELECT COALESCE(MAX(id),0) FROM public.chat_messages")) + 1
        )
        for index, spec in enumerate(specs):
            tag = str(spec["tag"])
            user_id = ctx["user_a"] if spec.get("user") != "b" else ctx["user_b"]
            created_at = base_utc + spec.get("offset", timedelta(hours=index + 1))
            deleted = bool(spec.get("deleted", False))
            deleted_at = created_at + timedelta(seconds=5) if deleted else None
            session_id = s_base + index
            q_id = m_base + 2 * index
            a_id = m_base + 2 * index + 1
            await owner.execute(
                "INSERT INTO public.chat_sessions "
                "(id,user_id,title,is_deleted,deleted_at,created_at,updated_at) "
                "OVERRIDING SYSTEM VALUE VALUES ($1,$2,$3,$4,$5,$6,$6)",
                session_id,
                user_id,
                f"统计会话_{tag}",
                deleted,
                deleted_at,
                created_at,
            )
            ctx["session_ids"].append(session_id)
            await owner.execute(
                "INSERT INTO public.chat_messages "
                "(id,session_id,role,seq_no,client_request_id,content,status,topic_id,"
                "created_at,updated_at) OVERRIDING SYSTEM VALUE "
                "VALUES ($1,$2,'user',1,$3,$4,'done',$5,$6,$6)",
                q_id,
                session_id,
                str(uuid4()),
                f"统计问题_{tag}_原始敏感问题",
                spec.get("topic_id", ctx["topic_a"]),
                created_at,
            )
            ctx["message_ids"].append(q_id)

            status = spec.get("status", "done")
            outcome = spec.get("outcome")
            if status == "done" and outcome is None:
                outcome = "answered"
            error_code = "UNAVAILABLE" if status == "error" else None
            finished_at = None if status == "streaming" else created_at + timedelta(seconds=1)
            content = "测试回答正文" if status in ("done", "streaming") else "受控片段"
            latency_ms = (
                spec.get("latency_ms", 1000 + index * 50) if status != "streaming" else None
            )
            first_token_ms = 100 if latency_ms is not None and status == "done" else None
            trace = spec.get("trace") or {}
            await owner.execute(
                """
                INSERT INTO public.chat_messages (
                    id,session_id,role,seq_no,reply_to,status,outcome,faq_id,content,trace,
                    error_code,latency_ms,first_token_ms,finished_at,created_at,updated_at
                ) OVERRIDING SYSTEM VALUE VALUES (
                    $1,$2,'assistant',2,$3,$4,$5,$6,$7,CAST($8 AS jsonb),$9,$10,$11,$12,$13,$13
                )
                """,
                a_id,
                session_id,
                q_id,
                status,
                outcome,
                spec.get("faq_id"),
                content,
                json.dumps(trace, ensure_ascii=False),
                error_code,
                latency_ms,
                first_token_ms,
                finished_at,
                created_at,
            )
            ctx["message_ids"].append(a_id)
            out[tag] = a_id
            out[f"{tag}_q"] = q_id
            out[f"{tag}_s"] = session_id

            chunks = spec.get("citation_chunks")
            if chunks is None and spec.get("cited", outcome in ("answered", "partial")):
                chunks = [ctx["chunk_a"]]
            if status != "done" or outcome not in ("answered", "partial"):
                chunks = []
            for rank, chunk_id in enumerate(chunks, start=1):
                await owner.execute(
                    "INSERT INTO public.message_citations "
                    "(message_id,chunk_id,document_id,version_no,doc_title,section_title,"
                    "page_no,page_end,excerpt,rank,score) "
                    "VALUES ($1,$2,$3,1,$4,'第一条',1,1,'引用快照内容',$5,$6)",
                    a_id,
                    chunk_id,
                    ctx["doc"],
                    ctx["doc_title"],
                    rank,
                    spec.get("citation_score", 0.8),
                )
    return out


def _day_window(base_utc: datetime, extra_days: int = 0) -> tuple[str, str]:
    d = (base_utc + timedelta(days=extra_days)).astimezone(BEIJING).date()
    return d.isoformat(), (d + timedelta(days=1)).isoformat()


async def test_pg_overview_denominator_soft_delete_and_topic_counts(pg_ctx: dict[str, Any]) -> None:
    base = datetime(2023, 2, 10, 16, 0, tzinfo=UTC)  # 北京 2023-02-11 00:00
    d_from, d_to = _day_window(base)
    specs: list[dict[str, Any]] = []
    # 6 条有据（其中 1 条 partial 带 2 条引用，验证 EXISTS 不相乘）+ 4 条无据成功终态 = 10 done。
    for i in range(4):
        specs.append(
            {"tag": f"ans{i}", "user": "a", "outcome": "answered", "topic_id": pg_ctx["topic_a"]}
        )
    specs.append(
        {
            "tag": "part1",
            "user": "b",
            "outcome": "partial",
            "topic_id": pg_ctx["topic_a"],
            "citation_chunks": [pg_ctx["chunk_a"], pg_ctx["chunk_b"]],
        }
    )
    specs.append({"tag": "part2", "user": "b", "outcome": "partial", "topic_id": pg_ctx["topic_b"]})
    specs.append({"tag": "clar1", "user": "a", "outcome": "clarify", "topic_id": pg_ctx["topic_b"]})
    specs.append({"tag": "clar2", "user": "b", "outcome": "clarify", "topic_id": None})
    specs.append({"tag": "ref1", "user": "a", "outcome": "refused", "topic_id": pg_ctx["topic_b"]})
    specs.append(
        {"tag": "uns1", "user": "b", "outcome": "unsupported", "topic_id": pg_ctx["topic_a"]}
    )
    for i in range(2):
        specs.append(
            {"tag": f"err{i}", "user": "a", "status": "error", "topic_id": pg_ctx["topic_a"]}
        )
    specs.append({"tag": "can1", "user": "b", "status": "cancelled", "topic_id": pg_ctx["topic_b"]})
    # 软删会话内的成功有据回答不进统计。
    specs.append({"tag": "deleted_round", "user": "a", "outcome": "answered", "deleted": True})
    # 窗口次日边界的记录不进本日窗口。
    specs.append(
        {
            "tag": "outside",
            "user": "a",
            "offset": timedelta(days=1, hours=2),
            "topic_id": pg_ctx["topic_a"],
        }
    )
    await _seed_turns(pg_ctx, specs, base)

    async with _client(pg_ctx) as client:
        resp = await client.get(
            OVERVIEW_URL, params={"from": d_from, "to": d_from}, headers=_headers(pg_ctx)
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 非软删窗口内：10 done + 2 error + 1 cancelled = 13 轮；活跃用户为甲乙 2 人。
    assert body["questionCount"] == 13
    assert body["activeUsers"] == 2
    assert body["successCount"] == 10
    assert body["coveredCount"] == 6
    assert body["coverage"] == pytest.approx(0.6)
    assert body["refusedCount"] == 1 and body["refusalRate"] == pytest.approx(0.1)
    assert body["errorCount"] == 2 and body["cancelledCount"] == 1
    assert body["avgLatencyMs"] is not None
    topic_total = sum(item["count"] for item in body["topicCounts"])
    assert topic_total == 13
    names = {item["topicName"] for item in body["topicCounts"] if item["topicName"]}
    assert f"统计主题甲_{pg_ctx['suffix']}" in names
    assert f"统计主题乙_{pg_ctx['suffix']}" in names
    assert any(item["topicId"] is None for item in body["topicCounts"])


async def test_pg_time_boundary_exact_and_zero_denominator(pg_ctx: dict[str, Any]) -> None:
    base = datetime(2023, 2, 10, 16, 0, tzinfo=UTC)
    d_from, _ = _day_window(base)
    # 精确在 from_ts（含）、to_ts - 1 秒（含）、to_ts（不含）。
    await _seed_turns(
        pg_ctx,
        [
            {"tag": "at_from", "offset": timedelta(seconds=0)},
            {"tag": "before_to", "offset": timedelta(hours=23, minutes=59, seconds=59)},
            {"tag": "at_to_excluded", "offset": timedelta(hours=24)},
        ],
        base,
    )
    # 另一个空成功窗口（只有 error/cancelled）验证分母 0 返回 null。
    empty_base = base + timedelta(days=5)
    await _seed_turns(
        pg_ctx,
        [
            {"tag": "empty_err", "status": "error", "offset": timedelta(hours=1)},
            {"tag": "empty_can", "status": "cancelled", "offset": timedelta(hours=2)},
        ],
        empty_base,
    )
    ef, _ = _day_window(empty_base)

    async with _client(pg_ctx) as client:
        overview = (
            await client.get(
                OVERVIEW_URL, params={"from": d_from, "to": d_from}, headers=_headers(pg_ctx)
            )
        ).json()
        empty_ov = (
            await client.get(OVERVIEW_URL, params={"from": ef, "to": ef}, headers=_headers(pg_ctx))
        ).json()
        empty_sat = (
            await client.get(SAT_URL, params={"from": ef, "to": ef}, headers=_headers(pg_ctx))
        ).json()
    assert overview["questionCount"] == 2
    assert overview["successCount"] == 2 and overview["coverage"] == pytest.approx(1.0)
    assert empty_ov["questionCount"] == 2 and empty_ov["successCount"] == 0
    assert (
        empty_ov["coverage"] is None
        and empty_ov["errorCount"] == 1
        and empty_ov["cancelledCount"] == 1
    )
    assert empty_sat["satisfaction"] is None and empty_sat["validVotes"] == 0


async def test_pg_trends_spine_and_week_labels(pg_ctx: dict[str, Any]) -> None:
    # 2023-02-06 为周一；base 为北京 2023-02-06 00:00（UTC 2023-02-05 16:00）。
    monday_base = datetime(2023, 2, 5, 16, 0, tzinfo=UTC)
    await _seed_turns(
        pg_ctx,
        [
            {"tag": "w1_d0", "offset": timedelta(hours=1), "outcome": "answered"},
            {"tag": "w1_d3", "offset": timedelta(days=3, hours=2), "outcome": "refused"},
            {"tag": "w2_d1", "offset": timedelta(days=8, hours=3), "outcome": "answered"},
        ],
        monday_base,
    )
    async with _client(pg_ctx) as client:
        day_resp = await client.get(
            TRENDS_URL,
            params={"from": "2023-02-06", "to": "2023-02-19", "granularity": "day"},
            headers=_headers(pg_ctx),
        )
        week_resp = await client.get(
            TRENDS_URL,
            params={"from": "2023-02-06", "to": "2023-02-19", "granularity": "week"},
            headers=_headers(pg_ctx),
        )
    assert day_resp.status_code == 200, day_resp.text
    items = day_resp.json()["items"]
    assert len(items) == 14
    assert (
        items[0]["start"] == "2023-02-06"
        and items[0]["questionCount"] == 1
        and items[0]["coverage"] == 1.0
    )
    assert (
        items[3]["start"] == "2023-02-09"
        and items[3]["successCount"] == 1
        and items[3]["coverage"] == 0.0
    )
    empty_bucket = items[1]
    assert empty_bucket["questionCount"] == 0 and empty_bucket["coverage"] is None
    assert sum(b["questionCount"] for b in items) == 3

    assert week_resp.status_code == 200
    weeks = week_resp.json()["items"]
    assert [w["start"] for w in weeks] == ["2023-02-06", "2023-02-13"]
    assert weeks[0]["questionCount"] == 2 and weeks[0]["coveredCount"] == 1
    assert weeks[0]["coverage"] == pytest.approx(0.5)
    assert weeks[1]["questionCount"] == 1 and weeks[1]["coverage"] == 1.0


async def test_pg_satisfaction_vote_change_withdraw_and_soft_delete(pg_ctx: dict[str, Any]) -> None:
    base = datetime(2023, 3, 1, 16, 0, tzinfo=UTC)  # 北京 2023-03-02 00:00
    d_str = _day_window(base)[0]
    ids = await _seed_turns(
        pg_ctx,
        [
            {"tag": "v1", "outcome": "answered"},
            {"tag": "v2", "outcome": "answered"},
            {"tag": "v3", "outcome": "refused"},
            {"tag": "v4", "outcome": "answered"},
        ],
        base,
    )
    owner: asyncpg.Connection = pg_ctx["owner"]
    # v1/v2 由 user_a 投票需满足 f.user_id = s.user_id；user_a 是本会话拥有者。
    await owner.execute(
        "INSERT INTO public.feedbacks(message_id,user_id,type) "
        "VALUES ($1,$2,'up'),($3,$2,'up'),($4,$2,'down')",
        ids["v1"],
        pg_ctx["user_a"],
        ids["v2"],
        ids["v3"],
    )

    async with _client(pg_ctx) as client:
        r1 = (
            await client.get(SAT_URL, params={"from": d_str, "to": d_str}, headers=_headers(pg_ctx))
        ).json()
        assert (r1["up"], r1["down"], r1["unrated"]) == (2, 1, 1)
        assert r1["satisfaction"] == pytest.approx(2 / 3) and r1["validVotes"] == 3

        # 改票：v2 由 up 改 down。
        await owner.execute(
            "UPDATE public.feedbacks SET type='down' WHERE message_id=$1 AND user_id=$2",
            ids["v2"],
            pg_ctx["user_a"],
        )
        r2 = (
            await client.get(SAT_URL, params={"from": d_str, "to": d_str}, headers=_headers(pg_ctx))
        ).json()
        assert (r2["up"], r2["down"], r2["unrated"]) == (1, 2, 1)
        assert r2["satisfaction"] == pytest.approx(1 / 3)

        # 撤票：删除 v3 的 down。
        await owner.execute(
            "DELETE FROM public.feedbacks WHERE message_id=$1 AND user_id=$2",
            ids["v3"],
            pg_ctx["user_a"],
        )
        r3 = (
            await client.get(SAT_URL, params={"from": d_str, "to": d_str}, headers=_headers(pg_ctx))
        ).json()
        assert (r3["up"], r3["down"], r3["unrated"]) == (1, 1, 2)
        assert r3["satisfaction"] == pytest.approx(0.5)

        # 软删含 up 票的 v1 会话：up 归零、仅剩 1 个 down，满意度 0.0（分母非零）。
        await owner.execute(
            "UPDATE public.chat_sessions SET is_deleted=true, deleted_at=now() WHERE id=$1",
            ids["v1_s"],
        )
        r4 = (
            await client.get(SAT_URL, params={"from": d_str, "to": d_str}, headers=_headers(pg_ctx))
        ).json()
        assert (r4["up"], r4["down"]) == (0, 1) and r4["satisfaction"] == 0.0


def _enhanced_trace_for_seed() -> dict[str, Any]:
    return {
        "path": "rag",
        "llmCalled": True,
        "configVersionNo": 3,
        "configSnapshot": {"topK": 5, "rerankThreshold": 0.35, "rerankEnabled": True},
        "clarifyRuleVersion": "clarify-v1",
        "context": {
            "rewrittenQuery": "缓考申请条件改写",
            "contextTurns": 5,
            "usedTurnSeqs": [],
            "droppedTurnSeqs": [],
        },
        "retrieval": {
            "vectorCount": 2,
            "fulltextCount": 1,
            "vectorDegraded": False,
            "fulltextDegraded": False,
            "rrfTopCount": 2,
        },
        "policyFilter": {"inputCount": 2, "excludedCount": 0},
        "rerank": {
            "degraded": False,
            "rerankSkippedByConfig": False,
            "rerankSkippedDueToError": False,
            "scoreSource": "rerank_sigmoid",
            "selectedCount": 1,
        },
        "verify": {"passedCount": 2, "blockedCount": 0, "blockedReasons": {}},
        "stageTimingsMs": {
            "rewrite": 12,
            "retrieve": 34,
            "rerank": 56,
            "generate": 700,
            "verify": 8,
        },
        "modelAttempts": [
            {
                "routeName": "main-route",
                "model": "deepseek-chat",
                "ok": True,
                "latencyMs": 690,
                "totalTokens": 88,
                "selected": True,
            }
        ],
        "upstreamUsage": {"promptTokens": 60, "completionTokens": 28, "totalTokens": 88},
        "candidates": [
            {
                "chunkId": "PLACEHOLDER_A",
                "documentId": "1",
                "docTitle": _DOC_TITLE,
                "vecRank": 1,
                "vecScore": 0.9,
                "textRank": 2,
                "textScore": 0.5,
                "rrfScore": 0.032,
                "rrfRank": 1,
                "rerankScore": 0.81,
                "rerankRank": 1,
                "kept": True,
                "fusionKept": True,
                "policyExcluded": False,
                "dropReason": None,
            },
        ],
    }


async def test_pg_trace_enhanced_alignment_and_audit(pg_ctx: dict[str, Any]) -> None:
    base = datetime(2023, 4, 10, 16, 0, tzinfo=UTC)
    trace = _enhanced_trace_for_seed()
    # 先用真实 chunk id 替换占位。
    trace["candidates"][0]["chunkId"] = str(pg_ctx["chunk_a"])
    trace["candidates"][0]["documentId"] = str(pg_ctx["doc"])
    trace["candidates"].append(
        {
            "chunkId": str(pg_ctx["chunk_b"]),
            "documentId": str(pg_ctx["doc"]),
            "docTitle": pg_ctx["doc_title"],
            "vecRank": None,
            "vecScore": None,
            "textRank": 1,
            "textScore": 0.7,
            "rrfScore": 0.016,
            "rrfRank": 2,
            "rerankScore": None,
            "rerankRank": None,
            "kept": False,
            "fusionKept": True,
            "policyExcluded": False,
            "dropReason": "rerank_threshold_or_topk_cutoff",
        }
    )
    # 放入内部推理金丝雀字段验证接口不透传。
    trace["systemPrompt"] = "PG_SECRET_SYSTEM_PROMPT_CANARY"
    trace["reasoningContent"] = "PG_HIDDEN_COT_CANARY"

    ids = await _seed_turns(
        pg_ctx,
        [
            {"tag": "t1", "outcome": "answered", "trace": trace},
            {
                "tag": "t_del",
                "outcome": "refused",
                "deleted": True,
                "trace": {"retrieval": {"vectorCount": 0, "fulltextCount": 0, "rrfTopCount": 0}},
            },
        ],
        base,
    )
    target_id = ids["t1"]
    question_text = "统计问题_t1_原始敏感问题"
    rewritten_text = "缓考申请条件改写"
    audit_before = await pg_ctx["owner"].fetchval(
        "SELECT count(*) FROM public.audit_logs WHERE actor_id=$1 AND action='qa_record.trace'",
        pg_ctx["admin_id"],
    )

    async with _client(pg_ctx) as client:
        resp = await client.get(f"{TRACE_BASE}/{target_id}/trace", headers=_headers(pg_ctx))
        deleted_resp = await client.get(
            f"{TRACE_BASE}/{ids['t_del']}/trace", headers=_headers(pg_ctx)
        )
        nf_id = await client.get(f"{TRACE_BASE}/99999999/trace", headers=_headers(pg_ctx))
        user_msg = await client.get(f"{TRACE_BASE}/{ids['t1_q']}/trace", headers=_headers(pg_ctx))
        bad_id = await client.get(f"{TRACE_BASE}/abc/trace", headers=_headers(pg_ctx))

    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["messageId"] == str(target_id) and body["completeness"] == "full"
    assert body["model"] == "deepseek-chat" and body["tokenCount"] == 88
    assert body["stages"][1]["stage"] == "retrieve" and body["stages"][1]["ms"] == 34
    assert body["candidates"][0]["cited"] is True
    assert len(body["candidates"][0]["citationIds"]) == 1
    assert body["citations"][0]["id"] == body["candidates"][0]["citationIds"][0]
    assert body["candidates"][1]["cited"] is False
    assert "PG_SECRET_SYSTEM_PROMPT_CANARY" not in resp.text
    assert "PG_HIDDEN_COT_CANARY" not in resp.text

    assert deleted_resp.status_code == 200 and deleted_resp.json()["sessionDeleted"] is True
    for err in (nf_id, user_msg, bad_id):
        assert err.status_code == 404 and err.json()["code"] == "TRACE_NOT_FOUND"

    audit_rows = await pg_ctx["owner"].fetch(
        "SELECT action,target_type,target_id,detail FROM public.audit_logs "
        "WHERE actor_id=$1 AND action='qa_record.trace' ORDER BY id",
        pg_ctx["admin_id"],
    )
    # 成功读取了 t1 与 t_del 两条（软删会话也允许只读并留痕）。
    assert len(audit_rows) == audit_before + 2
    raw_detail = str(audit_rows[0]["detail"])
    assert question_text not in raw_detail and rewritten_text not in raw_detail
    for row in audit_rows:
        assert row["target_type"] == "qa_record"
        assert int(row["target_id"]) in {target_id, ids["t_del"]}


async def test_pg_trace_legacy_faq_and_rerank_disabled(pg_ctx: dict[str, Any]) -> None:
    base = datetime(2023, 5, 10, 16, 0, tzinfo=UTC)
    legacy_trace = {
        "retrieval": {"vectorCount": 4, "fulltextCount": 3, "rrfTopCount": 5},
        "configSnapshot": {"topK": 5, "rerankEnabled": False, "rerankThreshold": 0.35},
    }
    faq_trace = {"context": {"contextTurns": 5}, "llmCalled": False}
    owner: asyncpg.Connection = pg_ctx["owner"]
    doc_id = int(pg_ctx["doc"])
    version_no = int(
        await owner.fetchval(
            "SELECT version_no FROM public.chunks WHERE id = $1", pg_ctx["chunk_a"]
        )
    )
    faq_id = int(
        await owner.fetchval(
            """
            INSERT INTO public.faqs (
                question, answer, topic_id, document_id, version_no, chunk_ids,
                normalized_key, enabled, created_by, status
            ) VALUES ($1, $2, $3, $4, $5, $6::bigint[], $7, false, $8, 'draft')
            RETURNING id
            """,
            "学生社区入住申请表怎么提交？",
            "提交学生社区入住申请表[1]。",
            pg_ctx["topic_a"],
            doc_id,
            version_no,
            [pg_ctx["chunk_a"]],
            "faq trace 学生社区入住申请 " + uuid4().hex,
            int(pg_ctx["admin_id"]),
        )
    )
    pg_ctx["faq_ids"].append(faq_id)
    ids = await _seed_turns(
        pg_ctx,
        [
            {"tag": "legacy", "outcome": "answered", "trace": legacy_trace, "citation_score": 0.66},
            {"tag": "faq", "outcome": "answered", "trace": faq_trace, "faq_id": faq_id},
        ],
        base,
    )
    async with _client(pg_ctx) as client:
        legacy = await client.get(f"{TRACE_BASE}/{ids['legacy']}/trace", headers=_headers(pg_ctx))
        faq = await client.get(f"{TRACE_BASE}/{ids['faq']}/trace", headers=_headers(pg_ctx))
    assert legacy.status_code == 200 and legacy.json()["completeness"] == "partial"
    lb = legacy.json()
    assert lb["candidateSource"] == "citations_fallback"
    assert lb["rerank"]["skippedByConfig"] is True
    assert lb["candidates"][0]["rerankScore"] is None
    assert lb["candidates"][0]["vecRank"] is None and lb["candidates"][0]["rrfScore"] is None

    assert faq.status_code == 200
    fb = faq.json()
    assert fb["path"] == "faq_direct" and fb["faqId"] == str(faq_id)
    assert fb["candidates"] == [] and fb["candidateSource"] == "none"
    assert len(fb["citations"]) == 1
    by_stage = {s["stage"]: s for s in fb["stages"]}
    assert by_stage["retrieve"]["status"] == "skipped"
    assert by_stage["retrieve"]["reason"] == "faq_direct_answer"
    assert by_stage["rerank"]["status"] == "skipped"


async def test_pg_auth_matrix_and_runtime_minimal_privileges(pg_ctx: dict[str, Any]) -> None:
    async with _client(pg_ctx) as client:
        plain_headers = _headers(pg_ctx, "user_a")
        for url in (OVERVIEW_URL, TRENDS_URL, SAT_URL, f"{TRACE_BASE}/12345/trace"):
            forbidden = await client.get(url, headers=plain_headers)
            unauth = await client.get(url)
            assert forbidden.status_code == 403 and forbidden.json()["code"] == "FORBIDDEN"
            assert unauth.status_code == 401 and unauth.json()["code"] == "AUTH_EXPIRED"

    # campusqa_app 列级/表级最小权限负例（RLS/权限在计划期即拒绝，不会改到数据）。
    runtime: asyncpg.Connection = pg_ctx["runtime_pg"]
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("UPDATE public.chat_messages SET created_at = created_at")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("UPDATE public.message_citations SET score = score")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("DELETE FROM public.audit_logs")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("TRUNCATE public.chat_messages")
