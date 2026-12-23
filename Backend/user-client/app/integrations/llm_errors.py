"模型调用异常体系 re-export；定义已迁移至共享包 campusqa_shared.llm。"

from campusqa_shared.llm.llm_errors import (
    LLM_ERROR_CODE,
    LlmConfigurationError,
    LlmError,
    LlmHttpStatusError,
    LlmResponseFormatError,
    LlmStreamInterruptedError,
    LlmTransportError,
)

__all__ = [
    "LLM_ERROR_CODE",
    "LlmConfigurationError",
    "LlmError",
    "LlmHttpStatusError",
    "LlmResponseFormatError",
    "LlmStreamInterruptedError",
    "LlmTransportError",
]
