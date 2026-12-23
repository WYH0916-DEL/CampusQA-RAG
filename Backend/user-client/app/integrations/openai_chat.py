"OpenAI 兼容 Chat Completions 适配器 re-export；实现已迁移至共享包 campusqa_shared.llm。"

from campusqa_shared.llm.openai_chat import (
    OpenAICompatibleChatClient,
    SseFrameParser,
    chat_completions_url,
    validate_base_url,
)

__all__ = [
    "OpenAICompatibleChatClient",
    "SseFrameParser",
    "chat_completions_url",
    "validate_base_url",
]
