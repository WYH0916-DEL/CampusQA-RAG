"""API-012 / API-013 热榜与个性化推荐离线契约与编排测试。"""

from __future__ import annotations

import secrets
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.questions.repository import (
    QuestionRow,
    QuestionsRepository,
    QuestionsStoreUnavailable,
)
from app.modules.questions.router import get_questions_repository

SECRET = secrets.token_hex(32)
USER = User(id=77, username="question_user", role="user", nickname="推荐测试用户")


def _headers(secret: str = SECRET, user: User = USER) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=secret,
    )
    return {"Authorization": f"Bearer {token}"}


def _row(id: int, topic_id: int, match_count: int = 0, sort_order: int = 0) -> QuestionRow:
    return QuestionRow(
        id=id,
        question=f"公开标准问题 {id}",
        topic_id=topic_id,
        sort_order=sort_order,
        match_count=match_count,
    )


class FakeQuestionsRepository:
    def __init__(
        self,
        *,
        hot: Sequence[QuestionRow] = (),
        topics: dict[int, Sequence[QuestionRow]] | None = None,
        history: Sequence[int] = (),
        fail: bool = False,
    ) -> None:
        self.hot = list(hot)
        self.topics = topics or {}
        self.history = list(history)
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def _check(self, name: str, value: Any = None) -> None:
        self.calls.append((name, value))
        if self.fail:
            raise QuestionsStoreUnavailable("down")

    async def list_hot_candidates(self, *, limit: int) -> Sequence[QuestionRow]:
        self._check("hot", limit)
        return self.hot[:limit]

    async def list_topic_candidates(
        self, *, topic_ids: Sequence[int], limit: int
    ) -> Sequence[QuestionRow]:
        self._check("topics", (list(topic_ids), limit))
        rows: list[QuestionRow] = []
        for topic_id in topic_ids:
            rows.extend(self.topics.get(topic_id, ()))
        return rows[:limit]

    async def user_history_topics(self, *, user_id: int) -> Sequence[int]:
        self._check("history", user_id)
        return self.history


@pytest.fixture
def make_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()

    def _build(repository: FakeQuestionsRepository) -> tuple[TestClient, Any]:
        app = create_app()
        store = AsyncMock(spec=AuthStore)
        store.resolve.return_value = USER
        app.state.auth_store = store
        app.dependency_overrides[get_questions_repository] = lambda: repository
        return TestClient(app), app

    clients: list[tuple[TestClient, Any]] = []

    def _factory(repository: FakeQuestionsRepository) -> TestClient:
        client, app = _build(repository)
        clients.append((client, app))
        return client

    try:
        yield _factory
    finally:
        for _, app in clients:
            app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_hot_top10_exact_dto_without_original_questions(make_client: Any) -> None:
    hot = [_row(i, 10 + i, 12 - i if i < 4 else 0, sort_order=i) for i in range(1, 13)]
    repo = FakeQuestionsRepository(hot=hot)
    client = make_client(repo)

    response = client.get("/api/v1/questions/hot", headers=_headers())

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items"} and len(body["items"]) == 10
    assert body["items"][0] == {
        "id": "1",
        "question": "公开标准问题 1",
        "topicId": "11",
        "source": "hot",
    }
    assert [item["source"] for item in body["items"][:5]] == [
        "hot",
        "hot",
        "hot",
        "preset",
        "preset",
    ]
    assert repo.calls == [("hot", 10)]


def test_hot_empty_bank_returns_empty_items(make_client: Any) -> None:
    client = make_client(FakeQuestionsRepository())
    response = client.get("/api/v1/questions/hot", headers=_headers())
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_recommended_cold_start_uses_hot_and_preset_labels(make_client: Any) -> None:
    hot = [_row(1, 11, 3), _row(2, 12, 0)]
    repo = FakeQuestionsRepository(hot=hot, history=[])
    client = make_client(repo)

    response = client.get("/api/v1/questions/recommended", headers=_headers())

    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {"id": "1", "question": "公开标准问题 1", "topicId": "11", "source": "hot"},
        {"id": "2", "question": "公开标准问题 2", "topicId": "12", "source": "preset"},
    ]
    assert repo.calls == [("history", 77), ("hot", 10)]


def test_recommended_history_then_dedup_hot_fill_to_ten(make_client: Any) -> None:
    topic_rows = {
        20: [_row(1, 20, 4), _row(2, 20, 1)],
        30: [_row(3, 30, 5)],
    }
    hot = [
        _row(3, 30, 9),
        _row(1, 20, 8),
        *[_row(i, 40, 0, sort_order=i) for i in range(4, 14)],
    ]
    repo = FakeQuestionsRepository(hot=hot, topics=topic_rows, history=[20, 30])
    client = make_client(repo)

    response = client.get("/api/v1/questions/recommended", headers=_headers())

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 10
    assert [item["id"] for item in items] == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]
    assert [item["source"] for item in items[:3]] == ["topic", "topic", "topic"]
    assert [item["source"] for item in items[3:]] == ["preset"] * 7
    assert repo.calls == [
        ("history", 77),
        ("topics", ([20, 30], 10)),
        ("hot", 10),
    ]


def test_recommended_explicit_topic_filters_without_history_or_hot(
    make_client: Any,
) -> None:
    repo = FakeQuestionsRepository(
        hot=[_row(9, 99, 100)],
        topics={42: [_row(7, 42, 2), _row(8, 42, 0)]},
        history=[20],
    )
    client = make_client(repo)

    response = client.get("/api/v1/questions/recommended?topicId=42", headers=_headers())

    assert response.status_code == 200, response.text
    assert response.json()["items"] == [
        {"id": "7", "question": "公开标准问题 7", "topicId": "42", "source": "topic"},
        {"id": "8", "question": "公开标准问题 8", "topicId": "42", "source": "topic"},
    ]
    assert repo.calls == [("topics", ([42], 10))]


@pytest.mark.parametrize(
    ("path", "expected_calls"),
    [
        ("/api/v1/questions/recommended?topicId=9223372036854775807", None),
        ("/api/v1/questions/recommended?topicId=1", None),
    ],
)
def test_recommended_accepts_bigint_topic_id(
    make_client: Any, path: str, expected_calls: Any
) -> None:
    repo = FakeQuestionsRepository()
    client = make_client(repo)
    response = client.get(path, headers=_headers())
    assert response.status_code == 200
    assert response.json() == {"items": []}
    assert repo.calls[0][0] == "topics"


@pytest.mark.parametrize("path", ["/api/v1/questions/hot", "/api/v1/questions/recommended"])
def test_question_endpoints_require_login(make_client: Any, path: str) -> None:
    client = make_client(FakeQuestionsRepository())
    response = client.get(path)
    assert response.status_code == 401 and response.json()["code"] == "AUTH_EXPIRED"


@pytest.mark.parametrize(
    "query",
    ["x=1", "topicId=1", "x=1&x=2", "x=1&page=1"],
)
def test_hot_rejects_unknown_or_duplicate_queries(make_client: Any, query: str) -> None:
    repo = FakeQuestionsRepository(hot=[_row(1, 1)])
    client = make_client(repo)
    response = client.get(f"/api/v1/questions/hot?{query}", headers=_headers())
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert repo.calls == []


@pytest.mark.parametrize(
    "query",
    [
        "unknown=1",
        "topicId=0",
        "topicId=01",
        "topicId=abc",
        "topicId=9223372036854775808",
        "topicId=1&topicId=2",
        "topicId=1&unknown=1",
    ],
)
def test_recommended_rejects_invalid_or_duplicate_queries(
    make_client: Any, query: str
) -> None:
    repo = FakeQuestionsRepository()
    client = make_client(repo)
    response = client.get(
        f"/api/v1/questions/recommended?{query}", headers=_headers()
    )
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert repo.calls == []


def test_recommended_requires_single_bearer_header(make_client: Any) -> None:
    client = make_client(FakeQuestionsRepository())
    token = _headers()["Authorization"]
    response = client.get(
        "/api/v1/questions/recommended",
        headers=[("Authorization", token), ("Authorization", token)],
    )
    assert response.status_code == 401


@pytest.mark.parametrize("path", ["/api/v1/questions/hot", "/api/v1/questions/recommended"])
def test_question_store_unavailable_returns_503_without_fake_items(
    make_client: Any, path: str
) -> None:
    repo = FakeQuestionsRepository(fail=True)
    client = make_client(repo)
    response = client.get(path, headers=_headers())
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["code"] == "UNAVAILABLE"
    assert "items" not in body
    assert body["requestId"] == response.headers["X-Request-Id"]


def test_fake_repository_matches_protocol_shape() -> None:
    repo: QuestionsRepository = FakeQuestionsRepository()
    assert hasattr(repo, "list_hot_candidates")
