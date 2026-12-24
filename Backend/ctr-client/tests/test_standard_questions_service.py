"""API-062～064 标准问服务层离线单测：SQL 参数、审计、乐观锁和错误映射。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import pytest
from campusqa_platform.questions import normalize_question_key

from app.core.errors import AppError
from app.modules.standard_questions import service
from app.modules.standard_questions.schemas import (
    StandardQuestionCreate,
    StandardQuestionPatch,
)


class _Transaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeConnection:
    def __init__(self) -> None:
        self.fetch_rows: list[Any] = []
        self.fetchrow_rows: list[Any] = []
        self.fetchval_rows: list[Any] = []
        self.fetched: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchrow_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def transaction(self) -> _Transaction:
        return _Transaction()

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        self.fetched.append((sql, args))
        return self.fetch_rows.pop(0)

    async def fetchrow(self, sql: str, *args: Any) -> Any:
        self.fetchrow_calls.append((sql, args))
        return self.fetchrow_rows.pop(0)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.fetchval_calls.append((sql, args))
        return self.fetchval_rows.pop(0)

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        return "INSERT 0 1"


def _install_db(monkeypatch: pytest.MonkeyPatch, connection: _FakeConnection) -> list[float]:
    timeouts: list[float] = []

    @asynccontextmanager
    async def fake_db(*, timeout: float = 15.0):
        timeouts.append(timeout)
        yield connection

    monkeypatch.setattr(service, "_db", fake_db)
    return timeouts


@pytest.mark.asyncio
async def test_list_parses_filters_maps_rows_and_uses_overflow_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    conn.fetch_rows.append(
        [
            {
                "id": 5,
                "question": "如何办理缓考？",
                "topic_id": 11,
                "enabled": True,
                "revision": 2,
                "total_count": 3,
            }
        ]
    )
    page = await service.list_standard_questions(
        topic_id="11", enabled=True, page=2, page_size=5
    )
    assert page.model_dump(by_alias=True) == {
        "items": [
            {
                "id": "5",
                "question": "如何办理缓考？",
                "topicId": "11",
                "enabled": True,
                "revision": 2,
            }
        ],
        "page": 2,
        "pageSize": 5,
        "total": 3,
    }
    sql, args = conn.fetched[0]
    assert "ORDER BY sort_order ASC, id ASC" in sql
    assert args == (11, True, 5, 5)
    assert conn.fetchval_calls == []

    conn.fetch_rows.append([])
    conn.fetchval_rows.append(3)
    far = await service.list_standard_questions(
        topic_id=None, enabled=None, page=99, page_size=20
    )
    assert far.items == [] and far.total == 3
    assert conn.fetchval_calls[0][1] == (None, None)

    conn.fetch_rows.append([])
    empty = await service.list_standard_questions(
        topic_id=None, enabled=False, page=1, page_size=20
    )
    assert empty.items == [] and empty.total == 0


@pytest.mark.parametrize("template", ["abc", "0", "01", "9223372036854775808"])
async def test_list_invalid_topic_id_fails_before_database(
    monkeypatch: pytest.MonkeyPatch, template: str
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    with pytest.raises(AppError) as exc_info:
        await service.list_standard_questions(
            topic_id=template, enabled=None, page=1, page_size=20
        )
    assert exc_info.value.status_code == 422
    assert conn.fetched == []


@pytest.mark.asyncio
async def test_create_inserts_normalized_key_and_writes_audit_in_same_db_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection()
    timeouts = _install_db(monkeypatch, conn)
    conn.fetchval_rows.append(1)
    conn.fetchrow_rows.append(
        {
            "id": 12,
            "question": "如何办理缓考？",
            "topic_id": 11,
            "enabled": True,
            "revision": 1,
        }
    )

    async def direct_idempotent(**kwargs: Any) -> tuple[int, Any]:
        assert kwargs["actor_id"] == 3
        assert kwargs["path"] == "/api/v1/admin/standard-questions"
        assert kwargs["key"]
        assert kwargs["payload"] == {
            "question": "如何办理缓考？",
            "topicId": "11",
            "enabled": True,
        }
        return await kwargs["operation"]()

    monkeypatch.setattr(service, "run_idempotent", direct_idempotent)
    status, out = await service.create_standard_question(
        body=StandardQuestionCreate(
            question="  如何办理缓考？ ", topicId="11", enabled=True
        ),
        actor_id=3,
        path="/api/v1/admin/standard-questions",
        idempotency_key="00000000-0000-0000-0000-000000000001",
    )
    assert status == 201 and out.model_dump(by_alias=True)["id"] == "12"
    assert conn.fetchval_calls[0][1] == (11,)
    insert_sql, insert_args = conn.fetchrow_calls[0]
    assert "INSERT INTO public.standard_questions" in insert_sql
    assert insert_args == (
        11,
        "如何办理缓考？",
        normalize_question_key("如何办理缓考？"),
        True,
        3,
    )
    audit_sql, audit_args = conn.executed[0]
    assert "INSERT INTO public.audit_logs" in audit_sql
    assert "standard_question.create" in audit_sql
    assert audit_args[:2] == (3, 12)
    assert '"enabled": true' in audit_args[2]
    assert timeouts == [15.0]


@pytest.mark.asyncio
async def test_create_disabled_does_not_assign_reviewer_and_rejects_disabled_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    conn.fetchval_rows.extend([1, None])
    conn.fetchrow_rows.append(
        {"id": 13, "question": "公开问法", "topic_id": 11, "enabled": False, "revision": 1}
    )
    out = await service._create_standard_question(
        StandardQuestionCreate(question="公开问法", topicId="11"), actor_id=4
    )
    assert out.enabled is False
    assert conn.fetchrow_calls[0][1][-1] is None

    with pytest.raises(AppError) as exc_info:
        await service._create_standard_question(
            StandardQuestionCreate(question="未启用主题问题", topicId="99"), actor_id=4
        )
    assert exc_info.value.status_code == 422
    assert len(conn.executed) == 1  # 失败创建不写审计


@pytest.mark.asyncio
async def test_patch_enable_locks_checks_revision_updates_and_audits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    conn.fetchrow_rows.extend(
        [
            {
                "id": 5,
                "topic_id": 11,
                "question": "旧问法？",
                "normalized_key": normalize_question_key("旧问法？"),
                "enabled": False,
                "reviewed_by": None,
                "revision": 2,
            },
            {
                "id": 5,
                "question": "旧问法？",
                "topic_id": 11,
                "enabled": True,
                "revision": 3,
            },
        ]
    )
    out = await service.patch_standard_question(
        raw_id="5",
        body=StandardQuestionPatch(enabled=True),
        if_match='"2"',
        actor_id=3,
    )
    assert out.enabled is True and out.revision == 3
    assert "FOR UPDATE" in conn.fetchrow_calls[0][0]
    update_sql, update_args = conn.fetchrow_calls[1]
    assert "SET question = $2" in update_sql and "revision = revision + 1" in update_sql
    assert update_args == (5, "旧问法？", normalize_question_key("旧问法？"), 11, True, 3, 2)
    assert conn.executed[0][1][:2] == (3, 5)
    assert '"changedFields": ["enabled"]' in conn.executed[0][1][2]


@pytest.mark.parametrize(
    ("initial", "expected"),
    [
        (None, 404),
        (
            {
                "id": 5,
                "topic_id": 11,
                "question": "旧问法？",
                "normalized_key": "旧问法",
                "enabled": False,
                "reviewed_by": None,
                "revision": 3,
            },
            409,
        ),
    ],
)
@pytest.mark.asyncio
async def test_patch_missing_or_stale_revision_fails_without_write(
    monkeypatch: pytest.MonkeyPatch, initial: Any, expected: int
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    conn.fetchrow_rows.append(initial)
    with pytest.raises(AppError) as exc_info:
        await service.patch_standard_question(
            raw_id="5",
            body=StandardQuestionPatch(enabled=True),
            if_match="2",
            actor_id=3,
        )
    assert exc_info.value.status_code == expected
    assert len(conn.fetchrow_calls) == 1
    assert conn.executed == []


@pytest.mark.asyncio
async def test_patch_rejects_disabled_topic_before_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection()
    _install_db(monkeypatch, conn)
    conn.fetchrow_rows.append(
        {
            "id": 5,
            "topic_id": 11,
            "question": "旧问法？",
            "normalized_key": "旧问法",
            "enabled": False,
            "reviewed_by": None,
            "revision": 1,
        }
    )
    conn.fetchval_rows.append(None)
    with pytest.raises(AppError) as exc_info:
        await service.patch_standard_question(
            raw_id="5", body=StandardQuestionPatch(topicId="99"), if_match="1", actor_id=3
        )
    assert exc_info.value.status_code == 422
    assert len(conn.fetchrow_calls) == 1 and conn.executed == []


def test_parse_question_id_accepts_max_bigint() -> None:
    assert service.parse_question_id("9223372036854775807") == 9223372036854775807
