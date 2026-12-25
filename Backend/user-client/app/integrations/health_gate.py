"""兼容层：健康门实现已下沉 campusqa_shared.llm.health_gate。"""

from __future__ import annotations

from campusqa_shared.llm.health_gate import (
    SELF_CHECK_MAX_TOKENS,
    SELF_CHECK_PROMPT,
    ConsecutiveHealthGate,
    LlmError,
    LlmRouteConfig,
    OpenAICompatibleChatClient,
    logger,
    probe_routes_for_admission,
)

__all__ = [
    "LlmError",
    "LlmRouteConfig",
    "OpenAICompatibleChatClient",
    "SELF_CHECK_MAX_TOKENS",
    "SELF_CHECK_PROMPT",
    "logger",
    "ConsecutiveHealthGate",
    "probe_routes_for_admission",
]
