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
    priority: int = 1
    trust_env: bool = True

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
class LlmAttemptRecord:
    "单次上游 HTTP 调用尝试记录；用于 AC-A08-06 分别记录各次上游消耗与 TC52 核对尝试次数。"

    attempt_no: int
    route_name: str
    model: str
    ok: bool
    category: str
    latency_ms: int
    upstream_status: int | None = None
    usage: LlmUsage | None = None


@dataclass(frozen=True, slots=True)
class LlmCompletion:
    "非流式调用完整结果，model 为上游返回的实际模型标识。"

    text: str
    model: str
    finish_reason: str | None
    usage: LlmUsage | None
    route_name: str
    latency_ms: int
    attempts: tuple[LlmAttemptRecord, ...] = ()


class LlmStreamEventType(StrEnum):
    "内部流事件类型；FINISHED 仅表示上游流结束且未持久化，不等于契约 SSE done 帧。"

    DELTA = "delta"
    FINISHED = "finished"


@dataclass(frozen=True, slots=True)
class LlmStreamEvent:
    "流式事件：DELTA 只含增量文本；FINISHED 汇总上游流结果、累计尝试记录与原始首块耗时。"

    type: LlmStreamEventType
    delta: str = ""
    model: str = ""
    finish_reason: str | None = None
    usage: LlmUsage | None = None
    first_raw_token_ms: int | None = None
    latency_ms: int = 0
    attempts: tuple[LlmAttemptRecord, ...] = ()
