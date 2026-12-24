"""PR #10 复核整改：G2-C 真实 API 状态机、If-Match 与幂等回归。"""

from __future__ import annotations

import asyncio
import io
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
from app.modules.documents import service

_SECRET = "documents-test-secret-" + "x" * 40
_ADMIN = User(id=900001, username="documents_admin", role="admin", nickname="文档测试管理员")
_JTI = uuid4()
_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _docx(prefix: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body>"
                + "".join(
                    f"<w:p><w:r><w:t>{prefix}第{i}条 本科生缓考与奖学金申请说明。</w:t></w:r></w:p>"
                    for i in range(1, 30)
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


@pytest.fixture
def documents_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrated_database
) -> Iterator[tuple[TestClient, dict[str, str]]]:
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
    published = client.post(publish_url, json={"versionNo": 1}, headers=publish_headers)
    assert published.status_code == 200, published.text
    pub = published.json()
    assert pub["publishStatus"] == "published" and pub["versionNo"] == 1
    assert client.post(publish_url, json={"versionNo": 1}, headers=publish_headers).json() == pub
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
        json={"versionNo": 2},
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
        json={"versionNo": 1},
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
        json={"versionNo": 2},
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
    assert set(diff["changed"][0]) == {"chunkIndex", "from", "to"}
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
    assert diff["relatedFaqCount"] is None and diff["faqComparisonAvailable"] is False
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
        json={"versionNo": 3},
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
