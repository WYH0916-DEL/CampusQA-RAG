"""会话管理与历史消息（API-005～009）的请求/响应 DTO 与常量。"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, StrictBool, field_validator, model_validator

from app.schemas.common import IdStr, Page, Schema, Timestamp

DEFAULT_SESSION_TITLE = "新会话"
MAX_TITLE_LENGTH = 80
MAX_KEYWORD_LENGTH = 80
MAX_CLIENT_REQUEST_ID_LENGTH = 128

ALLOWED_SESSION_QUERY_PARAMS = frozenset({"keyword", "page", "pageSize"})
ALLOWED_MESSAGE_QUERY_PARAMS = frozenset({"clientRequestId", "page", "pageSize"})


def _validate_title(value: str | None) -> str | None:
    """标题去首尾空白后必须为 1～80 码点；None 交由上层按字段规则处理。"""

    if value is None:
        return None
    stripped = value.strip()
    if not 1 <= len(stripped) <= MAX_TITLE_LENGTH:
        raise ValueError("标题去空白后长度须为 1～80 个字符")
    return stripped


class SessionCreate(Schema):
    """新建会话请求体：允许空对象 {}，title 显式 null 视同未传。"""

    title: str | None = None

    @field_validator("title")
    @classmethod
    def check_title(cls, value: str | None) -> str | None:
        return _validate_title(value)


class SessionUpdate(Schema):
    """重命名/置顶局部更新：至少提交一项，已提交字段不得为 null。"""

    title: str | None = None
    is_pinned: StrictBool | None = Field(default=None, alias="isPinned")

    @field_validator("title")
    @classmethod
    def check_title(cls, value: str | None) -> str | None:
        return _validate_title(value)

    @model_validator(mode="after")
    def check_at_least_one_non_null(self) -> Self:
        fields = self.model_fields_set
        if not fields:
            raise ValueError("至少提交 title 或 isPinned 一项")
        if "title" in fields and self.title is None:
            raise ValueError("title 不能为 null")
        if "is_pinned" in fields and self.is_pinned is None:
            raise ValueError("isPinned 不能为 null")
        return self


class SessionOut(Schema):
    """会话资料输出；包含 revision 供客户端构造 If-Match。"""

    id: IdStr
    title: str
    is_pinned: bool = Field(alias="isPinned")
    revision: int = Field(ge=1)
    created_at: Timestamp = Field(alias="createdAt")
    updated_at: Timestamp = Field(alias="updatedAt")


class SessionPage(Page[SessionOut]):
    """会话分页响应。"""


class CitationOut(Schema):
    """历史消息内嵌引用快照；citationId 为引用行 id，chunkId 为知识块 id。"""

    rank: int = Field(ge=1)
    citation_id: IdStr = Field(alias="citationId")
    document_id: str = Field(alias="documentId")
    chunk_id: str | None = Field(default=None, alias="chunkId")
    version_no: int = Field(alias="versionNo")
    doc_title: str = Field(alias="docTitle")
    section: str
    page: int | None = None
    page_end: int | None = Field(default=None, alias="pageEnd")
    score: float | None = None
    excerpt: str
    doc_kind: Literal["policy", "guide", "reference"] = Field(default="policy", alias="docKind")
    issuer: str | None = None


class ChatMessageOut(Schema):
    """历史消息输出；助手行 clientRequestId 回填同轮提问行键。"""

    id: IdStr
    session_id: IdStr = Field(alias="sessionId")
    client_request_id: str = Field(alias="clientRequestId")
    role: Literal["user", "assistant"]
    content: str
    status: Literal["streaming", "done", "error", "cancelled"]
    created_at: Timestamp = Field(alias="createdAt")
    topic_id: str | None = Field(default=None, alias="topicId")
    outcome: str | None = None
    error_code: str | None = Field(default=None, alias="errorCode")
    interrupted: bool = False
    truncated: bool = False
    conversational: bool = False
    choices: list[str] = Field(default_factory=list)
    citations: list[CitationOut] = Field(default_factory=list)


class ChatMessagePage(Page[ChatMessageOut]):
    """消息分页响应。"""

    title: str | None = None
    is_pinned: bool = Field(default=False, alias="isPinned")
