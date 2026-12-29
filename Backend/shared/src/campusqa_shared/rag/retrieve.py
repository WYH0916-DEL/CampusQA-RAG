"""双路候选召回单源 SQL（asyncpg 与 SQLAlchemy 双驱动）与 RRF（k=60）融合。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.embeddings import build_phrase_tsquery, tokenize_lexical

VECTOR_TOP_K = 50
FULLTEXT_TOP_K = 50
RRF_K = 60
RRF_LIMIT = 20

_TOKEN_SAFE_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{1,20}$")
_NAMED_PARAM_RE = re.compile(r":p(\d+)\b")

_BASE_FILTERS = (
    "d.publish_status = 'published'",
    "d.current_version = v.version_no",
    "v.status = 'ready'",
    "v.chunk_count > 0",
    "NOT c.is_deleted",
    "v.doc_kind IN ('policy', 'guide', 'reference')",
)

_SELECT_COLUMNS = """
    c.id AS chunk_id, c.document_id, v.version_no, v.title AS doc_title,
    c.section_title, c.page_no, c.page_end, c.content, v.policy_no,
    v.audiences, v.grades, v.campuses, v.topic_id, v.doc_kind, v.issuer
"""


class _NamedParams:
    """收集参数并产出固定 :pN 命名占位（索引来自代码生成整数）。"""

    def __init__(self, initial: Sequence[Any] = ()) -> None:
        self.values: list[Any] = list(initial)

    def add(self, value: Any) -> str:
        self.values.append(value)
        return f":p{len(self.values)}"

    def as_dict(self) -> dict[str, Any]:
        return {f"p{i}": value for i, value in enumerate(self.values, start=1)}


def sql_to_asyncpg(sql: str, params: Mapping[str, Any]) -> tuple[str, list[Any]]:
    """把代码常量 SQL 中的 :pN 占位按序号转换为 asyncpg $N 位置参数（不拼用户输入）。"""

    if not _NAMED_PARAM_RE.search(sql):
        raise ValueError("SQL 缺少命名参数占位符")

    def _replace(match: re.Match[str]) -> str:
        idx = int(match.group(1))
        if f"p{idx}" not in params:
            raise ValueError("SQL 参数与占位符不匹配")
        return f"${idx}"

    return _NAMED_PARAM_RE.sub(_replace, sql), [params[f"p{i}"] for i in range(1, len(params) + 1)]


def _hard_filter_sql(
    params: _NamedParams,
    *,
    effective_date: date,
    explicit_topic_id: int | None,
    audience: str | None,
    grade: int | None,
    campus: str | None,
) -> str:
    clauses = list(_BASE_FILTERS)
    p_date = params.add(effective_date)
    clauses.append(f"(v.valid_from IS NULL OR v.valid_from <= CAST({p_date} AS date))")
    clauses.append(f"(v.valid_to IS NULL OR v.valid_to >= CAST({p_date} AS date))")
    if explicit_topic_id is not None:
        p_topic = params.add(explicit_topic_id)
        clauses.append(f"v.topic_id = CAST({p_topic} AS bigint)")
    if audience is not None:
        p_aud = params.add(audience)
        clauses.append(
            f"(cardinality(v.audiences) = 0 OR CAST({p_aud} AS text) = ANY(v.audiences))"
        )
    if grade is not None:
        p_grade = params.add(grade)
        clauses.append(f"(cardinality(v.grades) = 0 OR CAST({p_grade} AS int) = ANY(v.grades))")
    if campus is not None:
        p_campus = params.add(campus)
        clauses.append(
            f"(cardinality(v.campuses) = 0 OR EXISTS ("
            f"SELECT 1 FROM unnest(v.campuses) AS campus_name "
            f"WHERE regexp_replace(campus_name, '校区$', '') = "
            f"regexp_replace(CAST({p_campus} AS text), '校区$', '')))"
        )
    return " AND ".join(clauses)


def _build_vector_query(
    *,
    query_vector: Sequence[float],
    model_id: str,
    similarity_threshold: float,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = VECTOR_TOP_K,
) -> tuple[str, dict[str, Any]]:
    vec_literal = "[" + ",".join(f"{float(x):.8f}" for x in query_vector) + "]"
    params = _NamedParams([vec_literal, model_id, similarity_threshold])
    where_sql = _hard_filter_sql(
        params,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
    )
    p_limit = params.add(limit)
    vec_expr = "CAST(CAST(:p1 AS text) AS vector)"
    sql = f"""
        SELECT {_SELECT_COLUMNS},
               NULL AS fulltext_score,
               (1 - (c.embedding <=> {vec_expr})) AS vector_score
        FROM public.chunks AS c
        JOIN public.document_versions AS v
          ON v.document_id = c.document_id AND v.version_no = c.version_no
        JOIN public.documents AS d ON d.id = c.document_id
        WHERE {where_sql}
          AND c.embedding IS NOT NULL
          AND c.embedding_model = :p2
          AND (1 - (c.embedding <=> {vec_expr})) >= :p3
        ORDER BY c.embedding <=> {vec_expr} ASC, c.id ASC
        LIMIT CAST({p_limit} AS integer)
    """
    return sql, params.as_dict()


def _build_fulltext_query(
    *,
    query_text: str,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = FULLTEXT_TOP_K,
) -> tuple[str, dict[str, Any]] | None:
    raw_tokens = [
        tok for tok in tokenize_lexical(query_text) if _TOKEN_SAFE_RE.fullmatch(tok)
    ][:64]
    tsq = build_phrase_tsquery(raw_tokens)
    if not tsq:
        return None
    params = _NamedParams([tsq])
    where_sql = _hard_filter_sql(
        params,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
    )
    p_limit = params.add(limit)
    sql = f"""
        WITH q AS (
            SELECT to_tsquery('simple', CAST(:p1 AS text)) AS query
        ),
        base AS (
            SELECT {_SELECT_COLUMNS},
                   NULL AS vector_score,
                   ts_rank_cd(c.search_vector, q.query, 32) AS fulltext_score
            FROM public.chunks AS c
            JOIN public.document_versions AS v
              ON v.document_id = c.document_id AND v.version_no = c.version_no
            JOIN public.documents AS d ON d.id = c.document_id
            CROSS JOIN q
            WHERE {where_sql} AND c.search_vector @@ q.query
        ),
        ranked AS (
            SELECT b.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY document_id
                       ORDER BY fulltext_score DESC, chunk_id ASC
                   ) AS doc_rn
            FROM base AS b
        )
        SELECT * FROM ranked
        ORDER BY CASE WHEN doc_rn <= 3 THEN 0 ELSE 1 END ASC,
                 fulltext_score DESC, doc_rn ASC, chunk_id ASC
        LIMIT CAST({p_limit} AS integer)
    """
    return sql, params.as_dict()


def _rows_to_candidates(
    rows: Sequence[Mapping[str, Any]], *, is_vector: bool
) -> list[EvidenceCandidate]:
    items = [EvidenceCandidate.from_row(row) for row in rows]
    for rank, item in enumerate(items, start=1):
        if is_vector:
            item.vector_rank = rank
        else:
            item.fulltext_rank = rank
    return items


async def vector_search(
    conn: asyncpg.Connection,
    *,
    query_vector: Sequence[float],
    model_id: str,
    similarity_threshold: float,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = VECTOR_TOP_K,
    ef_search: int | None = None,
) -> list[EvidenceCandidate]:
    """向量路余弦相似度召回（asyncpg 连接原签名）；可选同事务设置 HNSW ef_search。"""

    if ef_search is not None:
        ef_value = int(ef_search)
        if not (40 <= ef_value <= 1000):
            raise ValueError("ef_search 必须在 40～1000 范围内")
        # SET LOCAL 不支持绑定参数，此处仅拼接已校验的整数常量且须在事务内执行。
        await conn.execute(f"SET LOCAL hnsw.ef_search = {ef_value}")

    sql, raw_params = _build_vector_query(
        query_vector=query_vector,
        model_id=model_id,
        similarity_threshold=similarity_threshold,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
        limit=limit,
    )
    sql_pg, args = sql_to_asyncpg(sql, raw_params)
    rows = await conn.fetch(sql_pg, *args)
    return _rows_to_candidates(rows, is_vector=True)


async def fulltext_search(
    conn: asyncpg.Connection,
    *,
    query_text: str,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = FULLTEXT_TOP_K,
) -> list[EvidenceCandidate]:
    """全文路 tsvector 召回（asyncpg 连接原签名）。"""

    built = _build_fulltext_query(
        query_text=query_text,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
        limit=limit,
    )
    if built is None:
        return []
    sql, raw_params = built
    sql_pg, args = sql_to_asyncpg(sql, raw_params)
    rows = await conn.fetch(sql_pg, *args)
    return _rows_to_candidates(rows, is_vector=False)


async def vector_search_sa(
    session: AsyncSession,
    *,
    query_vector: Sequence[float],
    model_id: str,
    similarity_threshold: float,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = VECTOR_TOP_K,
    ef_search: int | None = None,
) -> list[EvidenceCandidate]:
    """向量路余弦相似度召回（SQLAlchemy AsyncSession 入口）。"""

    if ef_search is not None:
        ef_value = int(ef_search)
        if not (40 <= ef_value <= 1000):
            raise ValueError("ef_search 必须在 40～1000 范围内")
        await session.execute(text(f"SET LOCAL hnsw.ef_search = {ef_value}"))

    sql, params = _build_vector_query(
        query_vector=query_vector,
        model_id=model_id,
        similarity_threshold=similarity_threshold,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
        limit=limit,
    )
    result = await session.execute(text(sql), params)
    return _rows_to_candidates(list(result.mappings().all()), is_vector=True)


async def fulltext_search_sa(
    session: AsyncSession,
    *,
    query_text: str,
    effective_date: date,
    explicit_topic_id: int | None = None,
    audience: str | None = None,
    grade: int | None = None,
    campus: str | None = None,
    limit: int = FULLTEXT_TOP_K,
) -> list[EvidenceCandidate]:
    """全文路 tsvector 召回（SQLAlchemy AsyncSession 入口）。"""

    built = _build_fulltext_query(
        query_text=query_text,
        effective_date=effective_date,
        explicit_topic_id=explicit_topic_id,
        audience=audience,
        grade=grade,
        campus=campus,
        limit=limit,
    )
    if built is None:
        return []
    sql, params = built
    result = await session.execute(text(sql), params)
    return _rows_to_candidates(list(result.mappings().all()), is_vector=False)


def tokenize_query(text: str) -> list[str]:
    """生成全文查询词元（去重保序且限制安全字符）。"""

    seen: set[str] = set()
    result: list[str] = []
    for tok in tokenize_lexical(text):
        if tok not in seen and _TOKEN_SAFE_RE.fullmatch(tok):
            seen.add(tok)
            result.append(tok)
        if len(result) >= 64:
            break
    return result


def rrf_fuse(
    vector_hits: Sequence[EvidenceCandidate],
    fulltext_hits: Sequence[EvidenceCandidate],
    *,
    k: int = RRF_K,
    limit: int = RRF_LIMIT,
) -> list[EvidenceCandidate]:
    """RRF 倒数排名融合；同块两路只计一次、保留更好名次并合并分数。"""

    merged: dict[int, EvidenceCandidate] = {}

    for hits, is_vector in ((vector_hits, True), (fulltext_hits, False)):
        for rank, hit in enumerate(hits, start=1):
            existing = merged.get(hit.chunk_id)
            if existing is None:
                if not is_vector:
                    hit.vector_rank = None
                    hit.fulltext_rank = rank
                else:
                    hit.vector_rank = rank
                    hit.fulltext_rank = None
                hit.rrf_score = 0.0
                merged[hit.chunk_id] = hit
            elif is_vector:
                existing.vector_score = hit.vector_score
                existing.vector_rank = min(existing.vector_rank or rank, rank)
            else:
                existing.fulltext_score = hit.fulltext_score
                existing.fulltext_rank = min(existing.fulltext_rank or rank, rank)

    # 每路只对每块计一次贡献（同名块重复出现时只取首个名次）。
    scores: dict[int, float] = {cid: 0.0 for cid in merged}
    for hits in (vector_hits, fulltext_hits):
        seen: set[int] = set()
        for rank, hit in enumerate(hits, start=1):
            if hit.chunk_id in seen:
                continue
            seen.add(hit.chunk_id)
            scores[hit.chunk_id] += 1.0 / (k + rank)
    for cid, score in scores.items():
        merged[cid].rrf_score = score

    ordered = sorted(merged.values(), key=lambda c: (-c.rrf_score, c.chunk_id))
    return ordered[:limit]
