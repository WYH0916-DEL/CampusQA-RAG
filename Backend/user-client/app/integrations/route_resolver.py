"运行时模型路由解析：环境变量主路由 + DB 启用备用路由组装 LlmRouter 与 attempts 落账。"

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from campusqa_shared.db.model_route import ModelRoute
from campusqa_shared.llm.llm_errors import LlmConfigurationError
from campusqa_shared.llm.llm_router import LlmRouter
from campusqa_shared.llm.llm_types import LlmAttemptRecord, LlmRouteConfig
from campusqa_shared.llm.openai_chat import validate_base_url
from campusqa_shared.model_route_rules import RESERVED_PRIMARY_PRIORITY
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings

logger = logging.getLogger(__name__)

PRIMARY_ROUTE_NAME = "deepseek-primary"
PRIMARY_API_KEY_ENV = "DEEPSEEK_API_KEY"


@dataclass(frozen=True, slots=True)
class RuntimeRouteResolution:
    "解析出的候选路由及被跳过的 DB 备用脱敏原因。"

    routes: list[LlmRouteConfig]
    skipped: list[dict[str, str]]


def build_primary_route_config(settings: Settings) -> LlmRouteConfig:
    "从环境变量配置构造主路由；未配置模型或密钥时抛 LLM_UNAVAILABLE 配置错误。"

    model = (settings.deepseek_model or "").strip()
    base_url = (settings.deepseek_base_url or "").strip()
    api_key = settings.deepseek_api_key.get_secret_value()
    if not model or not api_key.strip():
        raise LlmConfigurationError(
            "环境变量主模型 DEEPSEEK_MODEL 或 DEEPSEEK_API_KEY 未配置或为空",
            route_name=PRIMARY_ROUTE_NAME,
            model=model,
        )
    try:
        clean_base = validate_base_url(
            base_url, route_name=PRIMARY_ROUTE_NAME, model=model
        )
    except LlmConfigurationError as exc:
        raise LlmConfigurationError(
            exc.safe_message, route_name=PRIMARY_ROUTE_NAME, model=model
        ) from exc
    return LlmRouteConfig(
        name=PRIMARY_ROUTE_NAME,
        base_url=clean_base,
        model=model,
        api_key_env=PRIMARY_API_KEY_ENV,
        api_key=SecretStr(api_key),
        priority=RESERVED_PRIMARY_PRIORITY,
    )


async def resolve_runtime_routes(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    environ: Mapping[str, str] | None = None,
) -> RuntimeRouteResolution:
    "读取环境变量主路由与 DB enabled=true 备用路由（按 priority 升序）。"

    cfg = settings or Settings()
    env = os.environ if environ is None else environ
    primary = build_primary_route_config(cfg)

    rows = (
        await session.scalars(
            select(ModelRoute)
            .where(ModelRoute.enabled.is_(True))
            .order_by(ModelRoute.priority.asc(), ModelRoute.id.asc())
        )
    ).all()

    backups: list[LlmRouteConfig] = []
    skipped: list[dict[str, str]] = []
    used_priorities: set[int] = {primary.priority}

    for row in rows:
        ref = row.api_key_ref
        reason: str | None = None
        if row.priority in used_priorities or row.priority < RESERVED_PRIMARY_PRIORITY:
            reason = "PRIORITY_CONFLICT_OR_RESERVED"
        else:
            key = env.get(ref, "")
            if not key or not key.strip():
                reason = "API_KEY_REF_UNCONFIGURED"
            else:
                try:
                    clean_base = validate_base_url(
                        row.base_url, route_name=row.name, model=row.model_name
                    )
                except LlmConfigurationError:
                    reason = "INVALID_BASE_URL"
                else:
                    backups.append(
                        LlmRouteConfig(
                            name=row.name,
                            base_url=clean_base,
                            model=row.model_name,
                            api_key_env=ref,
                            api_key=SecretStr(key),
                            priority=row.priority,
                        )
                    )
                    used_priorities.add(row.priority)
                    continue

        assert reason is not None
        skipped.append(
            {"routeName": row.name, "apiKeyRef": ref, "reason": reason}
        )
        logger.warning(
            "runtime model route skipped route=%s api_key_ref=%s reason=%s",
            row.name,
            ref,
            reason,
        )

    backups.sort(key=lambda r: r.priority)
    return RuntimeRouteResolution(routes=[primary, *backups], skipped=skipped)


async def build_runtime_router(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    environ: Mapping[str, str] | None = None,
    transport: Any = None,
    require_backup: bool = False,
) -> LlmRouter:
    "组装复用 LlmRouter 实例（不改动其选路、重试边界与防拼接语义）。"

    cfg = settings or Settings()
    resolution = await resolve_runtime_routes(
        session, settings=cfg, environ=environ
    )
    if require_backup and len(resolution.routes) < 2:
        raise LlmConfigurationError(
            "未配置已启用且密钥可用的备用模型路由",
            route_name=PRIMARY_ROUTE_NAME,
            model=cfg.deepseek_model,
        )
    return LlmRouter(
        resolution.routes,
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
                "completionTokens": (
                    usage.completion_tokens if usage is not None else None
                ),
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
        "modelAttempts": serialize_model_attempts(
            attempts, selected_route_name=selected_route_name
        )
    }
