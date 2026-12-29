"""FR-U13（API-029 文档在线预览）隔离真库端到端回归测试。"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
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

PDF_DATA = b"%PDF-1.7\n" + bytes(range(256)) * 20
CONVERTED_PDF_DATA = b"%PDF-1.4\nconverted-preview\n" + bytes(range(256)) * 8
_SECRET = secrets.token_hex(32)
_USER = User(id=914713, username="api029_pg_runtime", role="user", nickname="API029真库测试")


def _auth_headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_USER,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


async def _insert_document(
    owner: asyncpg.Connection,
    *,
    title: str,
    actor_id: int,
    dept_id: int,
    topic_id: int,
    file_type: str,
    storage_path: str,
    preview_path: str | None,
    publish_status: str = "published",
    version_no: int = 1,
) -> int:
    document_id = int(
        await owner.fetchval(
            "INSERT INTO public.documents(title,dept_id,topic_id,uploaded_by,status,"
            "publish_status) VALUES($1,$2,$3,$4,'ready','draft') RETURNING id",
            title,
            dept_id,
            topic_id,
            actor_id,
        )
    )
    await owner.execute(
        "INSERT INTO public.document_versions(document_id,version_no,change_type,created_by,"
        "title,dept_id,topic_id,file_name,file_type,file_size,file_hash,storage_path,"
        "preview_path,status,stage,progress,chunk_count,valid_from,published_at) "
        "VALUES($1,$2,'upload',$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'ready','ready',100,1,"
        "DATE '2020-01-01',now())",
        document_id,
        version_no,
        actor_id,
        title,
        dept_id,
        topic_id,
        f"doc.{file_type}",
        file_type,
        len(PDF_DATA),
        "c" * 64,
        storage_path,
        preview_path,
    )
    content = f"FR-U13 真库预览测试正文 {document_id}"
    await owner.execute(
        "INSERT INTO public.chunks(document_id,version_no,chunk_index,section_title,"
        "page_no,page_end,char_start,char_end,source_text,content,search_text,token_count) "
        "VALUES($1,$2,1,'第一章',1,1,0,$3,$4,$4,$4,10)",
        document_id,
        version_no,
        len(content),
        content,
    )
    await owner.execute(
        "UPDATE public.documents SET current_version=$2,status='ready',publish_status=$3 "
        "WHERE id=$1",
        document_id,
        version_no,
        publish_status,
    )
    return document_id


@pytest.fixture
async def preview_env(
    migrated_user_database: TestDatabaseSuite,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_user_database
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
    suffix = uuid4().hex[:8]
    ctx: dict[str, Any] = {"owner": owner, "documents": []}
    (tmp_path / "previews").mkdir()
    (tmp_path / "originals").mkdir()
    native_storage = f"originals/native-{suffix}.pdf"
    converted_preview = f"previews/converted-{suffix}.pdf"
    (tmp_path / native_storage).write_bytes(PDF_DATA)
    (tmp_path / converted_preview).write_bytes(CONVERTED_PDF_DATA)
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _USER
    original_store = app.state.auth_store
    try:
        async with owner.transaction():
            actor_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','admin','API029真库上传人') RETURNING id",
                    f"fr_u13_actor_{suffix}",
                )
            )
            dept_id = int(
                await owner.fetchval(
                    "INSERT INTO public.departments(name,sort_order,enabled) "
                    "VALUES($1,981,true) RETURNING id",
                    f"FR-U13部门_{suffix}",
                )
            )
            topic_id = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,981,true) RETURNING id",
                    f"FR-U13主题_{suffix}",
                )
            )
            ctx.update(actor_id=actor_id, dept_id=dept_id, topic_id=topic_id)
            for key, kwargs in (
                (
                    "native_pdf",
                    {
                        "title": "原生PDF预览政策",
                        "file_type": "pdf",
                        "storage_path": native_storage,
                        "preview_path": None,
                    },
                ),
                (
                    "converted_docx",
                    {
                        "title": "转换预览DOCX政策",
                        "file_type": "docx",
                        "storage_path": f"originals/word-{suffix}.docx",
                        "preview_path": converted_preview,
                    },
                ),
                (
                    "docx_no_preview",
                    {
                        "title": "无预览DOCX政策",
                        "file_type": "docx",
                        "storage_path": f"originals/missing-{suffix}.docx",
                        "preview_path": None,
                    },
                ),
                (
                    "disabled_pdf",
                    {
                        "title": "已停用预览政策",
                        "file_type": "pdf",
                        "storage_path": native_storage,
                        "preview_path": None,
                        "publish_status": "disabled",
                    },
                ),
            ):
                ctx[key] = await _insert_document(
                    owner,
                    actor_id=actor_id,
                    dept_id=dept_id,
                    topic_id=topic_id,
                    **kwargs,
                )
                ctx["documents"].append(ctx[key])
        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _SECRET)
        monkeypatch.setenv("FILE_ROOT", str(tmp_path))
        get_settings.cache_clear()
        app.state.auth_store = store
        yield ctx
    finally:
        app.state.auth_store = original_store
        get_settings.cache_clear()
        try:
            async with owner.transaction():
                docs = ctx.get("documents", [])
                if docs:
                    await owner.execute(
                        "UPDATE public.documents SET current_version=NULL, candidate_version=NULL "
                        "WHERE id = ANY($1::bigint[])",
                        docs,
                    )
                    await owner.execute(
                        "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", docs
                    )
                    await owner.execute(
                        "DELETE FROM public.document_versions WHERE document_id = "
                        "ANY($1::bigint[])",
                        docs,
                    )
                    await owner.execute(
                        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", docs
                    )
                if ctx.get("topic_id"):
                    await owner.execute(
                        "DELETE FROM public.topics WHERE id=$1", ctx["topic_id"]
                    )
                if ctx.get("dept_id"):
                    await owner.execute(
                        "DELETE FROM public.departments WHERE id=$1", ctx["dept_id"]
                    )
                if ctx.get("actor_id"):
                    await owner.execute(
                        "DELETE FROM public.users WHERE id=$1", ctx["actor_id"]
                    )
                docs = ctx.get("documents", [])
                if docs:
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.documents WHERE id = ANY($1::bigint[])",
                            docs,
                        )
                        == 0
                    )
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.document_versions "
                            "WHERE document_id = ANY($1::bigint[])",
                            docs,
                        )
                        == 0
                    )
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.chunks WHERE document_id = "
                            "ANY($1::bigint[])",
                            docs,
                        )
                        == 0
                    )
                if ctx.get("topic_id"):
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.topics WHERE id=$1", ctx["topic_id"]
                        )
                        == 0
                    )
                if ctx.get("dept_id"):
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.departments WHERE id=$1", ctx["dept_id"]
                        )
                        == 0
                    )
                if ctx.get("actor_id"):
                    assert (
                        await owner.fetchval(
                            "SELECT count(*) FROM public.users WHERE id=$1", ctx["actor_id"]
                        )
                        == 0
                    )
        finally:
            await runtime.close()
            await owner.close()


async def test_fr_u13_preview_real_pg_stream_range_version_and_formats(
    preview_env: dict[str, Any],
) -> None:
    native_id = preview_env["native_pdf"]
    docx_id = preview_env["converted_docx"]
    missing_id = preview_env["docx_no_preview"]
    disabled_id = preview_env["disabled_pdf"]
    client = TestClient(app)
    headers = _auth_headers()
    try:
        full = client.get(f"/api/v1/kb/documents/{native_id}/preview", headers=headers)
        assert full.status_code == 200, full.text
        assert full.content == PDF_DATA
        assert full.headers["content-type"].startswith("application/pdf")
        assert full.headers["accept-ranges"] == "bytes"
        assert full.headers["cache-control"] == "private, no-store"
        assert full.headers["x-content-type-options"] == "nosniff"
        assert "originals" not in full.headers.get("content-disposition", "")
        assert str(native_id) in full.headers.get("content-disposition", "")

        partial = client.get(
            f"/api/v1/kb/documents/{native_id}/preview",
            headers={**headers, "Range": "bytes=10-109"},
        )
        assert partial.status_code == 206, partial.text
        assert partial.content == PDF_DATA[10:110]
        assert partial.headers["content-range"] == f"bytes 10-109/{len(PDF_DATA)}"
        assert partial.headers["content-length"] == "100"

        suffix = client.get(
            f"/api/v1/kb/documents/{native_id}/preview",
            headers={**headers, "Range": "bytes=-48"},
        )
        assert suffix.status_code == 206
        assert suffix.content == PDF_DATA[-48:]

        unsatisfied = client.get(
            f"/api/v1/kb/documents/{native_id}/preview",
            headers={**headers, "Range": f"bytes={len(PDF_DATA) + 1}-"},
        )
        assert unsatisfied.status_code == 416
        assert unsatisfied.headers["content-range"] == f"bytes */{len(PDF_DATA)}"
        assert unsatisfied.json()["code"] == "RANGE_NOT_SATISFIABLE"

        exact_version = client.get(
            f"/api/v1/kb/documents/{native_id}/preview?versionNo=1", headers=headers
        )
        assert exact_version.status_code == 200 and exact_version.content == PDF_DATA
        stale_version = client.get(
            f"/api/v1/kb/documents/{native_id}/preview?versionNo=2", headers=headers
        )
        assert stale_version.status_code == 409
        assert stale_version.json()["code"] == "VERSION_CHANGED"
        assert "application/pdf" not in stale_version.headers.get("content-type", "")

        converted = client.get(
            f"/api/v1/kb/documents/{docx_id}/preview", headers=headers
        )
        assert converted.status_code == 200, converted.text
        assert converted.content == CONVERTED_PDF_DATA
        assert converted.headers["content-type"].startswith("application/pdf")

        missing = client.get(
            f"/api/v1/kb/documents/{missing_id}/preview", headers=headers
        )
        assert missing.status_code == 409
        assert missing.json()["code"] == "PREVIEW_UNAVAILABLE"
        assert "application/pdf" not in missing.headers.get("content-type", "")

        disabled = client.get(
            f"/api/v1/kb/documents/{disabled_id}/preview", headers=headers
        )
        assert disabled.status_code == 404
        assert disabled.json()["code"] == "NOT_FOUND"
        assert "已停用预览政策" not in disabled.text
    finally:
        client.close()
