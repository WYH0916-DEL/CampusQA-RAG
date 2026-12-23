"FR-A08 model_routes 共享领域校验与纯函数规则（管理端与运行时解析共用）。"

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from campusqa_shared.llm.llm_errors import LlmConfigurationError
from campusqa_shared.llm.openai_chat import validate_base_url

PROVIDER_WHITELIST: frozenset[str] = frozenset({"openai-compatible"})
HEALTH_STATUSES: frozenset[str] = frozenset({"unknown", "healthy", "unhealthy"})
API_KEY_REF_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
API_KEY_REF_MAX_LENGTH = 128
RESERVED_PRIMARY_PRIORITY = 1
SELF_CHECK_PROMPT = "请只回复两个字：正常，不要任何解释。"
SELF_CHECK_MAX_TOKENS = 8


class RouteRuleError(ValueError):
    "带稳定错误码与目标字段的安全校验错误，不携带密钥或原始上游响应。"

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.safe_message = message
        self.field = field


@dataclass(frozen=True, slots=True)
class RouteHealthView:
    "最后有效主路由判定所需的最小只读视图。"

    id: int
    enabled: bool
    health_status: str


def validate_provider(provider: str) -> str:
    trimmed = provider.strip()
    if trimmed not in PROVIDER_WHITELIST:
        raise RouteRuleError(
            422,
            "INVALID_ROUTE",
            f"provider 仅支持已实现适配器：{', '.join(sorted(PROVIDER_WHITELIST))}",
            field="provider",
        )
    return trimmed


def validate_api_key_ref_format(api_key_ref: str) -> str:
    trimmed = api_key_ref.strip()
    if (
        not trimmed
        or len(trimmed) > API_KEY_REF_MAX_LENGTH
        or not API_KEY_REF_PATTERN.fullmatch(trimmed)
        or "sk-" in trimmed.lower()
    ):
        raise RouteRuleError(
            422,
            "INVALID_ROUTE",
            "apiKeyRef 必须是合法环境变量名（^[A-Z_][A-Z0-9_]*$），禁止明文密钥",
            field="apiKeyRef",
        )
    return trimmed


def ensure_api_key_ref_configured(
    api_key_ref: str, environ: Mapping[str, str] | None = None
) -> str:
    env = os.environ if environ is None else environ
    ref = validate_api_key_ref_format(api_key_ref)
    value = env.get(ref, "")
    if not value or not value.strip():
        raise RouteRuleError(
            422,
            "INVALID_ROUTE",
            f"环境变量 {ref} 未配置或为空",
            field="apiKeyRef",
        )
    return ref


def validate_route_base_url(base_url: str) -> str:
    try:
        return validate_base_url(base_url, route_name="route", model="")
    except LlmConfigurationError as exc:
        raise RouteRuleError(
            422, "INVALID_ROUTE", exc.safe_message, field="baseUrl"
        ) from exc


def validate_priority_value(priority: int, *, enabled: bool) -> int:
    if isinstance(priority, bool) or not isinstance(priority, int) or priority <= 0:
        raise RouteRuleError(
            422, "VALIDATION_ERROR", "priority 必须为正整数", field="priority"
        )
    if enabled and priority == RESERVED_PRIMARY_PRIORITY:
        raise RouteRuleError(
            409,
            "ROUTE_CONFLICT",
            f"priority={RESERVED_PRIMARY_PRIORITY} 保留给环境变量主路由，启用路由 priority 须 >=2",
            field="priority",
        )
    return priority


def assert_last_effective_route(
    before: Sequence[RouteHealthView], after: Sequence[RouteHealthView]
) -> None:
    """停用最后有效主路由保护（纯函数）。

    有效可用路由定义为 enabled=True 且 health_status='healthy'。
    当变更前存在启用路由、或存在有效可用路由，而变更后对应集合变空时拒绝。
    """

    enabled_before = sum(1 for r in before if r.enabled)
    enabled_after = sum(1 for r in after if r.enabled)
    healthy_before = sum(1 for r in before if r.enabled and r.health_status == "healthy")
    healthy_after = sum(1 for r in after if r.enabled and r.health_status == "healthy")
    if (enabled_before > 0 and enabled_after == 0) or (
        healthy_before > 0 and healthy_after == 0
    ):
        raise RouteRuleError(
            409,
            "INVALID_TRANSITION",
            "不得停用最后一个有效主路由：停用后须至少保留一条 enabled=true 且健康的路由",
            field="enabled",
        )
