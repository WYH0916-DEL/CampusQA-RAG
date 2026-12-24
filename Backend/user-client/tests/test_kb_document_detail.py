"""API-028 `GET /kb/documents/{id}` 离线契约、可见性、参数与故障测试。"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.knowledge.repository import (
    ChapterRow,
    DepartmentRow,
    DocumentDetailRow,
    DocumentRow,
    KnowledgeStoreUnavailable,
    TopicRow,
)
from app.modules.knowledge.router import get_knowledge_service
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.visibility import DocumentVisibilityState, is_visible

TODAY = date(2026, 12, 24)
_TEST_SECRET = secrets.token_hex(32)
_TEST_USER = User(id=1, username="kb-detail-demo", role="user", nickname="详情测试用户")
_TEST_JTI = uuid4()


def _auth_headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_TEST_USER,
        jti=_TEST_JTI,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def kb_detail_auth_store(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
    get_settings.cache_clear()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _TEST_USER
    app.state.auth_store = store
    try:
        yield store
    finally:
        app.dependency_overrides.pop(get_knowledge_service, None)
        get_settings.cache_clear()


@dataclass(frozen=True)
class _Spec:
    id: int
    publish_status: str = "published"
    current_version: int | None = 1
    version_status: str = "ready"
    chunk_count: int = 3
    valid_from: date | None = date(2026, 9, 1)
    valid_to: date | None = None
    file_type: str = "pdf"
    storage_path: str = "docs/a.pdf"
    preview_path: str | None = None
    title: str = "线上发布版标题"


def _row_from_spec(spec: _Spec) -> DocumentDetailRow:
    return DocumentDetailRow(
        id=spec.id,
        title=spec.title,
        dept_id=10,
        dept_name="教务处",
        topic_id=20,
        topic_name="学籍与考务",
        version_no=spec.current_version or 1,
        summary="本文件规定课程考核与缓考办理条件。",
        policy_no="莞工规〔2026〕1号",
        source_url="https://example.edu/policy/1",
        issued_on=date(2026, 9, 1),
        valid_from=spec.valid_from,
        valid_to=spec.valid_to,
        audiences=("undergraduate",),
        grades=(2026, 2025),
        campuses=("松山湖",),
        chunk_count=spec.chunk_count,
        file_type=spec.file_type,
        storage_path=spec.storage_path,
        preview_path=spec.preview_path,
        updated_at=datetime(2026, 12, 20, 2, 0, tzinfo=UTC),  # 北京时间 10:00
        pages=5,
        chapters=(
            ChapterRow(title="第一章 总则", page=1),
            ChapterRow(title="第二章 申请条件", page=2),
        ),
    )


class _DetailRepo:
    """按 visibility.is_visible 过滤内存详情，并模拟线上版本指针隔离。"""

    def __init__(self, specs: list[_Spec], *, fail: bool = False) -> None:
        self._specs = {item.id: item for item in specs}
        self._fail = fail
        self.seen_today: list[date] = []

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
        if self._fail:
            raise KnowledgeStoreUnavailable("connection refused")
        self.seen_today.append(today)
        spec = self._specs.get(document_id)
        if spec is None:
            return None
        state = DocumentVisibilityState(
            publish_status=spec.publish_status,
            current_version=spec.current_version,
            version_no=spec.current_version or 0,
            version_status=spec.version_status,
            chunk_count=spec.chunk_count,
            valid_from=spec.valid_from,
            valid_to=spec.valid_to,
        )
        if not is_visible(state, today=today):
            return None
        return _row_from_spec(spec)


def _client_for(specs: list[_Spec], *, fail: bool = False) -> TestClient:
    missing_root = str(Path(__file__).parent / "__no_preview_storage__")
    service = KnowledgeService(
        _DetailRepo(specs, fail=fail),
        today_provider=lambda: TODAY,
        file_root_provider=lambda: missing_root,
    )
    app.dependency_overrides[get_knowledge_service] = lambda: service
    return TestClient(app)


@pytest.mark.parametrize(
    ("spec", "expected_preview"),
    [
        (_Spec(id=101, preview_path="preview/101.pdf"), True),
        (_Spec(id=102, preview_path=None), True),  # PDF 原件 storage_path 可用于预览
        (
            _Spec(id=103, file_type="docx", preview_path="preview/103.pdf"),
            True,
        ),  # docx 依赖转换后的预览文件
        (
            _Spec(id=104, file_type="docx", preview_path=None),
            False,
        ),
        (
            _Spec(id=105, file_type="pdf", storage_path="", preview_path=None),
            False,
        ),
    ],
)
def test_detail_200_contract_fields_policy_chapters_and_cache_header(
    spec: _Spec, expected_preview: bool
) -> None:
    client = _client_for([spec])
    response = client.get(f"/api/v1/kb/documents/{spec.id}", headers=_auth_headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["id"] == str(spec.id) and isinstance(body["id"], str)
    assert body["title"] == "线上发布版标题"
    assert body["summary"] == "本文件规定课程考核与缓考办理条件。"
    assert body["versionNo"] == 1
    assert body["previewAvailable"] is expected_preview
    assert body["chapters"] == [
        {"title": "第一章 总则", "page": 1},
        {"title": "第二章 申请条件", "page": 2},
    ]
    policy = body["policy"]
    assert policy["policyNo"] == "莞工规〔2026〕1号"
    assert policy["validFrom"] == "2026-09-01" and policy["validTo"] is None
    assert policy["audiences"] == ["undergraduate"]
    assert policy["grades"] == [2026, 2025]
    assert policy["campuses"] == ["松山湖"]
    assert policy["sourceUrl"] == "https://example.edu/policy/1"
    # 阅读页直接渲染所需只读派生字段
    assert body["deptId"] == "10" and body["deptName"] == "教务处"
    assert body["topicId"] == "20" and body["topicName"] == "学籍与考务"
    assert body["versionLabel"] == "第 1 版"
    assert body["pages"] == 5 and body["chunkCount"] == 3
    assert body["issuedOn"] == "2026-09-01"
    assert body["updatedAt"] == "2026-12-20T10:00:00+08:00"
    assert body["fileType"] == spec.file_type


@pytest.mark.parametrize(
    "spec",
    [
        _Spec(id=201, publish_status="disabled"),  # AC-U11-03 停用后旧详情不可访问
        _Spec(id=202, publish_status="deleted"),
        _Spec(id=203, publish_status="draft", current_version=None),
        _Spec(id=204, version_status="processing"),
        _Spec(id=205, version_status="failed"),
        _Spec(id=206, chunk_count=0),
        _Spec(id=207, valid_from=date(2027, 1, 1)),
        _Spec(id=208, valid_to=date(2026, 12, 23)),
    ],
)
def test_invisible_documents_return_uniform_404_without_leaking_existence(spec: _Spec) -> None:
    client = _client_for([spec, _Spec(id=999, title="不存在的邻近文档")])
    response = client.get(f"/api/v1/kb/documents/{spec.id}", headers=_auth_headers())
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert body["requestId"] == response.headers["X-Request-Id"]
    assert "previewAvailable" not in body and "policy" not in body and "chapters" not in body

    missing = client.get("/api/v1/kb/documents/999999", headers=_auth_headers())
    assert missing.status_code == 404
    assert missing.json()["code"] == body["code"]


def test_detail_route_uses_business_date_and_does_not_swallow_preview_route() -> None:
    client = _client_for([_Spec(id=301)], fail=False)
    ok = client.get("/api/v1/kb/documents/301", headers=_auth_headers())
    assert ok.status_code == 200

    # API-029 /preview 已挂载为独立真实路由，不被 /kb/documents/{id} 吞掉；
    # 此夹具没有真实文件卷，应返回业务错误而非脚手架 501。
    preview = client.get("/api/v1/kb/documents/301/preview", headers=_auth_headers())
    assert preview.status_code == 409
    assert preview.json()["code"] == "PREVIEW_UNAVAILABLE"

    spec = app.openapi()
    detail_op = spec["paths"]["/api/v1/kb/documents/{id}"]["get"]
    assert detail_op["operationId"] == "api_api_028_document_detail"
    preview_op = spec["paths"]["/api/v1/kb/documents/{id}/preview"]["get"]
    assert preview_op["operationId"] == "api_api_029_document_preview"


def test_detail_requires_bearer_token() -> None:
    client = _client_for([_Spec(id=401)])
    response = client.get("/api/v1/kb/documents/401")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc", "01", "9223372036854775808"])
def test_detail_rejects_invalid_path_id_with_422(bad_id: str) -> None:
    client = _client_for([_Spec(id=501)])
    response = client.get(f"/api/v1/kb/documents/{bad_id}", headers=_auth_headers())
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["requestId"] == response.headers["X-Request-Id"]
    assert body["details"][0]["loc"] == ["path", "id"]


@pytest.mark.parametrize("query", ["page=2", "deptId=10", "unknown=1", "a=1&a=2"])
def test_detail_rejects_any_query_params_with_422(query: str) -> None:
    client = _client_for([_Spec(id=601)])
    response = client.get(f"/api/v1/kb/documents/601?{query}", headers=_auth_headers())
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_detail_maps_store_unavailable_to_503_without_fabricating_detail() -> None:
    client = _client_for([_Spec(id=701)], fail=True)
    response = client.get("/api/v1/kb/documents/701", headers=_auth_headers())
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "UNAVAILABLE"
    assert "policy" not in body and "title" not in body
