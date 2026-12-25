"""兼容层：A07 七键 RagConfig 唯一实现已下沉 campusqa_shared.rag.config。"""

from __future__ import annotations

from campusqa_shared.rag.config import (
    RAG_CONFIG_KEYS,
    RagConfig,
    parse_rag_config_submission,
)

__all__ = [
    "RAG_CONFIG_KEYS",
    "RagConfig",
    "parse_rag_config_submission",
]
