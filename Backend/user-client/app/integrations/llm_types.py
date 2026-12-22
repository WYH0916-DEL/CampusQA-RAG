"模型集成层不可变数据结构；路由同时保留凭据环境变量名引用（apiKeyRef）。"

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import SecretStr


@dataclass(frozen=True, slots=True)
class LlmRouteConfig:
    "一条主/备模型路由；api_key 不参与 repr，api_key_env 对应契约 apiKeyRef。"

    name: str
    base_url: str
    model: str
    api_key_env: str
    api_key: SecretStr = field(repr=False)
    priority: int = 0

    @property
    def enabled(self) -> bool:
        return bool(self.api_key.get_secret_value().strip()) and bool(self.model.strip())


@dataclass(frozen=True, slots=True)
class LlmUsage:
    "Token 用量；上游未提供时字段为 None（未知），严禁用 0 冒充。"

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None

    @classmethod
    def from_payload(cls, raw: object) -> LlmUsage | None:
        if not isinstance(raw, dict):
            return None

        def _int(key: str) -> int | None:
            value = raw.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
            return None

        parsed = cls(_int("prompt_tokens"), _int("completion_tokens"), _int("total_tokens"))
        if (
            parsed.prompt_tokens is None
            and parsed.completion_tokens is None
            and parsed.total_tokens is None
        ):
            return None
        return parsed


@dataclass(frozen=True, slots=True)
class LlmCompletion:
    "非流式调用完整结果，model 为上游返回的实际模型标识。"

    text: str
    model: str
    finish_reason: str | None
    usage: LlmUsage | None
    route_name: str
    latency_ms: int


class LlmStreamEventType(StrEnum):
    DELTA = "delta"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class LlmStreamEvent:
    "流式事件：DELTA 只含增量文本；DONE 汇总实际模型、结束原因、用量与耗时。"

    type: LlmStreamEventType
    delta: str = ""
    model: str = ""
    finish_reason: str | None = None
    usage: LlmUsage | None = None
    first_token_ms: int | None = None
    latency_ms: int = 0
