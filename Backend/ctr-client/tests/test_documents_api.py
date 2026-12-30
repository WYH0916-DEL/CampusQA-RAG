"""PR #10 复核整改：G2-C 真实 API 状态机、If-Match 与幂等回归。"""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import normalize_database_url
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.documents import backfill, service
from app.modules.documents.parsing import DocumentParseError

_SECRET = "documents-test-secret-" + "x" * 40
_ADMIN = User(id=900001, username="documents_admin", role="admin", nickname="文档测试管理员")
_JTI = uuid4()
_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _docx(prefix: str = "", count: int = 29) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body>"
                + "".join(
                    f"<w:p><w:r><w:t>{prefix}第{i}条 本科生缓考与奖学金申请说明。</w:t></w:r></w:p>"
                    for i in range(1, count + 1)
                )
                + "</w:body></w:document>"
            ),
        )
    return buffer.getvalue()


def _docx_without_text() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body/></w:document>",
        )
    return buffer.getvalue()


def _prepare_database() -> None:
    async def run() -> None:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            await connection.execute(
                "TRUNCATE public.chunks, public.document_versions, "
                "public.documents RESTART IDENTITY CASCADE"
            )
            await connection.execute("DELETE FROM public.operation_keys")
            await connection.execute(
                "DELETE FROM public.audit_logs "
                "WHERE target_type IN ('document','chunk','operation_key')"
            )
            await connection.execute(
                "INSERT INTO public.departments(id,name,sort_order,enabled) "
                "OVERRIDING SYSTEM VALUE VALUES (1,'教务处',1,true) ON CONFLICT (id) DO NOTHING"
            )
            await connection.execute(
                "INSERT INTO public.topics(id,name,sort_order,enabled) "
                "OVERRIDING SYSTEM VALUE VALUES (1,'教务',1,true) ON CONFLICT (id) DO NOTHING"
            )
            await connection.execute(
                "INSERT INTO public.users(id,username,password_hash,role,nickname) "
                "OVERRIDING SYSTEM VALUE VALUES "
                "($1,$2,'synthetic','admin','文档测试管理员') "
                "ON CONFLICT (id) DO UPDATE SET role='admin', username=EXCLUDED.username",
                _ADMIN.id,
                _ADMIN.username,
            )
        finally:
            await connection.close()

    asyncio.run(run())


def _published_title(document_id: str) -> str | None:
    async def run() -> str | None:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            return await connection.fetchval(
                "SELECT v.title FROM public.documents AS d "
                "JOIN public.document_versions AS v "
                "ON v.document_id=d.id AND v.version_no=d.current_version "
                "WHERE d.id=$1 AND d.publish_status='published' AND v.status='ready'",
                int(document_id),
            )
        finally:
            await connection.close()

    return asyncio.run(run())


def _version_file_metadata(
    document_id: str, version_nos: list[int]
) -> dict[int, tuple[int, str, str]]:
    async def run() -> dict[int, tuple[int, str, str]]:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            rows = await connection.fetch(
                "SELECT version_no, file_size, file_hash, storage_path "
                "FROM public.document_versions "
                "WHERE document_id=$1 AND version_no = ANY($2::integer[])",
                int(document_id),
                version_nos,
            )
            return {
                int(row["version_no"]): (
                    int(row["file_size"]),
                    str(row["file_hash"]),
                    str(row["storage_path"]),
                )
                for row in rows
            }
        finally:
            await connection.close()

    return asyncio.run(run())


def _force_processing(actor_id: int, path: str, key: str) -> None:
    async def run() -> None:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            await connection.execute(
                "UPDATE public.operation_keys SET status='processing', result_ref=NULL "
                "WHERE actor_id=$1 AND method='POST' AND path=$2 AND request_key=$3",
                actor_id,
                path,
                key,
            )
        finally:
            await connection.close()

    asyncio.run(run())


def _owner_execute(sql: str, *args: object) -> None:
    async def run() -> None:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            await connection.execute(sql, *args)
        finally:
            await connection.close()

    asyncio.run(run())


def _owner_fetch(sql: str, *args: object) -> list[dict]:
    async def run() -> list[dict]:
        connection = await asyncpg.connect(
            normalize_database_url(os.environ["A08_CTR_DATABASE_URL"]), timeout=10
        )
        try:
            rows = await connection.fetch(sql, *args)
            return [dict(row.items()) for row in rows]
        finally:
            await connection.close()

    return asyncio.run(run())


def _chunk_full_rows(document_id: str, version_no: int) -> list[dict]:
    rows = _owner_fetch(
        "SELECT chunk_index, section_title, page_no, page_end, char_start, char_end, "
        "content, source_text, search_text, token_count, revision, "
        "embedding::text AS embedding_text, embedding_model, "
        "CAST(source_locator AS text) AS locator_text, edit_reason "
        "FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
        "AND NOT is_deleted ORDER BY chunk_index ASC",
        int(document_id),
        version_no,
    )
    return [
        {
            "chunkIndex": row["chunk_index"],
            "sectionTitle": row["section_title"],
            "pageStart": row["page_no"],
            "pageEnd": row["page_end"],
            "charStart": row["char_start"],
            "charEnd": row["char_end"],
            "content": row["content"],
            "sourceText": row["source_text"],
            "searchText": row["search_text"],
            "tokenCount": row["token_count"],
            "embedding": row["embedding_text"],
            "embeddingModel": row["embedding_model"],
            "sourceLocator": (
                json.loads(row["locator_text"]) if row["locator_text"] else None
            ),
            "editReason": row["edit_reason"],
        }
        for row in rows
    ]


def _publish_ready_version(
    client: TestClient,
    document_id: str,
    version_no: int,
    auth: dict[str, str],
    title: str | None = None,
) -> dict:
    doc = _ready_detail(client, document_id, auth)
    assert doc["versionNo"] == version_no and doc["status"] == "ready"
    revision = doc["revision"]
    if title is not None:
        patched = client.patch(
            f"/api/v1/admin/documents/{document_id}",
            json={"title": title},
            headers={**auth, "If-Match": str(revision)},
        )
        assert patched.status_code == 200, patched.text
        revision = patched.json()["revision"]

    async def _drain_main_backfill() -> None:
        for _ in range(50):
            if not await backfill.process_main_embedding_backfill_once(128):
                break

    asyncio.run(_drain_main_backfill())
    published = client.post(
        f"/api/v1/admin/documents/{document_id}/publish",
        json={"versionNo": version_no, "scopeVerified": True, "longTermValidConfirmed": True},
        headers={
            **auth,
            "If-Match": str(revision),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert published.status_code == 200, published.text
    return published.json()


@pytest.fixture
def documents_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    migrated_database,
    fake_office_preview,
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    del fake_office_preview
    _prepare_database()
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("INDEX_WORKER_POLL_SECONDS", "1")
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _ADMIN
    app.state.auth_store = store
    issued = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_ADMIN,
        jti=_JTI,
        issued_at=issued,
        expires_at=issued + timedelta(hours=1),
        secret=_SECRET,
    )
    try:
        with TestClient(app) as client:
            yield client, {"Authorization": f"Bearer {token}"}
    finally:
        get_settings.cache_clear()


def _post(
    client: TestClient,
    url: str,
    auth: dict[str, str],
    *,
    key: str | None = None,
    **kwargs,
) -> object:
    return client.post(
        url,
        headers={**auth, "Idempotency-Key": key or str(uuid4())},
        **kwargs,
    )


def _ready_detail(client: TestClient, document_id: str, auth: dict[str, str]) -> dict:
    deadline = time.monotonic() + 6
    while True:
        response = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] not in {"pending", "processing"} or time.monotonic() >= deadline:
            return body
        time.sleep(0.1)


def test_office_upload_worker_generates_private_preview_file(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    uploaded = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        files=[("files", ("preview.docx", _docx("预览转换"), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert uploaded.status_code == 202, uploaded.text
    document_id = str(uploaded.json()["items"][0]["documentId"])
    detail = _ready_detail(client, document_id, auth)
    assert detail["status"] == "ready", detail
    rows = _owner_fetch(
        "SELECT preview_path FROM public.document_versions "
        "WHERE document_id=$1 AND version_no=1",
        int(document_id),
    )
    preview_path = rows[0]["preview_path"]
    assert isinstance(preview_path, str)
    assert preview_path.startswith(f"previews/{document_id}/1/")
    assert preview_path.endswith(".pdf")
    stored = (Path(get_settings().file_root) / preview_path).resolve()
    assert stored.is_file()
    assert stored.read_bytes().startswith(b"%PDF-")


def test_office_preview_failure_marks_failed_and_persists_no_preview_path(
    documents_client: tuple[TestClient, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, auth = documents_client

    def fail_conversion(file_type: str, data: bytes, *, settings=None) -> bytes:
        del file_type, data, settings
        raise DocumentParseError(
            "PREVIEW_CONVERSION_FAILED", "文档预览转换失败，请检查文件结构后重试"
        )

    monkeypatch.setattr(service.document_preview, "convert_office_to_pdf", fail_conversion)
    uploaded = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        files=[("files", ("broken-preview.docx", _docx("预览失败"), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert uploaded.status_code == 202, uploaded.text
    document_id = str(uploaded.json()["items"][0]["documentId"])
    detail = _ready_detail(client, document_id, auth)
    assert detail["status"] == "failed", detail
    assert detail["errorCode"] == "PREVIEW_CONVERSION_FAILED"
    rows = _owner_fetch(
        "SELECT preview_path, status, error_code FROM public.document_versions "
        "WHERE document_id=$1 AND version_no=1",
        int(document_id),
    )
    assert rows[0]["preview_path"] is None
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_code"] == "PREVIEW_CONVERSION_FAILED"


def test_g2c_state_pointer_lock_idempotency_and_candidate_isolation(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    upload_key = str(uuid4())
    upload_args = {
        "files": [("files", ("policy.docx", _docx(), _MIME))],
        "data": {"deptId": "1", "topicId": "1"},
    }
    first = _post(client, "/api/v1/admin/documents/upload", auth, key=upload_key, **upload_args)
    assert first.status_code == 202, first.text
    created = first.json()["items"][0]
    document_id = created["documentId"]
    assert created["versionNo"] == 1 and created["status"] == "pending"
    replay = _post(client, "/api/v1/admin/documents/upload", auth, key=upload_key, **upload_args)
    assert replay.status_code == 202 and replay.json() == first.json()

    conflict = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        key=upload_key,
        files=[("files", ("other.docx", _docx() + b" ", _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    doc = _ready_detail(client, document_id, auth)
    assert doc["status"] == "ready" and doc["publishStatus"] == "draft"
    assert doc["versionNo"] == 1 and doc["publishedVersionNo"] is None
    assert doc["chunkCount"] > 0
    chunks = client.get(f"/api/v1/admin/documents/{document_id}/chunks", headers=auth).json()
    assert chunks["total"] > 0 and chunks["items"][0]["chunkIndex"] == 1

    metadata = {
        "title": "本科生缓考办法",
        "policy": {
            "validFrom": "2026-01-01",
            "validTo": "2027-12-31",
            "audiences": ["undergraduate"],
            "grades": [2026],
            "campuses": ["松山湖"],
        },
        "sourceUrl": "https://www.dgut.edu.cn/policy/1",
        "issuedOn": "2026-01-01",
    }
    assert (
        client.patch(
            f"/api/v1/admin/documents/{document_id}", json=metadata, headers=auth
        ).status_code
        == 400
    )
    patched = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json=metadata,
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert patched.status_code == 200, patched.text
    doc = patched.json()
    assert doc["policy"]["audiences"] == ["undergraduate"]
    assert doc["policy"]["grades"] == [2026] and doc["policy"]["campuses"] == ["松山湖"]
    after_title_only = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json={"title": "缓考办法（候选标题）"},
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert after_title_only.status_code == 200, after_title_only.text
    doc = after_title_only.json()
    assert doc["title"] == "缓考办法（候选标题）" and doc["policy"]["grades"] == [2026]

    publish_url = f"/api/v1/admin/documents/{document_id}/publish"
    assert client.post(publish_url, json={"versionNo": 1}, headers=auth).status_code == 400
    stale = client.post(
        publish_url,
        json={"versionNo": 1},
        headers={**auth, "Idempotency-Key": str(uuid4()), "If-Match": "1"},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    publish_key = str(uuid4())
    publish_headers = {**auth, "Idempotency-Key": publish_key, "If-Match": str(doc["revision"])}
    publish_body = {"versionNo": 1, "scopeVerified": True}
    published = client.post(publish_url, json=publish_body, headers=publish_headers)
    assert published.status_code == 200, published.text
    pub = published.json()
    assert pub["publishStatus"] == "published" and pub["versionNo"] == 1
    assert client.post(publish_url, json=publish_body, headers=publish_headers).json() == pub
    assert _published_title(document_id) == "缓考办法（候选标题）"

    explicit_alt = client.post(
        f"/api/v1/admin/documents/{document_id}/versions",
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(pub["revision"]),
        },
        files={"file": ("policy-v2.docx", _docx() + b"\n", _MIME)},
        data={"summary": "新版原件"},
    )
    assert explicit_alt.status_code == 202, explicit_alt.text
    assert explicit_alt.json()["versionNo"] == 2
    assert _published_title(document_id) == "缓考办法（候选标题）"
    candidate = _ready_detail(client, document_id, auth)
    assert candidate["versionNo"] == 2 and candidate["status"] == "ready"
    assert candidate["publishedVersionNo"] == 1 and candidate["publishStatus"] == "published"
    assert candidate["issuedOn"] == "2026-01-01"
    assert candidate["sourceUrl"] == "https://www.dgut.edu.cn/policy/1"
    assert candidate["policy"]["audiences"] == ["undergraduate"]
    assert candidate["policy"]["grades"] == [2026]
    assert candidate["policy"]["campuses"] == ["松山湖"]
    assert candidate["policy"]["validFrom"] == "2026-01-01"
    assert candidate["policy"]["validTo"] == "2027-12-31"
    assert _published_title(document_id) == "缓考办法（候选标题）"

    candidate_meta = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json={**metadata, "title": "新版候选稿"},
        headers={**auth, "If-Match": str(candidate["revision"])},
    )
    assert candidate_meta.status_code == 200, candidate_meta.text
    candidate = candidate_meta.json()
    assert candidate["title"] == "新版候选稿" and candidate["publishedVersionNo"] == 1
    assert _published_title(document_id) == "缓考办法（候选标题）"

    second_publish = client.post(
        publish_url,
        json={"versionNo": 2, "scopeVerified": True},
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(candidate["revision"]),
        },
    )
    assert second_publish.status_code == 200, second_publish.text
    pub2 = second_publish.json()
    assert pub2["versionNo"] == 2 and _published_title(document_id) == "新版候选稿"

    failed_alt = client.post(
        f"/api/v1/admin/documents/{document_id}/versions",
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(pub2["revision"]),
        },
        files={"file": ("empty-v3.docx", _docx_without_text(), _MIME)},
        data={"summary": "用于验证失败候选稿隔离"},
    )
    assert failed_alt.status_code == 202, failed_alt.text
    failed_candidate = _ready_detail(client, document_id, auth)
    assert failed_candidate["status"] == "failed"
    assert failed_candidate["versionNo"] == 3
    assert failed_candidate["publishedVersionNo"] == 2
    assert failed_candidate["publishStatus"] == "published"
    assert _published_title(document_id) == "新版候选稿"

    assert (
        client.post(
            f"/api/v1/admin/documents/{document_id}/disable",
            json={"reason": "测试"},
            headers=auth,
        ).status_code
        == 400
    )
    disabled = client.post(
        f"/api/v1/admin/documents/{document_id}/disable",
        json={"reason": "测试"},
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(failed_candidate["revision"]),
        },
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["publishStatus"] == "disabled"
    assert _published_title(document_id) is None


def test_g2c_validation_and_chunk_revision_boundaries(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    upload_url = "/api/v1/admin/documents/upload"
    assert client.get("/api/v1/admin/documents").status_code == 401
    assert (
        client.post(
            upload_url,
            headers=auth,
            files=[("files", ("notes.txt", b"not supported", "text/plain"))],
            data={"deptId": "1", "topicId": "1"},
        ).status_code
        == 400
    )
    invalid = _post(
        client,
        upload_url,
        auth,
        key=str(uuid4()),
        files=[
            ("files", ("notes.txt", b"not supported", "text/plain")),
            ("files", ("fake.pdf", b"not pdf", "application/pdf")),
        ],
        data={"deptId": "1", "topicId": "1"},
    )
    assert invalid.status_code == 422
    assert {item["code"] for item in invalid.json()["details"]} == {"UNSUPPORTED_TYPE"}

    upload_key = str(uuid4())
    accepted_args = {
        "files": [("files", ("policy.docx", _docx(), _MIME))],
        "data": {"deptId": "1", "topicId": "1"},
    }
    accepted = _post(
        client,
        upload_url,
        auth,
        key=upload_key,
        **accepted_args,
    )
    assert accepted.status_code == 202, accepted.text
    _force_processing(_ADMIN.id, upload_url, upload_key)
    in_progress = _post(client, upload_url, auth, key=upload_key, **accepted_args)
    assert in_progress.status_code == 409
    assert in_progress.json()["code"] == "IN_PROGRESS"
    document_id = accepted.json()["items"][0]["documentId"]
    assert client.get("/api/v1/admin/documents/999999", headers=auth).status_code == 404
    doc = _ready_detail(client, document_id, auth)
    assert doc["status"] == "ready"

    chunks_url = f"/api/v1/admin/documents/{document_id}/chunks"
    listed = client.get(chunks_url, headers=auth).json()
    assert listed["total"] >= 2
    first = listed["items"][0]
    edit_url = f"/api/v1/admin/chunks/{first['id']}"
    edit_body = {"content": "人工校订后的政策说明。", "reason": "对照原件校订"}
    assert client.patch(edit_url, json=edit_body, headers=auth).status_code == 400
    conflict = client.patch(edit_url, json=edit_body, headers={**auth, "If-Match": "999"})
    assert conflict.status_code == 409 and conflict.json()["code"] == "REVISION_CONFLICT"
    edited = client.patch(
        edit_url, json=edit_body, headers={**auth, "If-Match": str(first["revision"])}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["revision"] == first["revision"] + 1
    assert edited.json()["content"] == edit_body["content"]

    fresh = client.get(chunks_url, headers=auth).json()
    chunk_ids = [str(item["id"]) for item in fresh["items"][:2]]
    assert fresh["revision"] == listed["revision"] + 1
    merge_url = "/api/v1/admin/chunks/merge"
    stale_merge = _post(
        client,
        merge_url,
        auth,
        key=str(uuid4()),
        json={"chunkIds": chunk_ids, "revision": listed["revision"]},
    )
    assert stale_merge.status_code == 409 and stale_merge.json()["code"] == "REVISION_CONFLICT"
    merge_key = str(uuid4())
    merge_body = {"chunkIds": chunk_ids, "revision": fresh["revision"], "reason": "合并复核"}
    merged = _post(client, merge_url, auth, key=merge_key, json=merge_body)
    assert merged.status_code == 200, merged.text
    replay = _post(client, merge_url, auth, key=merge_key, json=merge_body)
    assert replay.status_code == 200 and replay.json() == merged.json()
    assert (
        _post(
            client,
            merge_url,
            auth,
            key=merge_key,
            json={**merge_body, "reason": "不同请求体"},
        ).status_code
        == 409
    )

    after_merge = client.get(chunks_url, headers=auth).json()
    assert after_merge["total"] == fresh["total"] - 1
    merged_chunk = after_merge["items"][0]
    split_url = f"/api/v1/admin/chunks/{merged_chunk['id']}/split"
    assert (
        _post(
            client,
            split_url,
            auth,
            key=str(uuid4()),
            json={"offset": 3, "revision": fresh["revision"]},
        ).status_code
        == 409
    )
    split = _post(
        client,
        split_url,
        auth,
        key=str(uuid4()),
        json={"offset": 3, "revision": after_merge["revision"], "reason": "拆分复核"},
    )
    assert split.status_code == 200, split.text
    items = split.json()["items"]
    assert len(items) == 2 and items[0]["chunkIndex"] + 1 == items[1]["chunkIndex"]
    removed = client.delete(
        f"/api/v1/admin/chunks/{items[1]['id']}",
        headers={**auth, "If-Match": str(items[1]["revision"])},
    )
    assert removed.status_code == 204, removed.text
    current_doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    assert client.delete(f"/api/v1/admin/documents/{document_id}", headers=auth).status_code == 400
    assert (
        client.delete(
            f"/api/v1/admin/documents/{document_id}",
            headers={**auth, "If-Match": "1"},
        ).status_code
        == 409
    )
    deleted = client.delete(
        f"/api/v1/admin/documents/{document_id}",
        headers={**auth, "If-Match": str(current_doc["revision"])},
    )
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).status_code == 404


def test_version_diff_and_rollback_creates_new_candidate_without_rewriting_history(
    documents_client: tuple[TestClient, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, auth = documents_client
    create_calls: list[tuple[bool | None, bytes | None]] = []
    real_create_version_row = service._create_version_row

    async def recording_create_version_row(*args, **kwargs):
        create_calls.append((kwargs.get("reuse_storage"), kwargs.get("data")))
        return await real_create_version_row(*args, **kwargs)

    monkeypatch.setattr(service, "_create_version_row", recording_create_version_row)
    accepted = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        key=str(uuid4()),
        files=[("files", ("policy.docx", _docx(), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["items"][0]["documentId"]
    doc = _ready_detail(client, document_id, auth)
    assert doc["status"] == "ready"
    metadata = {
        "title": "版本一",
        "policy": {
            "validFrom": "2026-01-01",
            "validTo": "2027-12-31",
            "audiences": ["undergraduate"],
            "grades": [2025],
            "campuses": ["松山湖"],
        },
        "sourceUrl": "https://www.dgut.edu.cn/policy/v1",
        "issuedOn": "2026-01-01",
    }
    first = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json=metadata,
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert first.status_code == 200, first.text
    doc = first.json()
    pub_headers = {
        **auth,
        "Idempotency-Key": str(uuid4()),
        "If-Match": str(doc["revision"]),
    }
    published = client.post(
        f"/api/v1/admin/documents/{document_id}/publish",
        json={"versionNo": 1, "scopeVerified": True},
        headers=pub_headers,
    )
    assert published.status_code == 200, published.text
    revision = published.json()["revision"]
    second = client.post(
        f"/api/v1/admin/documents/{document_id}/versions",
        headers={**auth, "Idempotency-Key": str(uuid4()), "If-Match": str(revision)},
        files={"file": ("policy-v2.docx", _docx("新版"), _MIME)},
        data={"summary": "修改正文与政策条件"},
    )
    assert second.status_code == 202, second.text
    doc = _ready_detail(client, document_id, auth)
    assert doc["versionNo"] == 2 and doc["status"] == "ready"
    second_metadata = {
        **metadata,
        "title": "版本二",
        "issuedOn": "2026-06-01",
        "policy": {
            **metadata["policy"],
            "validTo": "2028-06-30",
            "grades": [2026],
        },
    }
    changed_meta = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json=second_metadata,
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert changed_meta.status_code == 200, changed_meta.text
    doc = changed_meta.json()
    second_pub = client.post(
        f"/api/v1/admin/documents/{document_id}/publish",
        json={"versionNo": 2, "scopeVerified": True},
        headers={**auth, "Idempotency-Key": str(uuid4()), "If-Match": str(doc["revision"])},
    )
    assert second_pub.status_code == 200, second_pub.text
    published_revision = second_pub.json()["revision"]

    diff_path = f"/api/v1/admin/documents/{document_id}/versions/diff"
    assert client.get(diff_path).status_code == 401
    assert client.get(diff_path, headers=auth).status_code == 422
    assert client.get(diff_path, params={"to": 2}, headers=auth).status_code == 422
    assert client.get(diff_path, params={"from": 1}, headers=auth).status_code == 422
    assert client.get(diff_path, params={"from": 1, "to": 2}, headers=auth).status_code == 200
    diff = client.get(diff_path, params={"from": 1, "to": 2}, headers=auth).json()
    assert set(diff) == {
        "documentId",
        "fromVersionNo",
        "toVersionNo",
        "added",
        "removed",
        "changed",
        "policyDiff",
        "relatedFaqCount",
        "faqComparisonAvailable",
        "faqUnavailableReason",
    }
    assert diff["fromVersionNo"] == 1 and diff["toVersionNo"] == 2
    assert diff["added"] == [] and diff["removed"] == []
    assert len(diff["changed"]) >= 1
    assert set(diff["changed"][0]) == {"chunkIndex", "from", "to", "changedFields"}
    assert set(diff["changed"][0]["from"]) == {
        "id",
        "chunkIndex",
        "sectionTitle",
        "pageStart",
        "pageEnd",
        "charStart",
        "charEnd",
        "content",
        "revision",
    }
    assert all(item["from"]["content"] != item["to"]["content"] for item in diff["changed"])
    assert diff["policyDiff"]["title"] == {"from": "版本一", "to": "版本二"}
    assert diff["policyDiff"]["grades"] == {"from": [2025], "to": [2026]}
    assert diff["policyDiff"]["validTo"] == {"from": "2027-12-31", "to": "2028-06-30"}
    assert diff["policyDiff"]["issuedOn"] == {"from": "2026-01-01", "to": "2026-06-01"}
    assert diff["relatedFaqCount"] == 0 and diff["faqComparisonAvailable"] is True
    assert diff["faqUnavailableReason"] is None

    # 上游 0014_faqs 已合入：绑定基准版本 v1 的未归档 FAQ 计入 relatedFaqCount；
    # 绑定其他版本或已软删归档的 FAQ 不计入。
    chunk_rows = _owner_fetch(
        "SELECT id FROM public.chunks WHERE document_id=$1 AND version_no=1 AND NOT is_deleted "
        "ORDER BY chunk_index LIMIT 2",
        int(document_id),
    )
    assert len(chunk_rows) >= 1
    c1 = int(chunk_rows[0]["id"])
    topic_id = int(
        _owner_fetch("SELECT topic_id FROM public.documents WHERE id=$1", int(document_id))[0][
            "topic_id"
        ]
    )
    _owner_execute(
        "INSERT INTO public.faqs (question, answer, topic_id, document_id, version_no, chunk_ids, "
        "normalized_key, enabled, created_by, status) VALUES "
        "($1, $2, $3, $4, 1, $5::bigint[], 'diff-faq-a', false, $6, 'draft')",
        "差异测试问题甲",
        "应提交材料[1]。",
        topic_id,
        int(document_id),
        [c1],
        900001,
    )
    # 归档 FAQ（status=disabled 且 deleted_at 非空）不应计入。
    _owner_execute(
        "INSERT INTO public.faqs (question, answer, topic_id, document_id, version_no, chunk_ids, "
        "normalized_key, enabled, created_by, status, deleted_at) VALUES "
        "($1, $2, $3, $4, 1, $5::bigint[], 'diff-faq-archived', false, $6, 'disabled', now())",
        "已归档差异测试问题",
        "归档依据[1]。",
        topic_id,
        int(document_id),
        [c1],
        900001,
    )
    diff_with_faqs = client.get(
        diff_path, params={"from": 1, "to": 2}, headers=auth
    ).json()
    assert diff_with_faqs["relatedFaqCount"] == 1
    assert diff_with_faqs["faqComparisonAvailable"] is True
    assert diff_with_faqs["faqUnavailableReason"] is None
    _owner_execute(
        "DELETE FROM public.faqs WHERE document_id=$1 AND version_no=1 "
        "AND normalized_key IN ('diff-faq-a', 'diff-faq-archived')",
        int(document_id),
    )
    assert client.get(diff_path, params={"from": 0, "to": 2}, headers=auth).status_code == 422
    assert client.get(diff_path, params={"from": 1, "to": 99}, headers=auth).status_code == 404
    diff_openapi = client.app.openapi()[
        "paths"
    ]["/api/v1/admin/documents/{id}/versions/diff"]["get"]
    required_query = {
        item["name"]
        for item in diff_openapi["parameters"]
        if item["in"] == "query" and item.get("required") is True
    }
    assert {"from", "to"} <= required_query
    assert (
        diff_openapi["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/VersionDiffOut"
    )

    rollback_url = f"/api/v1/admin/documents/{document_id}/versions/1/rollback"
    rollback_body = {"reason": "恢复第一版正文与政策范围"}
    assert client.post(rollback_url, json=rollback_body, headers=auth).status_code == 400
    key = str(uuid4())
    rollback_headers = {
        **auth,
        "Idempotency-Key": key,
        "If-Match": str(published_revision),
    }
    stale = client.post(
        rollback_url,
        json=rollback_body,
        headers={**rollback_headers, "If-Match": "1"},
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    rolled = client.post(rollback_url, json=rollback_body, headers=rollback_headers)
    assert rolled.status_code == 202, rolled.text
    task = rolled.json()
    assert task["versionNo"] == 3 and task["sourceVersionNo"] == 1
    assert task["status"] == "pending"
    replay = client.post(rollback_url, json=rollback_body, headers=rollback_headers)
    assert replay.status_code == 202 and replay.json() == task
    assert _published_title(document_id) == "版本二"
    candidate = _ready_detail(client, document_id, auth)
    assert candidate["versionNo"] == 3 and candidate["status"] == "ready"
    assert candidate["publishedVersionNo"] == 2 and candidate["publishStatus"] == "published"
    assert candidate["title"] == "版本一" and candidate["policy"]["grades"] == [2025]
    reused_meta = _version_file_metadata(document_id, [1, 3])
    assert reused_meta[3] == reused_meta[1]
    assert (True, None) in create_calls
    # 新候选处理完成后线上仍指 v2；旧修订原样保留，不修改旧引用。
    assert _published_title(document_id) == "版本二"
    versions = client.get(
        f"/api/v1/admin/documents/{document_id}/versions?page=1&pageSize=20", headers=auth
    ).json()
    assert [item["versionNo"] for item in versions["items"]] == [3, 2, 1]
    assert (
        client.post(
            f"/api/v1/admin/documents/{document_id}/versions/99/rollback",
            json=rollback_body,
            headers={
                **auth,
                "Idempotency-Key": str(uuid4()),
                "If-Match": str(candidate["revision"]),
            },
        ).status_code
        == 404
    )
    final_pub = client.post(
        f"/api/v1/admin/documents/{document_id}/publish",
        json={"versionNo": 3, "scopeVerified": True},
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(candidate["revision"]),
        },
    )
    assert final_pub.status_code == 200, final_pub.text
    assert final_pub.json()["versionNo"] == 3 and _published_title(document_id) == "版本一"

    reprocessed = client.post(
        f"/api/v1/admin/documents/{document_id}/reprocess",
        json={},
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(final_pub.json()["revision"]),
        },
    )
    assert reprocessed.status_code == 202, reprocessed.text
    assert reprocessed.json()["versionNo"] == 4
    assert create_calls[-1] == (True, None)
    reprocess_meta = _version_file_metadata(document_id, [1, 3, 4])
    assert reprocess_meta[4] == reprocess_meta[3] == reprocess_meta[1]
    final_candidate = _ready_detail(client, document_id, auth)
    assert final_candidate["versionNo"] == 4 and final_candidate["status"] == "ready"
    assert _published_title(document_id) == "版本一"


def test_rollback_preserves_human_edited_chunks_snapshot_through_worker(
    documents_client: tuple[TestClient, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, auth = documents_client
    upload_url = "/api/v1/admin/documents/upload"
    accepted = _post(
        client,
        upload_url,
        auth,
        key=str(uuid4()),
        files=[("files", ("policy.docx", _docx(count=120), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["items"][0]["documentId"]
    doc = _ready_detail(client, document_id, auth)
    metadata = {
        "title": "人工校对历史版",
        "policy": {
            "validFrom": "2026-01-01",
            "validTo": "2028-12-31",
            "audiences": ["undergraduate"],
            "grades": [2025],
            "campuses": ["松山湖"],
        },
        "sourceUrl": "https://www.dgut.edu.cn/policy/manual-v1",
        "issuedOn": "2026-01-15",
    }
    patched = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json=metadata,
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert patched.status_code == 200, patched.text

    chunks_url = f"/api/v1/admin/documents/{document_id}/chunks?page=1&pageSize=100"
    listed = client.get(chunks_url, headers=auth).json()
    original_count = int(listed["total"])
    assert original_count >= 2

    # 1) 真实 API 合并前两块（块数 -1）
    merged = _post(
        client,
        "/api/v1/admin/chunks/merge",
        auth,
        key=str(uuid4()),
        json={
            "chunkIds": [listed["items"][0]["id"], listed["items"][1]["id"]],
            "revision": listed["revision"],
            "reason": "人工合并相邻条款",
        },
    )
    assert merged.status_code == 200, merged.text
    after_merge = client.get(chunks_url, headers=auth).json()
    assert after_merge["total"] == original_count - 1

    # 2) 真实 PATCH 修改合并块正文与章节名
    first_chunk = after_merge["items"][0]
    edited = client.patch(
        f"/api/v1/admin/chunks/{first_chunk['id']}",
        json={
            "content": first_chunk["content"] + "（人工校订定稿）",
            "sectionTitle": "人工校订定稿章节",
            "reason": "对照原件人工校订",
        },
        headers={**auth, "If-Match": str(first_chunk["revision"])},
    )
    assert edited.status_code == 200, edited.text

    # 3) 真实 API 拆分另一块（块数 +1）
    after_edit = client.get(chunks_url, headers=auth).json()
    split_source = next(
        item
        for item in reversed(after_edit["items"])
        if len(str(item["content"])) > 10
        and int(item["charStart"]) + 4 < int(item["charEnd"])
    )
    split = _post(
        client,
        f"/api/v1/admin/chunks/{split_source['id']}/split",
        auth,
        key=str(uuid4()),
        json={
            "offset": 4,
            "revision": after_edit["revision"],
            "reason": "人工拆分长段",
        },
    )
    assert split.status_code == 200, split.text

    # 4) 真实 DELETE 删除末尾块并重编号（净块数为 original_count - 1）
    before_delete = client.get(chunks_url, headers=auth).json()
    last_chunk = before_delete["items"][-1]
    deleted = client.delete(
        f"/api/v1/admin/chunks/{last_chunk['id']}",
        headers={**auth, "If-Match": str(last_chunk["revision"])},
    )
    assert deleted.status_code == 204, deleted.text
    calibrated = client.get(chunks_url, headers=auth).json()
    assert calibrated["total"] == original_count - 1
    assert [item["chunkIndex"] for item in calibrated["items"]] == list(
        range(1, original_count)
    )

    # 5) 通过 SQL 校准页码与字符偏移定位（模拟位置校对）与 source_locator
    position_target = calibrated["items"][1]
    _owner_execute(
        "UPDATE public.chunks SET page_no=3, page_end=5, char_start=42, char_end=58, "
        "source_locator=$2::jsonb WHERE id=$1",
        int(position_target["id"]),
        json.dumps(
            [{"pageNo": 3, "charStart": 42, "charEnd": 58, "humanVerified": True}],
            ensure_ascii=False,
        ),
    )

    _publish_ready_version(client, document_id, 1, auth)
    source_v1_snapshot = _chunk_full_rows(document_id, 1)
    assert len(source_v1_snapshot) == original_count - 1
    assert any(row["sectionTitle"] == "人工校订定稿章节" for row in source_v1_snapshot)
    assert any(row["pageEnd"] == 5 for row in source_v1_snapshot)
    assert any("人工校订定稿" in row["content"] for row in source_v1_snapshot)

    # 发布另一个线上 v2，使人工校对的 v1 成为历史版本
    second = client.post(
        f"/api/v1/admin/documents/{document_id}/versions",
        headers={
            **auth,
            "Idempotency-Key": str(uuid4()),
            "If-Match": str(
                client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()[
                    "revision"
                ]
            ),
        },
        files={"file": ("online-v2.docx", _docx("线上第二版"), _MIME)},
        data={"summary": "线上第二版"},
    )
    assert second.status_code == 202, second.text
    _publish_ready_version(client, document_id, 2, auth, title="线上第二版标题")
    assert _published_title(document_id) == "线上第二版标题"

    reparse_calls: list[str] = []

    def forbid_reparse(file_type: str, data: bytes) -> object:
        reparse_calls.append(file_type)
        raise AssertionError("回滚候选不得重新解析原件覆盖快照块")

    monkeypatch.setattr(service, "parse_document", forbid_reparse)

    current_doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    rolled = client.post(
        f"/api/v1/admin/documents/{document_id}/versions/1/rollback",
        json={"reason": "恢复人工校对后的 v1 块快照"},
        headers={
            **auth,
            "If-Match": str(current_doc["revision"]),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert rolled.status_code == 202, rolled.text
    task = rolled.json()
    assert task["versionNo"] == 3 and task["sourceVersionNo"] == 1
    assert task["status"] == "pending"
    assert _published_title(document_id) == "线上第二版标题"

    # 直接驱动真实 Worker 任务函数（后台 Worker 并发由 run_id/SKIP LOCKED 护栏保护）
    deadline = time.monotonic() + 15
    candidate_detail: dict = {}
    while time.monotonic() < deadline:
        asyncio.run(service.process_next_pending_document())
        candidate_detail = client.get(
            f"/api/v1/admin/documents/{document_id}", headers=auth
        ).json()
        if candidate_detail["versionNo"] == 3 and candidate_detail["status"] in {
            "ready",
            "failed",
        }:
            break
        time.sleep(0.05)
    assert candidate_detail.get("status") == "ready", candidate_detail
    assert candidate_detail["versionNo"] == 3 and candidate_detail["publishedVersionNo"] == 2
    assert reparse_calls == []

    rolled_chunks = _chunk_full_rows(document_id, 3)
    assert rolled_chunks == source_v1_snapshot
    assert _chunk_full_rows(document_id, 1) == source_v1_snapshot
    api_chunks = client.get(
        f"/api/v1/admin/documents/{document_id}/chunks?versionNo=3&page=1&pageSize=100",
        headers=auth,
    ).json()
    assert api_chunks["total"] == len(source_v1_snapshot)
    assert [item["content"] for item in api_chunks["items"]] == [
        row["content"] for row in source_v1_snapshot
    ]
    api_positions = [
        (item["pageStart"], item["pageEnd"], item["charStart"], item["charEnd"])
        for item in api_chunks["items"]
    ]
    expected_positions = [
        (row["pageStart"], row["pageEnd"], row["charStart"], row["charEnd"])
        for row in source_v1_snapshot
    ]
    assert api_positions == expected_positions
    # 新候选 ready 仍未直接发布，线上仍是 v2；另行发布后切到含人工校对块的新候选。
    assert _published_title(document_id) == "线上第二版标题"
    fresh_doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    publish_rollback = client.post(
        f"/api/v1/admin/documents/{document_id}/publish",
        json={"versionNo": 3, "scopeVerified": True},
        headers={
            **auth,
            "If-Match": str(fresh_doc["revision"]),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert publish_rollback.status_code == 200, publish_rollback.text
    assert _published_title(document_id) == "人工校对历史版"
    assert _chunk_full_rows(document_id, 3) == source_v1_snapshot


def test_rollback_rejects_incomplete_chunk_assets_without_new_candidate(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    accepted = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        key=str(uuid4()),
        files=[("files", ("policy.docx", _docx(), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["items"][0]["documentId"]
    _ready_detail(client, document_id, auth)
    metadata = {
        "title": "资产完整性测试版",
        "policy": {
            "validFrom": "2026-01-01",
            "validTo": "2028-12-31",
            "audiences": ["undergraduate"],
            "grades": [2025],
            "campuses": ["松山湖"],
        },
        "sourceUrl": "https://www.dgut.edu.cn/policy/asset-check",
        "issuedOn": "2026-01-15",
    }
    doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    assert (
        client.patch(
            f"/api/v1/admin/documents/{document_id}",
            json=metadata,
            headers={**auth, "If-Match": str(doc["revision"])},
        ).status_code
        == 200
    )
    _publish_ready_version(client, document_id, 1, auth)
    rollback_url = f"/api/v1/admin/documents/{document_id}/versions/1/rollback"

    def attempt_rollback() -> object:
        current = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
        return client.post(
            rollback_url,
            json={"reason": "尝试恢复资产不完整的历史版本"},
            headers={
                **auth,
                "If-Match": str(current["revision"]),
                "Idempotency-Key": str(uuid4()),
            },
        )

    # 情形 1：块向量缺失（DDL 允许 embedding 为 NULL）
    first_two = _owner_fetch(
        "SELECT id FROM public.chunks WHERE document_id=$1 AND version_no=1 "
        "AND NOT is_deleted ORDER BY chunk_index LIMIT 2",
        int(document_id),
    )
    _owner_execute("UPDATE public.chunks SET embedding=NULL WHERE id=$1", first_two[0]["id"])
    missing_embedding = attempt_rollback()
    assert missing_embedding.status_code == 409, missing_embedding.text
    assert missing_embedding.json()["code"] == "NOT_READY"

    # 情形 2：源版本活动块被清空（版本行仍为 ready 且 chunk_count>0）
    _owner_execute(
        "UPDATE public.chunks SET is_deleted=true WHERE document_id=$1 AND version_no=1",
        int(document_id),
    )
    empty_active = attempt_rollback()
    assert empty_active.status_code == 409 and empty_active.json()["code"] == "NOT_READY"

    # 情形 3：活动块数与版本 chunk_count 计数不一致
    _owner_execute(
        "UPDATE public.chunks SET is_deleted=false, "
        "embedding=(SELECT embedding FROM public.chunks WHERE document_id=$1 AND version_no=1 "
        "AND embedding IS NOT NULL LIMIT 1) WHERE document_id=$1 AND version_no=1",
        int(document_id),
    )
    _owner_execute(
        "UPDATE public.document_versions SET chunk_count=chunk_count+1 "
        "WHERE document_id=$1 AND version_no=1",
        int(document_id),
    )
    count_mismatch = attempt_rollback()
    assert count_mismatch.status_code == 409 and count_mismatch.json()["code"] == "NOT_READY"

    versions = client.get(
        f"/api/v1/admin/documents/{document_id}/versions?page=1&pageSize=20", headers=auth
    ).json()
    assert versions["total"] == 1 and [v["versionNo"] for v in versions["items"]] == [1]
    final_doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    assert final_doc["versionNo"] == 1 and final_doc["publishedVersionNo"] == 1
    assert _published_title(document_id) == "资产完整性测试版"


def test_diff_reports_position_only_changes_with_from_to(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    accepted = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        key=str(uuid4()),
        files=[("files", ("policy.docx", _docx(), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert accepted.status_code == 202, accepted.text
    document_id = accepted.json()["items"][0]["documentId"]
    _ready_detail(client, document_id, auth)
    doc = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()
    patched = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json={
            "title": "位置对比基准版",
            "policy": {
                "validFrom": "2026-01-01",
                "validTo": "2028-12-31",
                "audiences": ["undergraduate"],
                "grades": [2025],
                "campuses": ["松山湖"],
            },
            "sourceUrl": "https://www.dgut.edu.cn/policy/pos-diff",
            "issuedOn": "2026-01-15",
        },
        headers={**auth, "If-Match": str(doc["revision"])},
    )
    assert patched.status_code == 200, patched.text
    _publish_ready_version(client, document_id, 1, auth)
    rev1 = client.get(f"/api/v1/admin/documents/{document_id}", headers=auth).json()[
        "revision"
    ]
    second = client.post(
        f"/api/v1/admin/documents/{document_id}/versions",
        headers={
            **auth,
            "If-Match": str(rev1),
            "Idempotency-Key": str(uuid4()),
        },
        files={"file": ("same-text-v2.docx", _docx() + b"\n", _MIME)},
    )
    assert second.status_code == 202, second.text
    _ready_detail(client, document_id, auth)
    # DOCX 流式解析默认页码为空，先将两版页码统一置为同一基线，确保后续差异仅来自被测位置字段
    _owner_execute(
        "UPDATE public.chunks SET page_no=1, page_end=1 "
        "WHERE document_id=$1 AND version_no IN (1,2)",
        int(document_id),
    )

    rows = _owner_fetch(
        "SELECT id, chunk_index, page_no, page_end, char_start, char_end "
        "FROM public.chunks WHERE document_id=$1 AND version_no=2 AND NOT is_deleted "
        "ORDER BY chunk_index LIMIT 2",
        int(document_id),
    )
    assert len(rows) == 2
    page_row, char_row = rows
    old_page_end = int(page_row["page_end"])
    _owner_execute(
        "UPDATE public.chunks SET page_end=$2 WHERE id=$1",
        page_row["id"],
        old_page_end + 2,
    )
    _owner_execute(
        "UPDATE public.chunks SET char_start=char_start+3, char_end=char_end+9 WHERE id=$1",
        char_row["id"],
    )

    diff_resp = client.get(
        f"/api/v1/admin/documents/{document_id}/versions/diff",
        params={"from": 1, "to": 2},
        headers=auth,
    )
    assert diff_resp.status_code == 200, diff_resp.text
    diff = diff_resp.json()
    assert diff["added"] == [] and diff["removed"] == []
    assert diff["policyDiff"] == {}
    assert len(diff["changed"]) == 2
    by_index = {item["chunkIndex"]: item for item in diff["changed"]}
    page_change = by_index[page_row["chunk_index"]]
    assert page_change["changedFields"] == ["pageEnd"]
    assert page_change["from"]["content"] == page_change["to"]["content"]
    assert page_change["from"]["pageEnd"] + 2 == page_change["to"]["pageEnd"]
    assert page_change["from"]["charStart"] == page_change["to"]["charStart"]

    char_change = by_index[char_row["chunk_index"]]
    assert char_change["changedFields"] == ["charStart", "charEnd"]
    assert char_change["from"]["content"] == char_change["to"]["content"]
    assert char_change["from"]["charStart"] + 3 == char_change["to"]["charStart"]
    assert char_change["from"]["charEnd"] + 9 == char_change["to"]["charEnd"]


def test_rollback_same_idempotency_key_across_documents_never_replays_other_task(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    document_ids: list[str] = []
    for name, prefix in (("doc-a.docx", "文档A"), ("doc-b.docx", "文档B")):
        accepted = _post(
            client,
            "/api/v1/admin/documents/upload",
            auth,
            key=str(uuid4()),
            files=[("files", (name, _docx(prefix), _MIME))],
            data={"deptId": "1", "topicId": "1"},
        )
        assert accepted.status_code == 202, accepted.text
        document_id = accepted.json()["items"][0]["documentId"]
        doc = _ready_detail(client, document_id, auth)
        patched = client.patch(
            f"/api/v1/admin/documents/{document_id}",
            json={
                "title": f"{prefix}政策标题",
                "policy": {
                    "validFrom": "2026-01-01",
                    "validTo": "2028-12-31",
                    "audiences": ["undergraduate"],
                    "grades": [2025],
                    "campuses": ["松山湖"],
                },
                "sourceUrl": f"https://www.dgut.edu.cn/policy/{prefix}",
                "issuedOn": "2026-01-15",
            },
            headers={**auth, "If-Match": str(doc["revision"])},
        )
        assert patched.status_code == 200, patched.text
        published = _publish_ready_version(client, document_id, 1, auth)
        assert published["revision"] >= 1
        document_ids.append(document_id)

    doc_a, doc_b = document_ids
    shared_key = str(uuid4())
    body = {"reason": "相同请求体的跨文档恢复原因"}
    path_a = f"/api/v1/admin/documents/{doc_a}/versions/1/rollback"
    path_b = f"/api/v1/admin/documents/{doc_b}/versions/1/rollback"

    rev_a = client.get(f"/api/v1/admin/documents/{doc_a}", headers=auth).json()["revision"]
    first_a = client.post(
        path_a,
        json=body,
        headers={**auth, "If-Match": str(rev_a), "Idempotency-Key": shared_key},
    )
    assert first_a.status_code == 202, first_a.text
    task_a = first_a.json()
    assert task_a["documentId"] == str(doc_a) and task_a["sourceVersionNo"] == 1

    # 基线 8.3 与表唯一约束 uq_operation_keys_scope 均为 (actor_id, method, path, request_key)，
    # path 含完整 documentId，跨文档同键属于不同路径作用域，各自独立预留执行而非回放 A 的 taskId。
    rev_b = client.get(f"/api/v1/admin/documents/{doc_b}", headers=auth).json()["revision"]
    first_b = client.post(
        path_b,
        json=body,
        headers={**auth, "If-Match": str(rev_b), "Idempotency-Key": shared_key},
    )
    assert first_b.status_code == 202, first_b.text
    task_b = first_b.json()
    assert task_b["documentId"] == str(doc_b) and task_b["sourceVersionNo"] == 1
    assert task_b["taskId"] != task_a["taskId"]

    replay_a = client.post(
        path_a,
        json=body,
        headers={**auth, "If-Match": str(rev_a), "Idempotency-Key": shared_key},
    )
    replay_b = client.post(
        path_b,
        json=body,
        headers={**auth, "If-Match": str(rev_b), "Idempotency-Key": shared_key},
    )
    assert replay_a.status_code == 202 and replay_a.json() == task_a
    assert replay_b.status_code == 202 and replay_b.json() == task_b

    conflict_same_path = client.post(
        path_a,
        json={"reason": "同路径同键但不同请求体"},
        headers={**auth, "If-Match": str(rev_a), "Idempotency-Key": shared_key},
    )
    assert conflict_same_path.status_code == 409
    assert conflict_same_path.json()["code"] == "IDEMPOTENCY_CONFLICT"

    keys = _owner_fetch(
        "SELECT path, status FROM public.operation_keys "
        "WHERE actor_id=$1 AND method='POST' AND request_key=$2 ORDER BY path",
        _ADMIN.id,
        shared_key,
    )
    assert {row["path"] for row in keys} == {path_a, path_b} and len(keys) == 2
    assert all(row["status"] == "done" for row in keys)
    version_rows = _owner_fetch(
        "SELECT id, document_id, version_no FROM public.document_versions "
        "WHERE document_id = ANY($1::bigint[]) ORDER BY document_id, version_no",
        [int(doc_a), int(doc_b)],
    )
    nos_a = [
        int(r["version_no"]) for r in version_rows if int(r["document_id"]) == int(doc_a)
    ]
    nos_b = [
        int(r["version_no"]) for r in version_rows if int(r["document_id"]) == int(doc_b)
    ]
    assert nos_a == [1, 2] and nos_b == [1, 2]
    by_id = {str(r["id"]): str(r["document_id"]) for r in version_rows}
    assert by_id[task_a["taskId"]] == str(doc_a)
    assert by_id[task_b["taskId"]] == str(doc_b)


def test_document_detail_extracted_text_only_returns_for_editable_candidate_draft(
    documents_client: tuple[TestClient, dict[str, str]],
) -> None:
    client, auth = documents_client
    uploaded = _post(
        client,
        "/api/v1/admin/documents/upload",
        auth,
        files=[("files", ("extracted-source.docx", _docx("候选原文选区"), _MIME))],
        data={"deptId": "1", "topicId": "1"},
    )
    assert uploaded.status_code == 202, uploaded.text
    document_id = str(uploaded.json()["items"][0]["documentId"])
    default_detail = _ready_detail(client, document_id, auth)
    assert default_detail["status"] == "ready", default_detail
    assert default_detail["extractedText"] is None

    explicit_false = client.get(
        f"/api/v1/admin/documents/{document_id}?includeExtractedText=false",
        headers=auth,
    )
    assert explicit_false.status_code == 200, explicit_false.text
    assert explicit_false.json()["extractedText"] is None

    draft_detail = client.get(
        f"/api/v1/admin/documents/{document_id}?includeExtractedText=true",
        headers=auth,
    )
    assert draft_detail.status_code == 200, draft_detail.text
    draft_body = draft_detail.json()
    extracted = draft_body["extractedText"]
    assert isinstance(extracted, str) and "候选原文选区" in extracted
    assert {
        key: value for key, value in draft_body.items() if key != "extractedText"
    } == {
        key: value for key, value in default_detail.items() if key != "extractedText"
    }

    patched = client.patch(
        f"/api/v1/admin/documents/{document_id}",
        json={
            "sourceUrl": "https://www.dgut.edu.cn/policy/101",
            "issuedOn": "2026-08-20",
        },
        headers={**auth, "If-Match": str(draft_body["revision"])},
    )
    assert patched.status_code == 200, patched.text
    _publish_ready_version(client, document_id, 1, auth)
    published_detail = client.get(
        f"/api/v1/admin/documents/{document_id}?includeExtractedText=true",
        headers=auth,
    )
    assert published_detail.status_code == 200, published_detail.text
    assert published_detail.json()["extractedText"] is None
