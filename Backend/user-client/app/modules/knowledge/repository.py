"""知识库只读用例的仓库端口与行模型。

G2-D 阶段数据库迁移尚未合并到 feature-x，因此这里只冻结端口与行结构；
真实 Postgres 实现由 G2-C/梁展榕的迁移落地后接入，未就绪时由
UnavailableKnowledgeRepository 明确返回 503 UNAVAILABLE，绝不伪造成功数据。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol


class KnowledgeStoreUnavailable(RuntimeError):
    """知识库存储尚未就绪或暂时不可用。"""


@dataclass(frozen=True, slots=True)
class DepartmentRow:
    id: int
    name: str
    sort_order: int


@dataclass(frozen=True, slots=True)
class TopicRow:
    id: int
    name: str
    sort_order: int


@dataclass(frozen=True, slots=True)
class DocumentRow:
    id: int
    title: str
    dept_id: int
    dept_name: str
    topic_id: int
    topic_name: str
    version_no: int


class KnowledgeRepository(Protocol):
    """知识库只读查询端口，实现方负责排序、过滤、分页与事务一致性。"""

    async def list_departments(self) -> Sequence[DepartmentRow]:
        """返回启用部门，按 sort_order ASC, id ASC 排序。"""
        ...

    async def list_topics(self) -> Sequence[TopicRow]:
        """返回启用主题，按 sort_order ASC, id ASC 排序。"""
        ...

    async def list_visible_documents(
        self,
        *,
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
    ) -> tuple[Sequence[DocumentRow], int]:
        """返回当前可见文档的一页及过滤后的总数。

        实现必须满足 visibility.is_visible 的规则，并只读取 current_version 指向的
        已发布修订；排序固定为 issued_on DESC NULLS LAST, id DESC；total 与 items
        需基于同一快照。deptId/topicId 同时传入时取交集。
        """
        ...


class UnavailableKnowledgeRepository:
    """数据库未接入时的默认实现：每个查询都明确报告存储不可用。"""

    async def list_departments(self) -> Sequence[DepartmentRow]:
        raise KnowledgeStoreUnavailable("知识库存储尚未就绪")

    async def list_topics(self) -> Sequence[TopicRow]:
        raise KnowledgeStoreUnavailable("知识库存储尚未就绪")

    async def list_visible_documents(
        self,
        *,
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
    ) -> tuple[Sequence[DocumentRow], int]:
        raise KnowledgeStoreUnavailable("知识库存储尚未就绪")


def get_knowledge_repository() -> KnowledgeRepository:
    """FastAPI 依赖：返回当前知识库仓库。

    TODO(G2-C): 迁移与数据库依赖就绪后，在此按配置构造 Postgres 仓储实现。
    """

    return UnavailableKnowledgeRepository()
