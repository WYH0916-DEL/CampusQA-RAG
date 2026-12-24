"""API-011 取消接口无数据库契约、DTO 与取消并发协议单元测试。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.deps import get_current_principal
from app.api.registry import ENDPOINTS
from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Principal
from app.main import create_app
from app.modules.chat import ask_repository, repository
from app.modules.chat import ask_service as ask_mod
from app.modules.chat.ask_schemas import CancelTurnRequest, CancelTurnResponse
from app.modules.chat.ask_service import ChatAskService, get_chat_ask_service
from app.modules.chat.router import (
    CHAT_CANCEL_ENDPOINT_IDS,
    CHAT_SESSION_ENDPOINT_IDS,
    CHAT_STREAM_ENDPOINT_IDS,
)


class _FakeTx:
    async def __aenter__(self) -> _FakeTx:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _FakeConn:
    def transaction(self, **kwargs: Any) -> _FakeTx:
        return _FakeTx()


class _ExplodingModelProvider:
    async def acquire_router(self) -> Any:
        raise AssertionError("取消链路绝不能调用模型 provider")


_UNSET = object()


def _patch_cancel_db(
    monkeypatch: pytest.MonkeyPatch,
    *,
    lock_row: Any = _UNSET,
    found_row: dict[str, Any] | None = None,
    statuses: list[str | None] | None = None,
    finalize_cancel_ret: bool = True,
) -> dict[str, Any]:
    if lock_row is _UNSET:
        lock_row = {"id": 7}
    events: list[str] = []

    @asynccontextmanager
    async def fake_db(settings: Any, **kwargs: Any) -> AsyncIterator[_FakeConn]:
        events.append("enter")
        try:
            yield _FakeConn()
        finally:
            events.append("exit")

    monkeypatch.setattr(repository, "_chat_db", fake_db)
    status_iter = list(statuses or ["cancelled", "cancelled"])
    status_calls = {"n": 0}

    async def fake_status(*args: Any, **kwargs: Any) -> str | None:
        status_calls["n"] += 1
        if len(status_iter) == 1:
            return status_iter[0]
        idx = min(status_calls["n"] - 1, len(status_iter) - 1)
        return status_iter[idx]

    mocks = {
        "lock_owned": AsyncMock(return_value=lock_row),
        "find": AsyncMock(return_value=found_row),
        "lock_sid": AsyncMock(return_value=7),
        "get_status": AsyncMock(side_effect=fake_status),
        "finalize_cancel": AsyncMock(return_value=finalize_cancel_ret),
        "events": events,
    }
    monkeypatch.setattr(repository, "lock_owned_session", mocks["lock_owned"])
    monkeypatch.setattr(ask_repository, "find_by_client_request", mocks["find"])
    monkeypatch.setattr(ask_repository, "lock_session_row_by_id", mocks["lock_sid"])
    monkeypatch.setattr(ask_repository, "get_message_status", mocks["get_status"])
    monkeypatch.setattr(ask_repository, "finalize_cancelled", mocks["finalize_cancel"])
    return mocks


class _SpyRegistry(ask_mod.ActiveTurnRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.cancel_calls: list[int] = []
        self.fake_done_ev: Any = None
        self.fake_active = False

    def is_active(self, assistant_id: int) -> bool:
        return self.fake_active

    def request_cancel(self, assistant_id: int) -> bool:
        self.cancel_calls.append(assistant_id)
        return True

    def done_event(self, assistant_id: int) -> Any:
        return self.fake_done_ev


# ---------- OpenAPI 与 DTO ----------


def test_openapi_31_operations_and_api011_contract() -> None:
    spec = create_app().openapi()
    ops = [
        (p, m, op)
        for p, item in spec["paths"].items()
        for m, op in item.items()
        if m in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) == 31 and len({op["operationId"] for _, _, op in ops}) == 31
    by_id = {op["operationId"]: (p, m, op) for p, m, op in ops}
    p, m, op = by_id["api_api_011_cancel"]
    assert (p, m) == ("/api/v1/chat/sessions/{id}/cancel", "post")
    ref = op["responses"]["200"]["content"]["application/json"]["schema"].get("$ref", "")
    assert ref.endswith("CancelTurnResponse")
    schema = spec["components"]["schemas"]["CancelTurnResponse"]
    assert set(schema["required"]) == {"messageId", "status"}
    assert sorted(schema["properties"]["status"]["enum"]) == ["cancelled", "done", "error"]

    actual_pairs = {(r["method"].lower(), f"/api/v1{r['path']}") for r in ENDPOINTS}
    assert {(m, p) for p, m, _ in ops} == actual_pairs
    assert CHAT_CANCEL_ENDPOINT_IDS == {"API-011"}
    assert CHAT_SESSION_ENDPOINT_IDS == {"API-005", "API-006", "API-007", "API-008", "API-009"}
    assert CHAT_STREAM_ENDPOINT_IDS == {"API-010"}


def test_cancel_request_dto_boundaries() -> None:
    key = str(uuid4())
    dto = CancelTurnRequest.model_validate({"clientRequestId": f"  {key}  "})
    assert dto.client_request_id == key
    assert (
        CancelTurnRequest.model_validate({"clientRequestId": "legacy-01"}).client_request_id
        == "legacy-01"
    )
    for bad in (
        {},
        {"clientRequestId": "   "},
        {"clientRequestId": "k" * 129},
        {"clientRequestId": "x", "userId": "2"},
        {"clientRequestId": 123},
    ):
        with pytest.raises(ValidationError):
            CancelTurnRequest.model_validate(bad)


def test_cancel_response_dto_never_allows_streaming() -> None:
    for status in ("cancelled", "done", "error"):
        r = CancelTurnResponse(message_id="88", status=status)  # type: ignore[arg-type]
        assert r.model_dump(by_alias=True)["status"] == status
    for bad in (
        {"messageId": "88", "status": "streaming"},
        {"messageId": "0", "status": "cancelled"},
        {"messageId": "abc", "status": "cancelled"},
        {"messageId": "88"},
    ):
        with pytest.raises(ValidationError):
            CancelTurnResponse.model_validate(bad)


# ---------- service 分支 ----------


async def test_cancel_missing_session_or_turn_returns_404_without_side_effects(monkeypatch) -> None:
    mocks = _patch_cancel_db(monkeypatch, lock_row=None, found_row=None)
    reg = _SpyRegistry()
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    with pytest.raises(AppError) as exc1:
        await service.cancel_turn(session_id=7, user_id=1, client_request_id=str(uuid4()))
    assert exc1.value.status_code == 404 and exc1.value.code == "NOT_FOUND"
    mocks["find"].assert_not_awaited()
    assert reg.cancel_calls == []

    mocks["lock_owned"].return_value = {"id": 7}
    mocks["find"].return_value = None
    with pytest.raises(AppError) as exc2:
        await service.cancel_turn(session_id=7, user_id=1, client_request_id=str(uuid4()))
    assert exc2.value.status_code == 404
    mocks["finalize_cancel"].assert_not_awaited()
    assert reg.cancel_calls == []


@pytest.mark.parametrize("existing_status", ["done", "error", "cancelled"])
async def test_cancel_already_terminal_is_idempotent_and_no_signal(
    monkeypatch, existing_status: str
) -> None:
    mocks = _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": existing_status},
    )
    reg = _SpyRegistry()
    reg.fake_active = True
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    out = await service.cancel_turn(session_id=7, user_id=1, client_request_id="legacy-k")
    assert out.message_id == "55" and out.status == existing_status
    assert reg.cancel_calls == []
    mocks["finalize_cancel"].assert_not_awaited()
    assert mocks["lock_sid"].await_count == 0  # 已终态直接返回，无需第二段事务


async def test_cancel_local_stream_signals_and_waits_outside_transaction(monkeypatch) -> None:
    mocks = _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": "streaming"},
        statuses=["cancelled"],
    )
    reg = _SpyRegistry()
    reg.fake_active = True
    order: list[str] = []
    events = mocks["events"]
    orig_wait_calls: list[str] = []

    class _FakeDoneEvent:
        async def wait(self) -> bool:
            orig_wait_calls.append(list(events)[-1])
            assert events[-1] == "exit", "等待流收尾时绝不能持有 DB 事务连接"
            order.append("wait_done")
            return True

    reg.fake_done_ev = _FakeDoneEvent()
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    out = await service.cancel_turn(session_id=7, user_id=1, client_request_id="k")
    assert out.message_id == "55" and out.status == "cancelled"
    assert reg.cancel_calls == [55] and order == ["wait_done"]
    assert events[0] == "enter" and events[-1] == "exit" and len(events) == 4  # 恰好两段短事务


async def test_cancel_local_stream_grace_timeout_falls_back_to_db_cas(monkeypatch) -> None:
    mocks = _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": "streaming"},
        statuses=["streaming", "cancelled"],
    )
    monkeypatch.setattr(ask_mod, "CANCEL_LOCAL_GRACE_SECONDS", 0.02)
    reg = _SpyRegistry()
    reg.fake_active = True

    class _HungEvent:
        async def wait(self) -> bool:
            await asyncio.sleep(5)
            return True

    reg.fake_done_ev = _HungEvent()
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    out = await service.cancel_turn(session_id=7, user_id=1, client_request_id="k")
    assert out.status == "cancelled"
    mocks["finalize_cancel"].assert_awaited_once()
    kw = mocks["finalize_cancel"].await_args.kwargs
    assert kw["content"] == "" and kw["message_id"] == 55


async def test_cancel_cross_process_does_not_wait_and_cas_writes(monkeypatch) -> None:
    mocks = _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": "streaming"},
        statuses=["streaming", "cancelled"],
    )
    reg = _SpyRegistry()
    reg.fake_active = False
    reg.fake_done_ev = None
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    out = await service.cancel_turn(session_id=7, user_id=1, client_request_id="k")
    assert out.status == "cancelled"
    assert reg.cancel_calls == []
    mocks["finalize_cancel"].assert_awaited_once()


async def test_cancel_race_done_committed_first_not_overwritten(monkeypatch) -> None:
    mocks = _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": "streaming"},
        statuses=["done"],
    )
    reg = _SpyRegistry()
    reg.fake_active = False
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    out = await service.cancel_turn(session_id=7, user_id=1, client_request_id="k")
    assert out.status == "done"
    mocks["finalize_cancel"].assert_not_awaited()


async def test_cancel_defensive_non_terminal_raises_503_not_fake_success(monkeypatch) -> None:
    _patch_cancel_db(
        monkeypatch,
        found_row={"assistant_id": 55, "assistant_status": "streaming"},
        statuses=["streaming", "streaming"],
        finalize_cancel_ret=False,
    )
    reg = _SpyRegistry()
    reg.fake_active = False
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider(), registry=reg)
    with pytest.raises(AppError) as exc:
        await service.cancel_turn(session_id=7, user_id=1, client_request_id="k")
    assert exc.value.status_code == 503 and exc.value.code == "UNAVAILABLE"
    assert exc.value.message == "会话服务暂不可用"


async def test_cancel_stream_finally_sets_done_event_after_shield_cleanup(monkeypatch) -> None:
    # 验证 stream_turn 的 finally 顺序：清理落库完成后才 complete，之后 unregister。
    order: list[str] = []
    service = ChatAskService(Settings(), model_provider=_ExplodingModelProvider())
    service._registry.register(42)

    async def fake_iterate(*args: Any, **kwargs: Any) -> AsyncIterator[bytes]:
        yield b'event: stage\ndata: {"stage":"rewrite","ts":1}\n\n'
        raise asyncio.CancelledError

    async def fake_shield(reg: Any, state: Any) -> None:
        order.append("cleanup")
        assert not state.terminal_db_written

    monkeypatch.setattr(service, "_iterate_turn", fake_iterate)
    monkeypatch.setattr(service, "_shield_cancel_cleanup", fake_shield)
    monkeypatch.setattr(service._registry, "complete", lambda aid: order.append("complete"))
    monkeypatch.setattr(service._registry, "unregister", lambda aid: order.append("unregister"))
    monkeypatch.setattr(ask_mod, "_close_router_quietly", AsyncMock())

    class _DummyRouter:
        async def aclose(self) -> None:
            pass

    from app.modules.chat.ask_service import RegisteredTurn
    from app.rag.turn.contracts import RagConfigSnapshot
    from app.schemas.rag_config import RagConfig

    reg = RegisteredTurn(
        session_id=1,
        user_id=1,
        assistant_id=42,
        user_message_id=41,
        client_request_id=str(uuid4()),
        content="q",
        explicit_topic_id=None,
        as_of=None,
        clarifies_message_id=None,
        user_identity=None,
        router=_DummyRouter(),  # type: ignore[arg-type]
        config_snapshot=RagConfigSnapshot(config=RagConfig(), version_no=None, source="test"),
    )
    agen = service.stream_turn(reg, request_id="r")
    _ = await anext(agen)
    with pytest.raises(asyncio.CancelledError):
        async for _ in agen:
            pass
    assert order[0] == "cleanup" and order[1] == "complete" and order[-1] == "unregister"


# ---------- HTTP 层 ----------


def test_http_cancel_auth_query_path_and_error_envelope() -> None:
    app = create_app()
    with TestClient(app) as anon:
        r = anon.post("/api/v1/chat/sessions/7/cancel", json={"clientRequestId": str(uuid4())})
        assert r.status_code == 401 and r.json()["code"] == "AUTH_EXPIRED"

    stub = AsyncMock()
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject="42", role="user", jti=str(uuid4()), exp=9999999999
    )
    mock_service = AsyncMock()
    mock_service.cancel_turn = stub
    app.dependency_overrides[get_chat_ask_service] = lambda: mock_service

    with TestClient(app) as client:
        for qs in ("?foo=1", "?x=1&x=2"):
            bad = client.post(
                f"/api/v1/chat/sessions/7/cancel{qs}", json={"clientRequestId": str(uuid4())}
            )
            assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"
            assert bad.json()["requestId"] == bad.headers["X-Request-Id"]

        for bad_id in ("abc", "0", "01", "9223372036854775808"):
            r = client.post(f"/api/v1/chat/sessions/{bad_id}/cancel", json={"clientRequestId": "x"})
            assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"

        for bad_body in (
            {},
            {"clientRequestId": " "},
            {"clientRequestId": "k" * 129},
            {"clientRequestId": str(uuid4()), "userId": 1},
        ):
            r = client.post("/api/v1/chat/sessions/7/cancel", json=bad_body)
            assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"

        bad_json = client.post(
            "/api/v1/chat/sessions/7/cancel",
            content="{broken",
            headers={"Content-Type": "application/json"},
        )
        assert bad_json.status_code == 400 and bad_json.json()["code"] == "BAD_REQUEST"

        stub.side_effect = AppError(404, "NOT_FOUND", "该提问轮次不存在")
        r404 = client.post("/api/v1/chat/sessions/7/cancel", json={"clientRequestId": str(uuid4())})
        assert r404.status_code == 404 and r404.json()["code"] == "NOT_FOUND"
        assert r404.json()["requestId"] == r404.headers["X-Request-Id"]

        stub.side_effect = None
        stub.return_value = CancelTurnResponse(message_id="88", status="cancelled")
        ok = client.post("/api/v1/chat/sessions/7/cancel", json={"clientRequestId": str(uuid4())})
        assert ok.status_code == 200 and ok.json() == {"messageId": "88", "status": "cancelled"}
        assert ok.headers["Cache-Control"] == "no-store"
