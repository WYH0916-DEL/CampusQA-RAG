"模型集成层类型 re-export；定义已迁移至共享包 campusqa_shared.llm。"

from campusqa_shared.llm.llm_types import (
    LlmAttemptRecord,
    LlmCompletion,
    LlmRouteConfig,
    LlmStreamEvent,
    LlmStreamEventType,
    LlmUsage,
)

__all__ = [
    "LlmAttemptRecord",
    "LlmCompletion",
    "LlmRouteConfig",
    "LlmStreamEvent",
    "LlmStreamEventType",
    "LlmUsage",
]
