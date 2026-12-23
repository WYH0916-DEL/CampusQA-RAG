"""OpenAI 兼容模型适配器与主备路由共享实现。"""

from campusqa_shared.llm.llm_errors import (
    LLM_ERROR_CODE,
    LlmConfigurationError,
    LlmError,
    LlmHttpStatusError,
    LlmResponseFormatError,
    LlmStreamInterruptedError,
    LlmTransportError,
)
from campusqa_shared.llm.llm_router import (
    LlmRouter,
    LlmSettingsProtocol,
    build_route_configs,
)
from campusqa_shared.llm.llm_types import (
    LlmAttemptRecord,
    LlmCompletion,
    LlmRouteConfig,
    LlmStreamEvent,
    LlmStreamEventType,
    LlmUsage,
)
from campusqa_shared.llm.openai_chat import (
    OpenAICompatibleChatClient,
    SseFrameParser,
    chat_completions_url,
    validate_base_url,
)

__all__ = [
    "LLM_ERROR_CODE",
    "LlmAttemptRecord",
    "LlmCompletion",
    "LlmConfigurationError",
    "LlmError",
    "LlmHttpStatusError",
    "LlmResponseFormatError",
    "LlmRouteConfig",
    "LlmRouter",
    "LlmSettingsProtocol",
    "LlmStreamEvent",
    "LlmStreamEventType",
    "LlmStreamInterruptedError",
    "LlmTransportError",
    "LlmUsage",
    "OpenAICompatibleChatClient",
    "SseFrameParser",
    "build_route_configs",
    "chat_completions_url",
    "validate_base_url",
]
