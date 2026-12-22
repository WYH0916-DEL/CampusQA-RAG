"主备模型路由：只允许在用户可见正文产生前切换，杜绝拼接两个模型的半截回答。"

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

import httpx

from app.core.config import Settings
from app.integrations.llm_errors import LlmConfigurationError, LlmError
from app.integrations.llm_types import (
    LlmCompletion,
    LlmRouteConfig,
    LlmStreamEvent,
    LlmStreamEventType,
)
from app.integrations.openai_chat import OpenAICompatibleChatClient

logger = logging.getLogger(__name__)


def build_route_configs(settings: Settings) -> list[LlmRouteConfig]:
    "按优先级构造主（DeepSeek）备（Agnes）路由配置；未配置密钥的备用路由不启用。"

    primary = LlmRouteConfig(
        name="deepseek-primary",
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
        api_key_env="DEEPSEEK_API_KEY",
        api_key=settings.deepseek_api_key,
        priority=0,
    )
    backup = LlmRouteConfig(
        name="agnes-backup",
        base_url=settings.agnes_base_url,
        model=settings.agnes_model,
        api_key_env="AGNES_API_KEY",
        api_key=settings.agnes_api_key,
        priority=10,
    )
    return [primary, backup]


class LlmRouter:
    "按优先级选择主/备路由的生成入口；非流式预发正文失败可换备，流式仅首字前可换。"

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
        ordered = sorted(routes, key=lambda r: r.priority)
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
            if route.enabled
        ]

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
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
        "非流式整段调用未对用户输出，可按优先级在主备间有限切换。"

        clients = self._require_clients()
        last_error: LlmError | None = None
        for index, client in enumerate(clients):
            try:
                result = await client.complete(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    request_id=request_id,
                    read_timeout=read_timeout,
                )
                if index > 0:
                    logger.info("llm non-stream served by backup route=%s", client.route.name)
                return result
            except LlmError as exc:
                last_error = exc
                if not allow_failover or index == len(clients) - 1:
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
    ) -> AsyncIterator[LlmStreamEvent]:
        "流式生成：只在尚未向调用方 yield 任何正文增量前允许切换备用路由。"

        clients = self._require_clients()
        body_emitted = False
        for index, client in enumerate(clients):
            try:
                async for event in client.stream_events(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    request_id=request_id,
                    read_timeout=read_timeout,
                ):
                    if event.type is LlmStreamEventType.DELTA and event.delta:
                        body_emitted = True
                    yield event
                return
            except LlmError as exc:
                exc_emitted = getattr(exc, "content_emitted", False) or body_emitted
                if exc_emitted:
                    logger.warning(
                        "llm stream aborted after body emitted route=%s category=%s",
                        client.route.name,
                        exc.category,
                    )
                    raise
                if not allow_failover or index == len(clients) - 1:
                    raise
                logger.warning(
                    "llm pre-body failover from=%s to=%s category=%s",
                    client.route.name,
                    clients[index + 1].route.name,
                    exc.category,
                )
