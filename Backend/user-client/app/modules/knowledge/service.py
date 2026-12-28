"""知识库只读服务：业务日期计算、仓库调用与 DTO 映射。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from app.core.errors import AppError
from app.modules.knowledge.chunk_policy import ChunkNotFoundError, evaluate_chunk_detail
from app.modules.knowledge.preview import (
    OpenPreview,
    PreviewStorageError,
    PreviewUnavailableError,
    choose_preview_relative_path,
    open_preview_file,
)
from app.modules.knowledge.repository import (
    DepartmentRow,
    DocumentDetailRow,
    DocumentRow,
    KnowledgeRepository,
    KnowledgeStoreUnavailable,
    TopicRow,
)
from app.modules.knowledge.schemas import (
    ChunkDetail,
    DepartmentItem,
    DocumentChapterItem,
    KbDocumentDetail,
    KbDocumentItem,
    KbDocumentPage,
    KbSearchItem,
    KbSearchPage,
    PolicyInfo,
    TopicItem,
)
from app.modules.knowledge.search import SearchQueryError, build_snippet, clean_query, query_tokens

# 北京时间固定 UTC+8，无夏令时；不依赖 Windows 上的 IANA 时区数据库。
CHINA_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
SEARCH_MAX_RESULTS = 20


def current_business_date() -> date:
    """返回北京时间的业务日期，供政策有效期过滤使用。"""

    return datetime.now(CHINA_TZ).date()


def _unavailable_error() -> AppError:
    return AppError(503, "UNAVAILABLE", "知识库服务暂不可用，请稍后重试")


def _to_department_item(row: DepartmentRow) -> DepartmentItem:
    return DepartmentItem(id=str(row.id), name=row.name, sort_order=row.sort_order)


def _to_topic_item(row: TopicRow) -> TopicItem:
    return TopicItem(id=str(row.id), name=row.name, sort_order=row.sort_order)


def _to_document_item(row: DocumentRow) -> KbDocumentItem:
    return KbDocumentItem(
        id=str(row.id),
        title=row.title,
        dept_id=str(row.dept_id),
        dept_name=row.dept_name,
        topic_id=str(row.topic_id),
        topic_name=row.topic_name,
        version_no=row.version_no,
        issuer=getattr(row, "issuer", None),
        doc_kind=getattr(row, "doc_kind", None) or "policy",
    )


class KnowledgeService:
    """知识库只读编排。可见性过滤、排序与分页由仓库按冻结规则实现。"""

    def __init__(
        self,
        repository: KnowledgeRepository,
        today_provider: Callable[[], date] = current_business_date,
        file_root_provider: Callable[[], str] | None = None,
    ) -> None:
        self._repository = repository
        self._today_provider = today_provider
        self._file_root_provider = file_root_provider

    def _file_root(self) -> str:
        if self._file_root_provider is not None:
            return self._file_root_provider()
        from app.core.config import get_settings

        return get_settings().file_root

    async def _visible_detail_row(self, document_id: str) -> DocumentDetailRow:
        today = self._today_provider()
        try:
            row = await self._repository.get_visible_document_detail(
                document_id=int(document_id), today=today
            )
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        if row is None:
            # 防探测：草稿/未发布候选/停用/已删/过期/解析未就绪统一返回 404。
            raise AppError(404, "NOT_FOUND", "文档不存在或当前不可查看")
        return row

    async def list_departments(self) -> list[DepartmentItem]:
        try:
            rows = await self._repository.list_departments()
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return [_to_department_item(row) for row in rows]

    async def list_topics(self) -> list[TopicItem]:
        try:
            rows = await self._repository.list_topics()
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return [_to_topic_item(row) for row in rows]

    async def list_documents(
        self,
        *,
        dept_id: str | None,
        topic_id: str | None,
        page: int,
        page_size: int,
    ) -> KbDocumentPage:
        today = self._today_provider()
        try:
            rows, total = await self._repository.list_visible_documents(
                dept_id=int(dept_id) if dept_id is not None else None,
                topic_id=int(topic_id) if topic_id is not None else None,
                page=page,
                page_size=page_size,
                today=today,
            )
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return KbDocumentPage(
            items=[_to_document_item(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def get_document_detail(self, document_id: str) -> KbDocumentDetail:
        row = await self._visible_detail_row(document_id)
        preview_available = bool(row.preview_path) or (
            row.file_type == "pdf" and bool(row.storage_path)
        )
        return KbDocumentDetail(
            id=str(row.id),
            title=row.title,
            summary=row.summary,
            policy=PolicyInfo(
                policy_no=row.policy_no,
                issued_on=row.issued_on,
                valid_from=row.valid_from,
                valid_to=row.valid_to,
                audiences=list(row.audiences),
                grades=list(row.grades),
                campuses=list(row.campuses),
                source_url=row.source_url,
            ),
            version_no=row.version_no,
            preview_available=preview_available,
            chapters=[DocumentChapterItem(title=c.title, page=c.page) for c in row.chapters],
            dept_id=str(row.dept_id),
            dept_name=row.dept_name,
            topic_id=str(row.topic_id),
            topic_name=row.topic_name,
            version_label=f"第 {row.version_no} 版",
            issued_on=row.issued_on,
            valid_from=row.valid_from,
            valid_to=row.valid_to,
            pages=row.pages,
            chunk_count=row.chunk_count,
            updated_at=row.updated_at,
            source=row.source_url,
            file_type=row.file_type,
            issuer=getattr(row, "issuer", None),
            doc_kind=getattr(row, "doc_kind", None) or "policy",
        )

    async def get_chunk_detail(
        self,
        *,
        chunk_id: str,
        citation_id: str | None,
        user_id: int,
    ) -> ChunkDetail:
        """读取知识块可用原文或本人合法引用降级快照（API-030）。"""

        chunk_pk = int(chunk_id)
        citation_pk = int(citation_id) if citation_id is not None else None
        try:
            citation_row, chunk_row = await self._repository.get_chunk_read_context(
                chunk_id=chunk_pk,
                citation_id=citation_pk,
                user_id=user_id,
            )
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        try:
            return evaluate_chunk_detail(
                chunk_id=chunk_pk,
                chunk=chunk_row,
                citation=citation_row,
                citation_requested=citation_pk is not None,
                today=self._today_provider(),
            )
        except ChunkNotFoundError:
            raise AppError(404, "NOT_FOUND", "知识块不存在或当前不可查看") from None
    async def open_document_preview(
        self, document_id: str, version_no: int | None = None
    ) -> OpenPreview:
        """API-029：解析当前可见线上版本的 PDF 预览并打开受控文件。"""

        row = await self._visible_detail_row(document_id)
        if version_no is not None and version_no != row.version_no:
            raise AppError(
                409,
                "VERSION_CHANGED",
                "文档版本已变化，请刷新后查看当前版本",
                {"currentVersion": str(row.version_no)},
            )
        try:
            relative_path = choose_preview_relative_path(
                file_type=row.file_type,
                storage_path=row.storage_path,
                preview_path=row.preview_path,
            )
            return open_preview_file(
                file_root=self._file_root(),
                relative_path=relative_path,
                version_no=row.version_no,
            )
        except PreviewUnavailableError as exc:
            raise AppError(409, "PREVIEW_UNAVAILABLE", "该文档暂无可用的 PDF 预览") from exc
        except PreviewStorageError as exc:
            raise _unavailable_error() from exc

    async def search_documents(
        self,
        *,
        q: str,
        dept_id: str | None,
        topic_id: str | None,
        page: int,
        page_size: int,
    ) -> KbSearchPage:
        """API-031：清理关键词、按当前可见文档全文检索并生成安全片段与高亮区间。"""

        try:
            cleaned = clean_query(q)
        except SearchQueryError as exc:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "请求参数校验失败",
                [{"loc": ["query", "q"], "msg": str(exc), "type": "value_error"}],
            ) from exc
        tokens = query_tokens(cleaned)
        if not tokens:
            return KbSearchPage(items=[], page=page, page_size=page_size, total=0)
        today = self._today_provider()
        try:
            rows, total = await self._repository.search_visible_chunks(
                tokens=tokens,
                dept_id=int(dept_id) if dept_id is not None else None,
                topic_id=int(topic_id) if topic_id is not None else None,
                page=page,
                page_size=page_size,
                today=today,
                max_results=SEARCH_MAX_RESULTS,
            )
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        items: list[KbSearchItem] = []
        for row in rows:
            snippet = build_snippet(row.content, cleaned, tokens)
            items.append(
                KbSearchItem(
                    document_id=str(row.document_id),
                    title=row.title,
                    chunk_id=str(row.chunk_id),
                    section=row.section,
                    page_start=row.page_no,
                    page_end=row.page_end,
                    snippet=snippet.snippet,
                    highlights=[[start, end] for start, end in snippet.highlights],
                    doc_kind=getattr(row, "doc_kind", None) or "policy",
                )
            )
        return KbSearchPage(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
        )
