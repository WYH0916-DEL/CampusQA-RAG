"""FAQ 审核工作区 DTO：来源版本、角标映射、状态与乐观锁。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.standard_questions.schemas import IdStr, QuestionText
from app.schemas.common import Page, Schema

FaqStatus = Literal["draft", "published", "review", "disabled"]
_CITATION_RE = re.compile(r"\[([0-9]+)\]")
MAX_ANSWER_LENGTH = 10000
MAX_CHUNK_IDS = 50


def validate_citation_mapping(answer: str, chunk_ids: list[str]) -> None:
    """Web 角标 [n] 必须与 chunkIds 按序号一一对应，且不能引用不存在的来源。"""

    if not chunk_ids:
        raise ValueError("chunkIds 至少包含一个来源知识块")
    if len(set(chunk_ids)) != len(chunk_ids):
        raise ValueError("chunkIds 不能包含重复知识块")
    markers = [int(value) for value in _CITATION_RE.findall(answer)]
    expected = set(range(1, len(chunk_ids) + 1))
    if not markers:
        raise ValueError("FAQ 答案至少包含一个 [n] 引用角标，并与 chunkIds 一一对应")
    if set(markers) != expected:
        raise ValueError("FAQ 答案中的 [n] 角标须与 chunkIds 序号一一对应")


def _clean_answer(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("答案必须为字符串")
    if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("答案含不可保存的控制字符")
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= MAX_ANSWER_LENGTH:
        raise ValueError(f"答案去除首尾空白后长度须为 1～{MAX_ANSWER_LENGTH} 字")
    return cleaned


AnswerText = Annotated[str, AfterValidator(_clean_answer)]
ChunkIds = Annotated[list[IdStr], Field(min_length=1, max_length=MAX_CHUNK_IDS)]


def _unique_chunk_ids(value: list[str]) -> list[str]:
    if len(set(value)) != len(value):
        raise PydanticCustomError("duplicate_chunks", "chunkIds 不能包含重复知识块")
    return value


UniqueChunkIds = Annotated[ChunkIds, AfterValidator(_unique_chunk_ids)]
_NULL_FIELD_MESSAGE = "字段不能为 null，如无需修改请省略该字段"


class FaqCreate(Schema):
    question: QuestionText = Field(description="公开 FAQ 问题，1～500 字")
    answer: AnswerText = Field(description="答案；[n] 角标必须与 chunkIds 序号一一对应")
    topic_id: IdStr = Field(alias="topicId", description="主题 ID")
    standard_question_id: IdStr | None = Field(
        default=None, alias="standardQuestionId", description="可选关联标准问题 ID"
    )
    document_id: IdStr = Field(alias="documentId", description="来源文档 ID")
    version_no: int = Field(alias="versionNo", ge=1, le=2_147_483_647)
    chunk_ids: UniqueChunkIds = Field(alias="chunkIds", description="来源知识块 ID 有序列表")

    @model_validator(mode="after")
    def _validate_citations(self) -> FaqCreate:
        validate_citation_mapping(self.answer, self.chunk_ids)
        return self


class FaqPatch(Schema):
    question: QuestionText | None = Field(default=None, description="问题；省略表示不改")
    answer: AnswerText | None = Field(default=None, description="答案；省略表示不改")
    topic_id: IdStr | None = Field(default=None, alias="topicId", description="主题 ID")
    standard_question_id: IdStr | None = Field(
        default=None, alias="standardQuestionId", description="关联标准问题 ID"
    )
    document_id: IdStr | None = Field(default=None, alias="documentId", description="来源文档 ID")
    version_no: int | None = Field(
        default=None, alias="versionNo", ge=1, le=2_147_483_647, description="来源修订号"
    )
    chunk_ids: UniqueChunkIds | None = Field(
        default=None, alias="chunkIds", description="来源知识块 ID 有序列表"
    )
    status: FaqStatus | None = Field(default=None, description="目标状态")

    @field_validator(
        "question",
        "answer",
        "topic_id",
        "standard_question_id",
        "document_id",
        "version_no",
        "chunk_ids",
        "status",
        mode="before",
    )
    @classmethod
    def _reject_null(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_field", _NULL_FIELD_MESSAGE)
        return value

    @model_validator(mode="after")
    def _validate_patch(self) -> FaqPatch:
        fields = self.model_fields_set
        if not fields:
            raise PydanticCustomError("empty_update", "至少提交一个可修改字段")
        if ("document_id" in fields) != ("version_no" in fields):
            raise PydanticCustomError(
                "source_pair",
                "修改来源时 documentId 与 versionNo 必须同时提交",
            )
        if "status" in fields and fields & {
            "question",
            "answer",
            "topic_id",
            "standard_question_id",
            "document_id",
            "version_no",
            "chunk_ids",
        }:
            raise PydanticCustomError(
                "content_status",
                "修改内容与状态流转请分开提交",
            )
        if self.answer is not None and self.chunk_ids is not None:
            validate_citation_mapping(self.answer, self.chunk_ids)
        return self


class FaqOut(Schema):
    id: IdStr
    question: str
    answer: str
    topic_id: IdStr = Field(alias="topicId")
    standard_question_id: IdStr | None = Field(default=None, alias="standardQuestionId")
    document_id: IdStr = Field(alias="documentId")
    version_no: int = Field(alias="versionNo", ge=1)
    chunk_ids: list[IdStr] = Field(alias="chunkIds")
    citation_count: int = Field(alias="citationCount", ge=1)
    status: FaqStatus
    enabled: bool
    revision: int = Field(ge=1)
    hit_count: int = Field(alias="hitCount", ge=0)
    created_by: IdStr = Field(alias="createdBy")
    created_by_name: str | None = Field(default=None, alias="createdByName")
    reviewed_by: IdStr | None = Field(default=None, alias="reviewedBy")
    reviewed_by_name: str | None = Field(default=None, alias="reviewedByName")
    reviewed_at: datetime | None = Field(default=None, alias="reviewedAt")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")

    @model_validator(mode="after")
    def _citation_count_matches(self) -> FaqOut:
        if self.citation_count != len(self.chunk_ids):
            raise ValueError("citationCount 与 chunkIds 数量不一致")
        return self


class FaqPage(Page[FaqOut]):
    pass


__all__ = [
    "FaqCreate",
    "FaqOut",
    "FaqPage",
    "FaqPatch",
    "FaqStatus",
    "IdStr",
    "QuestionText",
    "validate_citation_mapping",
]
