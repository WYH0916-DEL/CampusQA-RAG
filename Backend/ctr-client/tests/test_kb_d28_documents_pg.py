"""D-28 管理端文档元数据、发布门禁、快照同步真库测试（campusqa_app 运行角色）。"""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import normalize_database_url
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.rag.embeddings import hash_embed_text
from campusqa_shared.rag.retrieve import fulltext_search, vector_search
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.documents import service as doc_service
from app.modules.documents.schemas import PublishRequest

_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_JWT_SECRET = "d28-docs-pg-secret-" + "y" * 40


def _docx(marker: str, count: int = 15) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body>"
                + "".join(
                    f"<w:p><w:r><w:t>{marker}第{i}条 培养与学籍管理规定条款正文。</w:t></w:r></w:p>"
                    for i in range(1, count + 1)
                )
                + "</w:body></w:document>"
            ),
        )
    return buffer.getvalue()


def _owner_run(coro):
    return asyncio.run(coro)


async def _owner_conn() -> asyncpg.Connection:
    return await asyncpg.connect(
        normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
    )


class AdminEnv:
    def __init__(
        self,
        client: TestClient,
        auth: dict[str, str],
        admin_id: int,
        topic_id: int,
        dept_ids: dict[str, int],
    ) -> None:
        self.client = client
        self.auth = auth
        self.admin_id = admin_id
        self.topic_id = topic_id
        self.dept_ids = dept_ids
        self.doc_ids: list[int] = []

    def upload(
        self,
        *,
        marker: str,
        dept_id: int | None = None,
        doc_kind: str | None = None,
        issuer: str | None = None,
        key: str | None = None,
        content: bytes | None = None,
    ):
        data: dict[str, str] = {
            "deptId": str(dept_id or self.dept_ids["研究生院"]),
            "topicId": str(self.topic_id),
        }
        if doc_kind is not None:
            data["docKind"] = doc_kind
        if issuer is not None:
            data["issuer"] = issuer
        resp = self.client.post(
            "/api/v1/admin/documents/upload",
            files=[("files", ("d28-test.docx", content or _docx(marker), _MIME))],
            data=data,
            headers={**self.auth, "Idempotency-Key": key or str(uuid4())},
        )
        if resp.status_code == 202:
            for item in resp.json()["items"]:
                if "documentId" in item:
                    self.doc_ids.append(int(item["documentId"]))
        return resp

    def detail(self, doc_id: int) -> dict:
        resp = self.client.get(
            f"/api/v1/admin/documents/{doc_id}", headers=self.auth
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def ready(self, doc_id: int) -> dict:
        deadline = time.monotonic() + 20
        while True:
            body = self.detail(doc_id)
            if body["status"] not in {"pending", "processing"}:
                assert body["status"] == "ready", body
                return body
            assert time.monotonic() < deadline, f"文档 {doc_id} 处理超时: {body}"
            time.sleep(0.15)

    def patch(self, doc_id: int, payload: dict, *, if_match: str | None = None):
        rev = if_match or str(self.detail(doc_id)["revision"])
        return self.client.patch(
            f"/api/v1/admin/documents/{doc_id}",
            json=payload,
            headers={**self.auth, "If-Match": rev},
        )

    def publish(
        self,
        doc_id: int,
        version_no: int,
        extra: dict | None = None,
        *,
        if_match: str | None = None,
        key: str | None = None,
    ):
        rev = if_match or str(self.detail(doc_id)["revision"])
        body: dict = {"versionNo": version_no}
        body.update(extra or {})
        return self.client.post(
            f"/api/v1/admin/documents/{doc_id}/publish",
            json=body,
            headers={
                **self.auth,
                "If-Match": rev,
                "Idempotency-Key": key or str(uuid4()),
            },
        )

    def ready_with_meta(
        self,
        *,
        marker: str,
        doc_kind: str = "policy",
        issuer: str | None = None,
        dept_id: int | None = None,
        meta: dict | None = None,
    ) -> tuple[int, dict]:
        resp = self.upload(
            marker=marker, doc_kind=doc_kind, issuer=issuer, dept_id=dept_id
        )
        assert resp.status_code == 202, resp.text
        item = resp.json()["items"][0]
        assert "documentId" in item, item
        doc_id = int(item["documentId"])
        self.ready(doc_id)
        base_meta = {
            "sourceUrl": "https://www.dgut.edu.cn/d28/policy-1",
            "issuedOn": "2026-01-10",
            "policy": {
                "validFrom": "2026-01-10",
                "validTo": "2027-12-31",
                "audiences": [],
                "grades": [],
                "campuses": [],
            },
        }
        base_meta.update(meta or {})
        patched = self.patch(doc_id, base_meta)
        assert patched.status_code == 200, patched.text
        return doc_id, patched.json()


@pytest.fixture
def d28_admin(
    migrated_database,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_office_preview,
) -> Iterator[AdminEnv]:
    del fake_office_preview
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("JWT_SECRET", _JWT_SECRET)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("INDEX_WORKER_POLL_SECONDS", "1")
    get_settings.cache_clear()

    async def _setup() -> tuple[int, int, dict[str, int]]:
        owner = await _owner_conn()
        try:
            names = ("研究生院", "国际交流处", "财务处", "学校办公室")
            rows = await owner.fetch(
                "SELECT id, name FROM public.departments WHERE name = ANY($1::text[]) AND enabled",
                list(names),
            )
            dept_ids = {str(r["name"]): int(r["id"]) for r in rows}
            assert len(dept_ids) == 4
            suffix = uuid4().hex[:8]
            admin_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users (username, password_hash, role, nickname) "
                    "VALUES ($1, 'pw-hash', 'admin', 'D28管理员') RETURNING id",
                    f"d28-admin-{suffix}",
                )
            )
            topic_id = int(
                await owner.fetchval(
                    "INSERT INTO public.topics (name, sort_order, enabled) "
                    "VALUES ($1, 888, true) RETURNING id",
                    f"D28文档主题-{suffix}",
                )
            )
            return admin_id, topic_id, dept_ids
        finally:
            await owner.close()

    admin_id, topic_id, dept_ids = _owner_run(_setup())
    admin_user = User(
        id=admin_id, username=f"d28-admin-{admin_id}", role="admin", nickname="D28管理员"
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
    env = AdminEnv(
        client=None,  # type: ignore[arg-type]
        auth={"Authorization": f"Bearer {token}"},
        admin_id=admin_id,
        topic_id=topic_id,
        dept_ids=dept_ids,
    )
    try:
        with TestClient(app) as client:
            env.client = client
            yield env
    finally:

        async def _cleanup() -> None:
            owner = await _owner_conn()
            try:
                if env.doc_ids:
                    await owner.execute(
                        "UPDATE public.documents SET current_version=NULL, candidate_version=NULL "
                        "WHERE id = ANY($1::bigint[])",
                        env.doc_ids,
                    )
                    await owner.execute(
                        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", env.doc_ids
                    )
                await owner.execute(
                    "DELETE FROM public.operation_keys WHERE actor_id = $1", admin_id
                )
                await owner.execute("DELETE FROM public.audit_logs WHERE actor_id = $1", admin_id)
                await owner.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
                await owner.execute("DELETE FROM public.users WHERE id = $1", admin_id)
            finally:
                await owner.close()

        _owner_run(_cleanup())
        get_settings.cache_clear()


def test_ac_d28_01_new_dept_upload_publish_retrievable_and_idempotency(d28_admin: AdminEnv) -> None:
    dept_id = d28_admin.dept_ids["研究生院"]
    resp = d28_admin.upload(marker="研究生学分绩点红线", issuer="  研究生院  ")
    assert resp.status_code == 202, resp.text
    item = resp.json()["items"][0]
    assert item["docKind"] == "policy" and item["issuer"] == "研究生院"
    doc_id = int(item["documentId"])
    d28_admin.ready(doc_id)

    doc = d28_admin.detail(doc_id)
    assert doc["docKind"] == "policy" and doc["issuer"] == "研究生院"
    assert doc["deptId"] == str(dept_id)
    meta_patch = d28_admin.patch(
        doc_id,
        {
            "sourceUrl": "https://www.dgut.edu.cn/d28/graduate-rule",
            "issuedOn": "2026-03-01",
        },
    )
    assert meta_patch.status_code == 200, meta_patch.text

    pub = d28_admin.publish(
        doc_id, 1, {"longTermValidConfirmed": True, "scopeVerified": True}
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["publishStatus"] == "published" and pub.json()["docKind"] == "policy"
    assert pub.json()["issuer"] == "研究生院"

    async def _check_db_and_rag() -> tuple[str, str, bool, bool]:
        rt = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_RUNTIME_DATABASE_URL"]), timeout=10
        )
        try:
            row = await rt.fetchrow(
                "SELECT publish_status, doc_kind, issuer FROM public.documents WHERE id = $1",
                doc_id,
            )
            model_id = await rt.fetchval(
                "SELECT active_model_id FROM public.embedding_space_state WHERE id = 1"
            )
            vec_hits = await vector_search(
                rt,
                query_vector=hash_embed_text("研究生学分绩点红线"),
                model_id=str(model_id),
                similarity_threshold=-1.0,
                effective_date=date.today(),
            )
            ft_hits = await fulltext_search(
                rt, query_text="研究生学分绩点红线", effective_date=date.today()
            )
            vec_found = any(h.document_id == doc_id for h in vec_hits)
            ft_found = any(h.document_id == doc_id for h in ft_hits)
            return str(row["doc_kind"]), str(row["issuer"]), vec_found, ft_found
        finally:
            await rt.close()

    kind, issuer, vec_found, ft_found = _owner_run(_check_db_and_rag())
    assert (kind, issuer) == ("policy", "研究生院")
    assert vec_found and ft_found

    # 幂等 fingerprint：未传 docKind 与显式 docKind='policy' 规范化一致 → 回放；异参 409
    key = str(uuid4())
    content = _docx("幂等指纹核对", count=10)
    first = d28_admin.upload(marker="幂等", key=key, content=content)
    assert first.status_code == 202
    replay = d28_admin.upload(
        marker="幂等", key=key, content=content, doc_kind="policy"
    )
    assert replay.status_code == 202 and replay.json() == first.json()
    conflict = d28_admin.upload(
        marker="幂等", key=key, content=content, doc_kind="guide"
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    conflict_issuer = d28_admin.upload(
        marker="幂等", key=key, content=content, issuer="教务处"
    )
    assert conflict_issuer.status_code == 409
    assert conflict_issuer.json()["code"] == "IDEMPOTENCY_CONFLICT"


def test_ac_d28_02_disabled_dept_and_upload_validation(d28_admin: AdminEnv) -> None:
    async def _temp_dept() -> int:
        owner = await _owner_conn()
        try:
            return int(
                await owner.fetchval(
                    "INSERT INTO public.departments (name, sort_order, enabled) "
                    "VALUES ($1, 997, true) RETURNING id",
                    f"D28停用测试部门-{uuid4().hex[:6]}",
                )
            )
        finally:
            await owner.close()

    dept_id = _owner_run(_temp_dept())
    try:
        ok = d28_admin.upload(marker="启用部门", dept_id=dept_id)
        assert ok.status_code == 202

        async def _disable() -> None:
            owner = await _owner_conn()
            try:
                await owner.execute(
                    "UPDATE public.departments SET enabled = false WHERE id = $1", dept_id
                )
            finally:
                await owner.close()

        _owner_run(_disable())
        bad = d28_admin.upload(marker="停用部门", dept_id=dept_id)
        assert bad.status_code == 422
        details = bad.json()["details"]
        assert any(d.get("field") == "deptId" for d in details), details
    finally:
        async def _cleanup() -> None:
            owner = await _owner_conn()
            try:
                await owner.execute(
                    "UPDATE public.documents SET current_version=NULL, candidate_version=NULL "
                    "WHERE dept_id = $1",
                    dept_id,
                )
                await owner.execute("DELETE FROM public.documents WHERE dept_id = $1", dept_id)
                await owner.execute("DELETE FROM public.departments WHERE id = $1", dept_id)
            finally:
                await owner.close()

        _owner_run(_cleanup())

    for kwargs, expected_field in (
        ({"doc_kind": "manual"}, "docKind"),
        ({"issuer": "   "}, "issuer"),
        ({"issuer": "长" * 201}, "issuer"),
    ):
        resp = d28_admin.upload(marker="参数校验", **kwargs)
        assert resp.status_code == 422, resp.text
        assert any(d.get("field") == expected_field for d in resp.json()["details"])


def test_ac_d28_05_strict_gate_fields_and_db_unchanged(d28_admin: AdminEnv) -> None:
    doc_id, _ = d28_admin.ready_with_meta(
        marker="严格门禁",
        meta={
            "sourceUrl": None,
            "issuedOn": None,
            "policy": {"validFrom": "2026-01-10", "validTo": None},
        },
    )

    def _publish_422(extra: dict, field: str) -> None:
        resp = d28_admin.publish(doc_id, 1, extra)
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "VALIDATION_ERROR"
        fields = [d.get("field") for d in resp.json().get("details", [])]
        assert field in fields, (field, fields, resp.text)

    _publish_422({"scopeVerified": True, "longTermValidConfirmed": True}, "sourceUrl")

    async def _set_bad_url() -> None:
        owner = await _owner_conn()
        try:
            await owner.execute(
                "UPDATE public.document_versions SET source_url = 'ftp://bad' "
                "WHERE document_id = $1 AND version_no = 1",
                doc_id,
            )
        finally:
            await owner.close()

    _owner_run(_set_bad_url())
    _publish_422({"scopeVerified": True, "longTermValidConfirmed": True}, "sourceUrl")

    patched = d28_admin.patch(
        doc_id, {"sourceUrl": "https://www.dgut.edu.cn/d28/ok"}
    )
    assert patched.status_code == 200
    _publish_422({"scopeVerified": True, "longTermValidConfirmed": True}, "issuedOn")

    patched = d28_admin.patch(doc_id, {"issuedOn": "2026-02-01"})
    assert patched.status_code == 200
    _publish_422({"scopeVerified": True, "longTermValidConfirmed": False}, "validTo")

    _publish_422({"longTermValidConfirmed": True, "scopeVerified": False}, "scopeVerified")
    # 不带 scopeVerified 默认 false 也拒绝
    _publish_422({"longTermValidConfirmed": True}, "scopeVerified")

    async def _state() -> tuple[str, object, object]:
        owner = await _owner_conn()
        try:
            r = await owner.fetchrow(
                "SELECT d.publish_status, d.current_version, v.published_at "
                "FROM public.documents d JOIN public.document_versions v "
                "ON v.document_id = d.id AND v.version_no = 1 WHERE d.id = $1",
                doc_id,
            )
            return str(r["publish_status"]), r["current_version"], r["published_at"]
        finally:
            await owner.close()

    assert _owner_run(_state()) == ("draft", None, None)

    ok = d28_admin.publish(doc_id, 1, {"longTermValidConfirmed": True, "scopeVerified": True})
    assert ok.status_code == 200, ok.text

    # 非法 If-Match 409 REVISION_CONFLICT；已发布定稿版本原地 PATCH docKind 409
    stale = d28_admin.patch(doc_id, {"docKind": "guide"}, if_match="1")
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    doc_after = d28_admin.detail(doc_id)
    assert doc_after["docKind"] == "policy"
    pub_patch = d28_admin.patch(doc_id, {"docKind": "guide"})
    assert pub_patch.status_code == 409 and pub_patch.json()["code"] == "NOT_DRAFT"


def test_ac_d28_13_form_gate_and_api033_filter(d28_admin: AdminEnv) -> None:
    doc_id, _ = d28_admin.ready_with_meta(
        marker="缓考申请表模板",
        doc_kind="form",
        issuer="教务处",
        meta={
            "sourceUrl": "https://www.dgut.edu.cn/forms/defer",
            "policy": {"validFrom": None, "validTo": None},
        },
    )
    # form 豁免 issuedOn：清空 issuedOn 后验证表单档豁免
    cleared = d28_admin.patch(doc_id, {"issuedOn": None})
    assert cleared.status_code == 200 and cleared.json()["issuedOn"] is None

    missing_scope = d28_admin.publish(doc_id, 1, {"scopeVerified": False})
    assert missing_scope.status_code == 422
    assert "scopeVerified" in [d["field"] for d in missing_scope.json()["details"]]

    ok = d28_admin.publish(doc_id, 1, {"scopeVerified": True})
    assert ok.status_code == 200, ok.text
    assert ok.json()["docKind"] == "form"

    # 缺合法 sourceUrl 的 form 422 field=sourceUrl
    doc2, _ = d28_admin.ready_with_meta(
        marker="空白成绩单模板", doc_kind="form", meta={"policy": {"validTo": None}}
    )
    cleared2 = d28_admin.patch(doc2, {"sourceUrl": None, "issuedOn": None})
    assert cleared2.status_code == 200
    pub2 = d28_admin.publish(doc2, 1, {"scopeVerified": True})
    assert pub2.status_code == 422
    assert "sourceUrl" in [d["field"] for d in pub2.json()["details"]]

    listed = d28_admin.client.get(
        "/api/v1/admin/documents",
        params={"docKind": "form", "pageSize": 100},
        headers=d28_admin.auth,
    )
    assert listed.status_code == 200, listed.text
    form_ids = {int(i["id"]) for i in listed.json()["items"]}
    assert {doc_id, doc2} <= form_ids
    policy_control, _ = d28_admin.ready_with_meta(
        marker="普通政策对照文档", doc_kind="policy"
    )
    assert policy_control not in form_ids
    for item in listed.json()["items"]:
        assert item["docKind"] == "form" and "issuer" in item

    invalid = d28_admin.client.get(
        "/api/v1/admin/documents", params={"docKind": "bad"}, headers=d28_admin.auth
    )
    assert invalid.status_code == 422
    assert "docKind" in [d.get("field") for d in invalid.json()["details"]]


def test_patch_snapshot_sync_audit_and_rollback_sync(d28_admin: AdminEnv) -> None:
    doc_id, _ = d28_admin.ready_with_meta(
        marker="快照同步办法", doc_kind="guide", issuer="教务处"
    )
    # 未发布时 documents 冗余草稿值同步
    patched = d28_admin.patch(doc_id, {"issuer": "教务处、研究生院", "docKind": "reference"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["issuer"] == "教务处、研究生院"
    assert patched.json()["docKind"] == "reference"

    async def _doc_snapshot() -> tuple[str, str]:
        owner = await _owner_conn()
        try:
            r = await owner.fetchrow(
                "SELECT issuer, doc_kind FROM public.documents WHERE id = $1", doc_id
            )
            return r["issuer"], r["doc_kind"]
        finally:
            await owner.close()

    assert _owner_run(_doc_snapshot()) == ("教务处、研究生院", "reference")

    for bad_patch, field in (({"docKind": "x"}, "docKind"), ({"issuer": "  "}, "issuer")):
        bad = d28_admin.patch(doc_id, bad_patch)
        assert bad.status_code == 422 and any(
            d.get("field") == field for d in bad.json()["details"]
        )

    pub1 = d28_admin.publish(doc_id, 1, {"longTermValidConfirmed": True, "scopeVerified": True})
    assert pub1.status_code == 200

    # 审计 detail 记录 issuer/docKind 前后值且不记正文
    async def _audit_details() -> list[dict]:
        owner = await _owner_conn()
        try:
            rows = await owner.fetch(
                "SELECT detail FROM public.audit_logs WHERE target_type = 'document' "
                "AND target_id = $1 AND action = 'document.update' ORDER BY id DESC",
                doc_id,
            )
            return [json.loads(r["detail"]) for r in rows]
        finally:
            await owner.close()

    details = _owner_run(_audit_details())
    change_entries = [d["changes"] for d in details if "changes" in d]
    assert change_entries and change_entries[0]["docKind"] == {
        "from": "guide",
        "to": "reference",
    }
    assert change_entries[0]["issuer"] == {"from": "教务处", "to": "教务处、研究生院"}
    assert all("content" not in json.dumps(d, ensure_ascii=False) for d in details)

    # 已发布文档新建 v2 候选并改 issuer/docKind：documents 仍保留 v1 发布快照
    rev1 = d28_admin.detail(doc_id)["revision"]
    alt = d28_admin.client.post(
        f"/api/v1/admin/documents/{doc_id}/versions",
        files={"file": ("v2.docx", _docx("第二版") + b"\n", _MIME)},
        data={"summary": "v2"},
        headers={**d28_admin.auth, "If-Match": str(rev1), "Idempotency-Key": str(uuid4())},
    )
    assert alt.status_code == 202, alt.text
    v2 = d28_admin.ready(doc_id)
    assert v2["versionNo"] == 2 and v2["issuer"] == "教务处、研究生院"
    p2 = d28_admin.patch(doc_id, {"issuer": "图书馆", "docKind": "policy"})
    assert p2.status_code == 200 and p2.json()["issuer"] == "图书馆"
    # 线上发布快照未被草稿覆盖（API-027/028 读 current_version 版本列，此处核对主表冗余值）
    assert _owner_run(_doc_snapshot()) == ("教务处、研究生院", "reference")

    pub2 = d28_admin.publish(doc_id, 2, {"longTermValidConfirmed": True, "scopeVerified": True})
    assert pub2.status_code == 200, pub2.text
    assert _owner_run(_doc_snapshot()) == ("图书馆", "policy")

    # API-048 回滚到 v1 → 新候选 v3 复制 v1 的 issuer/docKind，发布后主表同步
    rev2 = d28_admin.detail(doc_id)["revision"]
    rb = d28_admin.client.post(
        f"/api/v1/admin/documents/{doc_id}/versions/1/rollback",
        json={"reason": "回滚验证"},
        headers={**d28_admin.auth, "If-Match": str(rev2), "Idempotency-Key": str(uuid4())},
    )
    assert rb.status_code == 202, rb.text
    v3 = d28_admin.ready(doc_id)
    assert v3["versionNo"] == 3 and v3["issuer"] == "教务处、研究生院"
    assert v3["docKind"] == "reference"
    pub3 = d28_admin.publish(doc_id, 3, {"longTermValidConfirmed": True, "scopeVerified": True})
    assert pub3.status_code == 200, pub3.text
    assert _owner_run(_doc_snapshot()) == ("教务处、研究生院", "reference")


def test_ac_d28_08_concurrent_publish_same_if_match(d28_admin: AdminEnv) -> None:
    doc_id, _ = d28_admin.ready_with_meta(
        marker="并发发布门禁", doc_kind="policy"
    )

    async def _run_concurrent() -> list[int]:
        detail = d28_admin.detail(doc_id)
        rev = str(detail["revision"])
        async def _one() -> int:
            try:
                out = await doc_service.publish_document(
                    document_id=str(doc_id),
                    body=PublishRequest.model_validate(
                        {
                            "versionNo": 1,
                            "longTermValidConfirmed": True,
                            "scopeVerified": True,
                        }
                    ),
                    actor_id=d28_admin.admin_id,
                    request_id=str(uuid4()),
                    if_match=rev,
                )
                return 200 if out.publish_status == "published" else 500
            except Exception as exc:
                code = getattr(exc, "status_code", None)
                if code is not None:
                    return int(code)
                raise

        codes = await asyncio.gather(_one(), _one())
        return codes

    codes = _owner_run(_run_concurrent())
    assert sorted(codes) == [200, 409], codes

    async def _final_state() -> tuple[str, int | None, int]:
        owner = await _owner_conn()
        try:
            r = await owner.fetchrow(
                "SELECT publish_status, current_version, revision FROM public.documents "
                "WHERE id = $1",
                doc_id,
            )
            published_count = int(
                await owner.fetchval(
                    "SELECT count(*) FROM public.document_versions "
                    "WHERE document_id = $1 AND published_at IS NOT NULL",
                    doc_id,
                )
            )
            return str(r["publish_status"]), (
                int(r["current_version"]) if r["current_version"] is not None else None
            ), published_count
        finally:
            await owner.close()

    status, current_version, published_count = _owner_run(_final_state())
    assert status == "published" and current_version == 1 and published_count == 1
