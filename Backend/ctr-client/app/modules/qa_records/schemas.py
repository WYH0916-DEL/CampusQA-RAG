"""FR-A04 审计列表/详情响应 DTO（字段名为 camelCase 契约）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import Page, Schema


class QaRecordItem(Schema):
    message_id: str = Field(alias="messageId")
    question_id: str = Field(alias="questionId")
    user_id: str = Field(alias="userId")
    topic_id: str | None = Field(default=None, alias="topicId")
    question: str
    answer: str
    created_at: datetime = Field(alias="createdAt")
    status: str
    outcome: str | None = None
    satisfaction: Literal["up", "down", "none"]
    session_deleted: bool = Field(alias="sessionDeleted")


class QaRecordPage(Page[QaRecordItem]):
    pass


class CitationItem(Schema):
    id: str
    message_id: str = Field(alias="messageId")
    chunk_id: str | None = Field(default=None, alias="chunkId")
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    doc_title: str = Field(alias="docTitle")
    section_title: str | None = Field(default=None, alias="sectionTitle")
    page_start: int | None = Field(default=None, alias="pageStart")
    page_end: int | None = Field(default=None, alias="pageEnd")
    excerpt: str
    rank: int
    score: float | None = None
    created_at: datetime = Field(alias="createdAt")


class QualityMarkItem(Schema):
    id: str
    message_id: str = Field(alias="messageId")
    admin_id: str = Field(alias="adminId")
    reason: str
    note: str | None = None
    status: str
    resolved_by: str | None = Field(default=None, alias="resolvedBy")
    resolved_at: datetime | None = Field(default=None, alias="resolvedAt")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    revision: int


class CorrectionItem(Schema):
    id: str
    message_id: str = Field(alias="messageId")
    user_id: str = Field(alias="userId")
    kind: str
    content: str
    status: str
    handled_by: str | None = Field(default=None, alias="handledBy")
    handled_at: datetime | None = Field(default=None, alias="handledAt")
    resolution: str | None = None
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    revision: int


class QaRecordDetail(QaRecordItem):
    citations: list[CitationItem]
    quality_marks: list[QualityMarkItem] = Field(alias="qualityMarks")
    corrections: list[CorrectionItem]


class QualityMarkCreateRequest(Schema):
    reason: Literal["inaccurate", "incomplete", "off_topic", "bad_citation"]
    note: str | None = Field(default=None, max_length=1000)


class QualityMarkCreated(Schema):
    id: str
    message_id: str = Field(alias="messageId")
    status: Literal["open"]
    revision: int


class QualityMarkPage(Page[QualityMarkItem]):
    pass


class QualityMarkUpdateRequest(Schema):
    status: Literal["open", "resolved"]
    note: str = Field(min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def note_clean(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("note 不得为空")
        return cleaned
