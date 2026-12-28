"""API-028 真实 PostgreSQL 集成测试：campusqa_app 最小权限角色、线上版本隔离与零残留清理。"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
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
from app.modules.knowledge.repository import PostgresKnowledgeRepository
from app.modules.knowledge.service import KnowledgeService

DEPT_ID = 9461
TOPIC_ID = 9461
ACTOR_ID = 904661
DOC_ONLINE = 9461  # 已发布 v1 可见，另有未发布候选 v2 且 documents.status='processing'
DOC_DISABLED = 9462  # 曾发布后停用：AC-U11-03
DOC_EXPIRED = 9463  # 有效期已过
DOC_PROCESSING = 9464  # 当前线上版本解析未完成
DOC_DOCX_NO_PREVIEW = 9465  # 可见 docx 但无预览文件
ALL_DOC_IDS = [DOC_ONLINE, DOC_DISABLED, DOC_EXPIRED, DOC_PROCESSING, DOC_DOCX_NO_PREVIEW]
HASH = "b" * 64
TODAY = date(2026, 12, 24)

_TEST_SECRET = secrets.token_hex(32)
_TEST_USER = User(id=ACTOR_ID, username="api028_runtime", role="user", nickname="API028测试")


async def _insert_version(
    connection: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    title: str,
    summary: str | None,
    status: str = "ready",
    chunk_count: int = 2,
    valid_from: date | None = date(2026, 9, 1),
    valid_to: date | None = date(2027, 9, 1),
    file_type: str = "pdf",
    preview_path: str | None = "preview/9461.pdf",
) -> None:
    await connection.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, preview_path,
            summary, policy_no, source_url, status, stage, progress, chunk_count,
            issued_on, valid_from, valid_to, audiences, grades, campuses, published_at
        ) VALUES (
            $1, $2, 'upload', $3, $4, $5, $6,
            'policy.pdf', $7, 2048, $8, $9, $10,
            $11, '莞工规〔2026〕1号', 'https://example.edu/policy/9461', $12, 'ready', 100, $13,
            DATE '2026-09-01', $14, $15,
            ARRAY['undergraduate']::text[], ARRAY[2026]::smallint[], ARRAY['松山湖']::text[],
            TIMESTAMPTZ '2026-09-01 10:00:00+08'
        )
        """,
        document_id,
        version_no,
        ACTOR_ID,
        title,
        DEPT_ID,
        TOPIC_ID,
        file_type,
        HASH,
        f"originals/{document_id}-v{version_no}.pdf",
        preview_path,
        summary,
        status,
        chunk_count,
        valid_from,
        valid_to,
    )


async def _insert_chunk(
    connection: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    chunk_index: int,
    section_title: str | None,
    page_no: int | None,
    page_end: int | None,
    is_deleted: bool = False,
) -> None:
    text = f"api028-synthetic-{document_id}-{version_no}-{chunk_index}"
    await connection.execute(
        """
        INSERT INTO public.chunks (
            document_id, version_no, chunk_index, section_title, page_no, page_end,
            char_start, char_end, source_text, content, search_text, token_count, is_deleted
        ) VALUES ($1,$2,$3,$4,$5,$6,0,$7,$8,$8,$8,10,$9)
        """,
        document_id,
        version_no,
        chunk_index,
        section_title,
        page_no,
        page_end,
        len(text),
        text,
        is_deleted,
    )


async def _insert_document_row(
    connection: asyncpg.Connection,
    *,
    document_id: int,
    title: str,
    publish_status: str = "published",
    doc_status: str = "ready",
    current_version: int | None = 1,
    candidate_version: int | None = None,
) -> None:
    await connection.execute(
        """
        INSERT INTO public.documents (
            id, title, dept_id, topic_id, uploaded_by, current_version,
            candidate_version, status, publish_status
        ) OVERRIDING SYSTEM VALUE VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
        """,
        document_id,
        title,
        DEPT_ID,
        TOPIC_ID,
        ACTOR_ID,
        current_version,
        candidate_version,
        doc_status,
        publish_status,
    )


async def _seed(connection: asyncpg.Connection) -> None:
    await connection.execute(
        "INSERT INTO public.users(id,username,password_hash,role,nickname) "
        "OVERRIDING SYSTEM VALUE "
        "VALUES ($1,'api028_detail_actor','synthetic','admin','详情测试上传人')",
        ACTOR_ID,
    )
    await connection.execute(
        "INSERT INTO public.departments(id,name,sort_order,enabled) OVERRIDING SYSTEM VALUE "
        "VALUES ($1,'API028测试部门',99,true)",
        DEPT_ID,
    )
    await connection.execute(
        "INSERT INTO public.topics(id,name,sort_order,enabled) OVERRIDING SYSTEM VALUE "
        "VALUES ($1,'API028测试主题',99,true)",
        TOPIC_ID,
    )

    # 1. 线上已发布 v1 可见；v2 候选稿解析中
    #    documents.status 也被置为 processing（不得影响线上可见）
    await _insert_document_row(
        connection,
        document_id=DOC_ONLINE,
        title="主表候选草稿标题",
        doc_status="processing",
        current_version=1,
        candidate_version=2,
    )
    await _insert_version(
        connection,
        document_id=DOC_ONLINE,
        version_no=1,
        title="线上正式版标题",
        summary="线上版本摘要",
        status="ready",
        chunk_count=2,
    )
    await _insert_version(
        connection,
        document_id=DOC_ONLINE,
        version_no=2,
        title="未发布候选标题",
        summary="候选摘要",
        status="processing",
        chunk_count=0,
    )
    await _insert_chunk(
        connection,
        document_id=DOC_ONLINE,
        version_no=1,
        chunk_index=1,
        section_title="第一章 总则",
        page_no=1,
        page_end=1,
    )
    await _insert_chunk(
        connection,
        document_id=DOC_ONLINE,
        version_no=1,
        chunk_index=2,
        section_title="第二章 申请条件",
        page_no=2,
        page_end=3,
    )
    # 已软删 chunk 不应出现在章节目录与页数统计中
    await _insert_chunk(
        connection,
        document_id=DOC_ONLINE,
        version_no=1,
        chunk_index=3,
        section_title="已软删章节",
        page_no=99,
        page_end=99,
        is_deleted=True,
    )
    # 候选稿 chunk 不应混入线上章节
    await _insert_chunk(
        connection,
        document_id=DOC_ONLINE,
        version_no=2,
        chunk_index=1,
        section_title="候选稿专属章节",
        page_no=20,
        page_end=20,
    )

    # 2. AC-U11-03：曾发布后停用
    await _insert_document_row(
        connection, document_id=DOC_DISABLED, title="已停用政策", publish_status="disabled"
    )
    await _insert_version(
        connection,
        document_id=DOC_DISABLED,
        version_no=1,
        title="已停用政策",
        summary=None,
        status="ready",
        chunk_count=2,
    )

    # 3. 已过有效期
    await _insert_document_row(connection, document_id=DOC_EXPIRED, title="已过期政策")
    await _insert_version(
        connection,
        document_id=DOC_EXPIRED,
        version_no=1,
        title="已过期政策",
        summary=None,
        valid_to=date(2026, 12, 23),
    )

    # 4. 当前版本解析未完成
    await _insert_document_row(connection, document_id=DOC_PROCESSING, title="解析中政策")
    await _insert_version(
        connection,
        document_id=DOC_PROCESSING,
        version_no=1,
        title="解析中政策",
        summary=None,
        status="processing",
        chunk_count=0,
    )

    # 5. 可见 docx 但无预览文件 → previewAvailable=false
    await _insert_document_row(connection, document_id=DOC_DOCX_NO_PREVIEW, title="Word制度文件")
    await _insert_version(
        connection,
        document_id=DOC_DOCX_NO_PREVIEW,
        version_no=1,
        title="Word制度文件",
        summary=None,
        file_type="docx",
        preview_path=None,
    )


async def _cleanup(connection: asyncpg.Connection) -> None:
    # 只按本测试精确 ID 清理自有种子，不 TRUNCATE、不动预置主题/部门；
    # documents.current_version 与 document_versions 存在循环外键，先置 NULL 断开引用。
    await connection.execute(
        "UPDATE public.documents SET current_version = NULL, candidate_version = NULL "
        "WHERE id = ANY($1::bigint[])",
        ALL_DOC_IDS,
    )
    await connection.execute(
        "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", ALL_DOC_IDS
    )
    await connection.execute(
        "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])", ALL_DOC_IDS
    )
    await connection.execute(
        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", ALL_DOC_IDS
    )
    await connection.execute("DELETE FROM public.topics WHERE id = $1", TOPIC_ID)
    await connection.execute("DELETE FROM public.departments WHERE id = $1", DEPT_ID)
    await connection.execute("DELETE FROM public.users WHERE id = $1", ACTOR_ID)


@pytest.fixture
async def runtime_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_user_database
    admin_conn = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _TEST_USER
    original_store = app.state.auth_store
    try:
        await admin_conn.execute("BEGIN")
        await _seed(admin_conn)
        await admin_conn.execute("COMMIT")
        # 确认运行 DSN 确实以最小权限角色 campusqa_app 连接
        verify_conn = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
        try:
            current_user = await verify_conn.fetchval("SELECT current_user")
        finally:
            await verify_conn.close()
        assert current_user == "campusqa_app"

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
        get_settings.cache_clear()
        app.state.auth_store = store
        yield {"suite": suite, "admin": admin_conn}
    finally:
        app.state.auth_store = original_store
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        await admin_conn.execute("ROLLBACK")
        await _cleanup(admin_conn)
        # 零残留断言：文档、版本、知识块、主题、部门、用户全部清干净
        for table in ("chunks", "document_versions", "documents"):
            left = await admin_conn.fetchval(
                f"SELECT count(*) FROM public.{table} WHERE document_id = ANY($1::bigint[])"
                if table != "documents"
                else "SELECT count(*) FROM public.documents WHERE id = ANY($1::bigint[])",
                ALL_DOC_IDS,
            )
            assert left == 0, f"{table} 存在测试残留: {left}"
        assert (
            await admin_conn.fetchval("SELECT count(*) FROM public.topics WHERE id = $1", TOPIC_ID)
            == 0
        )
        assert (
            await admin_conn.fetchval(
                "SELECT count(*) FROM public.departments WHERE id = $1", DEPT_ID
            )
            == 0
        )
        assert (
            await admin_conn.fetchval("SELECT count(*) FROM public.users WHERE id = $1", ACTOR_ID)
            == 0
        )
        await admin_conn.close()


def _headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_TEST_USER,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_runtime_role_reads_online_revision_and_active_chapters(
    runtime_env: dict[str, Any],
) -> None:
    repo = PostgresKnowledgeRepository(runtime_env["suite"].runtime_url)
    service = KnowledgeService(repo, today_provider=lambda: TODAY)
    detail = await service.get_document_detail(str(DOC_ONLINE))
    assert detail.version_no == 1
    assert detail.title == "线上正式版标题"  # 读 v.title，非主表候选草稿标题
    assert detail.version_label == "第 1 版"
    assert detail.preview_available is True
    assert detail.pages == 3  # 忽略已软删块的 page_no=99
    assert [c.title for c in detail.chapters] == ["第一章 总则", "第二章 申请条件"]
    assert [c.page for c in detail.chapters] == [1, 2]
    assert detail.policy.policy_no == "莞工规〔2026〕1号"
    assert detail.policy.grades == [2026]
    assert detail.policy.audiences == ["undergraduate"]


@pytest.mark.asyncio
async def test_http_end_to_end_against_real_pg_as_campusqa_app(runtime_env: dict[str, Any]) -> None:
    client = TestClient(app)
    ok = client.get(f"/api/v1/kb/documents/{DOC_ONLINE}", headers=_headers())
    assert ok.status_code == 200, ok.text
    assert ok.headers["cache-control"] == "no-store"
    body = ok.json()
    assert body["id"] == str(DOC_ONLINE)
    assert body["title"] == "线上正式版标题"
    assert body["versionNo"] == 1
    assert body["policy"]["policyNo"] == "莞工规〔2026〕1号"
    assert body["deptName"] == "API028测试部门" and body["topicName"] == "API028测试主题"
    assert body["previewAvailable"] is True
    assert len(body["chapters"]) == 2

    no_preview = client.get(f"/api/v1/kb/documents/{DOC_DOCX_NO_PREVIEW}", headers=_headers())
    assert no_preview.status_code == 200
    assert no_preview.json()["previewAvailable"] is False
    assert no_preview.json()["fileType"] == "docx"


@pytest.mark.asyncio
async def test_ac_u11_03_disabled_and_invisible_old_urls_return_404_on_real_pg(
    runtime_env: dict[str, Any],
) -> None:
    client = TestClient(app)
    for doc_id in (DOC_DISABLED, DOC_EXPIRED, DOC_PROCESSING, 99999999):
        resp = client.get(f"/api/v1/kb/documents/{doc_id}", headers=_headers())
        assert resp.status_code == 404
        body = resp.json()
        assert body["code"] == "NOT_FOUND"
        assert "已停用政策" not in resp.text and "title" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("doc_id", [DOC_DISABLED, DOC_EXPIRED])
async def test_ac_u11_03_preview_stream_also_404_on_real_pg(
    runtime_env: dict[str, Any], doc_id: int
) -> None:
    """AC-U11-03 停用或过期文档不仅详情 404，/preview 原件流也不返回 PDF 且不泄露标题。"""
    client = TestClient(app)
    try:
        detail = client.get(f"/api/v1/kb/documents/{doc_id}", headers=_headers())
        preview = client.get(
            f"/api/v1/kb/documents/{doc_id}/preview", headers=_headers()
        )
        assert detail.status_code == 404 and detail.json()["code"] == "NOT_FOUND"
        assert preview.status_code == 404, preview.text[:200]
        assert "application/pdf" not in preview.headers.get("content-type", "")
        assert "已停用政策" not in detail.text and "已停用政策" not in preview.text
    finally:
        client.close()
