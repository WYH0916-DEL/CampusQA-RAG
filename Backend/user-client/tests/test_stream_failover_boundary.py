"""#140 Top 3：未发出已核验 token 的片段中断必须可切换备路由且不拼接残片。"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from campusqa_shared.llm.llm_errors import LlmStreamInterruptedError
from campusqa_shared.llm.llm_router import LlmRouter
from campusqa_shared.llm.llm_types import LlmRouteConfig, LlmStreamEventType
from pydantic import SecretStr
from test_chat_ask_contract import (
    FakeModelProvider,
    _candidate,
    _make_ask_data,
    _parse_sse,
    _patch_service_db,
)

from app.core.config import Settings
from app.modules.chat.ask_service import ChatAskService


def _route(name: str, base_url: str, priority: int) -> LlmRouteConfig:
    return LlmRouteConfig(
        name=name,
        base_url=base_url,
        model="m1",
        api_key_env="TEST_KEY",
        api_key=SecretStr("test-key"),
        priority=priority,
    )


def _sse_frames(chunks: list[str], *, finish: bool = True) -> bytes:
    parts: list[str] = []
    import json

    for text in chunks:
        parts.append(f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n")
    if finish:
        parts.append('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
        parts.append("data: [DONE]\n\n")
    return "".join(parts).encode("utf-8")


def _make_router(handler) -> LlmRouter:
    return LlmRouter(
        [
            _route("primary", "https://primary.local/v1", 1),
            _route("backup", "https://backup.local/v1", 2),
        ],
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )


async def test_router_switches_when_caller_not_committed_even_after_delta() -> None:
    urls: list[str] = []
    switches: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "primary" in str(request.url):
            return httpx.Response(
                200, content=_sse_frames(["根据"], finish=False),
                headers={"Content-Type": "text/event-stream"},
            )
        return httpx.Response(
                200, content=_sse_frames(["申请条件为绩点 3.0。[1]"]),
                headers={"Content-Type": "text/event-stream"},
            )

    router = _make_router(handler)
    pending_deltas: list[str] = []

    def on_switch(f: str, t: str) -> None:
        switches.append((f, t))
        pending_deltas.clear()

    events = []
    async for ev in router.stream_events(
        messages=[{"role": "user", "content": "问"}],
        body_committed=lambda: False,
        on_failover=on_switch,
    ):
        events.append(ev)
        if ev.type is LlmStreamEventType.DELTA and ev.delta:
            pending_deltas.append(ev.delta)
    assert len(urls) == 2
    assert switches == [("primary", "backup")]
    assert "".join(pending_deltas) == "申请条件为绩点 3.0。[1]"
    finished = [ev for ev in events if ev.type is LlmStreamEventType.FINISHED]
    assert finished and len(finished[-1].attempts) == 2


async def test_router_does_not_switch_once_caller_already_emitted_token() -> None:
    urls: list[str] = []
    switches: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(
                200, content=_sse_frames(["根据"], finish=False),
                headers={"Content-Type": "text/event-stream"},
            )

    router = _make_router(handler)
    with pytest.raises(LlmStreamInterruptedError):
        _ = [
            ev
            async for ev in router.stream_events(
                messages=[{"role": "user", "content": "问"}],
                body_committed=lambda: True,
                on_failover=lambda f, t: switches.append((f, t)),
            )
        ]
    assert len(urls) == 1
    assert switches == []


async def test_service_fragment_eof_switches_backup_without_concatenating_primary_fragment(
    monkeypatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "primary" in str(request.url):
            return httpx.Response(
                200, content=_sse_frames(["根据"], finish=False),
                headers={"Content-Type": "text/event-stream"},
            )
        return httpx.Response(
            200,
            content=_sse_frames(["蓝桥奖申请条件为绩点不低于 3.0。[1]"]),
            headers={"Content-Type": "text/event-stream"},
        )

    real_router = _make_router(handler)
    evidence_text = "蓝桥奖申请条件为绩点不低于 3.0。"
    mocks = _patch_service_db(monkeypatch)
    ev_cand = _candidate(1, evidence_text)
    monkeypatch.setattr(
        "app.modules.chat.ask_service.vector_search", AsyncMock(return_value=[ev_cand])
    )
    monkeypatch.setattr(
        "app.modules.chat.ask_service.fulltext_search", AsyncMock(return_value=[ev_cand])
    )

    class FakeRR:
        async def score_pairs(self, q: str, p: Any) -> list[float]:
            return [4.0]

    service = ChatAskService(
        Settings(),
        model_provider=FakeModelProvider(real_router),
        rerank_port=FakeRR(),
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_make_ask_data())
    raw = [chunk async for chunk in service.stream_turn(reg, request_id="req-failover-top3")]
    events, _ = _parse_sse(raw)
    names = [e for e, _ in events]
    assert "error" not in names and names[-1] == "done", names
    token_text = "".join(d["delta"] for e, d in events if e == "token")
    assert token_text.startswith("蓝桥奖申请条件为绩点不低于 3.0")
    assert not token_text.startswith("根据")
    done = events[-1][1]
    assert done["outcome"] == "answered"
    trace = mocks["done"].await_args.kwargs["trace"]
    assert len(trace["modelAttempts"]) == 2
