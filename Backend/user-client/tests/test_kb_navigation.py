"""G2-D 知识库只读接口测试：部门选项、交叉筛选与文档列表。"""

from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import dataclass, replace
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
from app.modules.knowledge.repository import DepartmentRow, DocumentRow, TopicRow
from app.modules.knowledge.router import get_knowledge_service
from app.modules.knowledge.schemas import DepartmentItem, KbDocumentPage, TopicItem
from app.modules.knowledge.service import KnowledgeService
from app.modules.knowledge.visibility import DocumentVisibilityState, is_visible

TODAY = date(2026, 12, 23)
_TEST_SECRET = secrets.token_hex(32)
_TEST_USER = User(id=1, username="kb-demo", role="user", nickname="知识库测试用户")
_TEST_JTI = uuid4()

client = TestClient(app)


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
def kb_auth_store(monkeypatch: pytest.MonkeyPatch) -> Any:
    """按 G1-C 真实认证依赖隔离登录态存储，测试令牌仍走 JWT 与 AuthStore.resolve 校验。"""

    monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
    # 模拟存储和未配置存储的用例都不应访问本机开发库。
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _TEST_USER
    app.state.auth_store = store
    try:
        yield store
    finally:
        get_settings.cache_clear()


@dataclass(frozen=True)
class FakeDepartment:
    id: int
    name: str
    sort_order: int
    enabled: bool = True


@dataclass(frozen=True)
class FakeTopic:
    id: int
    name: str
    sort_order: int
    enabled: bool = True


@dataclass(frozen=True)
class FakeVersion:
    version_no: int
    title: str
    issued_on: date | None
    status: str = "ready"
    chunk_count: int = 3
    valid_from: date | None = None
    valid_to: date | None = None


@dataclass(frozen=True)
class FakeDocument:
    id: int
    title: str
    dept_id: int
    topic_id: int
    publish_status: str
    current_version: int | None
    versions: tuple[FakeVersion, ...]
    latest_status: str = "ready"


class FakeKnowledgeRepository:
    """测试用内存仓库：严格按 visibility.is_visible 与冻结排序/分页语义实现。"""

    def __init__(
        self,
        departments: tuple[FakeDepartment, ...],
        topics: tuple[FakeTopic, ...],
        documents: tuple[FakeDocument, ...],
    ) -> None:
        self._departments = departments
        self._topics = topics
        self._documents = documents
        self.calls: list[dict[str, Any]] = []

    async def list_departments(self) -> list[DepartmentRow]:
        rows = sorted(
            (item for item in self._departments if item.enabled),
            key=lambda item: (item.sort_order, item.id),
        )
        return [
            DepartmentRow(id=item.id, name=item.name, sort_order=item.sort_order) for item in rows
        ]

    async def list_topics(self) -> list[TopicRow]:
        rows = sorted(
            (item for item in self._topics if item.enabled),
            key=lambda item: (item.sort_order, item.id),
        )
        return [TopicRow(id=item.id, name=item.name, sort_order=item.sort_order) for item in rows]

    async def list_visible_documents(
        self,
        *,
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
    ) -> tuple[list[DocumentRow], int]:
        self.calls.append(
            {
                "dept_id": dept_id,
                "topic_id": topic_id,
                "page": page,
                "page_size": page_size,
                "today": today,
            }
        )
        dept_names = {item.id: item.name for item in self._departments}
        topic_names = {item.id: item.name for item in self._topics}
        matched: list[tuple[DocumentRow, date | None]] = []
        for document in self._documents:
            version = next(
                (item for item in document.versions if item.version_no == document.current_version),
                None,
            )
            if version is None:
                continue
            state = DocumentVisibilityState(
                publish_status=document.publish_status,
                current_version=document.current_version,
                version_no=version.version_no,
                version_status=version.status,
                chunk_count=version.chunk_count,
                valid_from=version.valid_from,
                valid_to=version.valid_to,
            )
            if not is_visible(state, today=today):
                continue
            if dept_id is not None and document.dept_id != dept_id:
                continue
            if topic_id is not None and document.topic_id != topic_id:
                continue
            matched.append(
                (
                    DocumentRow(
                        id=document.id,
                        title=version.title,
                        dept_id=document.dept_id,
                        dept_name=dept_names[document.dept_id],
                        topic_id=document.topic_id,
                        topic_name=topic_names[document.topic_id],
                        version_no=version.version_no,
                    ),
                    version.issued_on,
                )
            )

        matched.sort(key=lambda pair: pair[0].id, reverse=True)
        matched.sort(
            key=lambda pair: (
                pair[1] is None,
                -(pair[1].toordinal() if pair[1] is not None else 0),
            )
        )
        total = len(matched)
        start = (page - 1) * page_size
        page_rows = [row for row, _ in matched[start : start + page_size]]
        return page_rows, total


def _doc(
    doc_id: int,
    *,
    dept_id: int = 1,
    topic_id: int = 1,
    publish_status: str = "published",
    current_version: int | None = 1,
    status: str = "ready",
    chunk_count: int = 3,
    issued_on: date | None = date(2026, 9, 1),
    valid_from: date | None = None,
    valid_to: date | None = None,
    title: str | None = None,
    versions: tuple[FakeVersion, ...] | None = None,
    latest_status: str = "ready",
) -> FakeDocument:
    version_title = title or f"校园制度文档 {doc_id}"
    version = FakeVersion(
        version_no=current_version or 1,
        title=version_title,
        issued_on=issued_on,
        status=status,
        chunk_count=chunk_count,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    return FakeDocument(
        id=doc_id,
        title=version_title,
        dept_id=dept_id,
        topic_id=topic_id,
        publish_status=publish_status,
        current_version=current_version,
        versions=versions if versions is not None else (version,),
        latest_status=latest_status,
    )


def _build_fixture() -> tuple[
    tuple[FakeDepartment, ...], tuple[FakeTopic, ...], tuple[FakeDocument, ...]
]:
    departments = (
        FakeDepartment(id=1, name="教务处", sort_order=10),
        FakeDepartment(id=2, name="学生工作部", sort_order=20),
        FakeDepartment(id=3, name="停用部门", sort_order=5, enabled=False),
        FakeDepartment(id=4, name="财务处", sort_order=10),
    )
    topics = (
        FakeTopic(id=1, name="学籍与考务", sort_order=10),
        FakeTopic(id=2, name="奖助评优", sort_order=20),
        FakeTopic(id=3, name="停用主题", sort_order=5, enabled=False),
        FakeTopic(id=4, name="图书馆", sort_order=10),
    )

    # 候选稿版本（112 的 v2）解析失败，但线上 v1 仍应可见。
    candidate_failed = FakeVersion(
        version_no=2,
        title="校园制度文档 112（候选失败稿）",
        issued_on=date(2026, 7, 1),
        status="failed",
    )
    documents = (
        # 可见：普通已发布，含有效期起点
        _doc(
            101,
            dept_id=1,
            topic_id=1,
            issued_on=date(2026, 9, 1),
            valid_from=date(2026, 1, 1),
        ),
        # 可见：有效期终点在今天之后
        _doc(102, dept_id=1, topic_id=2, issued_on=date(2026, 8, 15), valid_to=date(2026, 12, 31)),
        # 可见：最新发文，用于排序
        _doc(103, dept_id=2, topic_id=1, issued_on=date(2026, 12, 1), valid_from=date(2026, 12, 1)),
        # 不可见：草稿
        _doc(104, publish_status="draft"),
        # 不可见：当前版本处理中
        _doc(105, status="processing"),
        # 不可见：当前版本解析失败
        _doc(106, status="failed"),
        # 不可见：当前版本无知识块
        _doc(107, chunk_count=0),
        # 不可见：已停用
        _doc(108, publish_status="disabled"),
        # 不可见：已删除
        _doc(109, publish_status="deleted"),
        # 不可见：尚未生效
        _doc(110, valid_from=date(2027, 1, 1)),
        # 不可见：已过期（昨天截止）
        _doc(111, valid_to=date(2026, 12, 22)),
        # 可见：候选稿失败不屏蔽线上已发布版本
        _doc(
            112,
            dept_id=2,
            topic_id=2,
            issued_on=date(2026, 7, 1),
            versions=(_doc(112, issued_on=date(2026, 7, 1)).versions[0], candidate_failed),
            latest_status="failed",
        ),
        # 可见：生效起点恰为今天（双端包含）
        _doc(
            113,
            dept_id=1,
            topic_id=1,
            issued_on=date(2026, 6, 1),
            valid_from=TODAY,
        ),
        # 可见：失效终点恰为今天（双端包含）
        _doc(
            114,
            dept_id=2,
            topic_id=2,
            issued_on=date(2026, 5, 1),
            valid_to=TODAY,
        ),
        # 可见：字典已停用但旧文档仍可解析展示
        _doc(115, dept_id=3, topic_id=3, issued_on=date(2026, 4, 1)),
    )
    return departments, topics, documents


@pytest.fixture
def kb_repo() -> FakeKnowledgeRepository:
    departments, topics, documents = _build_fixture()
    return FakeKnowledgeRepository(departments, topics, documents)


@pytest.fixture
def kb_client(kb_repo: FakeKnowledgeRepository) -> Any:
    service = KnowledgeService(kb_repo, today_provider=lambda: TODAY)
    app.dependency_overrides[get_knowledge_service] = lambda: service
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_knowledge_service, None)


# ---------------------------------------------------------------- 鉴权与故障


def test_kb_read_endpoints_require_bearer_token() -> None:
    for path in (
        "/api/v1/kb/departments",
        "/api/v1/kb/topics",
        "/api/v1/kb/documents",
        "/api/v1/kb/documents/1",
        "/api/v1/kb/search?q=%E8%BD%AC%E4%B8%93%E4%B8%9A",
    ):
        response = client.get(path)
        assert response.status_code == 401
        assert response.json()["code"] == "AUTH_EXPIRED"
        assert response.json()["requestId"] == response.headers["X-Request-Id"]


def test_kb_read_endpoints_return_503_when_store_not_ready() -> None:
    for path in (
        "/api/v1/kb/departments",
        "/api/v1/kb/topics",
        "/api/v1/kb/documents",
        "/api/v1/kb/documents/1",
    ):
        response = client.get(path, headers=_auth_headers())
        assert response.status_code == 503
        body = response.json()
        assert body["code"] == "UNAVAILABLE"
        assert body["requestId"] == response.headers["X-Request-Id"]
        assert "items" not in body


def test_contract_registration_skips_implemented_endpoints() -> None:
    from fastapi import FastAPI

    from app.api.deps import get_current_principal
    from app.api.registry import ENDPOINTS
    from app.api.routes import register_contract_routes
    from app.modules.knowledge.router import IMPLEMENTED_USER_ENDPOINT_IDS

    assert IMPLEMENTED_USER_ENDPOINT_IDS == frozenset(
        {"API-025", "API-026", "API-027", "API-028", "API-029", "API-030", "API-031"}
    )
    probe = FastAPI()
    register_contract_routes(
        probe,
        ENDPOINTS,
        get_current_principal,
        skip_ids=IMPLEMENTED_USER_ENDPOINT_IDS,
    )
    registered = [
        route.path
        for route in probe.routes
        if getattr(route, "methods", None) and route.path.startswith("/api/v1/")
    ]
    assert len(registered) == len(ENDPOINTS) - len(IMPLEMENTED_USER_ENDPOINT_IDS)
    assert "/api/v1/kb/departments" not in registered
    assert "/api/v1/kb/documents" not in registered
    assert "/api/v1/kb/documents/{id}" not in registered
    assert "/api/v1/kb/documents/{id}/preview" not in registered
    assert "/api/v1/kb/search" not in registered
    assert "/api/v1/kb/topics" not in registered
    assert "/api/v1/kb/chunks/{id}" not in registered


# ---------------------------------------------------------------- 部门选项


def test_departments_returns_enabled_items_sorted_by_sort_order_then_id(
    kb_client: TestClient,
) -> None:
    response = kb_client.get("/api/v1/kb/departments", headers=_auth_headers())
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == ["1", "4", "2"]
    assert [item["name"] for item in body] == ["教务处", "财务处", "学生工作部"]
    assert [item["sortOrder"] for item in body] == [10, 10, 20]
    assert all(set(item) == {"id", "name", "sortOrder"} for item in body)
    assert all(isinstance(item["id"], str) for item in body)


def test_topics_returns_enabled_items_sorted_by_sort_order_then_id(
    kb_client: TestClient,
) -> None:
    response = kb_client.get("/api/v1/kb/topics", headers=_auth_headers())
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == ["1", "4", "2"]
    assert [item["name"] for item in body] == ["学籍与考务", "图书馆", "奖助评优"]
    assert [item["sortOrder"] for item in body] == [10, 10, 20]
    assert all(set(item) == {"id", "name", "sortOrder"} for item in body)
    assert all(isinstance(item["id"], str) for item in body)


def test_topics_does_not_leak_disabled_items(kb_client: TestClient) -> None:
    body = kb_client.get("/api/v1/kb/topics", headers=_auth_headers()).json()
    assert all(item["name"] != "停用主题" for item in body)


# ---------------------------------------------------------------- 文档列表可见性


def test_document_list_only_returns_currently_visible_documents(kb_client: TestClient) -> None:
    response = kb_client.get(
        "/api/v1/kb/documents?page=1&pageSize=100",
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    ids = [item["id"] for item in body["items"]]
    assert ids == ["103", "101", "102", "112", "113", "114", "115"]
    assert body["total"] == 7
    assert body["page"] == 1
    assert body["pageSize"] == 100
    # 草稿、处理中、失败、无块、停用、已删、未生效、已过期均不出现
    for hidden_id in ("104", "105", "106", "107", "108", "109", "110", "111"):
        assert hidden_id not in ids
    # 线上版本可用的同时，新候选稿失败不屏蔽；主表最新任务状态不参与过滤
    assert "112" in ids

    first = body["items"][0]
    assert set(first) == {
        "id",
        "title",
        "deptId",
        "deptName",
        "topicId",
        "topicName",
        "versionNo",
        "issuer",
        "docKind",
    }
    assert first == {
        "id": "103",
        "title": "校园制度文档 103",
        "deptId": "2",
        "deptName": "学生工作部",
        "topicId": "1",
        "topicName": "学籍与考务",
        "versionNo": 1,
        "issuer": None,
        "docKind": "policy",
    }
    assert isinstance(first["versionNo"], int)


def test_dept_and_topic_filters_intersect_regardless_of_order(kb_client: TestClient) -> None:
    forward = kb_client.get(
        "/api/v1/kb/documents?deptId=1&topicId=1",
        headers=_auth_headers(),
    )
    backward = kb_client.get(
        "/api/v1/kb/documents?topicId=1&deptId=1",
        headers=_auth_headers(),
    )
    assert forward.status_code == backward.status_code == 200
    assert forward.json() == backward.json()
    assert [item["id"] for item in forward.json()["items"]] == ["101", "113"]
    assert forward.json()["total"] == 2

    dept_only = kb_client.get("/api/v1/kb/documents?deptId=1", headers=_auth_headers())
    assert [item["id"] for item in dept_only.json()["items"]] == ["101", "102", "113"]
    assert dept_only.json()["total"] == 3

    topic_only = kb_client.get("/api/v1/kb/documents?topicId=1", headers=_auth_headers())
    assert [item["id"] for item in topic_only.json()["items"]] == ["103", "101", "113"]
    assert topic_only.json()["total"] == 3

    both_2_2 = kb_client.get(
        "/api/v1/kb/documents?deptId=2&topicId=2",
        headers=_auth_headers(),
    )
    assert [item["id"] for item in both_2_2.json()["items"]] == ["112", "114"]
    assert both_2_2.json()["total"] == 2


def test_unmatched_filter_returns_empty_page_not_404(kb_client: TestClient) -> None:
    response = kb_client.get(
        "/api/v1/kb/documents?deptId=999&topicId=1",
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    assert response.json() == {"items": [], "page": 1, "pageSize": 20, "total": 0}


def test_disabled_category_is_hidden_from_options_but_old_documents_resolve(
    kb_client: TestClient,
) -> None:
    options = kb_client.get("/api/v1/kb/departments", headers=_auth_headers()).json()
    assert "3" not in [item["id"] for item in options]

    response = kb_client.get("/api/v1/kb/documents?deptId=3", headers=_auth_headers())
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == ["115"]
    assert body["items"][0]["deptName"] == "停用部门"
    assert body["items"][0]["topicName"] == "停用主题"


# ---------------------------------------------------------------- 分页与参数校验


def test_pagination_preserves_filters_and_is_stable(kb_client: TestClient) -> None:
    pages: list[dict[str, Any]] = []
    for page in (1, 2, 3):
        response = kb_client.get(
            f"/api/v1/kb/documents?deptId=1&page={page}&pageSize=2",
            headers=_auth_headers(),
        )
        assert response.status_code == 200
        pages.append(response.json())

    assert [item["id"] for item in pages[0]["items"]] == ["101", "102"]
    assert [item["id"] for item in pages[1]["items"]] == ["113"]
    assert pages[2]["items"] == []
    assert [page["total"] for page in pages] == [3, 3, 3]
    assert all(page["pageSize"] == 2 for page in pages)
    assert all(page["page"] == index + 1 for index, page in enumerate(pages))

    combined = [item["id"] for page in pages for item in page["items"]]
    assert combined == ["101", "102", "113"]
    assert len(combined) == len(set(combined))


@pytest.mark.parametrize(
    "query",
    [
        "deptId=0",
        "deptId=abc",
        "deptId=01",
        "deptId=",
        "deptId=9223372036854775808",
        "topicId=-1",
        "topicId=9223372036854775808",
        "page=0",
        "page=abc",
        "pageSize=0",
        "pageSize=101",
        "pageSize=abc",
        "q=缓考",
        "status=published",
        "department=教务处",
        "deptId=1&deptId=2",
    ],
)
def test_invalid_or_unexpected_query_parameters_return_422(
    kb_client: TestClient, query: str
) -> None:
    response = kb_client.get(f"/api/v1/kb/documents?{query}", headers=_auth_headers())
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["requestId"] == response.headers["X-Request-Id"]


@pytest.mark.parametrize("query", ["foo=1", "deptId=1", "topicId=2", "page=1", "foo=1&foo=2"])
def test_departments_rejects_unknown_and_duplicate_query_parameters(
    kb_client: TestClient, query: str
) -> None:
    response = kb_client.get(f"/api/v1/kb/departments?{query}", headers=_auth_headers())
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["requestId"] == response.headers["X-Request-Id"]
    expected_name = "foo" if query.startswith("foo") else query.split("=")[0]
    assert any(detail["loc"] == ["query", expected_name] for detail in body["details"])


@pytest.mark.parametrize("query", ["foo=1", "topicId=1", "page=1", "foo=1&foo=2"])
def test_topics_rejects_unknown_and_duplicate_query_parameters(
    kb_client: TestClient, query: str
) -> None:
    response = kb_client.get(f"/api/v1/kb/topics?{query}", headers=_auth_headers())
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["requestId"] == response.headers["X-Request-Id"]
    expected_name = "foo" if query.startswith("foo") else query.split("=")[0]
    assert any(detail["loc"] == ["query", expected_name] for detail in body["details"])


def test_document_query_uses_beijing_business_date(kb_client: TestClient, kb_repo: Any) -> None:
    response = kb_client.get("/api/v1/kb/documents", headers=_auth_headers())
    assert response.status_code == 200
    assert kb_repo.calls[-1]["today"] == TODAY


# ---------------------------------------------------------------- 可见性纯函数与 DTO


def test_visibility_rule_boundaries() -> None:
    base = DocumentVisibilityState(
        publish_status="published",
        current_version=2,
        version_no=2,
        version_status="ready",
        chunk_count=4,
    )
    assert is_visible(base, today=TODAY)
    assert is_visible(replace(base, valid_from=TODAY), today=TODAY)
    assert not is_visible(replace(base, valid_from=date(2026, 12, 24)), today=TODAY)
    assert is_visible(replace(base, valid_to=TODAY), today=TODAY)
    assert not is_visible(replace(base, valid_to=date(2026, 12, 22)), today=TODAY)
    assert is_visible(replace(base, valid_from=TODAY, valid_to=TODAY), today=TODAY)

    for publish_status in ("draft", "disabled", "deleted"):
        assert not is_visible(replace(base, publish_status=publish_status), today=TODAY)
    assert not is_visible(replace(base, current_version=None), today=TODAY)
    assert not is_visible(replace(base, current_version=1), today=TODAY)
    assert not is_visible(replace(base, version_status="processing"), today=TODAY)
    assert not is_visible(replace(base, version_status="failed"), today=TODAY)
    assert not is_visible(replace(base, chunk_count=0), today=TODAY)


def test_department_service_returns_bare_items_in_order() -> None:
    departments, topics, documents = _build_fixture()
    repo = FakeKnowledgeRepository(departments, topics, documents)
    service = KnowledgeService(repo, today_provider=lambda: TODAY)
    result = asyncio.run(service.list_departments())
    payload = [item.model_dump(by_alias=True) for item in result]
    assert payload == [
        {"id": "1", "name": "教务处", "sortOrder": 10},
        {"id": "4", "name": "财务处", "sortOrder": 10},
        {"id": "2", "name": "学生工作部", "sortOrder": 20},
    ]


def test_topic_service_returns_bare_items_in_order() -> None:
    departments, topics, documents = _build_fixture()
    repo = FakeKnowledgeRepository(departments, topics, documents)
    service = KnowledgeService(repo, today_provider=lambda: TODAY)
    result = asyncio.run(service.list_topics())
    payload = [item.model_dump(by_alias=True) for item in result]
    assert payload == [
        {"id": "1", "name": "学籍与考务", "sortOrder": 10},
        {"id": "4", "name": "图书馆", "sortOrder": 10},
        {"id": "2", "name": "奖助评优", "sortOrder": 20},
    ]
    assert all(isinstance(item, TopicItem) for item in result)


def test_kb_document_page_accepts_empty_items() -> None:
    page = KbDocumentPage(items=[], page=1, page_size=20, total=0)
    assert page.model_dump(by_alias=True) == {
        "items": [],
        "page": 1,
        "pageSize": 20,
        "total": 0,
    }


def test_implemented_operation_ids_stay_compatible_with_contract() -> None:
    spec = app.openapi()
    assert spec["paths"]["/api/v1/kb/departments"]["get"]["operationId"] == (
        "api_api_025_departments"
    )
    assert spec["paths"]["/api/v1/kb/documents"]["get"]["operationId"] == "api_api_027_documents"
    assert spec["paths"]["/api/v1/kb/topics"]["get"]["operationId"] == "api_api_026_topics"


MOCK_DIR = Path(__file__).resolve().parents[3] / "docs" / "mock"


def test_mock_departments_matches_department_dto_schema() -> None:
    raw = json.loads((MOCK_DIR / "kb-departments.json").read_text(encoding="utf-8"))
    assert isinstance(raw, list) and raw, "部门样例应为非空裸数组"
    models = [DepartmentItem.model_validate(item) for item in raw]
    dumped = [m.model_dump(by_alias=True) for m in models]
    assert dumped == raw
    for item in raw:
        assert set(item) == {"id", "name", "sortOrder"}
        assert isinstance(item["id"], str) and item["id"].isdigit()


def test_mock_documents_matches_kb_document_page_dto_schema() -> None:
    raw = json.loads((MOCK_DIR / "kb-documents.json").read_text(encoding="utf-8"))
    page = KbDocumentPage.model_validate(raw)
    assert page.model_dump(by_alias=True) == raw
    assert page.total == len(page.items)
