"RAG 各阶段的类型化边界；详细字段随对应 TODO 实现定稿。"

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any


class Outcome(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    CLARIFY = "clarify"
    REFUSED = "refused"


class StageTrace:
    "TODO：定义稳定的追踪模式，包含模型、配置、索引版本与耗时。"

    def __init__(self, *, turn_id: str) -> None:
        self.turn_id = turn_id
        self.stages: list[dict[str, Any]] = []


class RagTurnInput:
    "POST /api/v1/chat/sessions/{id}/messages（API-010）接受的输入。"

    def __init__(
        self,
        *,
        session_id: str,
        client_request_id: str,
        content: str,
        topic_id: str | None = None,
        as_of: date | None = None,
        clarifies_message_id: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.client_request_id = client_request_id
        self.content = content
        self.topic_id = topic_id
        self.as_of = as_of
        self.clarifies_message_id = clarifies_message_id
