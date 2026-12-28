"""知识库只读接口的响应 DTO 与查询参数约束。

冻结口径（G2-D）：
- ID 一律为十进制正整数字符串（1～9223372036854775807），前端不得转 JS Number；
- 选项接口只返回启用字典项，按 sortOrder、id 升序，按 04 契约以非分页裸数组输出；
- 文档列表只返回当前可见文档的卡片字段，不包含摘要、章节、policy 等详情字段；
- 空值显式输出 null，字段按 camelCase 传输。
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas.common import IdStr, Page, Schema, Timestamp

__all__ = [
    "ChunkDetail",
    "DepartmentItem",
    "DocumentChapterItem",
    "IdStr",
    "KbDocumentDetail",
    "KbDocumentItem",
    "KbDocumentPage",
    "KbSearchItem",
    "KbSearchPage",
    "PolicyInfo",
    "TopicItem",
]


class DepartmentItem(Schema):
    id: IdStr
    name: str
    sort_order: int = Field(alias="sortOrder", ge=0)


class TopicItem(Schema):
    id: IdStr
    name: str
    sort_order: int = Field(alias="sortOrder", ge=0)


class KbDocumentItem(Schema):
    id: IdStr
    title: str
    dept_id: IdStr = Field(alias="deptId")
    dept_name: str = Field(alias="deptName")
    topic_id: IdStr = Field(alias="topicId")
    topic_name: str = Field(alias="topicName")
    version_no: int = Field(alias="versionNo", ge=1)
    issuer: str | None = None
    doc_kind: Literal["policy", "guide", "reference", "form"] = Field(
        default="policy", alias="docKind"
    )


class KbDocumentPage(Page[KbDocumentItem]):
    pass


class KbSearchItem(Schema):
    document_id: IdStr = Field(alias="documentId")
    title: str
    chunk_id: IdStr = Field(alias="chunkId")
    section: str
    page_start: int | None = Field(default=None, alias="pageStart", ge=1)
    page_end: int | None = Field(default=None, alias="pageEnd", ge=1)
    snippet: str
    highlights: list[list[int]] = Field(default_factory=list)
    doc_kind: Literal["policy", "guide", "reference", "form"] = Field(
        default="policy", alias="docKind"
    )


class KbSearchPage(Page[KbSearchItem]):
    pass


class PolicyInfo(Schema):
    """政策适用条件与来源信息（04 契约 policy 结构）。"""

    policy_no: str | None = Field(default=None, alias="policyNo")
    issued_on: date | None = Field(default=None, alias="issuedOn")
    valid_from: date | None = Field(default=None, alias="validFrom")
    valid_to: date | None = Field(default=None, alias="validTo")
    audiences: list[str] = Field(default_factory=list)
    grades: list[int] = Field(default_factory=list)
    campuses: list[str] = Field(default_factory=list)
    source_url: str | None = Field(default=None, alias="sourceUrl")


class DocumentChapterItem(Schema):
    """文档章节定位项；无页码信息时回退为第 1 页，标题缺失回退文档标题。"""

    title: str
    page: int = Field(ge=1)


class KbDocumentDetail(Schema):
    """API-028 `GET /kb/documents/{id}` 详情 DTO。

    包含 04 契约核心字段（摘要、policy、versionNo、previewAvailable、章节数组），
    并附带阅读页直接渲染所需的只读派生字段（部门/主题名称、版本标签、有效期与统计），
    客户端可忽略不需要的新增字段。
    """

    id: IdStr
    title: str
    summary: str | None = None
    policy: PolicyInfo
    version_no: int = Field(alias="versionNo", ge=1)
    preview_available: bool = Field(alias="previewAvailable")
    chapters: list[DocumentChapterItem] = Field(default_factory=list)

    # 阅读页展示所需的只读派生字段
    dept_id: IdStr = Field(alias="deptId")
    dept_name: str = Field(alias="deptName")
    topic_id: IdStr = Field(alias="topicId")
    topic_name: str = Field(alias="topicName")
    version_label: str = Field(alias="versionLabel")
    issued_on: date | None = Field(default=None, alias="issuedOn")
    valid_from: date | None = Field(default=None, alias="validFrom")
    valid_to: date | None = Field(default=None, alias="validTo")
    pages: int = Field(ge=0)
    chunk_count: int = Field(alias="chunkCount", ge=0)
    updated_at: Timestamp = Field(alias="updatedAt")
    source: str | None = None
    file_type: str = Field(alias="fileType")
    issuer: str | None = None
    doc_kind: Literal["policy", "guide", "reference", "form"] = Field(
        default="policy", alias="docKind"
    )


class ChunkDetail(Schema):
    """API-030 `GET /kb/chunks/{id}` 块原文与引用快照统一 DTO。

    模式 A（`snapshot=false`）返回当前线上可用块正文 `content` 与线上版本 `policy`；
    模式 B（`snapshot=true`）只返回本人合法引用保留的摘录 `excerpt` 作为 `content` 降级展示，
    严格保留历史 `versionNo` 与快照元数据，绝不返回已下线块原文或改写跳新版。
    """

    chunk_id: IdStr = Field(alias="chunkId")
    id: IdStr
    document_id: IdStr = Field(alias="documentId")
    version_no: int = Field(alias="versionNo", ge=1)
    chunk_index: int | None = Field(default=None, alias="chunkIndex", ge=1)
    doc_title: str = Field(alias="docTitle")
    section: str
    page: int | None = None
    page_end: int | None = Field(default=None, alias="pageEnd")
    content: str
    excerpt: str | None = None
    snapshot: bool
    content_source: Literal["chunk", "citation_snapshot"] = Field(alias="contentSource")
    stale: bool
    stale_reason: str | None = Field(default=None, alias="staleReason")
    score: float | None = None
    current_version_no: int | None = Field(default=None, alias="currentVersionNo")
    policy: PolicyInfo | None = None
