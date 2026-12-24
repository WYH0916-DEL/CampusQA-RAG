"""API-010 发问与 API-011 取消的请求/响应 DTO 与事件载荷模型。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import BEIJING_TZ, IdStr, Schema

MAX_ASK_CONTENT_LENGTH = 2000
SSE_HEARTBEAT_INTERVAL_SECONDS = 15.0
SSE_DB_HEARTBEAT_TOUCH_SECONDS = 20.0
STALE_STREAM_TIMEOUT_SECONDS = 120

STAGE_NAMES: tuple[str, ...] = ("rewrite", "retrieve", "rerank", "generate", "verify")

StageName = Literal["rewrite", "retrieve", "rerank", "generate", "verify"]
DoneOutcome = Literal["answered", "partial", "clarify", "refused", "unsupported"]


class AskRequest(Schema):
    """POST /chat/sessions/{id}/messages 请求体：拒绝系统提示与完整历史注入。"""

    client_request_id: str = Field(alias="clientRequestId")
    content: str
    topic_id: IdStr | None = Field(default=None, alias="topicId")
    as_of: date | None = Field(default=None, alias="asOf")
    clarifies_message_id: IdStr | None = Field(default=None, alias="clarifiesMessageId")

    @field_validator("client_request_id")
    @classmethod
    def check_client_request_id(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("clientRequestId 不能为空")
        try:
            return str(UUID(value.strip()))
        except ValueError:
            raise ValueError("clientRequestId 必须为合法 UUID") from None

    @field_validator("content")
    @classmethod
    def check_content(cls, value: str) -> str:
        stripped = value.strip()
        if not 1 <= len(stripped) <= MAX_ASK_CONTENT_LENGTH:
            raise ValueError("content 去空白后长度须为 1～2000 个字符")
        return stripped

    @field_validator("as_of")
    @classmethod
    def check_as_of_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > datetime.now(BEIJING_TZ).date():
            raise ValueError("asOf 不能晚于当前北京时间日期")
        return value


class StageEvent(Schema):
    stage: StageName
    ts: int


class TokenEvent(Schema):
    delta: str


CancelTurnTerminalStatus = Literal["done", "error", "cancelled"]


class CancelTurnRequest(Schema):
    """API-011 取消请求体：按 clientRequestId 定位本会话一轮提问。"""

    client_request_id: str = Field(alias="clientRequestId")

    @field_validator("client_request_id")
    @classmethod
    def check_client_request_id(cls, value: str) -> str:
        stripped = value.strip() if isinstance(value, str) else ""
        if not 1 <= len(stripped) <= 128:
            raise ValueError("clientRequestId 去空白后长度须为 1～128 个字符")
        return stripped


class CancelTurnResponse(Schema):
    """取消响应：状态保证为数据库已收敛的三终态之一。"""

    message_id: IdStr = Field(alias="messageId")
    status: CancelTurnTerminalStatus


class DoneEvent(Schema):
    message_id: str = Field(alias="messageId")
    outcome: DoneOutcome
    latency_ms: int = Field(alias="latencyMs", ge=0)
    token_count: int = Field(alias="tokenCount", ge=0)
    choices: list[str] | None = None


class SseErrorEvent(Schema):
    code: str
    message: str
    request_id: str = Field(alias="requestId")
    message_id: str | None = Field(default=None, alias="messageId")
