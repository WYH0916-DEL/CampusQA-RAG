"""兼容层：唯一实现已下沉 campusqa_shared.rag.context（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.context import (
    ContextTurn,
    ContextWindow,
    build_context_window,
)

__all__ = [
    "ContextTurn",
    "ContextWindow",
    "build_context_window",
]
