"""API-031 知识库全文检索离线契约、权限过滤、片段高亮与仓储 SQL 测试。"""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, timedelta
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
    KnowledgeStoreUnavailable,
    PostgresKnowledgeRepository,
    SearchChunkRow,
)
from app.modules.knowledge.router import get_knowledge_service
from app.modules.knowledge.search import (
    SearchQueryError,
    build_snippet,
    clean_query,
    query_tokens,
)
from app.modules.knowledge.service import KnowledgeService

TODAY = date(2026, 12, 24)
SECRET = secrets.token_hex(32)
USER = User(id=1, username="search-user", role="user", nickname="搜索测试用户")


def _headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=USER,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


class FakeSearchRepository:
    def __init__(
        self,
        rows: list[SearchChunkRow] | None = None,
        *,
        total: int | None = None,
        fail: bool = False,
    ) -> None:
        self.rows = rows or []
        self.total = len(self.rows) if total is None else total
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def search_visible_chunks(
        self,
        *,
        tokens: tuple[str, ...],
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
        max_results: int,
    ) -> tuple[list[SearchChunkRow], int]:
        self.calls.append(
            {
                "tokens": tokens,
                "dept_id": dept_id,
                "topic_id": topic_id,
                "page": page,
                "page_size": page_size,
                "today": today,
                "max_results": max_results,
            }
        )
        if self.fail:
            raise KnowledgeStoreUnavailable("down")
        return self.rows, min(self.total, max_results)


def _client(repo: FakeSearchRepository) -> TestClient:
    service = KnowledgeService(repo, today_provider=lambda: TODAY)
    app.dependency_overrides[get_knowledge_service] = lambda: service
    return TestClient(app)


@pytest.fixture(autouse=True)
def search_auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()
    original_store = getattr(app.state, "auth_store", None)
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = USER
    app.state.auth_store = store
    try:
        yield store
    finally:
        app.dependency_overrides.pop(get_knowledge_service, None)
        if original_store is not None:
            app.state.auth_store = original_store
        get_settings.cache_clear()


def _row(
    *,
    chunk_id: int = 81,
    document_id: int = 7,
    title: str = "本科生学籍管理办法",
    section: str = "第三章 转专业",
    page_no: int | None = 2,
    page_end: int | None = 3,
    content: str = "本科生申请转专业须在每学期第 8 周前向学院提交申请。",
) -> SearchChunkRow:
    return SearchChunkRow(
        chunk_id=chunk_id,
        document_id=document_id,
        title=title,
        section=section,
        page_no=page_no,
        page_end=page_end,
        content=content,
    )


def test_search_openapi_mounts_without_501_and_requires_auth() -> None:
    spec = app.openapi()
    op = spec["paths"]["/api/v1/kb/search"]["get"]
    assert op["operationId"] == "api_api_031_kb_search"
    assert "501" not in op["responses"]
    for code in ("200", "401", "422", "503"):
        assert code in op["responses"]
    response = TestClient(app).get("/api/v1/kb/search?q=转专业")
    assert response.status_code == 401 and response.json()["code"] == "AUTH_EXPIRED"


@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "?q=",
        "?q=%20%20",
        "?q=a",
        "?q=%20a%20",
        "?q=" + "%E8%BD%AC" * 101,
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&q=%E7%94%B3%E8%AF%B7",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&foo=bar",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&deptId=abc",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&topicId=0",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&page=0",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&pageSize=0",
        "?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&pageSize=21",
    ],
)
def test_search_rejects_invalid_or_unexpected_query(suffix: str) -> None:
    repo = FakeSearchRepository()
    client = _client(repo)
    try:
        response = client.get(f"/api/v1/kb/search{suffix}", headers=_headers())
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert repo.calls == []
    finally:
        client.close()


def test_search_returns_contract_fields_highlights_and_filters() -> None:
    repo = FakeSearchRepository([_row()], total=1)
    client = _client(repo)
    try:
        response = client.get(
            "/api/v1/kb/search?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&deptId=10&topicId=20",
            headers=_headers(),
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["page"] == 1 and body["pageSize"] == 20 and body["total"] == 1
        item = body["items"][0]
        assert set(item) == {
            "documentId",
            "title",
            "chunkId",
            "section",
            "pageStart",
            "pageEnd",
            "snippet",
            "highlights",
            "docKind",
        }
        assert item["documentId"] == "7" and item["chunkId"] == "81"
        assert item["section"] == "第三章 转专业"
        assert (item["pageStart"], item["pageEnd"]) == (2, 3)
        assert "转专业" in item["snippet"]
        start, end = item["highlights"][0]
        assert "".join(item["snippet"])[start:end] == "转专业"
        call = repo.calls[0]
        assert call["tokens"] == ("转专", "专业")
        assert call["dept_id"] == 10 and call["topic_id"] == 20
        assert call["today"] == TODAY and call["max_results"] == 20
    finally:
        client.close()


def test_search_highlights_are_codepoint_indexes_and_never_html() -> None:
    content = '<script>alert("转专业")</script><style>p{color:red}</style>😀转专业申请说明'
    repo = FakeSearchRepository([_row(content=content)])
    client = _client(repo)
    try:
        response = client.get("/api/v1/kb/search?q=%E8%BD%AC%E4%B8%93%E4%B8%9A", headers=_headers())
        assert response.status_code == 200
        item = response.json()["items"][0]
        snippet = item["snippet"]
        assert "<script>" in snippet and "<style>" in snippet
        assert "<mark" not in snippet and "&lt;" not in snippet
        for start, end in item["highlights"]:
            assert "".join(list(snippet)[start:end]) == "转专业"
        emoji_index = snippet.index("😀")
        assert any(start == emoji_index + 1 for start, _ in item["highlights"])
    finally:
        client.close()


def test_search_pagination_passes_page_and_caps_total_at_20() -> None:
    repo = FakeSearchRepository([_row(chunk_id=81)], total=35)
    client = _client(repo)
    try:
        response = client.get(
            "/api/v1/kb/search?q=%E8%BD%AC%E4%B8%93%E4%B8%9A&page=2&pageSize=5",
            headers=_headers(),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["page"] == 2 and body["pageSize"] == 5 and body["total"] == 20
        assert repo.calls[0]["page"] == 2 and repo.calls[0]["page_size"] == 5
    finally:
        client.close()


def test_search_query_without_safe_tokens_returns_empty_without_store_call() -> None:
    repo = FakeSearchRepository([_row()], total=1)
    client = _client(repo)
    try:
        response = client.get("/api/v1/kb/search?q=%3F%3F", headers=_headers())
        assert response.status_code == 200
        assert response.json() == {"items": [], "page": 1, "pageSize": 20, "total": 0}
        assert repo.calls == []
    finally:
        client.close()


def test_search_store_unavailable_returns_503_without_leaking_detail() -> None:
    repo = FakeSearchRepository(fail=True)
    client = _client(repo)
    try:
        response = client.get("/api/v1/kb/search?q=%E8%BD%AC%E4%B8%93%E4%B8%9A", headers=_headers())
        assert response.status_code == 503
        assert response.json()["code"] == "UNAVAILABLE"
        assert "down" not in response.text
    finally:
        client.close()


def test_clean_query_and_tokens_contract() -> None:
    assert clean_query("  转专业  申请  ") == "转专业 申请"
    for bad in ("", " ", "转", "a", "x" * 101, "转\x00专业", "\ud800转专业"):
        with pytest.raises(SearchQueryError):
            clean_query(bad)
    assert query_tokens("转专业 转专业 ABC abc") == ("转专", "专业", "abc")
    assert query_tokens("?? ??") == ()


def test_snippet_handles_case_fallback_truncation_and_no_match() -> None:
    ascii_snippet = build_snippet(
        "X" * 300 + "Need Scholarship here " + "Y" * 300, "scholarship", ("scholarship",)
    )
    assert "…" in ascii_snippet.snippet
    assert len(ascii_snippet.snippet) <= 222
    start, end = ascii_snippet.highlights[0]
    assert ascii_snippet.snippet[start:end] == "Scholarship"
    assert build_snippet("没有任何命中词", "转专业", ("转专", "专业")) == type(ascii_snippet)(
        "没有任何命中词", ()
    )


class _FakeTransaction:
    async def __aenter__(self) -> _FakeTransaction:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class _FakeConnection:
    def __init__(self, *, total: int = 35, rows: list[dict[str, Any]] | None = None) -> None:
        self.total = total
        self.rows = rows or []
        self.queries: list[tuple[str, str, tuple[Any, ...]]] = []
        self.tx_kwargs: dict[str, Any] = {}
        self.closed = False

    def transaction(self, **kwargs: Any) -> _FakeTransaction:
        self.tx_kwargs = kwargs
        return _FakeTransaction()

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.queries.append(("val", sql, args))
        return self.total

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.queries.append(("rows", sql, args))
        return self.rows

    async def close(self) -> None:
        self.closed = True


def test_postgres_search_sql_filters_visibility_and_maps_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeConnection(
        total=35,
        rows=[
            {
                "chunk_id": 81,
                "document_id": 7,
                "title": "本科生学籍管理办法",
                "section": "第三章 转专业",
                "page_no": None,
                "page_end": None,
                "content": "转专业申请说明",
                "rank": 0.5,
            }
        ],
    )
    repo = PostgresKnowledgeRepository(
        "postgresql://campusqa_app:pw@127.0.0.1:5432/test_campusqa_search"
    )
    monkeypatch.setattr(repo, "_connect", AsyncMock(return_value=connection))
    import asyncio

    rows, total = asyncio.run(
        repo.search_visible_chunks(
            tokens=("转专", "专业"),
            dept_id=10,
            topic_id=None,
            page=2,
            page_size=5,
            today=TODAY,
            max_results=20,
        )
    )
    assert total == 20
    assert len(rows) == 1
    row = rows[0]
    assert (row.chunk_id, row.document_id, row.page_no, row.page_end) == (81, 7, None, None)
    assert connection.tx_kwargs == {"isolation": "repeatable_read", "readonly": True}
    assert connection.closed
    assert [kind for kind, _, _ in connection.queries] == ["val", "rows"]
    count_sql = connection.queries[0][1]
    rows_sql = connection.queries[1][1]
    for sql in (count_sql, rows_sql):
        assert "d.publish_status = 'published'" in sql
        assert "d.current_version IS NOT NULL" in sql
        assert "v.status = 'ready'" in sql
        assert "c.version_no = v.version_no" in sql
        assert "c.is_deleted = false" in sql
        assert "valid_from <= $2::date" in sql
        assert "valid_to >= $2::date" in sql
        assert "d.dept_id = $3::bigint" in sql
        assert "d.topic_id = $4::bigint" in sql
        assert "c.search_vector @@ q.query" in sql
    assert connection.queries[0][2] == ("('转专' <-> '专业')", TODAY, 10, None)
    assert connection.queries[1][2] == ("('转专' <-> '专业')", TODAY, 10, None, 5, 5)
    assert "CASE WHEN doc_rn <= 3 THEN 0 ELSE 1 END" in rows_sql
    assert "ROW_NUMBER() OVER" in rows_sql


def test_postgres_search_beyond_result_cap_returns_empty_without_row_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _FakeConnection(total=100)
    repo = PostgresKnowledgeRepository(
        "postgresql://campusqa_app:pw@127.0.0.1:5432/test_campusqa_search"
    )
    monkeypatch.setattr(repo, "_connect", AsyncMock(return_value=connection))
    import asyncio

    rows, total = asyncio.run(
        repo.search_visible_chunks(
            tokens=("转专",),
            dept_id=None,
            topic_id=None,
            page=5,
            page_size=5,
            today=TODAY,
            max_results=20,
        )
    )
    assert rows == [] and total == 20
    assert [kind for kind, _, _ in connection.queries] == ["val"]
    assert connection.closed
