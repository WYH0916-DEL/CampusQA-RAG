"""SSE 帧编码函数与共享完整句切分/重排工具兼容导出。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from campusqa_shared.rag.sentence import (
    MAX_UNPUNCTUATED_LENGTH,
    SentenceBuffer,
    relabel_sentence,
)
from pydantic import BaseModel

__all__ = [
    "MAX_UNPUNCTUATED_LENGTH",
    "SentenceBuffer",
    "encode_sse_comment",
    "encode_sse_event",
    "relabel_sentence",
]


def encode_sse_event(event_name: str, data: Mapping[str, Any] | BaseModel) -> bytes:
    """编码单行 JSON 的标准 SSE 帧（UTF-8 字节）。"""

    payload_dict = (
        data.model_dump(mode="json", by_alias=True) if isinstance(data, BaseModel) else dict(data)
    )
    payload = json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event_name}\ndata: {payload}\n\n".encode()


def encode_sse_comment(text: str) -> bytes:
    """编码冒号开头的 SSE 注释保活帧（前端 SseParser 自动忽略）。"""

    safe = text.replace("\r", " ").replace("\n", " ")
    return f": {safe}\n\n".encode()
