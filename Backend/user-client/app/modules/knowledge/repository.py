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

import asyncpg
from campusqa_platform.db import normalize_database_url

from app.core.config import get_settings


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


class PostgresKnowledgeRepository:
    """G2-C 落地的 PostgreSQL 只读仓储：只读取当前发布且就绪的有效版本。"""

    def __init__(self, database_url: str) -> None:
        self._dsn = normalize_database_url(database_url)

    async def _connect(self) -> asyncpg.Connection:
        try:
            return await asyncpg.connect(
                self._dsn,
                timeout=5.0,
                command_timeout=5.0,
                server_settings={"search_path": "public, pg_temp"},
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None

    async def list_departments(self) -> Sequence[DepartmentRow]:
        try:
            connection = await self._connect()
            try:
                rows = await connection.fetch(
                    "SELECT id, name, sort_order FROM public.departments "
                    "WHERE enabled = true ORDER BY sort_order ASC, id ASC"
                )
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None
        return [
            DepartmentRow(
                id=int(row["id"]), name=str(row["name"]), sort_order=int(row["sort_order"])
            )
            for row in rows
        ]

    async def list_topics(self) -> Sequence[TopicRow]:
        try:
            connection = await self._connect()
            try:
                rows = await connection.fetch(
                    "SELECT id, name, sort_order FROM public.topics "
                    "WHERE enabled = true ORDER BY sort_order ASC, id ASC"
                )
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None
        return [
            TopicRow(id=int(row["id"]), name=str(row["name"]), sort_order=int(row["sort_order"]))
            for row in rows
        ]

    async def list_visible_documents(
        self,
        *,
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
    ) -> tuple[Sequence[DocumentRow], int]:
        query = """
            SELECT d.id, d.title, d.dept_id, dp.name AS dept_name,
                   d.topic_id, tp.name AS topic_name, d.current_version AS version_no,
                   count(*) OVER() AS total_count
            FROM public.documents AS d
            JOIN public.departments AS dp ON dp.id = d.dept_id
            JOIN public.topics AS tp ON tp.id = d.topic_id
            JOIN public.document_versions AS v
              ON v.document_id = d.id AND v.version_no = d.current_version
            WHERE d.publish_status = 'published'
              AND d.current_version IS NOT NULL
              AND v.status = 'ready'
              AND v.chunk_count > 0
              AND (v.valid_from IS NULL OR v.valid_from <= $1::date)
              AND (v.valid_to IS NULL OR v.valid_to >= $1::date)
              AND ($2::bigint IS NULL OR d.dept_id = $2::bigint)
              AND ($3::bigint IS NULL OR d.topic_id = $3::bigint)
            ORDER BY v.issued_on DESC NULLS LAST, d.id DESC
            LIMIT $4 OFFSET $5
        """
        offset = (page - 1) * page_size
        try:
            connection = await self._connect()
            try:
                async with connection.transaction(isolation="repeatable_read", readonly=True):
                    rows = await connection.fetch(
                        query, today, dept_id, topic_id, page_size, offset
                    )
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None
        total = int(rows[0]["total_count"]) if rows else 0
        if not rows and page > 1:
            count_query = """
                SELECT count(*)
                FROM public.documents AS d
                JOIN public.document_versions AS v
                  ON v.document_id = d.id AND v.version_no = d.current_version
                WHERE d.publish_status = 'published'
                  AND d.current_version IS NOT NULL
                  AND v.status = 'ready' AND v.chunk_count > 0
                  AND (v.valid_from IS NULL OR v.valid_from <= $1::date)
                  AND (v.valid_to IS NULL OR v.valid_to >= $1::date)
                  AND ($2::bigint IS NULL OR d.dept_id = $2::bigint)
                  AND ($3::bigint IS NULL OR d.topic_id = $3::bigint)
            """
            try:
                connection = await self._connect()
                try:
                    total = int(await connection.fetchval(count_query, today, dept_id, topic_id))
                finally:
                    await connection.close()
            except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
                raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None
        items = [
            DocumentRow(
                id=int(row["id"]),
                title=str(row["title"]),
                dept_id=int(row["dept_id"]),
                dept_name=str(row["dept_name"]),
                topic_id=int(row["topic_id"]),
                topic_name=str(row["topic_name"]),
                version_no=int(row["version_no"]),
            )
            for row in rows
        ]
        return items, total


def get_knowledge_repository() -> KnowledgeRepository:
    """FastAPI 依赖：返回当前知识库仓库。

    配置了数据库地址时返回 G2-C PostgreSQL 仓储；未配置时明确报告 503。
    """

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableKnowledgeRepository()
    return PostgresKnowledgeRepository(database_url)
