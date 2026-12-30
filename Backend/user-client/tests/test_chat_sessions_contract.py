"""API-005～009 无数据库纯契约、DTO、工具函数与服务分支单元测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from pydantic_core import PydanticSerializationError
from starlette.requests import Request

from app.api.deps import get_current_principal
from app.api.registry import ENDPOINTS
from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Principal
from app.main import create_app
from app.modules.chat import idempotency, repository
from app.modules.chat.router import CHAT_SESSION_ENDPOINT_IDS
from app.modules.chat.schemas import (
    ChatMessageOut,
    ChatMessagePage,
    CitationOut,
    SessionCreate,
    SessionOut,
    SessionPage,
    SessionUpdate,
)
from app.modules.chat.service import (
    ChatService,
    get_chat_service,
    message_out_from_row,
    parse_if_match,
    parse_session_id,
)
from app.schemas.common import MAX_BIGINT

NOW = datetime(2026, 12, 24, 2, 1, 0, tzinfo=UTC)
SESSION_ROW: dict[str, Any] = {
    "id": 101,
    "title": "新会话",
    "is_pinned": False,
    "revision": 1,
    "created_at": NOW,
    "updated_at": NOW,
}


def _make_request(headers: list[tuple[str, str]] | None = None, query: str = "") -> Request:
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/chat/sessions",
            "raw_path": b"/api/v1/chat/sessions",
            "query_string": query.encode("latin-1"),
            "root_path": "",
            "headers": [
                (key.lower().encode("latin-1"), value.encode("latin-1"))
                for key, value in (headers or [])
            ],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }
    )


def _patch_fake_db(
    monkeypatch: pytest.MonkeyPatch,
    conn: object | None = None,
    captured: list[tuple[str, bool]] | None = None,
) -> None:
    @asynccontextmanager
    async def fake_db(
        settings: Settings,
        *,
        isolation: str = "read committed",
        readonly: bool = False,
    ) -> AsyncIterator[object]:
        if captured is not None:
            captured.append((isolation, readonly))
        yield conn if conn is not None else object()

    monkeypatch.setattr(repository, "_chat_db", fake_db)


def _citation_fixture() -> CitationOut:
    return CitationOut(
        rank=1,
        citation_id="5001",
        document_id="77",
        chunk_id="9001",
        version_no=1,
        doc_title="学籍管理办法",
        section="第三章 缓考",
        page=3,
        page_end=None,
        score=None,
        excerpt="因故不能参加考试者可申请缓考。",
    )


def test_openapi_keeps_31_operations_and_fixed_chat_operation_ids() -> None:
    spec = create_app().openapi()
    operations = [
        (path, method, op)
        for path, item in spec["paths"].items()
        for method, op in item.items()
        if method in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(operations) == 31
    assert len({op["operationId"] for _, _, op in operations}) == 31

    by_id = {op["operationId"]: (path, method) for path, method, op in operations}
    expected = {
        "api_api_005_list_sessions": ("/api/v1/chat/sessions", "get"),
        "api_api_006_create_session": ("/api/v1/chat/sessions", "post"),
        "api_api_007_update_session": ("/api/v1/chat/sessions/{id}", "patch"),
        "api_api_008_delete_session": ("/api/v1/chat/sessions/{id}", "delete"),
        "api_api_009_list_messages": ("/api/v1/chat/sessions/{id}/messages", "get"),
    }
    for operation_id, target in expected.items():
        assert by_id[operation_id] == target

    actual_pairs = {(row["method"].lower(), f"/api/v1{row['path']}") for row in ENDPOINTS}
    assert {(m, p) for p, m, _ in operations} == actual_pairs
    assert CHAT_SESSION_ENDPOINT_IDS == {
        "API-005",
        "API-006",
        "API-007",
        "API-008",
        "API-009",
    }
    assert ("get", "/api/v1/chat/sessions/{id}") not in actual_pairs
    assert by_id["api_api_010_messages"] == (
        "/api/v1/chat/sessions/{id}/messages",
        "post",
    )
    assert by_id["api_api_011_cancel"] == (
        "/api/v1/chat/sessions/{id}/cancel",
        "post",
    )


def test_api_011_mounted_and_scaffold_501_semantics_preserved() -> None:
    # API-011 已实现并从 skip_ids 移除，其余未实现契约保持 501。
    # 动态从 OpenAPI 挑选仍声明 501 响应的静态 GET 路径，避免其他接口
    # （如 /profile）挂载真实实现后硬编码路径失效。
    from app.modules.chat.ask_schemas import CancelTurnResponse
    from app.modules.chat.ask_service import get_chat_ask_service

    app = create_app()
    spec = app.openapi()
    cancel_op = spec["paths"]["/api/v1/chat/sessions/{id}/cancel"]["post"]
    assert "501" not in cancel_op["responses"]

    scaffold_static = sorted(
        (method, path)
        for path, item in spec["paths"].items()
        if "{" not in path
        for method, operation in item.items()
        if method in {"get", "post", "put", "patch", "delete"}
        and "501" in operation.get("responses", {})
    )
    # 主干合入 API-030/031 后用户端静态脚手架 501 已全部清零；
    # scaffold_static 非空时仍验证占位 501 语义。

    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject="42", role="user", jti=str(uuid4()), exp=9999999999
    )
    stub = SimpleNamespace(
        cancel_turn=AsyncMock(return_value=CancelTurnResponse(message_id="93", status="cancelled"))
    )
    app.dependency_overrides[get_chat_ask_service] = lambda: stub
    with TestClient(app) as client:
        cancel = client.post(
            "/api/v1/chat/sessions/1/cancel",
            json={"clientRequestId": "k"},
        )
        scaffold = None
        if scaffold_static:
            scaffold_method, scaffold_path = scaffold_static[0]
            scaffold = client.request(scaffold_method.upper(), scaffold_path)
    assert cancel.status_code == 200
    assert cancel.json() == {"messageId": "93", "status": "cancelled"}
    assert cancel.headers["Cache-Control"] == "no-store"
    if scaffold is not None:
        assert scaffold.status_code == 501 and scaffold.json()["code"] == "NOT_IMPLEMENTED"


class SimpleStubAskService:
    async def register_turn(self, **kwargs: Any) -> Any:
        raise AssertionError("not expected in this test")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": None},
        {"title": "学"},
        {"title": "缓" * 80},
        {"title": "😀" * 80},
    ],
)
def test_session_create_accepts_valid_titles(payload: dict[str, Any]) -> None:
    dto = SessionCreate.model_validate(payload)
    if dto.title is not None:
        assert dto.title == dto.title.strip()


@pytest.mark.parametrize(
    "payload",
    [
        {"title": ""},
        {"title": "   "},
        {"title": "\t\n"},
        {"title": "长" * 81},
        {"userId": "1"},
        {"isPinned": False},
        {"isDeleted": False},
        {"revision": 1},
        {"title": 123},
    ],
)
def test_session_create_rejects_invalid_titles_and_extra_fields(
    payload: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        SessionCreate.model_validate(payload)


def test_session_create_strips_title_whitespace() -> None:
    assert SessionCreate.model_validate({"title": "  奖学金政策  "}).title == "奖学金政策"


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "改名", "isPinned": True},
        {"title": "改名"},
        {"isPinned": False},
        {"title": "😀"},
    ],
)
def test_session_update_accepts_valid_partial_bodies(
    payload: dict[str, Any],
) -> None:
    dto = SessionUpdate.model_validate(payload)
    assert dto.model_fields_set


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": None},
        {"isPinned": None},
        {"title": "", "isPinned": True},
        {"title": "   "},
        {"title": "题" * 81},
        {"isPinned": "true"},
        {"isPinned": "false"},
        {"isPinned": 1},
        {"isPinned": 0},
        {"userId": "99"},
        {"isDeleted": True},
        {"revision": 2},
    ],
)
def test_session_update_rejects_null_bool_coercion_and_extras(
    payload: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        SessionUpdate.model_validate(payload)


def test_session_update_field_names_and_id_timestamp_formats() -> None:
    dto = SessionUpdate.model_validate({"isPinned": True})
    assert "is_pinned" in dto.model_fields_set

    base = {**SESSION_ROW, "id": "101"}
    with pytest.raises(ValidationError):
        SessionOut.model_validate({**base, "id": "0"})
    with pytest.raises(ValidationError):
        SessionOut.model_validate({**base, "id": str(MAX_BIGINT + 1)})
    with pytest.raises(ValidationError):
        SessionOut.model_validate({**base, "id": "9223372036854775808"})

    aware = SessionOut.model_validate(
        {**base, "id": str(MAX_BIGINT), "updated_at": NOW}
    ).model_dump(mode="json", by_alias=True)
    assert aware["id"] == str(MAX_BIGINT)
    assert aware["createdAt"] == "2026-12-24T10:01:00+08:00"
    assert aware["isPinned"] is False

    beijing = NOW.astimezone(timezone(timedelta(hours=8)))
    out = SessionOut.model_validate({**base, "updated_at": beijing})
    assert out.model_dump(mode="json", by_alias=True)["updatedAt"].endswith("+08:00")

    naive_out = SessionOut.model_validate({**base, "created_at": datetime(2026, 12, 24, 10, 1, 0)})
    with pytest.raises(PydanticSerializationError):
        naive_out.model_dump(mode="json")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("100%", "100\\%"),
        ("a_b", "a\\_b"),
        ("反\\斜杠", "反\\\\斜杠"),
        ("50%_\\", "50\\%\\_\\\\"),
        ("普通词", "普通词"),
    ],
)
def test_escape_like_literals(raw: str, expected: str) -> None:
    assert repository.escape_like(raw) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("3", 3),
        ('"3"', 3),
        ('  "42"  ', 42),
        ("2147483647", 2147483647),
    ],
)
def test_parse_if_match_valid(value: str, expected: int) -> None:
    assert parse_if_match(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "0",
        '"0"',
        "01",
        "-1",
        "1.0",
        "abc",
        '"3',
        '3"',
        '" 3 "',
        "2147483648",
        str(2**40),
        "１２",
    ],
)
def test_parse_if_match_invalid_returns_400(value: str | None) -> None:
    with pytest.raises(AppError) as exc_info:
        parse_if_match(value)
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "BAD_REQUEST"


@pytest.mark.parametrize(
    "raw_id", ["abc", "0", "01", "-3", " 3 ", "9223372036854775808", "1e3", ""]
)
def test_parse_session_id_invalid_returns_404(raw_id: str) -> None:
    with pytest.raises(AppError) as exc_info:
        parse_session_id(raw_id)
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "NOT_FOUND"


def test_parse_session_id_valid_and_max_bigint() -> None:
    assert parse_session_id("1") == 1
    assert parse_session_id(str(MAX_BIGINT)) == MAX_BIGINT


def test_parse_idempotency_key_normalizes_and_rejects_bad_headers() -> None:
    raw_uuid = str(uuid4())
    key = idempotency.parse_idempotency_key(_make_request([("Idempotency-Key", raw_uuid.upper())]))
    assert key == raw_uuid

    for bad_headers in (
        [],
        [("Idempotency-Key", "   ")],
        [("Idempotency-Key", "not-a-uuid")],
        [("Idempotency-Key", raw_uuid), ("Idempotency-Key", raw_uuid)],
    ):
        with pytest.raises(AppError) as exc_info:
            idempotency.parse_idempotency_key(_make_request(bad_headers))
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "BAD_REQUEST"


def test_request_hash_scope_and_stability() -> None:
    assert idempotency.SCOPE_PATH == "/api/v1/chat/sessions"
    assert idempotency.SCOPE_METHOD == "POST"
    assert idempotency.compute_request_hash("新会话") == idempotency.compute_request_hash("新会话")
    assert idempotency.compute_request_hash("甲") != idempotency.compute_request_hash("乙")
    assert len(idempotency.compute_request_hash("甲")) == 64


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("第一行\n\t  第二行", "第一行 第二行"),
        ("  \n\r\t  ", "新会话"),
        ("\x00\x01\x07\x1f", "新会话"),
        ("你好\x00世界", "你好世界"),
        ("联系电话13800138000咨询", "联系电话[手机号]咨询"),
        ("身份证11010519491231002X备用", "身份证[证件号]备用"),
        ("身份证11010519491231002x", "身份证[证件号]"),
        ("", "新会话"),
        ("a" * 20, "a" * 20),
        ("a" * 21, "a" * 20 + "…"),
        ("😀" * 25, "😀" * 20 + "…"),
    ],
)
def test_make_auto_title_rules(raw: str, expected: str) -> None:
    result = repository.make_auto_title(raw)
    assert result == expected
    assert result == result.strip()


def test_internal_turn_helpers_sql_shape() -> None:
    # 供 API-010/011 复用的内部 SQL 不写 updated_at（由触发器刷新）。
    update_set = repository.UPDATE_SESSION_SQL.split("SET")[1].split("WHERE")[0]
    assert "updated_at" not in update_set
    assert "updated_at" not in repository.SOFT_DELETE_SESSION_SQL
    assert "title = $3 THEN $2" in repository.TOUCH_SESSION_FOR_TURN_SQL
    assert "FOR UPDATE" in repository.LOCK_OWNED_SESSION_SQL
    assert "statement_timestamp()" in repository.SOFT_DELETE_SESSION_SQL
    assert "public.chat_sessions" in repository.INSERT_SESSION_SQL
    assert "audit_logs" not in repository.SOFT_DELETE_SESSION_SQL


async def test_list_sessions_keyword_validation_and_snapshot(monkeypatch) -> None:
    captured: list[tuple[str, bool]] = []
    _patch_fake_db(monkeypatch, captured=captured)
    seen: dict[str, Any] = {}

    async def fake_list(
        conn: object, *, user_id: int, keyword: str | None, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        seen.update(user_id=user_id, keyword=keyword, limit=limit, offset=offset)
        return [SESSION_ROW], 1

    monkeypatch.setattr(repository, "list_sessions_page", fake_list)
    service = ChatService(Settings())

    for bad in ("   ", "词" * 81):
        with pytest.raises(AppError) as exc_info:
            await service.list_sessions(user_id=7, keyword=bad, page=1, page_size=20)
        assert exc_info.value.status_code == 422
        assert exc_info.value.code == "VALIDATION_ERROR"

    page = await service.list_sessions(user_id=7, keyword="  缓考  ", page=2, page_size=10)
    assert seen == {"user_id": 7, "keyword": "缓考", "limit": 10, "offset": 10}
    assert captured[-1] == ("repeatable read", True)
    assert page.total == 1 and page.page == 2 and page.page_size == 10
    assert page.items[0].id == "101"


async def test_update_session_service_branches(monkeypatch) -> None:
    _patch_fake_db(monkeypatch)
    service = ChatService(Settings())
    monkeypatch.setattr(repository, "lock_owned_session", AsyncMock(return_value=None))
    monkeypatch.setattr(repository, "update_session", AsyncMock())

    with pytest.raises(AppError) as exc_info:
        await service.update_session(
            user_id=8,
            session_id=101,
            if_match=1,
            data=SessionUpdate.model_validate({"title": "新标题"}),
        )
    assert exc_info.value.status_code == 404 and exc_info.value.code == "NOT_FOUND"
    repository.update_session.assert_not_called()

    monkeypatch.setattr(repository, "lock_owned_session", AsyncMock(return_value=dict(SESSION_ROW)))
    with pytest.raises(AppError) as conflict:
        await service.update_session(
            user_id=8,
            session_id=101,
            if_match=2,
            data=SessionUpdate.model_validate({"title": "新标题"}),
        )
    assert conflict.value.status_code == 409
    assert conflict.value.code == "REVISION_CONFLICT"
    assert conflict.value.details == {"currentRevision": 1}
    repository.update_session.assert_not_called()

    updated_row = {**SESSION_ROW, "title": "新标题", "is_pinned": True, "revision": 2}
    monkeypatch.setattr(repository, "update_session", AsyncMock(return_value=updated_row))
    result = await service.update_session(
        user_id=8,
        session_id=101,
        if_match=1,
        data=SessionUpdate.model_validate({"title": " 新标题 ", "isPinned": True}),
    )
    assert result.title == "新标题" and result.revision == 2 and result.is_pinned is True
    assert repository.update_session.await_args.kwargs["has_title"] is True
    assert repository.update_session.await_args.kwargs["has_is_pinned"] is True


async def test_delete_session_service_busy_and_soft_delete(monkeypatch) -> None:
    _patch_fake_db(monkeypatch)
    service = ChatService(Settings())
    monkeypatch.setattr(repository, "lock_owned_session", AsyncMock(return_value=dict(SESSION_ROW)))
    monkeypatch.setattr(repository, "soft_delete_session", AsyncMock())
    busy_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(repository, "has_streaming_message", busy_mock)

    with pytest.raises(AppError) as busy:
        await service.delete_session(user_id=8, session_id=101, if_match=1)
    assert busy.value.status_code == 409 and busy.value.code == "SESSION_BUSY"
    repository.soft_delete_session.assert_not_called()

    with pytest.raises(AppError) as rev:
        await service.delete_session(user_id=8, session_id=101, if_match=3)
    assert rev.value.code == "REVISION_CONFLICT"
    assert busy_mock.await_count == 1

    busy_mock.return_value = False
    await service.delete_session(user_id=8, session_id=101, if_match=1)
    repository.soft_delete_session.assert_awaited_once()


async def test_create_session_service_idempotency_branches(monkeypatch) -> None:
    _patch_fake_db(monkeypatch)
    service = ChatService(Settings())
    key = str(uuid4())

    reserve_mock = AsyncMock(return_value={"id": 501})
    monkeypatch.setattr(idempotency, "reserve_operation", reserve_mock)
    insert_mock = AsyncMock(return_value=dict(SESSION_ROW))
    monkeypatch.setattr(repository, "insert_session", insert_mock)
    complete_mock = AsyncMock()
    monkeypatch.setattr(idempotency, "complete_operation", complete_mock)

    created = await service.create_session(
        user_id=7, data=SessionCreate.model_validate({}), idempotency_key=key
    )
    assert created.title == "新会话" and created.revision == 1
    assert insert_mock.await_args.kwargs["title"] == "新会话"
    assert complete_mock.await_count == 1
    assert complete_mock.await_args.kwargs == {"operation_id": 501, "session_id": 101}

    # 同键异体：预留返回 None，已有 request_hash 不同 → 409 且不插会话。
    reserve_mock.return_value = None
    insert_mock.reset_mock()
    monkeypatch.setattr(
        idempotency,
        "read_operation",
        AsyncMock(
            return_value={
                "request_hash": "0" * 64,
                "status": "done",
                "result_ref": "101",
            }
        ),
    )
    with pytest.raises(AppError) as conflict:
        await service.create_session(
            user_id=7,
            data=SessionCreate.model_validate({"title": "别的标题"}),
            idempotency_key=key,
        )
    assert conflict.value.status_code == 409
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    insert_mock.assert_not_called()

    # 同键同体：回放 result_ref 指向的原会话当前行。
    digest = idempotency.compute_request_hash("新会话")
    monkeypatch.setattr(
        idempotency,
        "read_operation",
        AsyncMock(
            return_value={
                "request_hash": digest,
                "status": "done",
                "result_ref": "101",
            }
        ),
    )
    monkeypatch.setattr(
        repository,
        "get_owned_session",
        AsyncMock(return_value={**SESSION_ROW, "title": "改后标题", "revision": 3}),
    )
    replay = await service.create_session(
        user_id=7, data=SessionCreate.model_validate({}), idempotency_key=key
    )
    assert replay.id == "101" and replay.title == "改后标题" and replay.revision == 3
    insert_mock.assert_not_called()

    # 原会话已被软删 → 404，不复活也不新建。
    monkeypatch.setattr(repository, "get_owned_session", AsyncMock(return_value=None))
    with pytest.raises(AppError) as gone:
        await service.create_session(
            user_id=7, data=SessionCreate.model_validate({}), idempotency_key=key
        )
    assert gone.value.status_code == 404 and gone.value.code == "NOT_FOUND"

    # 防御分支：同体但仍 processing → 409 IN_PROGRESS。
    monkeypatch.setattr(
        idempotency,
        "read_operation",
        AsyncMock(
            return_value={
                "request_hash": digest,
                "status": "processing",
                "result_ref": None,
            }
        ),
    )
    with pytest.raises(AppError) as inflight:
        await service.create_session(
            user_id=7, data=SessionCreate.model_validate({}), idempotency_key=key
        )
    assert inflight.value.status_code == 409 and inflight.value.code == "IN_PROGRESS"


async def test_list_messages_service_mapping_and_pagination(monkeypatch) -> None:
    _patch_fake_db(monkeypatch)
    service = ChatService(Settings())
    monkeypatch.setattr(repository, "get_owned_session", AsyncMock(return_value=dict(SESSION_ROW)))

    base_msg = {
        "session_id": 101,
        "client_request_id": "crid-1",
        "created_at": NOW,
        "topic_id": 88,
        "outcome": None,
        "error_code": None,
    }
    rows = [
        {**base_msg, "id": 1, "role": "user", "content": "缓考怎么办", "status": "done"},
        {
            **base_msg,
            "id": 2,
            "role": "assistant",
            "content": "可以缓考",
            "status": "done",
            "outcome": "answered",
        },
        {
            **base_msg,
            "id": 3,
            "role": "assistant",
            "content": "部分回答",
            "status": "error",
            "error_code": "LLM_UNAVAILABLE",
            "outcome": None,
        },
        {
            **base_msg,
            "id": 4,
            "role": "assistant",
            "content": "",
            "status": "streaming",
        },
    ]
    monkeypatch.setattr(repository, "list_messages", AsyncMock(return_value=(rows, 4)))
    citation = _citation_fixture()
    fake_citations = AsyncMock(return_value={2: [citation]})
    monkeypatch.setattr(repository, "list_citations_by_message_ids", fake_citations)

    page = await service.list_messages(
        user_id=7, session_id=101, client_request_id=None, page=1, page_size=20
    )
    assert [m.citations for m in page.items] == [[], [citation], [], []]
    assert page.items[0].outcome is None
    assert page.items[1].outcome == "answered" and page.items[1].error_code is None
    assert page.items[2].error_code == "LLM_UNAVAILABLE" and page.items[2].outcome is None
    assert page.items[3].error_code is None and page.items[3].citations == []
    assert page.items[1].topic_id == "88" and page.items[0].client_request_id == "crid-1"
    assert fake_citations.await_args.kwargs["message_ids"] == [2]

    # 指定 clientRequestId 时忽略分页参数，返回整轮；空命中也不触发 Page.page_size<1。
    monkeypatch.setattr(repository, "list_messages", AsyncMock(return_value=(rows[:2], 2)))
    turn = await service.list_messages(
        user_id=7, session_id=101, client_request_id=" crid-1 ", page=5, page_size=1
    )
    assert turn.page == 1 and turn.page_size == 2 and turn.total == 2 and len(turn.items) == 2

    monkeypatch.setattr(repository, "list_messages", AsyncMock(return_value=([], 0)))
    empty_turn = await service.list_messages(
        user_id=7, session_id=101, client_request_id="missing", page=3, page_size=50
    )
    assert empty_turn.page == 1 and empty_turn.total == 0 and empty_turn.items == []

    for bad_crid in ("   ", "k" * 129):
        with pytest.raises(AppError) as bad:
            await service.list_messages(
                user_id=7,
                session_id=101,
                client_request_id=bad_crid,
                page=1,
                page_size=20,
            )
        assert bad.value.status_code == 422

    monkeypatch.setattr(repository, "get_owned_session", AsyncMock(return_value=None))
    with pytest.raises(AppError) as not_found:
        await service.list_messages(
            user_id=9, session_id=101, client_request_id=None, page=1, page_size=20
        )
    assert not_found.value.status_code == 404


def test_message_out_force_rules() -> None:
    row = {
        "id": 9,
        "session_id": 3,
        "client_request_id": "k",
        "role": "user",
        "content": "q",
        "status": "done",
        "created_at": NOW,
        "topic_id": None,
        "outcome": "answered",
        "error_code": "SHOULD_HIDE",
    }
    dto: ChatMessageOut = message_out_from_row(row, [_citation_fixture()])
    assert dto.citations == [] and dto.outcome is None and dto.error_code is None


async def test_chat_db_maps_connect_and_sql_errors_to_503(monkeypatch) -> None:
    empty_settings = Settings(database_url=SecretStr("   "))
    with pytest.raises(AppError) as missing:
        async with repository._chat_db(empty_settings):
            pass
    assert missing.value.status_code == 503 and missing.value.code == "UNAVAILABLE"
    assert missing.value.message == "会话服务暂不可用"
    assert "认证服务" not in missing.value.message

    for bad_url in ("mysql://u:p@127.0.0.1/db", "postgresql://"):
        with pytest.raises(AppError) as bad:
            async with repository._chat_db(Settings(database_url=SecretStr(bad_url))):
                pass
        assert bad.value.status_code == 503

    async def fail_pool(*args: Any, **kwargs: Any) -> Any:
        raise OSError("connection refused with private detail")

    monkeypatch.setattr(repository, "get_shared_pool", fail_pool)
    ok_settings = Settings(database_url=SecretStr("postgresql://u:p@127.0.0.1:55432/db"))
    with pytest.raises(AppError) as conn_fail:
        async with repository._chat_db(ok_settings):
            pass
    assert conn_fail.value.status_code == 503 and conn_fail.value.message == "会话服务暂不可用"

    class FakeTx:
        def __init__(self, owner: FakeConn) -> None:
            self._owner = owner

        async def __aenter__(self) -> FakeTx:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            if self._owner.raise_on_body is not None:
                raise self._owner.raise_on_body
            return False

    class FakeConn:
        def __init__(self) -> None:
            self.raise_on_body: BaseException | None = None
            self.last_tx: dict[str, Any] = {}

        def transaction(self, **kwargs: Any) -> FakeTx:
            self.last_tx = kwargs
            return FakeTx(self)

        async def close(self, timeout: float = 2.0) -> None:
            return None

        def terminate(self) -> None:
            return None

    fake_conn = FakeConn()

    class FakeAcquire:
        async def __aenter__(self) -> FakeConn:
            return fake_conn

        async def __aexit__(self, *args: Any) -> bool:
            return False

    class FakePool:
        def acquire(self, *, timeout: float | None = None) -> FakeAcquire:
            return FakeAcquire()

    async def ok_pool(*args: Any, **kwargs: Any) -> FakePool:
        return FakePool()

    monkeypatch.setattr(repository, "get_shared_pool", ok_pool)

    # 业务 AppError 原样穿透，不被 _chat_db 吞成 503。
    with pytest.raises(AppError) as passthrough:
        async with repository._chat_db(ok_settings, isolation="repeatable read", readonly=True):
            raise AppError(409, "SESSION_BUSY", "忙")
    assert passthrough.value.code == "SESSION_BUSY" and passthrough.value.status_code == 409
    assert fake_conn.last_tx == {"isolation": "repeatable_read", "readonly": True}

    # 未被内层捕获的 PG 约束异常统一兜底为 503 UNAVAILABLE，文案非认证服务。
    fake_conn.raise_on_body = asyncpg.UniqueViolationError("duplicate key private")
    with pytest.raises(AppError) as pg_fail:
        async with repository._chat_db(ok_settings):
            pass
    assert pg_fail.value.status_code == 503 and pg_fail.value.code == "UNAVAILABLE"
    assert pg_fail.value.message == "会话服务暂不可用"
    assert "duplicate key" not in pg_fail.value.message


def test_http_router_auth_headers_whitelist_and_envelopes() -> None:
    app = create_app()
    from app.modules.chat.service import session_out_from_row

    session_out = session_out_from_row(SESSION_ROW)
    service = SimpleStubService(session_out)
    app.dependency_overrides[get_chat_service] = lambda: service

    with TestClient(app) as unauth_client:
        unauth_cases = [
            ("get", "/api/v1/chat/sessions"),
            ("post", "/api/v1/chat/sessions"),
            ("patch", "/api/v1/chat/sessions/101"),
            ("delete", "/api/v1/chat/sessions/101"),
            ("get", "/api/v1/chat/sessions/101/messages"),
            ("post", "/api/v1/chat/sessions/101/messages"),
            ("post", "/api/v1/chat/sessions/101/cancel"),
        ]
        for method, path in unauth_cases:
            resp = unauth_client.request(method, path, json={})
            assert resp.status_code == 401, (method, path, resp.text)
            assert resp.json()["code"] == "AUTH_EXPIRED"

    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject="42", role="admin", jti=str(uuid4()), exp=9999999999
    )
    with TestClient(app) as client:
        # 白名单与分页边界
        bad_query_urls = [
            "/api/v1/chat/sessions?unknown=1",
            "/api/v1/chat/sessions?page=1&page=2",
            "/api/v1/chat/sessions?page=0",
            "/api/v1/chat/sessions?pageSize=101",
            "/api/v1/chat/sessions?pageSize=abc",
        ]
        for url in bad_query_urls:
            resp = client.get(url)
            assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"
            assert resp.json()["requestId"] == resp.headers["X-Request-Id"]
        extra_detail = client.get("/api/v1/chat/sessions?foo=1&foo=1").json()["details"]
        assert {d["loc"][1] for d in extra_detail} == {"foo"}
        for d in extra_detail:
            assert set(d) == {"loc", "msg", "type"}

        msg_bad_urls = [
            "/api/v1/chat/sessions/101/messages?foo=1",
            "/api/v1/chat/sessions/101/messages?clientRequestId=a&clientRequestId=b",
        ]
        for url in msg_bad_urls:
            assert client.get(url).status_code == 422

        # 200 列表响应：no-store 与 camelCase/+08:00
        ok_list = client.get("/api/v1/chat/sessions?page=1&pageSize=20&keyword=缓考")
        assert ok_list.status_code == 200
        assert ok_list.headers["Cache-Control"] == "no-store"
        assert ok_list.json()["items"][0]["isPinned"] is False
        assert ok_list.json()["items"][0]["createdAt"].endswith("+08:00")
        assert service.list_sessions.await_args.kwargs == {
            "user_id": 42,
            "keyword": "缓考",
            "page": 1,
            "page_size": 20,
        }

        # 幂等头多值/缺失/非法 → 400 BAD_REQUEST
        for hdrs in (
            [],
            [("Idempotency-Key", str(uuid4())), ("Idempotency-Key", str(uuid4()))],
            [("Idempotency-Key", "bad-key")],
        ):
            resp = client.post("/api/v1/chat/sessions", json={}, headers=hdrs)
            assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"

        created = client.post(
            "/api/v1/chat/sessions", json={}, headers={"Idempotency-Key": str(uuid4())}
        )
        assert created.status_code == 201 and created.json()["revision"] == 1
        assert created.headers["Cache-Control"] == "no-store"

        # If-Match 多值/缺失 → 400；路径 ID 非法 → 404 且不调用 service
        for hdrs in ([], [("If-Match", "1"), ("If-Match", "2")], [("If-Match", "0")]):
            resp = client.patch("/api/v1/chat/sessions/101", json={"title": "x"}, headers=hdrs)
            assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"
            resp_del = client.delete("/api/v1/chat/sessions/101", headers=hdrs)
            assert resp_del.status_code == 400

        for bad_id in ("abc", "0", "01", "9223372036854775808"):
            r1 = client.patch(
                f"/api/v1/chat/sessions/{bad_id}", json={"title": "x"}, headers={"If-Match": "1"}
            )
            r2 = client.delete(f"/api/v1/chat/sessions/{bad_id}", headers={"If-Match": "1"})
            r3 = client.get(f"/api/v1/chat/sessions/{bad_id}/messages")
            assert r1.status_code == r2.status_code == r3.status_code == 404
            assert r1.json()["code"] == "NOT_FOUND"
        service.update_session.assert_not_called()
        service.delete_session.assert_not_called()

        ok_patch = client.patch(
            "/api/v1/chat/sessions/101", json={"isPinned": True}, headers={"If-Match": '"1"'}
        )
        assert ok_patch.status_code == 200 and ok_patch.headers["Cache-Control"] == "no-store"

        ok_del = client.delete("/api/v1/chat/sessions/101", headers={"If-Match": "1"})
        assert ok_del.status_code == 204 and ok_del.content == b""

        ok_msg = client.get("/api/v1/chat/sessions/101/messages")
        assert ok_msg.status_code == 200 and ok_msg.headers["Cache-Control"] == "no-store"
        assert ok_msg.json() == {
            "items": [], "page": 1, "pageSize": 20, "total": 0,
            "title": "缓考申请", "isPinned": True,
        }


class SimpleStubService:
    """HTTP 路由测试用假服务：方法均为 AsyncMock，不触碰数据库。"""

    def __init__(self, session: SessionOut) -> None:
        self.list_sessions = AsyncMock(
            return_value=SessionPage(items=[session], page=1, page_size=20, total=1)
        )
        self.create_session = AsyncMock(return_value=session)
        self.update_session = AsyncMock(return_value=session)
        self.delete_session = AsyncMock(return_value=None)
        self.list_messages = AsyncMock(
            return_value=ChatMessagePage(
                items=[], page=1, page_size=20, total=0, title="缓考申请", is_pinned=True
            )
        )
