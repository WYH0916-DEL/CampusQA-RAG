"""知识库只读服务：业务日期计算、仓库调用与 DTO 映射。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from app.core.errors import AppError
from app.modules.knowledge.repository import (
    DepartmentRow,
    DocumentRow,
    KnowledgeRepository,
    KnowledgeStoreUnavailable,
    TopicRow,
)
from app.modules.knowledge.schemas import (
    DepartmentItem,
    DepartmentList,
    KbDocumentItem,
    KbDocumentPage,
    TopicItem,
    TopicList,
)

# 北京时间固定 UTC+8，无夏令时；不依赖 Windows 上的 IANA 时区数据库。
CHINA_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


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
    )


class KnowledgeService:
    """知识库只读编排。可见性过滤、排序与分页由仓库按冻结规则实现。"""

    def __init__(
        self,
        repository: KnowledgeRepository,
        today_provider: Callable[[], date] = current_business_date,
    ) -> None:
        self._repository = repository
        self._today_provider = today_provider

    async def list_departments(self) -> DepartmentList:
        try:
            rows = await self._repository.list_departments()
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return DepartmentList(items=[_to_department_item(row) for row in rows])

    async def list_topics(self) -> TopicList:
        try:
            rows = await self._repository.list_topics()
        except KnowledgeStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return TopicList(items=[_to_topic_item(row) for row in rows])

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
