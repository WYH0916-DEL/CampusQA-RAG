"""#140 Top 2：重排/模型启动前取消竞态，取消后绝不发出模型请求。"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock

from test_chat_ask_contract import (
    FakeModelProvider,
    FakeRouter,
    _candidate,
    _make_ask_data,
    _parse_sse,
    _patch_service_db,
)

from app.core.config import Settings
from app.modules.chat import ask_service as ask_mod
from app.modules.chat.ask_service import ChatAskService


class _SlowReranker:
    model_id = "slow-rerank"

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.started = asyncio.Event()

    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        self.started.set()
        await asyncio.sleep(self.delay)
        return [4.0] * len(passages)


def _wire_retrieval(monkeypatch) -> list[dict[str, Any]]:
    mocks = _patch_service_db(monkeypatch)
    ev = _candidate(1, "蓝桥奖申请条件为绩点不低于 3.0。")
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=[ev]))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[ev]))
    return mocks


async def test_local_cancel_signal_during_rerank_stops_promptly_without_llm(monkeypatch) -> None:
    mocks = _wire_retrieval(monkeypatch)
    slow_rr = _SlowReranker(delay=0.6)
    router = FakeRouter([])
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=slow_rr
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_make_ask_data())

    raw: list[bytes] = []

    async def consume() -> None:
        async for chunk in service.stream_turn(reg, request_id="req-cancel-rerank-local"):
            raw.append(chunk)

    task = asyncio.create_task(consume())
    await asyncio.wait_for(slow_rr.started.wait(), timeout=2.0)
    t0 = time.monotonic()
    service.request_cancel_turn(reg.assistant_id)
    await asyncio.wait_for(task, timeout=3.0)
    elapsed = time.monotonic() - t0

    assert router.calls == 0, f"取消信号发出后仍调用了模型 {router.calls} 次"
    assert elapsed < 0.4, f"重排阶段未响应本地取消信号而硬等超时：{elapsed:.3f}s"
    assert mocks["done"].await_count == 0
    assert mocks["cancel"].await_count >= 1
    events, _ = _parse_sse(raw)
    names = [e for e, _ in events]
    assert "done" not in names and "error" not in names and "token" not in names


async def test_db_cancelled_during_rerank_cross_process_blocks_llm(monkeypatch) -> None:
    # 跨进程取消：API 在另一实例已把 DB 落为 cancelled，本地内存 cancel_event 未被置位。
    mocks = _wire_retrieval(monkeypatch)
    slow_rr = _SlowReranker(delay=0.05)
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA, delta="蓝桥奖申请条件为绩点不低于 3.0。[1]"
            )
        ]
    )
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=slow_rr
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_make_ask_data())
    # 模拟重排执行期间另一进程完成 DB 取消 CAS：get_message_status 读到 cancelled
    mocks["msg_status"].return_value = "cancelled"

    raw = [
        chunk
        async for chunk in service.stream_turn(reg, request_id="req-cancel-rerank-cross")
    ]
    assert router.calls == 0, f"DB 已 cancelled 仍发起了模型请求（共 {router.calls} 次）"
    assert mocks["done"].await_count == 0
    events, _ = _parse_sse(raw)
    names = [e for e, _ in events]
    assert "done" not in names and "error" not in names and "token" not in names
