"""兼容层：唯一实现已下沉 campusqa_shared.rag.generate（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.generate import (
    PROMPT_VERSION,
    SYSTEM_RULES,
    ContextTurn,
    EvidenceCandidate,
    SemanticFrame,
    build_prompt_messages,
)

__all__ = [
    "ContextTurn",
    "PROMPT_VERSION",
    "EvidenceCandidate",
    "SemanticFrame",
    "SYSTEM_RULES",
    "build_prompt_messages",
]
