"""G2-C 文档、知识块和版本管理接口的请求/响应模型。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from app.schemas.common import Page, Schema


def validate_bigint_text(value: object, *, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{field} 必须是十进制正整数字符串")
    text = str(value).strip()
    if not text.isdigit() or text.startswith("0") or len(text) > 19:
        raise ValueError(f"{field} 必须是十进制正整数字符串")
    number = int(text)
    if number > 2**63 - 1:
        raise ValueError(f"{field} 超出范围")
    return str(number)


IdStr = Annotated[
    str,
    Field(pattern=r"^[1-9][0-9]{0,18}$"),
]


class Policy(Schema):
    valid_from: date | None = Field(default=None, alias="validFrom")
    valid_to: date | None = Field(default=None, alias="validTo")
    audiences: list[Literal["undergraduate", "graduate", "staff"]] = Field(default_factory=list)
    grades: list[int] = Field(default_factory=list)
    campuses: list[str] = Field(default_factory=list)
    supersedes_id: IdStr | None = Field(default=None, alias="supersedesId")

    @field_validator("grades")
    @classmethod
    def grades_valid(cls, values: list[int]) -> list[int]:
        if any(isinstance(v, bool) or not 1000 <= v <= 9999 for v in values):
            raise ValueError("grades 必须是四位入学年份")
        return list(dict.fromkeys(values))

    @field_validator("campuses")
    @classmethod
    def campuses_valid(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values]
        if any(not v or len(v) > 80 for v in cleaned):
            raise ValueError("campuses 必须是非空规范校区名")
        return list(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def dates_valid(self) -> Self:
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("validFrom 不得晚于 validTo")
        return self


DocKind = Literal["policy", "guide", "reference", "form"]


class DocumentPatch(Schema):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    dept_id: IdStr | None = Field(default=None, alias="deptId")
    topic_id: IdStr | None = Field(default=None, alias="topicId")
    policy: Policy | None = None
    policy_no: str | None = Field(default=None, alias="policyNo", max_length=100)
    source_url: str | None = Field(default=None, alias="sourceUrl", max_length=2048)
    issued_on: date | None = Field(default=None, alias="issuedOn")
    issuer: str | None = Field(default=None, alias="issuer")
    doc_kind: str | None = Field(default=None, alias="docKind")

    @model_validator(mode="after")
    def non_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("至少提交一个可修改字段")
        return self


class PublishRequest(Schema):
    version_no: int = Field(alias="versionNo", ge=1)
    reason: str | None = Field(default=None, max_length=500)
    long_term_valid_confirmed: bool = Field(default=False, alias="longTermValidConfirmed")
    scope_verified: bool = Field(default=False, alias="scopeVerified")
    confirm_no_text_pages: bool = Field(default=False, alias="confirmNoTextPages")
    confirm_reason: str | None = Field(default=None, max_length=500, alias="confirmReason")


class DisableRequest(Schema):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason 不得为空")
        return value.strip()


class ReprocessRequest(Schema):
    pass


class RollbackRequest(Schema):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason 不得为空")
        return value.strip()


class VersionUploadMeta(Schema):
    summary: str | None = Field(default=None, max_length=500)


class AddChunkRequest(Schema):
    version_no: int = Field(alias="versionNo", ge=1)
    section_title: str | None = Field(default=None, alias="sectionTitle", max_length=255)
    char_start: int = Field(alias="charStart", ge=0)
    char_end: int = Field(alias="charEnd", ge=1)


class EditChunkRequest(Schema):
    content: str | None = Field(default=None, max_length=20000)
    section_title: str | None = Field(default=None, alias="sectionTitle", max_length=255)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def has_change(self) -> Self:
        if self.content is None and self.section_title is None:
            raise ValueError("至少提交 content 或 sectionTitle")
        if self.content is not None and not self.content.strip():
            raise ValueError("content 不得为空")
        if not self.reason.strip():
            raise ValueError("reason 必填且不得为空白")
        return self


class MergeChunksRequest(Schema):
    chunk_ids: list[IdStr] = Field(alias="chunkIds", min_length=2, max_length=100)
    revision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class SplitChunkRequest(Schema):
    offset: int = Field(ge=1)
    revision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class DocumentSummary(Schema):
    id: str
    title: str
    dept_id: str = Field(alias="deptId")
    topic_id: str = Field(alias="topicId")
    status: str
    publish_status: str = Field(alias="publishStatus")
    version_no: int | None = Field(alias="versionNo")
    published_version_no: int | None = Field(alias="publishedVersionNo")
    revision: int
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    issuer: str | None = None
    doc_kind: DocKind = Field(default="policy", alias="docKind")


class PageReportPageOut(Schema):
    # 数据库 page_report 的 JSONB 键为 camelCase，Python 属性保持 snake_case + alias 风格。
    page_no: int = Field(alias="pageNo")
    char_count: int = Field(alias="charCount")
    block_count: int = Field(alias="blockCount")


class PageReportFurnitureItemOut(Schema):
    page_no: int = Field(alias="pageNo")
    bbox: list[float]
    text: str
    reason: str


class PageReportOut(Schema):
    layout_version: str = Field(alias="layoutVersion")
    parser_engine: str = Field(alias="parserEngine")
    page_count: int = Field(alias="pageCount")
    char_count: int = Field(alias="charCount")
    no_text_pages: list[int] = Field(alias="noTextPages")
    pages: list[PageReportPageOut]
    furniture_count: int = Field(alias="furnitureCount")
    furniture_char_count: int = Field(alias="furnitureCharCount")
    furniture_items: list[PageReportFurnitureItemOut] = Field(alias="furnitureItems")
    layout_fallback: bool = Field(alias="layoutFallback")
    layout_fallback_pages: list[int] = Field(alias="layoutFallbackPages")


class DocumentDetail(DocumentSummary):
    uploaded_by: str = Field(alias="uploadedBy")
    file_name: str = Field(alias="fileName")
    file_type: str = Field(alias="fileType")
    file_size: int = Field(alias="fileSize")
    progress: int
    step: str
    error_code: str | None = Field(default=None, alias="errorCode")
    error_msg: str | None = Field(default=None, alias="errorMsg")
    policy: Policy
    policy_no: str | None = Field(default=None, alias="policyNo")
    source_url: str | None = Field(default=None, alias="sourceUrl")
    issued_on: date | None = Field(default=None, alias="issuedOn")
    chunk_count: int = Field(alias="chunkCount")
    page_report: PageReportOut | None = Field(default=None, alias="pageReport")
    page_gate: str | None = Field(default=None, alias="pageGate")
    extracted_text: str | None = Field(default=None, alias="extractedText")


class DocumentPage(Page[DocumentSummary]):
    pass


class ChunkOut(Schema):
    id: str
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    chunk_index: int = Field(alias="chunkIndex")
    section_title: str | None = Field(default=None, alias="sectionTitle")
    page_start: int | None = Field(default=None, alias="pageStart")
    page_end: int | None = Field(default=None, alias="pageEnd")
    char_start: int = Field(alias="charStart")
    char_end: int = Field(alias="charEnd")
    content: str
    revision: int


class ChunkListOut(Schema):
    items: list[ChunkOut]
    page: int
    page_size: int = Field(alias="pageSize")
    total: int
    version_no: int = Field(alias="versionNo")
    revision: int


class ChunkOperationOut(Schema):
    items: list[ChunkOut]


class PublishOut(Schema):
    id: str
    version_no: int = Field(alias="versionNo")
    publish_status: str = Field(alias="publishStatus")
    revision: int
    issuer: str | None = None
    doc_kind: DocKind = Field(default="policy", alias="docKind")


class VersionOut(Schema):
    id: str
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    change_type: str = Field(alias="changeType")
    summary: str | None
    status: str
    stage: str
    progress: int
    chunk_count: int = Field(alias="chunkCount")
    file_name: str = Field(alias="fileName")
    file_type: str = Field(alias="fileType")
    file_size: int = Field(alias="fileSize")
    created_at: datetime = Field(alias="createdAt")
    published_at: datetime | None = Field(default=None, alias="publishedAt")
    issuer: str | None = None
    doc_kind: DocKind = Field(default="policy", alias="docKind")


class VersionPage(Page[VersionOut]):
    pass


class ChunkDiffEntry(Schema):
    id: str
    chunk_index: int = Field(alias="chunkIndex")
    section_title: str | None = Field(default=None, alias="sectionTitle")
    page_start: int | None = Field(default=None, alias="pageStart")
    page_end: int | None = Field(default=None, alias="pageEnd")
    char_start: int | None = Field(default=None, alias="charStart")
    char_end: int | None = Field(default=None, alias="charEnd")
    content: str
    revision: int


class ChunkDiffChange(Schema):
    chunk_index: int = Field(alias="chunkIndex")
    from_chunk: ChunkDiffEntry = Field(alias="from")
    to_chunk: ChunkDiffEntry = Field(alias="to")
    changed_fields: list[str] = Field(default_factory=list, alias="changedFields")


class PolicyDiffEntry(Schema):
    from_value: Any = Field(alias="from")
    to_value: Any = Field(alias="to")


class VersionDiffOut(Schema):
    document_id: str = Field(alias="documentId")
    from_version_no: int = Field(alias="fromVersionNo")
    to_version_no: int = Field(alias="toVersionNo")
    added: list[ChunkDiffEntry]
    removed: list[ChunkDiffEntry]
    changed: list[ChunkDiffChange]
    policy_diff: dict[str, PolicyDiffEntry] = Field(alias="policyDiff")
    related_faq_count: int | None = Field(default=None, alias="relatedFaqCount")
    faq_comparison_available: bool = Field(alias="faqComparisonAvailable")
    faq_unavailable_reason: str | None = Field(default=None, alias="faqUnavailableReason")
