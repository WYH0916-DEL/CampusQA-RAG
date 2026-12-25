"两次连续健康探测接纳门（02:336）：落在运行时选路前置探测，管理端 /test 为单次手动探测。"

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence

import httpx

from campusqa_shared.llm.llm_errors import LlmError
from campusqa_shared.llm.llm_types import LlmRouteConfig
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient
from campusqa_shared.model_route_rules import SELF_CHECK_MAX_TOKENS, SELF_CHECK_PROMPT

logger = logging.getLogger(__name__)


class ConsecutiveHealthGate:
    """记录各路由连续探测成功次数；连续 N 次（默认 2）成功才接纳/恢复新流量。

    - 第 1 次 healthy：累计成功次数为 1，尚不恢复接纳；
    - 第 2 次连续 healthy：达到阈值，允许接纳新请求；
    - 任意一次失败：立即清零连续次数并撤出可接纳集合（在途回答不迁移）。
    """

    def __init__(self, required_successes: int = 2) -> None:
        if required_successes < 2:
            raise ValueError("至少需要连续两次探测成功")
        self.required_successes = required_successes
        self._streaks: dict[str, int] = {}
        self._admitted: set[str] = set()
        self._configurations: dict[str, tuple[LlmRouteConfig, int | None]] = {}
        self._probe_lock = asyncio.Lock()

    def reconcile(self, routes: Sequence[LlmRouteConfig], revisions: Mapping[str, int]) -> None:
        current = {route.name: (route, revisions.get(route.name)) for route in routes}
        for name in self._configurations.keys() | current.keys():
            if self._configurations.get(name) != current.get(name):
                self._streaks.pop(name, None)
                self._admitted.discard(name)
        self._configurations = current

    def admits_route(self, route: LlmRouteConfig, revision: int | None) -> bool:
        return self._configurations.get(route.name) == (route, revision) and self.is_admitted(
            route.name
        )

    def record_result(self, route_key: str, healthy: bool) -> bool:
        if healthy:
            streak = self._streaks.get(route_key, 0) + 1
            self._streaks[route_key] = min(streak, self.required_successes)
            if streak >= self.required_successes:
                self._admitted.add(route_key)
        else:
            self._streaks[route_key] = 0
            self._admitted.discard(route_key)
        return route_key in self._admitted

    def is_admitted(self, route_key: str) -> bool:
        return route_key in self._admitted

    def streak(self, route_key: str) -> int:
        return self._streaks.get(route_key, 0)


async def probe_routes_for_admission(
    routes: Sequence[LlmRouteConfig],
    gate: ConsecutiveHealthGate,
    *,
    revisions: Mapping[str, int] | None = None,
    timeout_seconds: float = 10.0,
    connect_timeout_seconds: float = 5.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LlmRouteConfig]:
    "对候选路由各执行一次非流式探测（max_retries=0），返回当前允许接纳流量的路由子集。"

    async with gate._probe_lock:
        gate.reconcile(routes, revisions or {})
        return await _probe_routes(
            routes, gate, timeout_seconds, connect_timeout_seconds, transport
        )


async def _probe_routes(
    routes: Sequence[LlmRouteConfig],
    gate: ConsecutiveHealthGate,
    timeout_seconds: float,
    connect_timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> list[LlmRouteConfig]:
    admitted: list[LlmRouteConfig] = []
    for route in routes:
        ok = False
        if route.enabled:
            client = OpenAICompatibleChatClient(
                route,
                connect_timeout=min(connect_timeout_seconds, timeout_seconds),
                read_timeout=timeout_seconds,
                max_retries=0,
                transport=transport,
            )
            try:
                async with asyncio.timeout(timeout_seconds):
                    completion = await client.complete(
                        messages=[{"role": "user", "content": SELF_CHECK_PROMPT}],
                        temperature=0.0,
                        max_tokens=SELF_CHECK_MAX_TOKENS,
                        read_timeout=timeout_seconds,
                    )
                ok = bool(completion.text.strip())
            except (LlmError, httpx.HTTPError, TimeoutError):
                ok = False
            finally:
                await client.aclose()
        gate.record_result(route.name, ok)
        if gate.is_admitted(route.name):
            admitted.append(route)
        else:
            logger.info(
                "model health probe pending admission streak=%s ok=%s",
                gate.streak(route.name),
                ok,
            )
    return admitted
