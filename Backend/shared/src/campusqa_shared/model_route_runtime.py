"运行时模型路由解析：环境变量主路由 + DB 启用备用路由组装 LlmRouter 与 attempts 落账。"

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from campusqa_shared.db.model_route import ModelRoute
from campusqa_shared.llm.health_gate import ConsecutiveHealthGate, probe_routes_for_admission
from campusqa_shared.llm.llm_errors import LlmConfigurationError
from campusqa_shared.llm.llm_router import LlmRouter
from campusqa_shared.llm.llm_types import LlmAttemptRecord, LlmRouteConfig
from campusqa_shared.model_route_rules import (
    RESERVED_PRIMARY_PRIORITY,
    RouteRuleError,
    model_route_endpoint,
    resolve_registered_model_key,
    validate_route_base_url,
)

logger = logging.getLogger(__name__)

PRIMARY_ROUTE_NAME = "deepseek-primary"
PRIMARY_API_KEY_ENV = "DEEPSEEK_API_KEY"


@dataclass(frozen=True, slots=True)
class RuntimeRouteResolution:
    "解析出的候选路由及被跳过的 DB 备用脱敏原因。"

    routes: list[LlmRouteConfig]
    skipped: list[dict[str, str]]
    revisions: dict[str, int]


class RouteRuntimeSettingsProtocol(Protocol):
    """两端 Settings 共享的路由运行时字段结构协议。"""

    campusqa_model_route_keys: Any
    model_api_key_values: Any
    deepseek_api_key: Any
    deepseek_base_url: Any
    llm_trust_env: bool
    llm_connect_timeout_seconds: Any
    llm_read_timeout_seconds: Any
    llm_max_retries: Any
    llm_retry_backoff_seconds: Any
    llm_max_tokens: Any
    deepseek_model: Any
    llm_self_check_timeout_seconds: Any

    def model_api_key_values(self) -> dict[str, str]: ...


def build_primary_route_config(settings: RouteRuntimeSettingsProtocol) -> LlmRouteConfig:
    "从环境变量配置构造主路由；未配置模型或密钥时抛 LLM_UNAVAILABLE 配置错误。"

    model = (settings.deepseek_model or "").strip()
    api_key = settings.deepseek_api_key.get_secret_value()
    if not model or not api_key.strip():
        raise LlmConfigurationError(
            "环境变量主模型 DEEPSEEK_MODEL 或 DEEPSEEK_API_KEY 未配置或为空",
            route_name=PRIMARY_ROUTE_NAME,
            model=model,
        )
    try:
        clean_base = validate_route_base_url(settings.deepseek_base_url)
    except RouteRuleError as exc:
        raise LlmConfigurationError(
            exc.safe_message, route_name=PRIMARY_ROUTE_NAME, model=model
        ) from None
    return LlmRouteConfig(
        name=PRIMARY_ROUTE_NAME,
        base_url=clean_base,
        model=model,
        api_key_env=PRIMARY_API_KEY_ENV,
        api_key=SecretStr(api_key),
        priority=RESERVED_PRIMARY_PRIORITY,
        trust_env=settings.llm_trust_env,
    )


async def resolve_runtime_routes(
    session: AsyncSession,
    *,
    settings: RouteRuntimeSettingsProtocol | None = None,
) -> RuntimeRouteResolution:
    "读取 RouteRuntimeSettingsProtocol 解析的主路由与已启用、健康且经登记的备用路由。"

    if settings is None:
        raise ValueError("settings must be explicitly provided")
    cfg = settings
    approved_map = cfg.campusqa_model_route_keys
    secret_source = cfg.model_api_key_values()
    primary = build_primary_route_config(cfg)
    primary_endpoint = model_route_endpoint(primary.base_url)

    rows = (
        await session.scalars(
            select(ModelRoute)
            .where(ModelRoute.enabled.is_(True))
            .order_by(ModelRoute.priority.asc(), ModelRoute.id.asc())
        )
    ).all()

    backups: list[LlmRouteConfig] = []
    skipped: list[dict[str, str]] = []
    revisions: dict[str, int] = {}
    used_priorities: set[int] = {primary.priority}

    for row in rows:
        ref = row.api_key_ref
        if row.health_status != "healthy":
            reason = "ROUTE_NOT_HEALTHY"
        elif row.priority in used_priorities or row.priority < RESERVED_PRIMARY_PRIORITY:
            reason = "PRIORITY_CONFLICT_OR_RESERVED"
        elif row.name == PRIMARY_ROUTE_NAME:
            reason = "RESERVED_PRIMARY_NAME"
        else:
            try:
                endpoint = model_route_endpoint(row.base_url)
                key = resolve_registered_model_key(
                    ref,
                    row.base_url,
                    approved_map=approved_map,
                    secret_source=secret_source,
                )
            except RouteRuleError as exc:
                reason = (
                    "INVALID_BASE_URL" if exc.field == "baseUrl" else "API_KEY_REF_UNCONFIGURED"
                )
            else:
                if (
                    endpoint.scheme == primary_endpoint.scheme
                    and endpoint.netloc == primary_endpoint.netloc
                ):
                    reason = "SHARED_PRIMARY_ORIGIN"
                else:
                    backups.append(
                        LlmRouteConfig(
                            name=row.name,
                            base_url=row.base_url,
                            model=row.model_name,
                            api_key_env=ref,
                            api_key=SecretStr(key),
                            priority=row.priority,
                            trust_env=cfg.llm_trust_env,
                        )
                    )
                    used_priorities.add(row.priority)
                    revisions[row.name] = row.revision
                    continue

        skipped.append({"routeName": row.name, "apiKeyRef": ref, "reason": reason})
        logger.info("runtime model route skipped reason=%s", reason)

    backups.sort(key=lambda r: r.priority)
    return RuntimeRouteResolution(routes=[primary, *backups], skipped=skipped, revisions=revisions)


async def refresh_runtime_route_health(
    session_factory: async_sessionmaker[AsyncSession],
    health_gate: ConsecutiveHealthGate,
    *,
    settings: RouteRuntimeSettingsProtocol | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LlmRouteConfig]:
    "读取一份路由快照，释放数据库连接后进行一轮固定文本探测。"
    if settings is None:
        raise ValueError("settings must be explicitly provided")
    cfg = settings
    async with session_factory() as session:
        resolution = await resolve_runtime_routes(session, settings=cfg)
    return await probe_routes_for_admission(
        resolution.routes,
        health_gate,
        revisions=resolution.revisions,
        timeout_seconds=cfg.llm_self_check_timeout_seconds,
        connect_timeout_seconds=cfg.llm_connect_timeout_seconds,
        transport=transport,
    )


async def build_runtime_router(
    session: AsyncSession,
    *,
    health_gate: ConsecutiveHealthGate,
    settings: RouteRuntimeSettingsProtocol | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    require_backup: bool = False,
) -> LlmRouter:
    "从已通过连续探测的当前路由组装新请求使用的路由器。"

    if settings is None:
        raise ValueError("settings must be explicitly provided")
    cfg = settings
    resolution = await resolve_runtime_routes(session, settings=cfg)
    admitted = [
        route
        for route in resolution.routes
        if health_gate.admits_route(route, resolution.revisions.get(route.name))
    ]
    if require_backup and not any(route.priority > RESERVED_PRIMARY_PRIORITY for route in admitted):
        raise LlmConfigurationError(
            "暂无通过连续健康探测的备用模型路由",
            route_name=PRIMARY_ROUTE_NAME,
            model=cfg.deepseek_model,
        )
    if not admitted:
        raise LlmConfigurationError(
            "暂无通过连续健康探测的模型路由",
            route_name=PRIMARY_ROUTE_NAME,
            model=cfg.deepseek_model,
        )
    return LlmRouter(
        admitted,
        connect_timeout=cfg.llm_connect_timeout_seconds,
        read_timeout=cfg.llm_read_timeout_seconds,
        max_retries=cfg.llm_max_retries,
        retry_backoff=cfg.llm_retry_backoff_seconds,
        default_max_tokens=cfg.llm_max_tokens,
        transport=transport,
    )


def serialize_model_attempts(
    attempts: Iterable[LlmAttemptRecord],
    *,
    selected_route_name: str | None = None,
) -> list[dict[str, Any]]:
    """映射为 chat_messages.trace["modelAttempts"] 的安全 JSON 结构。

    仅输出契约白名单字段；usage 未知记 None（不填 0），绝不包含密钥、请求头或原始异常文本。
    """

    items = list(attempts)
    selected_index: int | None = None
    for idx, item in enumerate(items):
        if not item.ok:
            continue
        if selected_route_name is None or item.route_name == selected_route_name:
            selected_index = idx
    result: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        usage = item.usage
        result.append(
            {
                "routeName": item.route_name,
                "model": item.model,
                "ok": bool(item.ok),
                "category": item.category,
                "status": item.upstream_status,
                "latencyMs": max(0, int(item.latency_ms)),
                "promptTokens": usage.prompt_tokens if usage is not None else None,
                "completionTokens": (usage.completion_tokens if usage is not None else None),
                "totalTokens": usage.total_tokens if usage is not None else None,
                "selected": idx == selected_index,
            }
        )
    return result


def build_model_attempts_trace(
    attempts: Iterable[LlmAttemptRecord],
    *,
    selected_route_name: str | None = None,
) -> dict[str, Any]:
    "生成可合并进 chat_messages.trace 的字段片段。"

    return {
        "modelAttempts": serialize_model_attempts(attempts, selected_route_name=selected_route_name)
    }
