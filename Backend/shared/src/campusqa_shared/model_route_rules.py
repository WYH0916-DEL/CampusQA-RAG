"FR-A08 model_routes 共享领域校验与纯函数规则（管理端与运行时解析共用）。"

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from campusqa_shared.llm.llm_errors import LlmConfigurationError
from campusqa_shared.llm.openai_chat import chat_completions_url, validate_base_url

PROVIDER_WHITELIST: frozenset[str] = frozenset({"openai-compatible"})
HEALTH_STATUSES: frozenset[str] = frozenset({"unknown", "healthy", "unhealthy"})
API_KEY_REF_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
API_KEY_REF_MAX_LENGTH = 128
MODEL_KEY_NAMESPACE_PREFIX = "LLM_"
ALLOWED_MODEL_KEY_REFS: frozenset[str] = frozenset({"DEEPSEEK_API_KEY", "AGNES_API_KEY"})
# 部署密钥即使被误写进 CAMPUSQA_MODEL_ROUTE_KEYS，也绝不能作为模型密钥外送。
FORBIDDEN_MODEL_KEY_REFS: frozenset[str] = frozenset(
    {
        "JWT_SECRET",
        "JWT_ALGORITHM",
        "DATABASE_URL",
        "CAMPUSQA_MIGRATION_DATABASE_URL",
        "CAMPUSQA_MODEL_ROUTE_KEYS",
        "CAMPUSQA_DB_BOOTSTRAP_PASSWORD",
        "CAMPUSQA_DB_MIGRATION_PASSWORD",
        "CAMPUSQA_DB_RUNTIME_PASSWORD",
        "CAMPUSQA_AUTH_TEST_DATABASE_URL",
        "CAMPUSQA_AUTH_TEST_APP_DATABASE_URL",
        "A08_USER_DATABASE_URL",
        "A08_CTR_DATABASE_URL",
        "A08_MIG_DATABASE_URL",
        "A08_CTR_RUNTIME_DATABASE_URL",
        "A08_MIG_RUNTIME_DATABASE_URL",
    }
)
FORBIDDEN_MODEL_KEY_PREFIXES: tuple[str, ...] = ("JWT_", "DATABASE_", "CAMPUSQA_", "A08_")
RESERVED_PRIMARY_PRIORITY = 1
MAX_ROUTE_PRIORITY = 2**31 - 1
SELF_CHECK_PROMPT = "请只回复两个字：正常，不要任何解释。"
SELF_CHECK_MAX_TOKENS = 256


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
        or not is_allowed_model_key_ref(trimmed)
    ):
        raise RouteRuleError(
            422,
            "INVALID_ROUTE",
            "apiKeyRef 仅允许模型密钥命名空间 LLM_* 或显式允许的模型密钥变量名，"
            "禁止引用通用部署密钥或明文密钥",
            field="apiKeyRef",
        )
    return trimmed


def is_allowed_model_key_ref(name: str) -> bool:
    """判断变量名是否属于允许读取的模型密钥命名空间。"""

    if not isinstance(name, str) or not name or not API_KEY_REF_PATTERN.fullmatch(name):
        return False
    if name in FORBIDDEN_MODEL_KEY_REFS:
        return False
    if name.startswith(FORBIDDEN_MODEL_KEY_PREFIXES):
        return False
    return name in ALLOWED_MODEL_KEY_REFS or name.startswith(MODEL_KEY_NAMESPACE_PREFIX)


def resolve_registered_model_key(
    api_key_ref: str,
    base_url: str,
    *,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> str:
    """使用 Settings 解析出的登记表和密钥读取源校验配对绑定并返回密钥。

    本函数不读取进程环境或文件；部署配置统一经 Settings 校验后显式传入，
    避免 .env 与 os.environ 双轨以及探测阶段二次读取环境变量。
    """

    ref = validate_api_key_ref_format(api_key_ref)
    if not isinstance(approved_map, Mapping):
        raise RouteRuleError(
            422, "INVALID_ROUTE", "模型路由密钥登记配置格式非法", field="CAMPUSQA_MODEL_ROUTE_KEYS"
        )
    approved_url = approved_map.get(ref)
    if not isinstance(approved_url, str):
        raise RouteRuleError(422, "INVALID_ROUTE", "模型密钥引用未登记", field="apiKeyRef")
    if model_route_endpoint(approved_url) != model_route_endpoint(base_url):
        raise RouteRuleError(422, "INVALID_ROUTE", "模型地址与登记地址不一致", field="baseUrl")

    raw_value = secret_source.get(ref, "")
    if isinstance(raw_value, SecretStr):
        value = raw_value.get_secret_value()
    elif isinstance(raw_value, str):
        value = raw_value
    else:
        value = ""
    if not value or not value.strip():
        raise RouteRuleError(
            422,
            "INVALID_ROUTE",
            "模型密钥引用未配置或为空",
            field="apiKeyRef",
        )
    return value


def validate_model_route_keys_registry(value: object) -> dict[str, str]:
    """校验 Settings 中的 CAMPUSQA_MODEL_ROUTE_KEYS 登记表，异常时不静默降级。"""

    if not isinstance(value, Mapping):
        raise ValueError("模型路由密钥登记必须是 keyRef 到 baseUrl 的 JSON 对象")
    normalized: dict[str, str] = {}
    for raw_ref, raw_url in value.items():
        if not isinstance(raw_ref, str) or not isinstance(raw_url, str) or not raw_url.strip():
            raise ValueError("模型路由密钥登记每项必须为非空字符串")
        try:
            ref = validate_api_key_ref_format(raw_ref)
            clean_url = validate_route_base_url(raw_url)
        except RouteRuleError as exc:
            raise ValueError(exc.safe_message) from None
        normalized[ref] = clean_url
    return normalized


def _route_address(base_url: str) -> tuple[str, httpx.URL]:
    try:
        clean_base = validate_base_url(base_url, route_name="route", model="")
    except LlmConfigurationError as exc:
        raise RouteRuleError(
            422, "INVALID_ROUTE", exc.safe_message, field="baseUrl"
        ) from None

    try:
        if (
            any(char in clean_base for char in "@?#")
            or any(ord(char) < 32 or ord(char) == 127 for char in clean_base)
            or urlsplit(clean_base).port == 0
        ):
            raise ValueError
        endpoint = httpx.URL(chat_completions_url(clean_base))
    except (httpx.InvalidURL, ValueError):
        raise RouteRuleError(
            422, "INVALID_ROUTE", "模型 Base URL 格式非法", field="baseUrl"
        ) from None
    return clean_base, endpoint


def validate_route_base_url(base_url: str) -> str:
    return _route_address(base_url)[0]


def model_route_endpoint(base_url: str) -> httpx.URL:
    """返回适配器实际请求的地址，供部署授权和同源检查使用。"""
    return _route_address(base_url)[1]


def validate_priority_value(priority: int, *, enabled: bool) -> int:
    if (
        isinstance(priority, bool)
        or not isinstance(priority, int)
        or not 1 <= priority <= MAX_ROUTE_PRIORITY
    ):
        raise RouteRuleError(
            422, "VALIDATION_ERROR", f"priority 须在 1～{MAX_ROUTE_PRIORITY} 内", field="priority"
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
