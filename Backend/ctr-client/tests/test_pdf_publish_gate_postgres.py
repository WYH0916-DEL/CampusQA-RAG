"""0019_doc_page_confirm 迁移权限回环与无文本页发布门禁真 PG16 测试（PR-B）。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pymupdf
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
    normalize_database_url,
)
from campusqa_platform.tokens import encode_access_token
from conftest import run_alembic
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.documents import service

_HEAD = "0020_experiment_custom_arms"
_PREV_0018 = "0018_doc_page_report"
_NEW_COLUMNS = ("page_confirmed_by", "page_confirmed_at", "page_confirm_reason")
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
_JWT_SECRET = "pdf-gate-pr-b-secret-" + "z" * 40


def _report(no_text_pages: list[int]) -> dict:
    return {
        "layoutVersion": "pymupdf-xycut-v1",
        "parserEngine": "pymupdf",
        "pageCount": 7,
        "charCount": 500,
        "noTextPages": list(no_text_pages),
        "pages": [],
        "furnitureCount": 0,
        "furnitureCharCount": 0,
        "furnitureItems": [],
        "layoutFallback": False,
        "layoutFallbackPages": [],
    }


def _pdf() -> bytes:
    doc = pymupdf.open()
    try:
        for page_no in range(1, 4):
            page = doc.new_page(width=595, height=842)
            for line in range(10):
                page.insert_text(
                    (40, 60 + line * 20),
                    f"GraduatePolicyPage{page_no}Clause{line} management regulation text.",
                    fontsize=11,
                )
        return doc.tobytes()
    finally:
        doc.close()


async def _owner_conn() -> asyncpg.Connection:
    return await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
    )


class GateAdminEnv:
    def __init__(
        self,
        client: TestClient,
        auth: dict[str, str],
        admin_id: int,
        dept_id: int,
        topic_id: int,
    ) -> None:
        self.client = client
        self.auth = auth
        self.admin_id = admin_id
        self.dept_id = dept_id
        self.topic_id = topic_id

    def detail(self, doc_id: int) -> dict:
        resp = self.client.get(f"/api/v1/admin/documents/{doc_id}", headers=self.auth)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def ready_with_meta(self, marker: str) -> int:
        resp = self.client.post(
            "/api/v1/admin/documents/upload",
            files=[("files", (f"{marker}.pdf", _pdf(), "application/pdf"))],
            data={
                "deptId": str(self.dept_id),
                "topicId": str(self.topic_id),
                "docKind": "policy",
                "issuer": "研究生院",
            },
            headers={**self.auth, "Idempotency-Key": str(uuid4())},
        )
        assert resp.status_code == 202, resp.text
        doc_id = int(resp.json()["items"][0]["documentId"])
        deadline = time.monotonic() + 25
        while True:
            body = self.detail(doc_id)
            if body["status"] not in {"pending", "processing"}:
                assert body["status"] == "ready", body
                break
            assert time.monotonic() < deadline, f"文档解析超时: {body}"
            time.sleep(0.15)
        patched = self.client.patch(
            f"/api/v1/admin/documents/{doc_id}",
            json={
                "sourceUrl": "https://www.dgut.edu.cn/gate/policy-1",
                "issuedOn": "2026-01-10",
                "policy": {
                    "validFrom": "2026-01-10",
                    "validTo": "2027-12-31",
                    "audiences": [],
                    "grades": [],
                    "campuses": [],
                },
            },
            headers={**self.auth, "If-Match": str(self.detail(doc_id)["revision"])},
        )
        assert patched.status_code == 200, patched.text
        return doc_id

    def publish(self, doc_id: int, extra: dict | None = None):
        body: dict = {"versionNo": 1, "scopeVerified": True}
        body.update(extra or {})
        return self.client.post(
            f"/api/v1/admin/documents/{doc_id}/publish",
            json=body,
            headers={
                **self.auth,
                "If-Match": str(self.detail(doc_id)["revision"]),
                "Idempotency-Key": str(uuid4()),
            },
        )


@pytest.fixture
def gate_admin(
    migrated_database,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[GateAdminEnv]:
    del migrated_database
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("JWT_SECRET", _JWT_SECRET)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("PDF_PARSER_ENGINE", "pymupdf")
    get_settings.cache_clear()

    suffix = uuid4().hex[:8]

    async def _setup() -> tuple[int, int, int]:
        owner = await _owner_conn()
        try:
            dept_id = int(
                await owner.fetchval(
                    "INSERT INTO public.departments (name, sort_order, enabled) "
                    "VALUES ($1, $2, true) RETURNING id",
                    f"门禁测试部门-{suffix}",
                    700000 + int(suffix[:4], 16) % 10000,
                )
            )
            topic_id = int(
                await owner.fetchval(
                    "INSERT INTO public.topics (name, sort_order, enabled) "
                    "VALUES ($1, $2, true) RETURNING id",
                    f"门禁测试主题-{suffix}",
                    700000 + int(suffix[4:], 16) % 10000,
                )
            )
            admin_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users (username, password_hash, role, nickname) "
                    "VALUES ($1, 'pw-hash', 'admin', '门禁管理员') RETURNING id",
                    f"gate-admin-{suffix}",
                )
            )
            return admin_id, dept_id, topic_id
        finally:
            await owner.close()

    admin_id, dept_id, topic_id = asyncio.run(_setup())
    admin_user = User(
        id=admin_id, username=f"gate-admin-{suffix}", role="admin", nickname="门禁管理员"
    )
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = admin_user
    app.state.auth_store = store
    token = encode_access_token(
        user=admin_user,
        jti=uuid4(),
        issued_at=datetime.now(UTC).replace(microsecond=0),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        secret=_JWT_SECRET,
    )
    env = GateAdminEnv(
        client=None,  # type: ignore[arg-type]
        auth={"Authorization": f"Bearer {token}"},
        admin_id=admin_id,
        dept_id=dept_id,
        topic_id=topic_id,
    )
    try:
        with TestClient(app) as client:
            env.client = client
            yield env
    finally:
        async def _cleanup() -> None:
            owner = await _owner_conn()
            try:
                doc_ids = [
                    int(r["id"])
                    for r in await owner.fetch(
                        "SELECT id FROM public.documents WHERE dept_id = $1", dept_id
                    )
                ]
                if doc_ids:
                    await owner.execute(
                        "UPDATE public.documents SET current_version=NULL, candidate_version=NULL "
                        "WHERE id = ANY($1::bigint[])",
                        doc_ids,
                    )
                    await owner.execute(
                        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
                    )
                await owner.execute(
                    "DELETE FROM public.operation_keys WHERE actor_id = $1", admin_id
                )
                await owner.execute("DELETE FROM public.audit_logs WHERE actor_id = $1", admin_id)
                await owner.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
                await owner.execute("DELETE FROM public.users WHERE id = $1", admin_id)
                await owner.execute("DELETE FROM public.departments WHERE id = $1", dept_id)
            finally:
                await owner.close()

        asyncio.run(_cleanup())
        get_settings.cache_clear()


async def _set_page_report(doc_id: int, report: dict | None) -> None:
    owner = await _owner_conn()
    try:
        await owner.execute(
            "UPDATE public.document_versions SET page_report=$2::jsonb "
            "WHERE document_id=$1 AND version_no=1",
            doc_id,
            json.dumps(report) if report is not None else None,
        )
    finally:
        await owner.close()


async def _version_confirm_state(doc_id: int) -> tuple[int | None, object, str | None]:
    owner = await _owner_conn()
    try:
        row = await owner.fetchrow(
            "SELECT page_confirmed_by, page_confirmed_at, page_confirm_reason "
            "FROM public.document_versions WHERE document_id=$1 AND version_no=1",
            doc_id,
        )
        assert row is not None
        return row["page_confirmed_by"], row["page_confirmed_at"], row["page_confirm_reason"]
    finally:
        await owner.close()


async def _confirm_audit_count(doc_id: int) -> int:
    owner = await _owner_conn()
    try:
        return int(
            await owner.fetchval(
                "SELECT count(*) FROM public.audit_logs WHERE target_type='document' "
                "AND target_id=$1 AND action='document.publish.confirm_no_text_pages'",
                doc_id,
            )
        )
    finally:
        await owner.close()


def test_no_text_pages_blocks_until_confirmed_and_audits(gate_admin: GateAdminEnv) -> None:
    doc_id = gate_admin.ready_with_meta("blocked")
    asyncio.run(_set_page_report(doc_id, _report([2, 7])))

    detail = gate_admin.detail(doc_id)
    assert detail["pageGate"] == "blocked_no_text_pages"
    assert detail["pageReport"]["noTextPages"] == [2, 7]

    blocked = gate_admin.publish(doc_id)
    assert blocked.status_code == 409, blocked.text
    body = blocked.json()
    assert body["code"] == "NOT_READY"
    assert "2、7" in body["message"]
    assert body["details"][0]["field"] == "confirmNoTextPages"
    assert asyncio.run(_version_confirm_state(doc_id))[1] is None
    assert asyncio.run(_confirm_audit_count(doc_id)) == 0
    assert gate_admin.detail(doc_id)["publishStatus"] == "draft"

    blank = gate_admin.publish(
        doc_id, {"confirmNoTextPages": True, "confirmReason": "   "}
    )
    assert blank.status_code == 422 and blank.json()["code"] == "VALIDATION_ERROR"
    assert blank.json()["details"][0]["field"] == "confirmReason"
    assert asyncio.run(_version_confirm_state(doc_id))[1] is None

    rollback = gate_admin.publish(
        doc_id,
        {
            "confirmNoTextPages": True,
            "confirmReason": "已核对第2、7页附表",
            "scopeVerified": False,
        },
    )
    assert rollback.status_code == 422 and rollback.json()["code"] == "VALIDATION_ERROR"
    confirmed_by, confirmed_at, reason_db = asyncio.run(_version_confirm_state(doc_id))
    assert confirmed_at is None and confirmed_by is None and reason_db is None
    assert asyncio.run(_confirm_audit_count(doc_id)) == 0
    assert gate_admin.detail(doc_id)["publishStatus"] == "draft"

    ok = gate_admin.publish(
        doc_id,
        {"confirmNoTextPages": True, "confirmReason": "  已核对第2、7页附表  "},
    )
    assert ok.status_code == 200, ok.text
    confirmed_by, confirmed_at, reason_db = asyncio.run(_version_confirm_state(doc_id))
    assert confirmed_by == gate_admin.admin_id
    assert confirmed_at is not None
    assert reason_db == "已核对第2、7页附表"
    assert asyncio.run(_confirm_audit_count(doc_id)) == 1

    published_detail = gate_admin.detail(doc_id)
    assert published_detail["pageGate"] == "confirmed"

    # 已确认版本再次发布不覆盖原确认信息、不重复写确认审计。
    again = gate_admin.publish(doc_id, {"confirmNoTextPages": False})
    assert again.status_code == 200, again.text
    assert asyncio.run(_version_confirm_state(doc_id)) == (
        confirmed_by,
        confirmed_at,
        reason_db,
    )
    assert asyncio.run(_confirm_audit_count(doc_id)) == 1


def test_clean_and_null_page_report_publish_directly_and_clear_input_consistency(
    gate_admin: GateAdminEnv,
) -> None:
    clean_doc = gate_admin.ready_with_meta("clean")
    asyncio.run(_set_page_report(clean_doc, _report([])))
    assert gate_admin.detail(clean_doc)["pageGate"] == "clear"

    # confirmNoTextPages=true 但原因空白时，即使 clean 文档也统一 422。
    bad_clean = gate_admin.publish(
        clean_doc, {"confirmNoTextPages": True, "confirmReason": " "}
    )
    assert bad_clean.status_code == 422
    assert asyncio.run(_version_confirm_state(clean_doc))[1] is None

    ok_clean = gate_admin.publish(clean_doc)
    assert ok_clean.status_code == 200, ok_clean.text
    assert asyncio.run(_version_confirm_state(clean_doc))[1] is None
    assert gate_admin.detail(clean_doc)["pageGate"] == "clear"

    null_doc = gate_admin.ready_with_meta("nullreport")
    asyncio.run(_set_page_report(null_doc, None))
    assert gate_admin.detail(null_doc)["pageGate"] is None
    ok_null = gate_admin.publish(null_doc)
    assert ok_null.status_code == 200, ok_null.text
    assert asyncio.run(_version_confirm_state(null_doc))[1] is None
    assert gate_admin.detail(null_doc)["pageGate"] is None

    # service.get_document 直接读取亦返回一致 page_gate。
    assert asyncio.run(service.get_document(str(null_doc))).page_gate is None
    assert asyncio.run(service.get_document(str(clean_doc))).page_gate == "clear"


async def test_0019_migration_columns_privileges_and_roundtrip() -> None:
    script = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI)))
    assert script.get_heads() == [_HEAD]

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
    ids: tuple[int, int, int, int, int] | None = None
    try:
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version")
            == _HEAD
        )
        for col in _NEW_COLUMNS:
            for priv in ("SELECT", "INSERT", "UPDATE"):
                assert await runtime.fetchval(
                    "SELECT has_column_privilege('campusqa_app', "
                    "'public.document_versions', $1, $2)",
                    col,
                    priv,
                )

        dept_id = int(
            await owner.fetchval(
                "INSERT INTO public.departments (name, sort_order, enabled) "
                "VALUES ($1, $2, true) RETURNING id",
                f"0019部门-{suffix}",
                900000,
            )
        )
        topic_id = int(
            await owner.fetchval(
                "INSERT INTO public.topics (name, sort_order, enabled) "
                "VALUES ($1, $2, true) RETURNING id",
                f"0019主题-{suffix}",
                900001,
            )
        )
        user_id = int(
            await owner.fetchval(
                "INSERT INTO public.users (username, password_hash, role, nickname) "
                "VALUES ($1, 'pw-hash', 'admin', '0019测试员') RETURNING id",
                f"u0019-{suffix}",
            )
        )
        doc_id = int(
            await owner.fetchval(
                "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, "
                "candidate_version) VALUES ($1, $2, $3, $4, NULL) RETURNING id",
                f"0019文档-{suffix}",
                dept_id,
                topic_id,
                user_id,
            )
        )
        version_id = int(
            await owner.fetchval(
                "INSERT INTO public.document_versions ("
                "document_id, version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path"
                ") VALUES ($1, 1, $2, 'v1', $3, $4, 'a.pdf', 'pdf', 100, $5, 'a.pdf') "
                "RETURNING id",
                doc_id,
                user_id,
                dept_id,
                topic_id,
                "c" * 64,
            )
        )
        await owner.execute(
            "UPDATE public.documents SET candidate_version=1 WHERE id=$1", doc_id
        )
        ids = (dept_id, topic_id, user_id, doc_id, version_id)

        # runtime 角色可 UPDATE 并 SELECT 三个确认列。
        await runtime.execute(
            "UPDATE public.document_versions SET page_confirmed_by=$2, "
            "page_confirmed_at=now(), page_confirm_reason=$3 WHERE id=$1",
            version_id,
            user_id,
            "人工确认原因",
        )
        row = await runtime.fetchrow(
            "SELECT page_confirmed_by, page_confirmed_at, page_confirm_reason "
            "FROM public.document_versions WHERE id=$1",
            version_id,
        )
        assert row["page_confirmed_by"] == user_id
        assert row["page_confirmed_at"] is not None
        assert row["page_confirm_reason"] == "人工确认原因"

        # runtime 角色可在 INSERT 中写入三个确认列。
        inserted_id = int(
            await runtime.fetchval(
                "INSERT INTO public.document_versions ("
                "document_id, version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path, "
                "page_confirmed_by, page_confirmed_at, page_confirm_reason"
                ") VALUES ($1, 2, $2, 'v2', $3, $4, 'b.pdf', 'pdf', 100, $5, 'b.pdf', "
                "$6, now(), $7) RETURNING id",
                doc_id,
                user_id,
                dept_id,
                topic_id,
                "d" * 64,
                user_id,
                "插入确认",
            )
        )
        assert inserted_id > version_id
        await owner.execute(
            "DELETE FROM public.document_versions WHERE id=$1", inserted_id
        )

        # 降级到 0018：三列消失但 PR-A 的 page_report 保留。
        await asyncio.to_thread(
            run_alembic, suite.migration_url, "downgrade", _PREV_0018
        )
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version")
            == _PREV_0018
        )
        remaining = {
            r["column_name"]
            for r in await owner.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='document_versions' "
                "AND column_name = ANY($1::text[])",
                list(_NEW_COLUMNS),
            )
        }
        assert remaining == set()
        assert await owner.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='document_versions' "
            "AND column_name='page_report')"
        )
        with pytest.raises(asyncpg.UndefinedColumnError):
            await runtime.fetchval(
                "SELECT page_confirm_reason FROM public.document_versions WHERE id=$1",
                version_id,
            )

        # 重新升级 head：三列与列权限全部恢复。
        await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version")
            == _HEAD
        )
        for col in _NEW_COLUMNS:
            for priv in ("SELECT", "INSERT", "UPDATE"):
                assert await runtime.fetchval(
                    "SELECT has_column_privilege('campusqa_app', "
                    "'public.document_versions', $1, $2)",
                    col,
                    priv,
                )
        # 重新升级 head：三列与列权限全部恢复（DROP 后重建列原值为 NULL，可重新写入）。
        assert (
            await runtime.fetchval(
                "SELECT page_confirm_reason FROM public.document_versions WHERE id=$1",
                version_id,
            )
            is None
        )
        await runtime.execute(
            "UPDATE public.document_versions SET page_confirm_reason=$2 WHERE id=$1",
            version_id,
            "回环后再次写入",
        )
        assert (
            await runtime.fetchval(
                "SELECT page_confirm_reason FROM public.document_versions WHERE id=$1",
                version_id,
            )
            == "回环后再次写入"
        )
    finally:
        await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")
        if ids is not None:
            dept_id, topic_id, user_id, doc_id, _ = ids
            await owner.execute("DELETE FROM public.documents WHERE id=$1", doc_id)
            await owner.execute("DELETE FROM public.users WHERE id=$1", user_id)
            await owner.execute("DELETE FROM public.topics WHERE id=$1", topic_id)
            await owner.execute("DELETE FROM public.departments WHERE id=$1", dept_id)
        await owner.close()
        await runtime.close()
