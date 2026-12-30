"""#185 PR-1 入库嵌入超时/失败落库与批次续租失权保护真 PG16 测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.db import normalize_database_url

from app.core.config import get_settings
from app.modules.documents import service
from app.modules.documents.parsing import ChunkDraft, ParsedDocument

SECRET_KEY = "s" * 40
CANARY = "canary-pg-secret-never-persist"


def _vec_for(text: str) -> list[float]:
    row = [0.0] * 1024
    row[sum(ord(c) for c in text) % 1024] = 2.0
    return row


async def _insert_docx_fixture(
    owner: asyncpg.Connection, storage_root: Path, suffix: str
) -> tuple[int, int, int, int, int]:
    sort_base = int(suffix[:4], 16) % 100000
    rel_docx = f"sample-{suffix}.docx"
    docx_path = storage_root / rel_docx
    docx_path.write_bytes(b"fake-office-bytes-for-stubbed-parser")
    async with owner.transaction():
        # 前序测试可能显式插入固定 id（OVERRIDING SYSTEM VALUE）或 TRUNCATE RESTART IDENTITY
        # 导致序列落后于 MAX(id)，夹具内先按 MAX(id) 校准本批用到的 identity 序列。
        for seq_tbl in (
            "departments",
            "topics",
            "users",
            "documents",
            "document_versions",
            "chunks",
        ):
            await owner.execute(
                f"SELECT setval(pg_get_serial_sequence('public.{seq_tbl}', 'id'), "
                f"GREATEST(1, (SELECT COALESCE(MAX(id), 0) FROM public.{seq_tbl})))"
            )
        dept_id = int(
            await owner.fetchval(
                "SELECT COALESCE(MAX(id), 0) + 1 FROM public.departments"
            )
        )
        await owner.execute(
            "INSERT INTO public.departments (id, name, sort_order, enabled) "
            "OVERRIDING SYSTEM VALUE VALUES ($1, $2, $3, true)",
            dept_id,
            f"EMB超时测试部门-{suffix}",
            300000 + sort_base,
        )
        topic_id = int(
            await owner.fetchval("SELECT COALESCE(MAX(id), 0) + 1 FROM public.topics")
        )
        await owner.execute(
            "INSERT INTO public.topics (id, name, sort_order, enabled) "
            "OVERRIDING SYSTEM VALUE VALUES ($1, $2, $3, true)",
            topic_id,
            f"EMB超时测试主题-{suffix}",
            400000 + sort_base,
        )
        user_id = int(
            await owner.fetchval("SELECT COALESCE(MAX(id), 0) + 1 FROM public.users")
        )
        await owner.execute(
            "INSERT INTO public.users (id, username, password_hash, role, nickname) "
            "OVERRIDING SYSTEM VALUE VALUES ($1, $2, 'pw-hash', 'admin', $3)",
            user_id,
            f"emb-user-{suffix}",
            "EMB测试员",
        )
        doc_id = int(
            await owner.fetchval(
                "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, "
                "candidate_version) VALUES ($1, $2, $3, $4, NULL) RETURNING id",
                f"EMB超时测试文档-{suffix}",
                dept_id,
                topic_id,
                user_id,
            )
        )
        version_id = int(
            await owner.fetchval(
                "INSERT INTO public.document_versions ("
                "document_id, version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path, status, stage"
                ") VALUES ($1, 1, $2, $3, $4, $5, 'sample.docx', 'docx', $6, $7, $8, "
                "'pending', 'queued') RETURNING id",
                doc_id,
                user_id,
                f"EMB超时测试文档-{suffix}",
                dept_id,
                topic_id,
                docx_path.stat().st_size,
                "b" * 64,
                rel_docx,
            )
        )
        await owner.execute(
            "UPDATE public.documents SET candidate_version=1 WHERE id=$1", doc_id
        )
    return dept_id, topic_id, user_id, doc_id, version_id


async def _cleanup_fixture(
    owner: asyncpg.Connection, ids: tuple[int, int, int, int, int] | None
) -> None:
    if ids is None:
        return
    dept_id, topic_id, user_id, doc_id, _ = ids
    await owner.execute("DELETE FROM public.chunks WHERE document_id=$1", doc_id)
    await owner.execute("DELETE FROM public.documents WHERE id=$1", doc_id)
    await owner.execute("DELETE FROM public.document_versions WHERE document_id=$1", doc_id)
    await owner.execute("DELETE FROM public.users WHERE id=$1", user_id)
    await owner.execute("DELETE FROM public.topics WHERE id=$1", topic_id)
    await owner.execute("DELETE FROM public.departments WHERE id=$1", dept_id)


def _install_chunk_stubs(monkeypatch: pytest.MonkeyPatch, drafts: list[ChunkDraft]) -> None:
    parsed = ParsedDocument(
        text="\n".join(d.content for d in drafts), blocks=(), page_report=None
    )
    monkeypatch.setattr(service, "parse_document", lambda *a, **k: parsed)
    monkeypatch.setattr(service, "chunk_document", lambda *a, **k: drafts)


def _remaining_preview_files(storage_root: Path) -> list[Path]:
    preview_dir = storage_root / "previews"
    if not preview_dir.exists():
        return []
    return [p for p in preview_dir.rglob("*") if p.is_file()]


async def test_timeout_marks_failed_cleans_preview_and_chunks_zero(
    migrated_database, fake_office_preview, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del migrated_database
    storage_root = tmp_path / "storage"
    storage_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JWT_SECRET", SECRET_KEY)
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("FILE_ROOT", str(storage_root))
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://127.0.0.1:18081")
    monkeypatch.setenv("EMBEDDING_INGEST_BATCH_MAX_ITEMS", "2")
    monkeypatch.setenv("EMBEDDING_INGEST_TIMEOUT_SECONDS", "10")
    get_settings.cache_clear()

    drafts = [
        ChunkDraft(i + 1, None, None, i * 10, (i + 1) * 10, f"第{i}块校园制度条款内容")
        for i in range(5)
    ]
    _install_chunk_stubs(monkeypatch, drafts)

    real_embed_texts_async = service.embed_texts_async
    seen_clients: list[httpx.AsyncClient] = []

    async def fake_timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"read timed out {CANARY}", request=req)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(fake_timeout_handler))

    async def _wrapped(texts, settings, *, model_id=None, on_batch_done=None, client=None):
        seen_clients.append(mock_client)
        return await real_embed_texts_async(
            texts,
            settings,
            client=mock_client,
            model_id="BAAI/bge-m3",
            on_batch_done=on_batch_done,
        )

    monkeypatch.setattr(service, "embed_texts_async", _wrapped)

    owner = await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
    )
    ids = None
    try:
        ids = await _insert_docx_fixture(owner, storage_root, uuid4().hex[:8])
        _, _, _, doc_id, version_id = ids
        assert await service.process_pending_document(doc_id) is True
        await mock_client.aclose()
        assert seen_clients, "process_pending_document 未走 embed_texts_async 路径"

        vrow = await owner.fetchrow(
            "SELECT status, error_code, error_msg FROM public.document_versions WHERE id=$1",
            version_id,
        )
        assert vrow["status"] == "failed"
        assert vrow["error_code"] == "EMBEDDING_FAILED"
        assert "超时" in vrow["error_msg"]
        assert CANARY not in vrow["error_msg"]

        drow = await owner.fetchrow(
            "SELECT status, error_msg FROM public.documents WHERE id=$1", doc_id
        )
        assert drow["status"] == "failed"
        assert CANARY not in (drow["error_msg"] or "")
        assert (
            await owner.fetchval(
                "SELECT count(*) FROM public.chunks WHERE document_id=$1", doc_id
            )
            == 0
        )
        assert fake_office_preview is not None
        assert _remaining_preview_files(storage_root) == []
    finally:
        await mock_client.aclose()
        await _cleanup_fixture(owner, ids)
        await owner.close()


async def test_lease_loss_aborts_batches_without_marking_failed(
    migrated_database, fake_office_preview, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del migrated_database, fake_office_preview
    storage_root = tmp_path / "storage"
    storage_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JWT_SECRET", SECRET_KEY)
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("FILE_ROOT", str(storage_root))
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://127.0.0.1:18081")
    monkeypatch.setenv("EMBEDDING_INGEST_BATCH_MAX_ITEMS", "2")
    monkeypatch.setenv("EMBEDDING_INGEST_TIMEOUT_SECONDS", "10")
    get_settings.cache_clear()

    drafts = [
        ChunkDraft(i + 1, None, None, i * 10, (i + 1) * 10, f"第{i}块租约续期测试内容")
        for i in range(5)
    ]
    _install_chunk_stubs(monkeypatch, drafts)

    real_embed_texts_async = service.embed_texts_async
    owner = await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
    )
    ids = None
    mock_client = None
    stolen_run_id = uuid4()
    http_calls: list[int] = []
    try:
        ids = await _insert_docx_fixture(owner, storage_root, uuid4().hex[:8])
        _, _, _, doc_id, version_id = ids

        async def async_handler(req: httpx.Request) -> httpx.Response:
            batch = json.loads(req.content.decode())["inputs"]
            http_calls.append(len(batch))
            if len(http_calls) == 2:
                await owner.execute(
                    "UPDATE public.document_versions SET run_id=$2, "
                    "lease_until=now()+interval '10 minutes' WHERE id=$1",
                    version_id,
                    stolen_run_id,
                )
            return httpx.Response(200, json=[_vec_for(t) for t in batch])

        mock_client = httpx.AsyncClient(
            transport=httpx.MockTransport(async_handler)
        )

        async def _wrapped(texts, settings, *, model_id=None, on_batch_done=None, client=None):
            return await real_embed_texts_async(
                texts,
                settings,
                client=mock_client,
                model_id="BAAI/bge-m3",
                on_batch_done=on_batch_done,
            )

        monkeypatch.setattr(service, "embed_texts_async", _wrapped)
        result = await service.process_pending_document(doc_id)
        assert result is False
        assert http_calls == [2, 2], f"失权后未中止后续批次: {http_calls}"

        vrow = await owner.fetchrow(
            "SELECT status, run_id, error_code, error_msg FROM public.document_versions "
            "WHERE id=$1",
            version_id,
        )
        assert vrow["status"] == "processing"
        assert vrow["run_id"] == stolen_run_id
        assert vrow["error_code"] is None

        drow = await owner.fetchrow(
            "SELECT status, error_msg FROM public.documents WHERE id=$1", doc_id
        )
        assert drow["status"] == "processing"
        assert drow["error_msg"] is None
        assert (
            await owner.fetchval(
                "SELECT count(*) FROM public.chunks WHERE document_id=$1", doc_id
            )
            == 0
        )
        assert _remaining_preview_files(storage_root) == []

        # 直接验证 _mark_failed 在 run_id 不匹配时不覆盖 documents / document_versions
        await service._mark_failed(
            doc_id, version_id, 1, uuid4(), "EMBEDDING_FAILED", "旧 run 误写"
        )
        drow2 = await owner.fetchrow(
            "SELECT status, error_msg FROM public.documents WHERE id=$1", doc_id
        )
        assert drow2["status"] == "processing"
        assert drow2["error_msg"] is None
    finally:
        if mock_client is not None:
            await mock_client.aclose()
        await _cleanup_fixture(owner, ids)
        await owner.close()


async def test_normal_batches_renew_lease_and_commit_preview(
    migrated_database, fake_office_preview, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del migrated_database, fake_office_preview
    storage_root = tmp_path / "storage"
    storage_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JWT_SECRET", SECRET_KEY)
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("FILE_ROOT", str(storage_root))
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://127.0.0.1:18081")
    monkeypatch.setenv("EMBEDDING_INGEST_BATCH_MAX_ITEMS", "2")
    monkeypatch.setenv("EMBEDDING_INGEST_TIMEOUT_SECONDS", "10")
    get_settings.cache_clear()

    drafts = [
        ChunkDraft(i + 1, None, None, i * 10, (i + 1) * 10, f"正常入库条款第{i}段文本")
        for i in range(5)
    ]
    _install_chunk_stubs(monkeypatch, drafts)

    real_embed_texts_async = service.embed_texts_async
    batch_sizes: list[int] = []

    def ok_handler(req: httpx.Request) -> httpx.Response:
        batch = json.loads(req.content.decode())["inputs"]
        batch_sizes.append(len(batch))
        return httpx.Response(200, json=[_vec_for(t) for t in batch])

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))

    async def _wrapped(texts, settings, *, model_id=None, on_batch_done=None, client=None):
        return await real_embed_texts_async(
            texts,
            settings,
            client=mock_client,
            model_id="BAAI/bge-m3",
            on_batch_done=on_batch_done,
        )

    monkeypatch.setattr(service, "embed_texts_async", _wrapped)
    owner = await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
    )
    ids = None
    try:
        ids = await _insert_docx_fixture(owner, storage_root, uuid4().hex[:8])
        _, _, _, doc_id, version_id = ids
        assert await service.process_pending_document(doc_id) is True
        assert batch_sizes == [2, 2, 1]
        vrow = await owner.fetchrow(
            "SELECT status, preview_path FROM public.document_versions WHERE id=$1",
            version_id,
        )
        assert vrow["status"] == "ready"
        assert vrow["preview_path"]
        assert (storage_root / vrow["preview_path"]).is_file()
        assert (
            await owner.fetchval(
                "SELECT count(*) FROM public.chunks WHERE document_id=$1", doc_id
            )
            == 5
        )
    finally:
        await mock_client.aclose()
        await _cleanup_fixture(owner, ids)
        await owner.close()
