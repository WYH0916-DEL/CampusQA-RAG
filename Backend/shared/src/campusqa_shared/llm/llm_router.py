"主备模型路由：只允许在用户可见正文产生前切换，杜绝拼接两个模型的半截回答。"

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Protocol

import httpx
from pydantic import SecretStr

from campusqa_shared.llm.llm_errors import LlmConfigurationError, LlmError
from campusqa_shared.llm.llm_types import (
    LlmAttemptRecord,
    LlmCompletion,
    LlmRouteConfig,
    LlmStreamEvent,
    LlmStreamEventType,
)
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient

logger = logging.getLogger(__name__)


class LlmSettingsProtocol(Protocol):
    "LlmRouter 所需的最小配置接口，避免耦合具体 FastAPI 子项目的 Settings 类。"

    deepseek_base_url: str
    deepseek_model: str
    deepseek_api_key: SecretStr
    agnes_base_url: str
    agnes_model: str
    agnes_api_key: SecretStr
    llm_trust_env: bool
    llm_connect_timeout_seconds: float
    llm_read_timeout_seconds: float
    llm_max_retries: int
    llm_retry_backoff_seconds: float
    llm_max_tokens: int


def build_route_configs(settings: LlmSettingsProtocol) -> list[LlmRouteConfig]:
    "按优先级构造主（DeepSeek）备（Agnes）路由配置；未配置密钥的备用路由不启用。"

    primary = LlmRouteConfig(
        name="deepseek-primary",
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        api_key_env="DEEPSEEK_API_KEY",
        trust_env=settings.llm_trust_env,
        api_key=settings.deepseek_api_key,
        priority=1,
    )
    backup = LlmRouteConfig(
        name="agnes-backup",
        base_url=settings.agnes_base_url,
        model=settings.agnes_model,
        api_key_env="AGNES_API_KEY",
        trust_env=settings.llm_trust_env,
        api_key=settings.agnes_api_key,
        priority=10,
    )
    return [primary, backup]


class LlmRouter:
    "按优先级选择主/备路由；流式仅在产生正文前切换，并累计记录每次上游尝试与消耗。"

    def __init__(
        self,
        routes: Sequence[LlmRouteConfig],
        *,
        connect_timeout: float = 5.0,
        read_timeout: float = 60.0,
        max_retries: int = 1,
        retry_backoff: float = 0.5,
        default_max_tokens: int = 2048,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        enabled = [route for route in routes if route.enabled]
        for route in enabled:
            if isinstance(route.priority, bool) or route.priority <= 0:
                raise LlmConfigurationError(
                    f"路由 {route.name} 的 priority 必须为正整数",
                    route_name=route.name,
                    model=route.model,
                )
        priorities = [route.priority for route in enabled]
        if len(priorities) != len(set(priorities)):
            raise LlmConfigurationError(
                "启用路由的 priority 不能重复",
                route_name="router",
                model="",
            )
        ordered = sorted(enabled, key=lambda r: r.priority)
        self.clients: list[OpenAICompatibleChatClient] = [
            OpenAICompatibleChatClient(
                route,
                connect_timeout=connect_timeout,
                read_timeout=read_timeout,
                max_retries=max_retries,
                retry_backoff=retry_backoff,
                default_max_tokens=default_max_tokens,
                client=client,
                transport=transport,
                sleeper=sleeper,
            )
            for route in ordered
        ]

    @classmethod
    def from_settings(
        cls,
        settings: LlmSettingsProtocol,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> LlmRouter:
        return cls(
            build_route_configs(settings),
            connect_timeout=settings.llm_connect_timeout_seconds,
            read_timeout=settings.llm_read_timeout_seconds,
            max_retries=settings.llm_max_retries,
            retry_backoff=settings.llm_retry_backoff_seconds,
            default_max_tokens=settings.llm_max_tokens,
            client=client,
            transport=transport,
            sleeper=sleeper,
        )

    @property
    def enabled_route_names(self) -> list[str]:
        return [c.route.name for c in self.clients]

    def _require_clients(self) -> list[OpenAICompatibleChatClient]:
        if not self.clients:
            raise LlmConfigurationError(
                "没有已启用且配置了密钥的模型路由", route_name="router", model=""
            )
        return self.clients

    async def aclose(self) -> None:
        for client in self.clients:
            await client.aclose()

    async def __aenter__(self) -> LlmRouter:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def complete(
        self,
        *,
        messages: Sequence[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        request_id: str | None = None,
        read_timeout: float | None = None,
        allow_failover: bool = True,
    ) -> LlmCompletion:
        "非流式整段调用未对用户输出，可按优先级在主备间有限切换并保留全部尝试记录。"

        clients = self._require_clients()
        records: list[LlmAttemptRecord] = []
        last_error: LlmError | None = None
        for index, client in enumerate(clients):
            try:
                result = await client.complete(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    request_id=request_id,
                    read_timeout=read_timeout,
                    attempt_log=records,
                )
                if index > 0:
                    logger.info("llm non-stream served by backup route=%s", client.route.name)
                return result
            except LlmError as exc:
                last_error = exc
                if not allow_failover or index == len(clients) - 1:
                    exc.attempts = tuple(records)
                    raise
                logger.warning(
                    "llm non-stream failover from=%s to=%s category=%s",
                    client.route.name,
                    clients[index + 1].route.name,
                    exc.category,
                )
        assert last_error is not None  # pragma: no cover
        raise last_error

    async def stream_events(
        self,
        *,
        messages: Sequence[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        request_id: str | None = None,
        read_timeout: float | None = None,
        allow_failover: bool = True,
        body_committed: Callable[[], bool] | None = None,
        on_failover: Callable[[str, str], None] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        "流式生成：只在尚未发正文前切换；传入 body_committed 时以调用方已发正文判据为准。"

        clients = self._require_clients()
        records: list[LlmAttemptRecord] = []
        body_emitted = False
        for index, client in enumerate(clients):
            try:
                async for event in client.stream_events(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    request_id=request_id,
                    read_timeout=read_timeout,
                    attempt_log=records,
                ):
                    if event.type is LlmStreamEventType.DELTA and event.delta:
                        body_emitted = True
                    yield event
                return
            except LlmError as exc:
                if body_committed is not None:
                    exc_emitted = bool(body_committed())
                else:
                    exc_emitted = getattr(exc, "content_emitted", False) or body_emitted
                if exc_emitted:
                    logger.warning(
                        "llm stream aborted after body emitted route=%s category=%s",
                        client.route.name,
                        exc.category,
                    )
                    exc.attempts = tuple(records)
                    raise
                if not allow_failover or index == len(clients) - 1:
                    exc.attempts = tuple(records)
                    raise
                logger.warning(
                    "llm pre-body failover from=%s to=%s category=%s",
                    client.route.name,
                    clients[index + 1].route.name,
                    exc.category,
                )
                if on_failover is not None:
                    on_failover(client.route.name, clients[index + 1].route.name)
