"""知识库只读用例的仓库端口、行模型与真实 PostgreSQL 实现。

可见性过滤、排序、快照读取与只读事务由实现方保证；未配置数据库或连接异常时
由 UnavailableKnowledgeRepository / KnowledgeStoreUnavailable 明确报告 503，绝不伪造成功数据。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

import asyncpg
from campusqa_platform.db import normalize_database_url
from campusqa_shared.rag.embeddings import build_phrase_tsquery

from app.core.config import get_settings
from app.modules.knowledge.chunk_policy import CITATION_RETENTION_DAYS

_DB_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)

_CITATION_FOR_USER_SQL = """
    SELECT mc.id, mc.chunk_id, mc.document_id, mc.version_no, mc.doc_title,
           mc.section_title, mc.page_no, mc.page_end, mc.excerpt, mc.score, mc.created_at
    FROM public.message_citations AS mc
    JOIN public.chat_messages AS m ON m.id = mc.message_id
    JOIN public.chat_sessions AS s ON s.id = m.session_id
    WHERE mc.id = $1::bigint
      AND s.user_id = $2::bigint
      AND s.is_deleted = false
      AND m.role = 'assistant'
      AND m.status = 'done'
      AND m.outcome IN ('answered', 'partial')
      AND mc.created_at >= statement_timestamp() - ($3::int * interval '1 day')
"""

_CHUNK_SOURCE_SQL = """
    SELECT c.id, c.document_id, c.version_no, c.chunk_index, c.section_title,
           c.page_no, c.page_end, c.content, c.is_deleted,
           v.title AS doc_title, d.publish_status, d.current_version,
           v.status AS version_status, v.chunk_count,
           v.valid_from, v.valid_to, v.audiences, v.grades, v.campuses,
           v.policy_no, v.source_url, v.issued_on
    FROM public.chunks AS c
    JOIN public.documents AS d ON d.id = c.document_id
    JOIN public.document_versions AS v
      ON v.document_id = c.document_id AND v.version_no = c.version_no
    WHERE c.id = $1::bigint
"""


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
    issuer: str | None = None
    doc_kind: str = "policy"


@dataclass(frozen=True, slots=True)
class SearchChunkRow:
    chunk_id: int
    document_id: int
    title: str
    section: str
    page_no: int | None
    page_end: int | None
    content: str
    doc_kind: str = "policy"


@dataclass(frozen=True, slots=True)
class ChapterRow:
    title: str
    page: int


@dataclass(frozen=True, slots=True)
class DocumentDetailRow:
    """当前线上发布版本（current_version）的详情快照及章节定位。"""

    id: int
    title: str
    dept_id: int
    dept_name: str
    topic_id: int
    topic_name: str
    version_no: int
    summary: str | None
    policy_no: str | None
    source_url: str | None
    issued_on: date | None
    valid_from: date | None
    valid_to: date | None
    audiences: tuple[str, ...]
    grades: tuple[int, ...]
    campuses: tuple[str, ...]
    chunk_count: int
    file_type: str
    storage_path: str
    preview_path: str | None
    updated_at: datetime
    pages: int
    chapters: tuple[ChapterRow, ...]
    issuer: str | None = None
    doc_kind: str = "policy"


@dataclass(frozen=True, slots=True)
class CitationSnapshotRow:
    """当前用户本人未软删会话中合法证据消息的引用快照行。"""

    id: int
    chunk_id: int | None
    document_id: int
    version_no: int
    doc_title: str
    section_title: str | None
    page_no: int | None
    page_end: int | None
    excerpt: str
    score: float | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChunkSourceRow:
    """目标知识块及其所属版本/文档可见性原始字段（不在 SQL 预过滤，交由纯函数判定）。"""

    id: int
    document_id: int
    version_no: int
    chunk_index: int
    section_title: str | None
    page_no: int | None
    page_end: int | None
    content: str
    is_deleted: bool
    doc_title: str
    publish_status: str
    current_version: int | None
    version_status: str
    chunk_count: int
    valid_from: date | None
    valid_to: date | None
    audiences: tuple[str, ...]
    grades: tuple[int, ...]
    campuses: tuple[str, ...]
    policy_no: str | None
    source_url: str | None
    issued_on: date | None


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

    async def get_visible_document_detail(
        self,
        *,
        document_id: int,
        today: date,
    ) -> DocumentDetailRow | None:
        """返回当前可见文档的线上版本详情与章节；不可见（停用/草稿/过期/未发布）返回 None。"""
        ...

    async def get_chunk_read_context(
        self,
        *,
        chunk_id: int,
        citation_id: int | None,
        user_id: int,
    ) -> tuple[CitationSnapshotRow | None, ChunkSourceRow | None]:
        """在同一 REPEATABLE READ READ ONLY 事务内读取本人引用快照与目标块行。"""
        ...

    async def search_visible_chunks(
        self,
        *,
        tokens: Sequence[str],
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
        max_results: int,
    ) -> tuple[Sequence[SearchChunkRow], int]:
        """按相关性搜索当前可见线上版本的全文索引，返回一页与权限过滤后总数。"""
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

    async def get_visible_document_detail(
        self,
        *,
        document_id: int,
        today: date,
    ) -> DocumentDetailRow | None:
        raise KnowledgeStoreUnavailable("知识库存储尚未就绪")

    async def get_chunk_read_context(
        self,
        *,
        chunk_id: int,
        citation_id: int | None,
        user_id: int,
    ) -> tuple[CitationSnapshotRow | None, ChunkSourceRow | None]:
        raise KnowledgeStoreUnavailable("知识库存储尚未就绪")

    async def search_visible_chunks(
        self,
        *,
        tokens: Sequence[str],
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
        max_results: int,
    ) -> tuple[Sequence[SearchChunkRow], int]:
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
                   v.issuer, v.doc_kind,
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
                issuer=(str(row.get("issuer")) if row.get("issuer") is not None else None),
                doc_kind=str(row.get("doc_kind") or "policy"),
            )
            for row in rows
        ]
        return items, total

    async def get_visible_document_detail(
        self,
        *,
        document_id: int,
        today: date,
    ) -> DocumentDetailRow | None:
        # WHERE 条件与 list_visible_documents 及 visibility.is_visible 逐条一致；
        # 不读取 documents.status（避免新候选稿状态掩盖仍可用的已发布修订）。
        detail_sql = """
            SELECT d.id, v.title, d.dept_id, dp.name AS dept_name,
                   d.topic_id, tp.name AS topic_name, v.version_no,
                   v.summary, v.policy_no, v.source_url, v.issued_on,
                   v.valid_from, v.valid_to, v.audiences, v.grades, v.campuses,
                   v.chunk_count, v.file_type, v.storage_path, v.preview_path, v.updated_at,
                   v.issuer, v.doc_kind
            FROM public.documents AS d
            JOIN public.departments AS dp ON dp.id = d.dept_id
            JOIN public.topics AS tp ON tp.id = d.topic_id
            JOIN public.document_versions AS v
              ON v.document_id = d.id AND v.version_no = d.current_version
            WHERE d.id = $1
              AND d.publish_status = 'published'
              AND d.current_version IS NOT NULL
              AND v.status = 'ready'
              AND v.chunk_count > 0
              AND (v.valid_from IS NULL OR v.valid_from <= $2::date)
              AND (v.valid_to IS NULL OR v.valid_to >= $2::date)
        """
        # 章节排除已软删知识块，按首次出现顺序排序；无章节名回退文档标题、无页码回退第 1 页。
        chapters_sql = """
            SELECT COALESCE(NULLIF(btrim(c.section_title), ''), $3::text) AS chapter_title,
                   COALESCE(MIN(c.page_no), 1) AS chapter_page
            FROM public.chunks AS c
            WHERE c.document_id = $1 AND c.version_no = $2 AND c.is_deleted = false
            GROUP BY COALESCE(NULLIF(btrim(c.section_title), ''), $3::text)
            ORDER BY MIN(c.chunk_index) ASC
        """
        pages_sql = """
            SELECT COALESCE(MAX(COALESCE(c.page_end, c.page_no)), 0)
            FROM public.chunks AS c
            WHERE c.document_id = $1 AND c.version_no = $2 AND c.is_deleted = false
        """
        try:
            connection = await self._connect()
            try:
                async with connection.transaction(isolation="repeatable_read", readonly=True):
                    detail = await connection.fetchrow(detail_sql, document_id, today)
                    if detail is None:
                        return None
                    version_no = int(detail["version_no"])
                    chapter_rows = await connection.fetch(
                        chapters_sql, document_id, version_no, str(detail["title"])
                    )
                    pages = int(await connection.fetchval(pages_sql, document_id, version_no))
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None

        return DocumentDetailRow(
            id=int(detail["id"]),
            title=str(detail["title"]),
            dept_id=int(detail["dept_id"]),
            dept_name=str(detail["dept_name"]),
            topic_id=int(detail["topic_id"]),
            topic_name=str(detail["topic_name"]),
            version_no=version_no,
            summary=detail["summary"],
            policy_no=detail["policy_no"],
            source_url=detail["source_url"],
            issued_on=detail["issued_on"],
            valid_from=detail["valid_from"],
            valid_to=detail["valid_to"],
            audiences=tuple(str(x) for x in detail["audiences"] or []),
            grades=tuple(int(x) for x in detail["grades"] or []),
            campuses=tuple(str(x) for x in detail["campuses"] or []),
            chunk_count=int(detail["chunk_count"]),
            file_type=str(detail["file_type"]),
            storage_path=str(detail["storage_path"]),
            preview_path=detail["preview_path"],
            updated_at=detail["updated_at"],
            pages=pages,
            chapters=tuple(
                ChapterRow(title=str(c["chapter_title"]), page=int(c["chapter_page"]))
                for c in chapter_rows
            ),
            issuer=(str(detail.get("issuer")) if detail.get("issuer") is not None else None),
            doc_kind=str(detail.get("doc_kind") or "policy"),
        )

    async def search_visible_chunks(
        self,
        *,
        tokens: Sequence[str],
        dept_id: int | None,
        topic_id: int | None,
        page: int,
        page_size: int,
        today: date,
        max_results: int,
    ) -> tuple[Sequence[SearchChunkRow], int]:
        if not tokens or max_results <= 0:
            return [], 0
        tsquery = build_phrase_tsquery(tokens)
        if not tsquery:
            return [], 0
        offset = (page - 1) * page_size
        limit = min(page_size, max(0, max_results - offset))
        filters = """
            FROM public.chunks AS c
            JOIN public.documents AS d ON d.id = c.document_id
            JOIN public.document_versions AS v
              ON v.document_id = d.id AND v.version_no = d.current_version
            CROSS JOIN q
            WHERE d.publish_status = 'published'
              AND d.current_version IS NOT NULL
              AND v.status = 'ready'
              AND v.chunk_count > 0
              AND c.version_no = v.version_no
              AND c.is_deleted = false
              AND (v.valid_from IS NULL OR v.valid_from <= $2::date)
              AND (v.valid_to IS NULL OR v.valid_to >= $2::date)
              AND ($3::bigint IS NULL OR d.dept_id = $3::bigint)
              AND ($4::bigint IS NULL OR d.topic_id = $4::bigint)
              AND c.search_vector @@ q.query
        """
        count_sql = f"""
            WITH q AS (SELECT to_tsquery('simple', $1::text) AS query),
            base AS (
                SELECT c.id AS chunk_id {filters}
            )
            SELECT count(*) FROM base
        """
        rows_sql = f"""
            WITH q AS (SELECT to_tsquery('simple', $1::text) AS query),
            base AS (
                SELECT c.id AS chunk_id, c.document_id, v.title,
                       COALESCE(NULLIF(btrim(c.section_title), ''), v.title) AS section,
                       c.page_no, c.page_end, c.content, v.doc_kind,
                       ts_rank_cd(c.search_vector, q.query, 32) AS rank
                {filters}
            ),
            ranked AS (
                SELECT b.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY document_id ORDER BY rank DESC, chunk_id ASC
                       ) AS doc_rn
                FROM base AS b
            )
            SELECT chunk_id, document_id, title, section, page_no, page_end, content, doc_kind, rank
            FROM ranked
            ORDER BY CASE WHEN doc_rn <= 3 THEN 0 ELSE 1 END ASC,
                     rank DESC, doc_rn ASC, chunk_id ASC
            LIMIT $5 OFFSET $6
        """
        try:
            connection = await self._connect()
            try:
                async with connection.transaction(isolation="repeatable_read", readonly=True):
                    total_matches = int(
                        await connection.fetchval(count_sql, tsquery, today, dept_id, topic_id)
                    )
                    total = min(total_matches, max_results)
                    if total == 0 or limit <= 0:
                        rows = []
                    else:
                        rows = await connection.fetch(
                            rows_sql, tsquery, today, dept_id, topic_id, limit, offset
                        )
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None
        items = [
            SearchChunkRow(
                chunk_id=int(row["chunk_id"]),
                document_id=int(row["document_id"]),
                title=str(row["title"]),
                section=str(row["section"]),
                page_no=int(row["page_no"]) if row["page_no"] is not None else None,
                page_end=int(row["page_end"]) if row["page_end"] is not None else None,
                content=str(row["content"]),
                doc_kind=str(row.get("doc_kind") or "policy"),
            )
            for row in rows
        ]
        return items, total


    async def get_chunk_read_context(
        self,
        *,
        chunk_id: int,
        citation_id: int | None,
        user_id: int,
    ) -> tuple[CitationSnapshotRow | None, ChunkSourceRow | None]:
        """同事务只读取数：引用不可见时直接短路返回，不再查询块行以收敛时序侧信道。"""

        citation_row: asyncpg.Record | None = None
        try:
            connection = await self._connect()
            try:
                async with connection.transaction(isolation="repeatable_read", readonly=True):
                    if citation_id is not None:
                        citation_row = await connection.fetchrow(
                            _CITATION_FOR_USER_SQL,
                            citation_id,
                            user_id,
                            CITATION_RETENTION_DAYS,
                        )
                        if citation_row is None:
                            return None, None
                    chunk_row = await connection.fetchrow(_CHUNK_SOURCE_SQL, chunk_id)
            finally:
                await connection.close()
        except KnowledgeStoreUnavailable:
            raise
        except _DB_ERRORS:
            raise KnowledgeStoreUnavailable("知识库存储暂不可用") from None

        citation = (
            CitationSnapshotRow(
                id=int(citation_row["id"]),
                chunk_id=(
                    int(citation_row["chunk_id"])
                    if citation_row["chunk_id"] is not None
                    else None
                ),
                document_id=int(citation_row["document_id"]),
                version_no=int(citation_row["version_no"]),
                doc_title=str(citation_row["doc_title"]),
                section_title=citation_row["section_title"],
                page_no=citation_row["page_no"],
                page_end=citation_row["page_end"],
                excerpt=str(citation_row["excerpt"]),
                score=float(citation_row["score"]) if citation_row["score"] is not None else None,
                created_at=citation_row["created_at"],
            )
            if citation_row is not None
            else None
        )
        chunk = (
            ChunkSourceRow(
                id=int(chunk_row["id"]),
                document_id=int(chunk_row["document_id"]),
                version_no=int(chunk_row["version_no"]),
                chunk_index=int(chunk_row["chunk_index"]),
                section_title=chunk_row["section_title"],
                page_no=chunk_row["page_no"],
                page_end=chunk_row["page_end"],
                content=str(chunk_row["content"]),
                is_deleted=bool(chunk_row["is_deleted"]),
                doc_title=str(chunk_row["doc_title"]),
                publish_status=str(chunk_row["publish_status"]),
                current_version=(
                    int(chunk_row["current_version"])
                    if chunk_row["current_version"] is not None
                    else None
                ),
                version_status=str(chunk_row["version_status"]),
                chunk_count=int(chunk_row["chunk_count"]),
                valid_from=chunk_row["valid_from"],
                valid_to=chunk_row["valid_to"],
                audiences=tuple(str(x) for x in chunk_row["audiences"] or []),
                grades=tuple(int(x) for x in chunk_row["grades"] or []),
                campuses=tuple(str(x) for x in chunk_row["campuses"] or []),
                policy_no=chunk_row["policy_no"],
                source_url=chunk_row["source_url"],
                issued_on=chunk_row["issued_on"],
            )
            if chunk_row is not None
            else None
        )
        return citation, chunk


def get_knowledge_repository() -> KnowledgeRepository:
    """FastAPI 依赖：返回当前知识库仓库。

    配置了数据库地址时返回 G2-C PostgreSQL 仓储；未配置时明确报告 503。
    """

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableKnowledgeRepository()
    return PostgresKnowledgeRepository(database_url)
