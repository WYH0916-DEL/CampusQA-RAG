"""0018_doc_page_report 迁移权限、升降级与 page_report 真库读写测试（PR-A）。"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from uuid import uuid4

import asyncpg
import pymupdf
import pytest
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
    normalize_database_url,
)
from conftest import run_alembic

from app.core.config import get_settings
from app.modules.documents import service

# 当前最新 head；0018 列升降级通过 downgrade 到 0017 跨越 0018 完成验证。
_CURRENT_HEAD = "0020_experiment_custom_arms"
_PREV = "0017_faq_embedding_model"


def _pdf(marker: str) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=595, height=842)
        page.insert_text((40, 25), "SharedCampusHeader", fontsize=10)
        page.insert_text((40, 120), f"{marker}LeftClause", fontsize=10)
        page.insert_text((320, 128), f"{marker}RightClause", fontsize=10)
        page.insert_text((290, 815), "1", fontsize=10)
        page2 = doc.new_page(width=595, height=842)
        page2.insert_text((40, 25), "SharedCampusHeader", fontsize=10)
        page2.insert_text((40, 120), f"{marker}PageTwoClause", fontsize=10)
        page2.insert_text((290, 815), "2", fontsize=10)
        return doc.tobytes()
    finally:
        doc.close()


async def _insert_fixture_rows(
    conn: asyncpg.Connection, suffix: str, *, pdf_path: Path
) -> tuple[int, int, int, int, int]:
    sort_base = int(suffix[:4], 16) % 100000
    dept_id = int(
        await conn.fetchval(
            "INSERT INTO public.departments (name, sort_order, enabled) "
            "VALUES ($1, $2, true) RETURNING id",
            f"PDF测试部门-{suffix}",
            100000 + sort_base,
        )
    )
    topic_id = int(
        await conn.fetchval(
            "INSERT INTO public.topics (name, sort_order, enabled) "
            "VALUES ($1, $2, true) RETURNING id",
            f"PDF测试主题-{suffix}",
            200000 + sort_base,
        )
    )
    user_id = int(
        await conn.fetchval(
            "INSERT INTO public.users (username, password_hash, role, nickname) "
            "VALUES ($1, 'pw-hash', 'admin', 'PDF测试员') RETURNING id",
            f"pdf-user-{suffix}",
        )
    )
    doc_id = int(
        await conn.fetchval(
            "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, "
            "candidate_version) VALUES ($1, $2, $3, $4, NULL) RETURNING id",
            f"PDF报告测试-{suffix}",
            dept_id,
            topic_id,
            user_id,
        )
    )
    version_id = int(
        await conn.fetchval(
            "INSERT INTO public.document_versions ("
            "document_id, version_no, created_by, title, dept_id, topic_id, "
            "file_name, file_type, file_size, file_hash, storage_path, status, stage"
            ") VALUES ($1, 1, $2, $3, $4, $5, 'sample.pdf', 'pdf', "
            "$6, $7, $8, 'pending', 'queued') RETURNING id",
            doc_id,
            user_id,
            f"PDF报告测试-{suffix}",
            dept_id,
            topic_id,
            pdf_path.stat().st_size,
            "a" * 64,
            pdf_path.name,
        )
    )
    await conn.execute(
        "UPDATE public.documents SET candidate_version=1 WHERE id=$1", doc_id
    )
    return dept_id, topic_id, user_id, doc_id, version_id


async def _cleanup_fixture_rows(
    conn: asyncpg.Connection, ids: tuple[int, int, int, int, int] | None
) -> None:
    if ids is None:
        return
    dept_id, topic_id, user_id, doc_id, _ = ids
    await conn.execute("DELETE FROM public.documents WHERE id=$1", doc_id)
    await conn.execute("DELETE FROM public.users WHERE id=$1", user_id)
    await conn.execute("DELETE FROM public.topics WHERE id=$1", topic_id)
    await conn.execute("DELETE FROM public.departments WHERE id=$1", dept_id)


async def test_0018_column_privileges_and_upgrade_downgrade_roundtrip() -> None:
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)

    suite = load_test_database_suite("migration")
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")

    owner, _ = await connect_test_database("migration", role="migration")
    runtime, _ = await connect_test_database("migration", role="runtime")
    suffix = uuid4().hex[:8]
    ids = None
    pdf_path: Path | None = None
    try:
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version")
            == _CURRENT_HEAD
        )
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        for priv in ("SELECT", "INSERT", "UPDATE"):
            assert await runtime.fetchval(
                "SELECT has_column_privilege('campusqa_app', "
                "'public.document_versions', 'page_report', $1)",
                priv,
            )

        pdf_path = Path(tempfile.gettempdir()) / f"pg-priv-{suffix}.pdf"
        pdf_path.write_bytes(_pdf("Priv"))
        ids = await _insert_fixture_rows(owner, suffix, pdf_path=pdf_path)
        version_id = ids[4]
        doc_id = ids[3]

        assert await runtime.fetchval(
            "SELECT page_report FROM public.document_versions WHERE id=$1", version_id
        ) is None
        payload = {"layoutVersion": "pymupdf-xycut-v1", "noTextPages": [2]}
        await runtime.execute(
            "UPDATE public.document_versions SET page_report=$2::jsonb WHERE id=$1",
            version_id,
            json.dumps(payload),
        )
        raw = await runtime.fetchval(
            "SELECT page_report FROM public.document_versions WHERE id=$1", version_id
        )
        assert service._load_jsonb(raw) == payload

        inserted_id = int(
            await runtime.fetchval(
                "INSERT INTO public.document_versions ("
                "document_id, version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path, page_report"
                ") VALUES ($1, 2, $2, 'v2', $3, $4, 'v2.pdf', 'pdf', 100, $5, 'v2.pdf', $6::jsonb) "
                "RETURNING id",
                doc_id,
                ids[2],
                ids[0],
                ids[1],
                "b" * 64,
                json.dumps({"pageCount": 1}),
            )
        )
        assert inserted_id > 0
        await owner.execute("DELETE FROM public.document_versions WHERE id=$1", inserted_id)

        await asyncio.to_thread(run_alembic, suite.migration_url, "downgrade", _PREV)
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version") == _PREV
        )
        assert not await owner.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='document_versions' "
            "AND column_name='page_report')"
        )
        with pytest.raises(asyncpg.UndefinedColumnError):
            await runtime.fetchval(
                "SELECT page_report FROM public.document_versions "
                "WHERE id=$1 AND version_no=1",
                version_id,
            )

        await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version") == _CURRENT_HEAD
        )
        for priv in ("SELECT", "INSERT", "UPDATE"):
            assert await runtime.fetchval(
                "SELECT has_column_privilege('campusqa_app', "
                "'public.document_versions', 'page_report', $1)",
                priv,
            )
    finally:
        await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
        await _cleanup_fixture_rows(owner, ids)
        await owner.close()
        await runtime.close()
        if pdf_path is not None:
            pdf_path.unlink(missing_ok=True)


async def test_process_pending_document_persists_page_report_and_locator(
    migrated_database, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    del migrated_database
    ctr_migration_url = os.environ["A08_CTR_DATABASE_URL"]
    ctr_runtime_url = os.environ["A08_CTR_RUNTIME_DATABASE_URL"]
    storage_root = tmp_path / "storage"
    storage_root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", ctr_runtime_url)
    monkeypatch.setenv("FILE_ROOT", str(storage_root))
    monkeypatch.setenv("PDF_PARSER_ENGINE", "pymupdf")
    get_settings.cache_clear()

    owner = await asyncpg.connect(normalize_database_url(ctr_migration_url), timeout=10)
    suffix = uuid4().hex[:8]
    fixtures: list[tuple[int, int, int, int, int]] = []
    try:
        rel_pdf1 = f"pdf1-{suffix}.pdf"
        (storage_root / rel_pdf1).write_bytes(_pdf("Alpha"))
        ids1 = await _insert_fixture_rows(
            owner, suffix + "a", pdf_path=storage_root / rel_pdf1
        )
        await owner.execute(
            "UPDATE public.document_versions SET storage_path=$2 WHERE id=$1",
            ids1[4],
            rel_pdf1,
        )
        fixtures.append(ids1)

        assert await service.process_pending_document(ids1[3]) is True

        rt = await asyncpg.connect(normalize_database_url(ctr_runtime_url), timeout=10)
        try:
            raw_report = await rt.fetchval(
                "SELECT page_report FROM public.document_versions WHERE id=$1", ids1[4]
            )
            report = service._load_jsonb(raw_report)
            assert report is not None
            assert report["layoutVersion"] == "pymupdf-xycut-v1"
            assert report["parserEngine"] == "pymupdf"
            assert report["pageCount"] == 2
            assert report["noTextPages"] == []
            assert report["furnitureCount"] == 4  # 2 页眉 + 2 页码

            loc_rows = await rt.fetch(
                "SELECT source_locator FROM public.chunks "
                "WHERE document_id=$1 AND version_no=1 ORDER BY chunk_index",
                ids1[3],
            )
            assert loc_rows
            locators = [service._load_jsonb(r["source_locator"]) for r in loc_rows]
            assert all("blockNo" in loc[0] and "bbox" in loc[0] for loc in locators)
            assert all(len(loc[0]["bbox"]) == 4 for loc in locators)
            assert all({"pageNo", "charStart", "charEnd"} <= set(loc[0]) for loc in locators)

            detail = await service.get_document(str(ids1[3]))
            dumped = detail.model_dump(by_alias=True)
            assert dumped["pageReport"]["layoutVersion"] == "pymupdf-xycut-v1"
            assert dumped["pageReport"]["furnitureCount"] == 4
            assert dumped["pageGate"] == "clear"

            # pypdf 回滚写 NULL，source_locator 保持原三键形状。
            monkeypatch.setenv("PDF_PARSER_ENGINE", "pypdf")
            get_settings.cache_clear()
            rel_pdf2 = f"pdf2-{suffix}.pdf"
            (storage_root / rel_pdf2).write_bytes(_pdf("Beta"))
            ids2 = await _insert_fixture_rows(
                owner, suffix + "b", pdf_path=storage_root / rel_pdf2
            )
            await owner.execute(
                "UPDATE public.document_versions SET storage_path=$2 WHERE id=$1",
                ids2[4],
                rel_pdf2,
            )
            fixtures.append(ids2)
            assert await service.process_pending_document(ids2[3]) is True
            assert await rt.fetchval(
                "SELECT page_report FROM public.document_versions WHERE id=$1", ids2[4]
            ) is None
            loc2 = service._load_jsonb(
                await rt.fetchval(
                    "SELECT source_locator FROM public.chunks "
                    "WHERE document_id=$1 AND version_no=1 LIMIT 1",
                    ids2[3],
                )
            )
            assert set(loc2[0]) == {"pageNo", "charStart", "charEnd"}
            detail2 = await service.get_document(str(ids2[3]))
            assert detail2.page_report is None
            assert detail2.page_gate is None
        finally:
            await rt.close()
    finally:
        for ids in reversed(fixtures):
            await _cleanup_fixture_rows(owner, ids)
        await owner.close()
        get_settings.cache_clear()
