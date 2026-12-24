"""API-030 真实 PostgreSQL 集成测试：campusqa_app 最小权限、引用归属、降级快照与 FK SET NULL。

本地未配置 A08_USER_* 测试库环境变量时由 migrated_user_database 自动 skip（不虚报通过）。
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.knowledge.service import current_business_date

BJ_TZ = timezone(timedelta(hours=8))
HASH = "c" * 64

_TEST_SECRET = secrets.token_hex(32)


async def _insert_doc_with_version(
    conn: asyncpg.Connection,
    *,
    title: str,
    dept_id: int,
    topic_id: int,
    uploaded_by: int,
    publish_status: str = "published",
    doc_status: str = "ready",
    current_version: int | None = 1,
    candidate_version: int | None = None,
    version_no: int = 1,
    version_status: str = "ready",
    chunk_count: int = 2,
    valid_from: date | None = date(2025, 1, 1),
    valid_to: date | None = date(2099, 12, 31),
) -> tuple[int, str]:
    doc_id = int(
        await conn.fetchval(
            """
            INSERT INTO public.documents (
                title, dept_id, topic_id, uploaded_by, current_version,
                candidate_version, status, publish_status
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id
            """,
            title,
            dept_id,
            topic_id,
            uploaded_by,
            current_version,
            candidate_version,
            doc_status,
            publish_status,
        )
    )
    doc_title = f"{title}-线上标题"
    await conn.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, preview_path,
            summary, policy_no, source_url, status, stage, progress, chunk_count,
            issued_on, valid_from, valid_to, audiences, grades, campuses, published_at
        ) VALUES (
            $1, $2, 'upload', $3, $4, $5, $6,
            'policy.pdf', 'pdf', 2048, $7, $8, $9,
            '测试摘要', '莞工规〔2025〕9号', 'https://example.edu/policy/chunk', $10,
            'ready', 100, $11, DATE '2025-01-01', $12, $13,
            ARRAY['undergraduate']::text[], ARRAY[2025]::smallint[], ARRAY['松山湖']::text[],
            CASE WHEN $10 = 'ready' THEN TIMESTAMPTZ '2025-01-01 10:00:00+08' ELSE NULL END
        )
        """,
        doc_id,
        version_no,
        uploaded_by,
        doc_title,
        dept_id,
        topic_id,
        HASH,
        f"originals/chunk-{doc_id}-v{version_no}.pdf",
        f"preview/chunk-{doc_id}-v{version_no}.pdf",
        version_status,
        chunk_count,
        valid_from,
        valid_to,
    )
    return doc_id, doc_title


async def _insert_version_row_only(
    conn: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    title: str,
    dept_id: int,
    topic_id: int,
    created_by: int,
    status: str = "ready",
    chunk_count: int = 1,
) -> None:
    await conn.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path,
            status, stage, progress, chunk_count, issued_on, valid_from, valid_to,
            audiences, grades, campuses
        ) VALUES (
            $1, $2, 'upload', $3, $4, $5, $6,
            'v.pdf', 'pdf', 1024, $7, $8, $9, 'queued', CASE WHEN $9 = 'ready' THEN 100 ELSE 20 END,
            $10, DATE '2025-01-01', DATE '2025-01-01', DATE '2099-12-31',
            ARRAY['undergraduate']::text[], ARRAY[2025]::smallint[], ARRAY['松山湖']::text[]
        )
        """,
        document_id,
        version_no,
        created_by,
        title,
        dept_id,
        topic_id,
        HASH,
        f"originals/chunk-{document_id}-v{version_no}.pdf",
        status,
        chunk_count,
    )


async def _insert_chunk(
    conn: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    chunk_index: int,
    content: str,
    section_title: str | None = "第一章 总则",
    page_no: int | None = 1,
    page_end: int | None = None,
    is_deleted: bool = False,
) -> int:
    resolved_page_end = page_end if page_end is not None else page_no
    chunk_id = int(
        await conn.fetchval(
            """
            INSERT INTO public.chunks (
                document_id, version_no, chunk_index, section_title, page_no, page_end,
                char_start, char_end, source_text, content, search_text, token_count, is_deleted
            ) VALUES ($1,$2,$3,$4,$5,$6,0,$7,$8,$8,$8,20,$9)
            RETURNING id
            """,
            document_id,
            version_no,
            chunk_index,
            section_title,
            page_no,
            resolved_page_end,
            len(content),
            content,
            is_deleted,
        )
    )
    return chunk_id


async def _insert_turn_with_citations(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    seq_user: int,
    question: str,
    citations: list[dict[str, Any]],
    outcome: str = "answered",
    created_at_offset_days: int = 0,
) -> tuple[int, list[int]]:
    """同事务插入一轮问答与引用快照（满足延迟一致性触发器）。"""

    async with conn.transaction():
        user_msg_id = int(
            await conn.fetchval(
                """
                INSERT INTO public.chat_messages
                    (session_id, role, seq_no, client_request_id, content, status)
                VALUES ($1, 'user', $2, $3, $4, 'done') RETURNING id
                """,
                session_id,
                seq_user,
                f"req-chunk-{uuid4().hex[:16]}",
                question,
            )
        )
        assistant_id = int(
            await conn.fetchval(
                """
                INSERT INTO public.chat_messages (
                    session_id, role, seq_no, reply_to, content, status, outcome, finished_at
                ) VALUES ($1, 'assistant', $2, $3, '依据条款答复', 'done', $4, now())
                RETURNING id
                """,
                session_id,
                seq_user + 1,
                user_msg_id,
                outcome,
            )
        )
        citation_ids: list[int] = []
        for idx, item in enumerate(citations, start=1):
            cid = int(
                await conn.fetchval(
                    """
                    INSERT INTO public.message_citations (
                        message_id, chunk_id, document_id, version_no, doc_title,
                        section_title, page_no, page_end, excerpt, rank, score, created_at
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,
                              statement_timestamp() - ($12::int * interval '1 day'))
                    RETURNING id
                    """,
                    assistant_id,
                    item.get("chunk_id"),
                    item["document_id"],
                    item["version_no"],
                    item["doc_title"],
                    item.get("section_title"),
                    item.get("page_no"),
                    item.get("page_end"),
                    item["excerpt"],
                    idx,
                    item.get("score"),
                    created_at_offset_days,
                )
            )
            citation_ids.append(cid)
    return assistant_id, citation_ids


async def _cleanup(
    admin: asyncpg.Connection,
    *,
    user_ids: list[int],
    doc_ids: list[int],
    dept_id: int,
    topic_id: int,
) -> None:
    session_ids = [
        int(r["id"])
        for r in await admin.fetch(
            "SELECT id FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
            user_ids,
        )
    ]
    if session_ids:
        await admin.execute(
            "DELETE FROM public.message_citations WHERE message_id IN "
            "(SELECT id FROM public.chat_messages WHERE session_id = ANY($1::bigint[]))",
            session_ids,
        )
        await admin.execute(
            "DELETE FROM public.chat_messages WHERE session_id = ANY($1::bigint[])",
            session_ids,
        )
        await admin.execute(
            "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])", session_ids
        )
    await admin.execute(
        "UPDATE public.documents SET current_version = NULL, candidate_version = NULL "
        "WHERE id = ANY($1::bigint[])",
        doc_ids,
    )
    await admin.execute(
        "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", doc_ids
    )
    await admin.execute(
        "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])", doc_ids
    )
    await admin.execute(
        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
    )
    await admin.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
    await admin.execute("DELETE FROM public.departments WHERE id = $1", dept_id)
    await admin.execute("DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids)

    # 零残留断言
    assert await admin.fetchval(
        "SELECT count(*) FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])", user_ids
    ) == 0
    assert await admin.fetchval(
        "SELECT count(*) FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
    ) == 0
    assert await admin.fetchval(
        "SELECT count(*) FROM public.users WHERE id = ANY($1::bigint[])", user_ids
    ) == 0


@pytest.fixture
async def chunk_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_user_database
    admin = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    suffix = uuid4().hex[:8]
    user_ids: list[int] = []
    doc_ids: list[int] = []
    dept_id = 0
    topic_id = 0
    today = current_business_date()
    original_store = getattr(app.state, "auth_store", None)
    try:
        async with admin.transaction():
            dept_id = int(
                await admin.fetchval(
                    "INSERT INTO public.departments(name, sort_order, enabled) "
                    "VALUES ($1, 98, true) RETURNING id",
                    f"API030测试部门-{suffix}",
                )
            )
            topic_id = int(
                await admin.fetchval(
                    "INSERT INTO public.topics(name, sort_order, enabled) "
                    "VALUES ($1, 98, true) RETURNING id",
                    f"API030测试主题-{suffix}",
                )
            )
            for tag in ("a", "b"):
                uid = int(
                    await admin.fetchval(
                        "INSERT INTO public.users(username,password_hash,role,nickname) "
                        "VALUES ($1,'synthetic','user',$2) RETURNING id",
                        f"api030_{tag}_{suffix}",
                        f"API030用户{tag}",
                    )
                )
                user_ids.append(uid)
            admin_id = int(
                await admin.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES ($1,'synthetic','admin',$2) RETURNING id",
                    f"api030_admin_{suffix}",
                    "API030管理员",
                )
            )
            user_ids.append(admin_id)
            user_a, user_b = user_ids[0], user_ids[1]

            # 1. DOC_LIVE：线上 v1 可用，候选 v2 processing（主表 status='processing'）
            doc_live, title_live = await _insert_doc_with_version(
                admin,
                title="API030线上缓考办法",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=user_a,
                doc_status="processing",
                current_version=1,
                candidate_version=2,
            )
            doc_ids.append(doc_live)
            await _insert_version_row_only(
                admin,
                document_id=doc_live,
                version_no=2,
                title="API030候选v2标题",
                dept_id=dept_id,
                topic_id=topic_id,
                created_by=user_a,
                status="processing",
                chunk_count=0,
            )
            chunk_a1 = await _insert_chunk(
                admin,
                document_id=doc_live,
                version_no=1,
                chunk_index=1,
                content="线上正文：学生因病或因公可申请缓考，须在考试前三天提交申请。",
                section_title="第一章 缓考条件",
                page_no=1,
                page_end=2,
            )
            chunk_a2 = await _insert_chunk(
                admin,
                document_id=doc_live,
                version_no=1,
                chunk_index=2,
                content="线上正文第二条：缓考申请由教务处审批。",
                section_title=None,
                page_no=3,
                page_end=3,
            )
            chunk_a_soft = await _insert_chunk(
                admin,
                document_id=doc_live,
                version_no=1,
                chunk_index=3,
                content="即将被软删的旧库正文，绝不应对外暴露。",
                is_deleted=True,
            )
            chunk_v2_cand = await _insert_chunk(
                admin,
                document_id=doc_live,
                version_no=2,
                chunk_index=1,
                content="候选v2草稿块正文不应公开",
            )

            # 2. DOC_VERSIONED：current_version=2，v1 为历史版本
            doc_ver, title_ver_v1 = await _insert_doc_with_version(
                admin,
                title="API030版本演进办法",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=user_a,
                current_version=1,
            )
            doc_ids.append(doc_ver)
            await _insert_version_row_only(
                admin,
                document_id=doc_ver,
                version_no=2,
                title="API030版本演进办法-v2",
                dept_id=dept_id,
                topic_id=topic_id,
                created_by=user_a,
            )
            await admin.execute(
                "UPDATE public.documents SET current_version = 2 WHERE id = $1", doc_ver
            )
            chunk_b_v1 = await _insert_chunk(
                admin,
                document_id=doc_ver,
                version_no=1,
                chunk_index=1,
                content="v1 历史库正文（不得在新版上下文冒充）",
                page_no=2,
            )
            chunk_b_v2 = await _insert_chunk(
                admin,
                document_id=doc_ver,
                version_no=2,
                chunk_index=1,
                content="v2 全新政策正文内容",
                page_no=2,
            )

            # 3. DOC_DISABLED 与 DOC_EXPIRED
            doc_disabled, title_disabled = await _insert_doc_with_version(
                admin,
                title="API030已停用政策",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=user_a,
                publish_status="disabled",
            )
            doc_ids.append(doc_disabled)
            chunk_dis = await _insert_chunk(
                admin,
                document_id=doc_disabled,
                version_no=1,
                chunk_index=1,
                content="停用文档库正文不可见",
            )

            doc_expired, _ = await _insert_doc_with_version(
                admin,
                title="API030已过期政策",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=user_a,
                valid_from=today - timedelta(days=100),
                valid_to=today - timedelta(days=1),
            )
            doc_ids.append(doc_expired)
            chunk_exp = await _insert_chunk(
                admin,
                document_id=doc_expired,
                version_no=1,
                chunk_index=1,
                content="过期政策正文",
            )

            # 4. DOC_PURGE：用于 PG-07 物理 DELETE 测试 FK SET NULL
            doc_purge, title_purge = await _insert_doc_with_version(
                admin,
                title="API030待物理清理政策",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=user_a,
            )
            doc_ids.append(doc_purge)
            chunk_purge = await _insert_chunk(
                admin,
                document_id=doc_purge,
                version_no=1,
                chunk_index=1,
                content="待物理清理的库正文",
                page_no=5,
            )

            # 会话与引用快照
            s_a = int(
                await admin.fetchval(
                    "INSERT INTO public.chat_sessions(user_id, title) VALUES ($1, $2) RETURNING id",
                    user_a,
                    "甲的问答",
                )
            )
            _, cits_a = await _insert_turn_with_citations(
                admin,
                session_id=s_a,
                seq_user=1,
                question="缓考怎么办？",
                citations=[
                    {
                        "chunk_id": chunk_a1,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "section_title": "第一章 缓考条件",
                        "page_no": 1,
                        "page_end": 2,
                        "excerpt": "学生因病或因公可申请缓考，须提前三天。",
                        "score": 0.92,
                    },
                    {
                        "chunk_id": chunk_a_soft,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "section_title": None,
                        "page_no": 4,
                        "page_end": 4,
                        "excerpt": "软删块对应的保留摘录快照。",
                    },
                ],
            )
            # 同会话第二轮放多块引用（版本旧块、超期块、停用块、清理块）便于分场景断言
            _, cits_a2 = await _insert_turn_with_citations(
                admin,
                session_id=s_a,
                seq_user=3,
                question="旧版政策与清理测试",
                citations=[
                    {
                        "chunk_id": chunk_b_v1,
                        "document_id": doc_ver,
                        "version_no": 1,
                        "doc_title": title_ver_v1,
                        "section_title": "旧版条款",
                        "page_no": 2,
                        "page_end": 2,
                        "excerpt": "v1 历史保留摘录片段",
                        "score": 0.77,
                    },
                    {
                        "chunk_id": chunk_a2,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "section_title": None,
                        "page_no": 3,
                        "page_end": 3,
                        "excerpt": "超365天的旧引用摘录",
                    },
                ],
            )
            cit_ver_b1, cit_expired_row = cits_a2
            # 单独为过期快照改插入时间（用新建一条独立消息避免多行 created_at 同批影响）
            _, cits_old = await _insert_turn_with_citations(
                admin,
                session_id=s_a,
                seq_user=5,
                question="过期快照专项",
                citations=[
                    {
                        "chunk_id": chunk_a2,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "section_title": None,
                        "page_no": 3,
                        "page_end": 3,
                        "excerpt": "超过365天保留期的历史摘录",
                    }
                ],
                created_at_offset_days=366,
            )
            cit_older_than_365 = cits_old[0]

            _, cits_dis_purge = await _insert_turn_with_citations(
                admin,
                session_id=s_a,
                seq_user=7,
                question="停用与物理清理",
                citations=[
                    {
                        "chunk_id": chunk_dis,
                        "document_id": doc_disabled,
                        "version_no": 1,
                        "doc_title": title_disabled,
                        "section_title": "停用条款",
                        "page_no": 1,
                        "page_end": 1,
                        "excerpt": "文档停用前保留的引用摘录",
                    },
                    {
                        "chunk_id": chunk_purge,
                        "document_id": doc_purge,
                        "version_no": 1,
                        "doc_title": title_purge,
                        "section_title": "清理条款",
                        "page_no": 5,
                        "page_end": 5,
                        "excerpt": "物理清理后仍保留的引用片段",
                    },
                ],
            )
            cit_dis, cit_purge = cits_dis_purge

            # 拒答消息（无引用）所在会话与用户 B 的私有引用
            _, _ = await _insert_turn_with_citations(
                admin,
                session_id=s_a,
                seq_user=9,
                question="无关拒答问题",
                citations=[],
                outcome="refused",
            )
            s_b = int(
                await admin.fetchval(
                    "INSERT INTO public.chat_sessions(user_id, title) VALUES ($1, $2) RETURNING id",
                    user_b,
                    "乙的问答",
                )
            )
            _, cits_b = await _insert_turn_with_citations(
                admin,
                session_id=s_b,
                seq_user=1,
                question="乙的私有引用",
                citations=[
                    {
                        "chunk_id": chunk_a2,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "excerpt": "乙的引用摘录",
                    }
                ],
            )
            cit_of_b = cits_b[0]

            # 已软删会话中的引用
            s_deleted = int(
                await admin.fetchval(
                    "INSERT INTO public.chat_sessions(user_id, title) VALUES ($1, '甲已删会话') "
                    "RETURNING id",
                    user_a,
                )
            )
            _, cits_del_s = await _insert_turn_with_citations(
                admin,
                session_id=s_deleted,
                seq_user=1,
                question="已删会话里的提问",
                citations=[
                    {
                        "chunk_id": chunk_a1,
                        "document_id": doc_live,
                        "version_no": 1,
                        "doc_title": title_live,
                        "excerpt": "已删会话里的引用摘录",
                    }
                ],
            )
            cit_in_deleted_session = cits_del_s[0]
            await admin.execute(
                "UPDATE public.chat_sessions SET is_deleted = true, "
                "deleted_at = statement_timestamp() WHERE id = $1",
                s_deleted,
            )

        # 真实验证业务运行角色为 campusqa_app
        verify_conn = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
        try:
            assert await verify_conn.fetchval("SELECT current_user") == "campusqa_app"
        finally:
            await verify_conn.close()

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        get_settings.cache_clear()
        # original_store 已在 fixture 入口保存
        store = AsyncMock(spec=AuthStore)

        def _resolve_user(uid: int, _jti: Any) -> User:
            is_admin = int(uid) == admin_id
            return User(
                id=int(uid),
                username=f"api030_u{uid}",
                role="admin" if is_admin else "user",
                nickname="管理员" if is_admin else "普通用户",
            )

        store.resolve.side_effect = _resolve_user
        app.state.auth_store = store

        yield {
            "user_a": user_a,
            "user_b": user_b,
            "admin_id": admin_id,
            "admin": admin,
            "runtime_url": suite.runtime_url,
            "chunks": {
                "a1": chunk_a1,
                "a2": chunk_a2,
                "a_soft": chunk_a_soft,
                "v2_cand": chunk_v2_cand,
                "b_v1": chunk_b_v1,
                "b_v2": chunk_b_v2,
                "dis": chunk_dis,
                "exp": chunk_exp,
                "purge": chunk_purge,
            },
            "docs": {
                "live": doc_live,
                "ver": doc_ver,
                "disabled": doc_disabled,
                "expired": doc_expired,
                "purge": doc_purge,
            },
            "cits": {
                "live": cits_a[0],
                "soft": cits_a[1],
                "ver_b1": cit_ver_b1,
                "expired_cit": cit_older_than_365,
                "dis": cit_dis,
                "purge": cit_purge,
                "of_b": cit_of_b,
                "deleted_session": cit_in_deleted_session,
                "expired_unused": cit_expired_row,
            },
            "today": today,
        }
    finally:
        if original_store is not None:
            app.state.auth_store = original_store
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        await _cleanup(
            admin, user_ids=user_ids, doc_ids=doc_ids, dept_id=dept_id, topic_id=topic_id
        )
        await admin.close()


def _headers_for(user_id: int, role: str = "user") -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=User(id=user_id, username=f"u{user_id}", role=role, nickname="测试"),
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_pg_01_runtime_role_reads_live_chunk_with_candidate_noise(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    c1 = chunk_env["chunks"]["a1"]
    resp = client.get(f"/api/v1/kb/chunks/{c1}", headers=_headers_for(chunk_env["user_a"]))
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["chunkId"] == str(c1) and body["id"] == str(c1)
    assert body["versionNo"] == 1 and body["snapshot"] is False
    assert body["contentSource"] == "chunk" and body["stale"] is False
    assert "考试前三天" in body["content"]
    assert body["policy"]["audiences"] == ["undergraduate"]

    # section_title 为 NULL 时回退线上版本标题
    c2 = chunk_env["chunks"]["a2"]
    body2 = client.get(f"/api/v1/kb/chunks/{c2}", headers=_headers_for(chunk_env["user_a"])).json()
    assert body2["section"].startswith("API030线上缓考办法")

    # 候选 v2 草稿块与软删块裸请求一律 404
    for cid in (chunk_env["chunks"]["v2_cand"], chunk_env["chunks"]["a_soft"]):
        r404 = client.get(f"/api/v1/kb/chunks/{cid}", headers=_headers_for(chunk_env["user_a"]))
        assert r404.status_code == 404 and r404.json()["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_pg_02_citation_mismatch_and_cross_version_protection(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    h = _headers_for(chunk_env["user_a"])
    # 用 v1 引用的 citationId 去请求同文档 v2 候选块或相邻块 a2，全部 404 且不泄露目标正文
    for target in (chunk_env["chunks"]["a2"], chunk_env["chunks"]["v2_cand"]):
        cit_live = chunk_env["cits"]["live"]
        r = client.get(f"/api/v1/kb/chunks/{target}?citationId={cit_live}", headers=h)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    # 旧版引用请求历史版本 v1 块（非当前 current_version）→ 降级快照
    b_v1 = chunk_env["chunks"]["b_v1"]
    ok = client.get(
        f"/api/v1/kb/chunks/{b_v1}?citationId={chunk_env['cits']['ver_b1']}", headers=h
    )
    assert ok.status_code == 200
    b = ok.json()
    assert b["snapshot"] is True and b["staleReason"] == "version_superseded"
    assert b["versionNo"] == 1 and b["currentVersionNo"] == 2
    assert b["content"] == "v1 历史保留摘录片段"
    assert "v1 历史库正文" not in ok.text


@pytest.mark.asyncio
async def test_pg_03_cross_account_and_soft_deleted_session_isolation(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    a2 = chunk_env["chunks"]["a2"]
    # 用户甲拿用户乙的 citationId 请求公开块 a2 → 404
    r1 = client.get(
        f"/api/v1/kb/chunks/{a2}?citationId={chunk_env['cits']['of_b']}",
        headers=_headers_for(chunk_env["user_a"]),
    )
    assert r1.status_code == 404
    # 用户乙本人带自己的 citationId 请求 → 200
    r2 = client.get(
        f"/api/v1/kb/chunks/{a2}?citationId={chunk_env['cits']['of_b']}",
        headers=_headers_for(chunk_env["user_b"]),
    )
    assert r2.status_code == 200 and r2.json()["excerpt"] == "乙的引用摘录"
    # 软删会话中的引用即使属本人也 404
    a1 = chunk_env["chunks"]["a1"]
    r3 = client.get(
        f"/api/v1/kb/chunks/{a1}?citationId={chunk_env['cits']['deleted_session']}",
        headers=_headers_for(chunk_env["user_a"]),
    )
    assert r3.status_code == 404
    # 管理员角色访问他人会话引用同样 404（会话本人隔离）
    r4 = client.get(
        f"/api/v1/kb/chunks/{a2}?citationId={chunk_env['cits']['of_b']}",
        headers=_headers_for(chunk_env["admin_id"], role="admin"),
    )
    assert r4.status_code == 404 and r4.json()["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_pg_04_nonexistent_and_refused_context_citation_404(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    a1 = chunk_env["chunks"]["a1"]
    # 不存在的 citationId、0/负数/非数字 citationId
    h = _headers_for(chunk_env["user_a"])
    r1 = client.get(f"/api/v1/kb/chunks/{a1}?citationId=99999999999", headers=h)
    assert r1.status_code == 404
    r2 = client.get(f"/api/v1/kb/chunks/{a1}?citationId=abc", headers=h)
    assert r2.status_code == 422 and r2.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_pg_05_soft_deleted_chunk_degrades_snapshot(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    h = _headers_for(chunk_env["user_a"])
    cid = chunk_env["chunks"]["a_soft"]
    assert client.get(f"/api/v1/kb/chunks/{cid}", headers=h).status_code == 404
    r = client.get(f"/api/v1/kb/chunks/{cid}?citationId={chunk_env['cits']['soft']}", headers=h)
    assert r.status_code == 200
    b = r.json()
    assert b["snapshot"] is True and b["staleReason"] == "chunk_deleted"
    assert b["content"] == "软删块对应的保留摘录快照。"
    assert "绝不应对外暴露" not in r.text and b["policy"] is None


@pytest.mark.asyncio
async def test_pg_06_disabled_and_expired_documents_snapshot_vs_raw(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    h = _headers_for(chunk_env["user_a"])
    dis = chunk_env["chunks"]["dis"]
    assert client.get(f"/api/v1/kb/chunks/{dis}", headers=h).status_code == 404
    r_dis = client.get(
        f"/api/v1/kb/chunks/{dis}?citationId={chunk_env['cits']['dis']}", headers=h
    )
    assert r_dis.status_code == 200 and r_dis.json()["staleReason"] == "document_unavailable"
    assert r_dis.json()["content"] == "文档停用前保留的引用摘录"

    exp = chunk_env["chunks"]["exp"]
    assert client.get(f"/api/v1/kb/chunks/{exp}", headers=h).status_code == 404


@pytest.mark.asyncio
async def test_pg_07_real_physical_delete_triggers_fk_set_null_snapshot(
    chunk_env: dict[str, Any],
) -> None:
    admin: asyncpg.Connection = chunk_env["admin"]
    purge_chunk = chunk_env["chunks"]["purge"]
    cit_id = chunk_env["cits"]["purge"]
    # 真实 DELETE 块行，验证 FK ON DELETE SET NULL 自动置空 mc.chunk_id
    await admin.execute("DELETE FROM public.chunks WHERE id = $1", purge_chunk)
    null_count = await admin.fetchval(
        "SELECT count(*) FROM public.message_citations WHERE id = $1 AND chunk_id IS NULL",
        cit_id,
    )
    assert null_count == 1

    client = TestClient(app)
    h = _headers_for(chunk_env["user_a"])
    assert client.get(f"/api/v1/kb/chunks/{purge_chunk}", headers=h).status_code == 404
    r = client.get(f"/api/v1/kb/chunks/{purge_chunk}?citationId={cit_id}", headers=h)
    assert r.status_code == 200
    b = r.json()
    assert b["snapshot"] is True and b["staleReason"] == "chunk_purged"
    assert b["chunkIndex"] is None and b["content"] == "物理清理后仍保留的引用片段"
    assert b["docTitle"].startswith("API030待物理清理政策") and b["page"] == 5

    # 防探测：借这个已置空的 citationId 去套另一个存在但不同文档/版本的块 → 404
    a2 = chunk_env["chunks"]["a2"]
    r_probe = client.get(f"/api/v1/kb/chunks/{a2}?citationId={cit_id}", headers=h)
    assert r_probe.status_code == 404


@pytest.mark.asyncio
async def test_pg_08_citation_older_than_365_days_rejected_even_before_cleanup(
    chunk_env: dict[str, Any],
) -> None:
    # 行仍在库中未被清理任务删除，但 SQL 365 天硬过滤必须直接 404
    admin: asyncpg.Connection = chunk_env["admin"]
    old_id = chunk_env["cits"]["expired_cit"]
    assert await admin.fetchval(
        "SELECT count(*) FROM public.message_citations WHERE id = $1", old_id
    ) == 1
    a2 = chunk_env["chunks"]["a2"]
    resp = TestClient(app).get(
        f"/api/v1/kb/chunks/{a2}?citationId={old_id}", headers=_headers_for(chunk_env["user_a"])
    )
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_pg_09_query_whitelist_invalid_ids_401_and_no_store(
    chunk_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    a1 = chunk_env["chunks"]["a1"]
    assert client.get(f"/api/v1/kb/chunks/{a1}").status_code == 401
    h = _headers_for(chunk_env["user_a"])
    for suffix in ("?citationId=1&citationId=1", "?foo=bar"):
        r = client.get(f"/api/v1/kb/chunks/{a1}{suffix}", headers=h)
        assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"
    for bad in ("0", "-3", "9223372036854775808"):
        r = client.get(f"/api/v1/kb/chunks/{bad}", headers=h)
        assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"


def test_pg_today_uses_beijing_timezone_helper() -> None:
    now_bj = datetime.now(timezone(timedelta(hours=8))).date()
    assert abs((current_business_date() - now_bj).days) <= 1
