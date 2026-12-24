"""API-030 `GET /kb/chunks/{id}` 离线契约、可见性、引用归属与快照降级测试。"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, date, datetime, timedelta
from itertools import product
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.knowledge.chunk_policy import (
    ChunkNotFoundError,
    evaluate_chunk_detail,
    is_live_chunk,
)
from app.modules.knowledge.repository import (
    ChunkSourceRow,
    CitationSnapshotRow,
    DepartmentRow,
    DocumentDetailRow,
    DocumentRow,
    KnowledgeStoreUnavailable,
    TopicRow,
    UnavailableKnowledgeRepository,
)
from app.modules.knowledge.router import (
    IMPLEMENTED_USER_ENDPOINT_IDS,
    get_knowledge_service,
)
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.visibility import DocumentVisibilityState, is_visible

TODAY = date(2026, 12, 24)
ACTOR_ID = 900301
OTHER_DOC_ID = 778899
RAW_CONTENT = "本科生申请缓考须在考试前提交教务系统申请，经审核通过后方可缓考。"
EXCERPT = "考试前提交教务系统申请，经审核通过后方可缓考。"

_TEST_SECRET = secrets.token_hex(32)
_TEST_USER = User(id=ACTOR_ID, username="kb-chunk-demo", role="user", nickname="块原文测试")
_TEST_JTI = uuid4()


def _headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_TEST_USER,
        jti=_TEST_JTI,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def _chunk(**overrides: Any) -> ChunkSourceRow:
    base: dict[str, Any] = {
        "id": 101,
        "document_id": 7,
        "version_no": 1,
        "chunk_index": 3,
        "section_title": "第三章 缓考",
        "page_no": 2,
        "page_end": 3,
        "content": RAW_CONTENT,
        "is_deleted": False,
        "doc_title": "本科生缓考管理办法（线上版）",
        "publish_status": "published",
        "current_version": 1,
        "version_status": "ready",
        "chunk_count": 12,
        "valid_from": date(2026, 9, 1),
        "valid_to": None,
        "audiences": ("undergraduate",),
        "grades": (2026, 2025),
        "campuses": ("松山湖",),
        "policy_no": "莞工规〔2026〕3号",
        "source_url": "https://example.edu/policy/7",
        "issued_on": date(2026, 9, 1),
    }
    base.update(overrides)
    return ChunkSourceRow(**base)


def _citation(**overrides: Any) -> CitationSnapshotRow:
    base: dict[str, Any] = {
        "id": 501,
        "chunk_id": 101,
        "document_id": 7,
        "version_no": 1,
        "doc_title": "本科生缓考管理办法（引用时标题）",
        "section_title": "第三章 缓考",
        "page_no": 2,
        "page_end": 3,
        "excerpt": EXCERPT,
        "score": 0.87,
        "created_at": datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return CitationSnapshotRow(**base)


class _ChunkRepoStub:
    """内存仓储替身：只实现接口 4 个既有方法与新增上下文读取方法。"""

    def __init__(
        self,
        *,
        citation: CitationSnapshotRow | None = None,
        chunk: ChunkSourceRow | None = None,
        fail: bool = False,
    ) -> None:
        self._citation = citation
        self._chunk = chunk
        self._fail = fail
        self.calls: list[tuple[int, int | None, int]] = []

    async def list_departments(self) -> list[DepartmentRow]:
        return []

    async def list_topics(self) -> list[TopicRow]:
        return []

    async def list_visible_documents(
        self, *, dept_id: int | None, topic_id: int | None, page: int, page_size: int, today: date
    ) -> tuple[list[DocumentRow], int]:
        return [], 0

    async def get_visible_document_detail(
        self, *, document_id: int, today: date
    ) -> DocumentDetailRow | None:
        return None

    async def get_chunk_read_context(
        self, *, chunk_id: int, citation_id: int | None, user_id: int
    ) -> tuple[CitationSnapshotRow | None, ChunkSourceRow | None]:
        self.calls.append((chunk_id, citation_id, user_id))
        if self._fail:
            raise KnowledgeStoreUnavailable("simulated db failure with secret dsn")
        # 与真实 SQL 语义一致：未传 citation_id 时不返回引用行；传了但 ID 不匹配视同查不到。
        if citation_id is None:
            return None, self._chunk
        if self._citation is None or self._citation.id != citation_id:
            return None, None
        return self._citation, self._chunk


@pytest.fixture(autouse=True)
def kb_chunk_auth_store(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
    get_settings.cache_clear()
    original_store = getattr(app.state, "auth_store", None)
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _TEST_USER
    app.state.auth_store = store
    try:
        yield store
    finally:
        app.dependency_overrides.pop(get_knowledge_service, None)
        app.state.auth_store = original_store
        get_settings.cache_clear()


def _client(repo: _ChunkRepoStub | UnavailableKnowledgeRepository) -> TestClient:
    service = KnowledgeService(repo, today_provider=lambda: TODAY)  # type: ignore[arg-type]
    app.dependency_overrides[get_knowledge_service] = lambda: service
    return TestClient(app)


def test_openapi_mounted_api_030_and_other_scaffolds_keep_501() -> None:
    assert "API-030" in IMPLEMENTED_USER_ENDPOINT_IDS
    spec = app.openapi()
    paths = spec["paths"]
    operations = [
        (path, method)
        for path, item in paths.items()
        for method in ("get", "post", "patch", "put", "delete")
        if method in item
    ]
    assert len(operations) == 31
    op_ids = [paths[p][m]["operationId"] for p, m in operations]
    assert len(set(op_ids)) == 31

    chunk_op = paths["/api/v1/kb/chunks/{id}"]["get"]
    assert chunk_op["operationId"] == "api_api_030_chunk_detail"
    assert "501" not in chunk_op["responses"]
    for code in ("200", "401", "404", "422", "503"):
        assert code in chunk_op["responses"]

    scaffold_ops = [
        (method, p)
        for p, item in sorted(paths.items())
        for method in ("get", "post", "patch", "put", "delete")
        if method in item and "501" in item[method].get("responses", {})
    ]
    client = TestClient(app)
    for method, path in scaffold_ops:
        url = re.sub(r"\{[^}]+\}", "1", path)
        scaffold_resp = client.request(method, url, headers=_headers())
        assert scaffold_resp.status_code == 501
        assert scaffold_resp.json()["code"] == "NOT_IMPLEMENTED"


def test_requires_auth_401() -> None:
    client = _client(_ChunkRepoStub(chunk=_chunk()))
    resp = client.get("/api/v1/kb/chunks/101")
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTH_EXPIRED"


@pytest.mark.parametrize(
    "query",
    [
        "citationId=501&citationId=501",
        "citationId=501&citationId=502",
        "versionNo=1",
        "userId=900301",
        "citationId=501&extra=x",
    ],
)
def test_unknown_or_duplicate_query_params_422_without_db_call(query: str) -> None:
    repo = _ChunkRepoStub(chunk=_chunk())
    client = _client(repo)
    resp = client.get(f"/api/v1/kb/chunks/101?{query}", headers=_headers())
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/kb/chunks/0",
        "/api/v1/kb/chunks/-1",
        "/api/v1/kb/chunks/abc",
        "/api/v1/kb/chunks/01",
        "/api/v1/kb/chunks/9223372036854775808",
        "/api/v1/kb/chunks/101?citationId=0",
        "/api/v1/kb/chunks/101?citationId=abc",
        "/api/v1/kb/chunks/101?citationId=9223372036854775808",
    ],
)
def test_invalid_id_formats_return_422(url: str) -> None:
    repo = _ChunkRepoStub(chunk=_chunk())
    resp = _client(repo).get(url, headers=_headers())
    assert resp.status_code == 422
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.calls == []


def test_live_chunk_200_full_contract_policy_and_cache_header() -> None:
    repo = _ChunkRepoStub(chunk=_chunk())
    resp = _client(repo).get("/api/v1/kb/chunks/101", headers=_headers())
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["chunkId"] == "101" and isinstance(body["chunkId"], str)
    assert body["id"] == "101"
    assert body["documentId"] == "7"
    assert body["versionNo"] == 1
    assert body["chunkIndex"] == 3
    assert body["docTitle"] == "本科生缓考管理办法（线上版）"
    assert body["section"] == "第三章 缓考"
    assert body["page"] == 2 and body["pageEnd"] == 3
    assert body["content"] == RAW_CONTENT
    assert body["excerpt"] is None
    assert body["snapshot"] is False
    assert body["contentSource"] == "chunk"
    assert body["stale"] is False and body["staleReason"] is None
    assert body["score"] is None
    assert body["currentVersionNo"] == 1
    policy = body["policy"]
    assert policy["policyNo"] == "莞工规〔2026〕3号"
    assert policy["validFrom"] == "2026-09-01" and policy["validTo"] is None
    assert policy["audiences"] == ["undergraduate"]
    assert policy["grades"] == [2026, 2025]
    assert policy["campuses"] == ["松山湖"]
    assert repo.calls == [(101, None, ACTOR_ID)]
    assert "source_text" not in body and "storage_path" not in body


@pytest.mark.parametrize(
    ("raw_section", "expected"),
    [
        (None, "本科生缓考管理办法（线上版）"),
        ("", "本科生缓考管理办法（线上版）"),
        ("   ", "本科生缓考管理办法（线上版）"),
        ("  第四章 申请  ", "第四章 申请"),
    ],
)
def test_section_fallback_to_doc_title(raw_section: str | None, expected: str) -> None:
    client = _client(_ChunkRepoStub(chunk=_chunk(section_title=raw_section)))
    body = client.get("/api/v1/kb/chunks/101", headers=_headers()).json()
    assert body["section"] == expected


def test_validity_inclusive_date_boundaries() -> None:
    ok_start = _client(
        _ChunkRepoStub(chunk=_chunk(valid_from=TODAY, valid_to=None))
    ).get("/api/v1/kb/chunks/101", headers=_headers())
    ok_end = _client(
        _ChunkRepoStub(chunk=_chunk(valid_from=None, valid_to=TODAY))
    ).get("/api/v1/kb/chunks/101", headers=_headers())
    assert ok_start.status_code == 200 and ok_end.status_code == 200

    for bad in (
        _chunk(valid_from=date(2026, 12, 25)),
        _chunk(valid_to=date(2026, 12, 23)),
    ):
        resp = _client(_ChunkRepoStub(chunk=bad)).get(
            "/api/v1/kb/chunks/101", headers=_headers()
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    "chunk",
    [
        None,
        _chunk(publish_status="draft", current_version=None),
        _chunk(publish_status="disabled"),
        _chunk(publish_status="deleted"),
        _chunk(is_deleted=True),
        _chunk(current_version=None),
        _chunk(current_version=2),
        _chunk(version_no=2, current_version=1),
        _chunk(version_status="processing"),
        _chunk(version_status="failed"),
        _chunk(chunk_count=0),
    ],
)
def test_invisible_or_old_chunk_without_citation_404_uniform_body(
    chunk: ChunkSourceRow | None,
) -> None:
    client = _client(_ChunkRepoStub(chunk=chunk))
    resp = client.get("/api/v1/kb/chunks/101", headers=_headers())
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "NOT_FOUND"
    assert body["message"] == "知识块不存在或当前不可查看"
    assert "content" not in body and "excerpt" not in body
    assert RAW_CONTENT not in resp.text and EXCERPT not in resp.text


def test_matching_citation_on_live_chunk_returns_live_with_excerpt() -> None:
    repo = _ChunkRepoStub(citation=_citation(), chunk=_chunk())
    resp = _client(repo).get(
        "/api/v1/kb/chunks/101?citationId=501", headers=_headers()
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["snapshot"] is False and body["contentSource"] == "chunk"
    assert body["content"] == RAW_CONTENT
    assert body["excerpt"] == EXCERPT and body["score"] == 0.87
    assert repo.calls == [(101, 501, ACTOR_ID)]


def test_soft_deleted_chunk_with_citation_degrades_to_excerpt_not_raw_text() -> None:
    soft_deleted = _chunk(is_deleted=True, content="敏感旧正文不应返回")
    client = _client(_ChunkRepoStub(citation=_citation(), chunk=soft_deleted))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["snapshot"] is True and body["contentSource"] == "citation_snapshot"
    assert body["stale"] is True and body["staleReason"] == "chunk_deleted"
    assert body["content"] == EXCERPT and body["excerpt"] == EXCERPT
    assert "敏感旧正文不应返回" not in resp.text
    assert body["policy"] is None
    assert body["docTitle"] == "本科生缓考管理办法（引用时标题）"


@pytest.mark.parametrize(
    ("chunk_overrides", "expected_reason"),
    [
        ({"publish_status": "disabled"}, "document_unavailable"),
        ({"publish_status": "deleted"}, "document_unavailable"),
        ({"publish_status": "draft", "current_version": None}, "document_unavailable"),
        ({"current_version": 2}, "version_superseded"),
        ({"version_status": "processing"}, "version_not_ready"),
        ({"version_status": "failed", "chunk_count": 0}, "version_not_ready"),
        ({"valid_to": date(2026, 12, 1)}, "policy_out_of_date"),
        ({"valid_from": date(2027, 1, 1)}, "policy_out_of_date"),
    ],
)
def test_document_or_version_unavailable_degrades_snapshot(
    chunk_overrides: dict[str, Any], expected_reason: str
) -> None:
    chunk = _chunk(**chunk_overrides)
    client = _client(_ChunkRepoStub(citation=_citation(), chunk=chunk))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["snapshot"] is True and body["stale"] is True
    assert body["staleReason"] == expected_reason
    assert body["content"] == EXCERPT
    assert body["content"] != RAW_CONTENT
    assert body["versionNo"] == 1 and body["policy"] is None


def test_tc14_version_upgrade_snapshot_keeps_historical_version_and_never_new_text() -> None:
    # 块仍指向 v1 行，但文档 current_version 已升到 2。
    old_version_chunk = _chunk(
        version_no=1,
        current_version=2,
        content="v1数据库正文（即使存在也不应替代引用快照输出）",
    )
    citation = _citation(version_no=1, excerpt="当时引用快照片段", doc_title="历史标题")
    client = _client(_ChunkRepoStub(citation=citation, chunk=old_version_chunk))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    body = resp.json()
    assert body["snapshot"] is True and body["staleReason"] == "version_superseded"
    assert body["versionNo"] == 1 and body["currentVersionNo"] == 2
    assert body["content"] == "当时引用快照片段"
    assert body["docTitle"] == "历史标题"
    assert "v1数据库正文" not in resp.text


def test_policy_pure_function_refuses_snapshot_when_citation_not_requested() -> None:
    # 防御式双保险：即使调用方误传了非空 citation 对象，只要 citation_requested=False 也拒绝降级。
    with pytest.raises(ChunkNotFoundError):
        evaluate_chunk_detail(
            chunk_id=101,
            chunk=_chunk(is_deleted=True),
            citation=_citation(),
            citation_requested=False,
            today=TODAY,
        )


def test_tc15_deleted_document_snapshot_kept_but_raw_url_404() -> None:
    deleted_doc_chunk = _chunk(publish_status="deleted")
    repo = _ChunkRepoStub(citation=_citation(), chunk=deleted_doc_chunk)
    client = _client(repo)

    raw_resp = client.get("/api/v1/kb/chunks/101", headers=_headers())
    assert raw_resp.status_code == 404

    snap_resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert snap_resp.status_code == 200
    body = snap_resp.json()
    assert body["snapshot"] is True and body["stale"] is True
    assert body["staleReason"] == "document_unavailable"
    assert body["content"] == EXCERPT


def test_purged_chunk_returns_snapshot_and_null_chunk_index() -> None:
    citation = _citation(chunk_id=None, version_no=2)
    client = _client(_ChunkRepoStub(citation=citation, chunk=None))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["snapshot"] is True and body["staleReason"] == "chunk_purged"
    assert body["chunkIndex"] is None and body["currentVersionNo"] is None
    assert body["chunkId"] == "101" and body["versionNo"] == 2
    assert body["content"] == EXCERPT


def test_mismatched_citation_chunk_never_returns_public_target_chunk() -> None:
    citation = _citation(chunk_id=999)  # 引用指向 999，路径请求 101
    public_chunk = _chunk(id=101)
    client = _client(_ChunkRepoStub(citation=citation, chunk=public_chunk))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert resp.status_code == 404
    assert RAW_CONTENT not in resp.text and EXCERPT not in resp.text


def test_purged_citation_cannot_probe_other_document_or_version_chunk() -> None:
    citation = _citation(chunk_id=None, document_id=7, version_no=1)
    for other_chunk in (
        _chunk(id=101, document_id=OTHER_DOC_ID, version_no=1),
        _chunk(id=101, document_id=7, version_no=2, current_version=2),
    ):
        client = _client(_ChunkRepoStub(citation=citation, chunk=other_chunk))
        resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
        assert resp.status_code == 404
        assert other_chunk.content not in resp.text


def test_citation_document_id_mismatch_with_chunk_rejected() -> None:
    citation = _citation(chunk_id=101, document_id=888)
    client = _client(_ChunkRepoStub(citation=citation, chunk=_chunk(document_id=7)))
    resp = client.get("/api/v1/kb/chunks/101?citationId=501", headers=_headers())
    assert resp.status_code == 404


@pytest.mark.parametrize("chunk_present", [True, False])
def test_unresolvable_citation_never_silently_ignored(chunk_present: bool) -> None:
    # 仓储查不到合法本人引用时，即使块本身公开可见，带无效 citationId 也统一 404。
    repo = _ChunkRepoStub(citation=None, chunk=_chunk() if chunk_present else None)
    resp = _client(repo).get("/api/v1/kb/chunks/101?citationId=999", headers=_headers())
    assert resp.status_code == 404
    assert repo.calls[-1] == (101, 999, ACTOR_ID)


def test_refused_or_non_evidence_context_without_citation_row_404() -> None:
    # AC-U03-04：拒答/取消/错误消息无合法引用行，仓储按归属与证据状态查不到即 404。
    resp = _client(_ChunkRepoStub(citation=None, chunk=_chunk())).get(
        "/api/v1/kb/chunks/101?citationId=777", headers=_headers()
    )
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"


def test_live_visibility_rule_never_drifts_from_visibility_module() -> None:
    statuses = ("published", "draft", "disabled", "deleted")
    current_versions = (None, 1, 2)
    v_statuses = ("pending", "processing", "ready", "failed")
    flags = (True, False)
    counts = (0, 5)
    for pub, cur, vst, deleted, cnt in product(
        statuses, current_versions, v_statuses, flags, counts
    ):
        row = _chunk(
            publish_status=pub,
            current_version=cur,
            version_status=vst,
            is_deleted=deleted,
            chunk_count=cnt,
        )
        expected = is_visible(
            DocumentVisibilityState(
                publish_status=pub,
                current_version=cur,
                version_no=row.version_no,
                version_status=vst,
                chunk_count=cnt,
                valid_from=row.valid_from,
                valid_to=row.valid_to,
            ),
            today=TODAY,
        ) and not deleted
        assert is_live_chunk(row, today=TODAY) is expected


def test_store_unavailable_maps_to_503_knowledge_unavailable() -> None:
    repo = _ChunkRepoStub(chunk=_chunk(), fail=True)
    resp = _client(repo).get("/api/v1/kb/chunks/101", headers=_headers())
    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "UNAVAILABLE"
    assert body["message"] == "知识库服务暂不可用，请稍后重试"
    assert "认证服务" not in body["message"]
    assert "secret dsn" not in resp.text


@pytest.mark.asyncio
async def test_unavailable_repository_raises_store_unavailable() -> None:
    repo = UnavailableKnowledgeRepository()
    with pytest.raises(KnowledgeStoreUnavailable):
        await repo.get_chunk_read_context(chunk_id=101, citation_id=None, user_id=ACTOR_ID)
    resp = _client(repo).get("/api/v1/kb/chunks/101", headers=_headers())
    assert resp.status_code == 503 and resp.json()["code"] == "UNAVAILABLE"
