"""双路候选召回 SQL 与 RRF（k=60）融合。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

import asyncpg

from app.rag.turn.contracts import EvidenceCandidate
from app.rag.turn.embeddings import tokenize_lexical

VECTOR_TOP_K = 50
FULLTEXT_TOP_K = 50
RRF_K = 60
RRF_LIMIT = 20

_TOKEN_SAFE_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{1,20}$")

_BASE_FILTERS = (
    "d.publish_status = 'published'",
    "d.current_version = v.version_no",
    "v.status = 'ready'",
    "v.chunk_count > 0",
    "NOT c.is_deleted",
)

_SELECT_COLUMNS = """
    c.id AS chunk_id, c.document_id, v.version_no, v.title AS doc_title,
    c.section_title, c.page_no, c.page_end, c.content, v.policy_no,
    v.audiences, v.grades, v.campuses, v.topic_id
"""


class _Params:
    """收集参数并返回固定 $n 占位符（索引为代码生成整数，不拼用户字符串）。"""

    def __init__(self, initial: Sequence[Any] = ()) -> None:
        self.values: list[Any] = list(initial)

    def add(self, value: Any) -> str:
        self.values.append(value)
        return f"${len(self.values)}"


def _hard_filter_sql(
    params: _Params,
    *,
    effective_date: date,
    explicit_topic_id: int | None,
    audience: str | None,
    grade: int | None,
    campus: str | None,
) -> str:
    clauses = list(_BASE_FILTERS)
    p_date = params.add(effective_date)
    clauses.append(f"(v.valid_from IS NULL OR v.valid_from <= {p_date}::date)")
    clauses.append(f"(v.valid_to IS NULL OR v.valid_to >= {p_date}::date)")
    if explicit_topic_id is not None:
        p_topic = params.add(explicit_topic_id)
        clauses.append(f"v.topic_id = {p_topic}::bigint")
    if audience is not None:
        p_aud = params.add(audience)
        clauses.append(f"(cardinality(v.audiences) = 0 OR {p_aud}::text = ANY(v.audiences))")
    if grade is not None:
        p_grade = params.add(grade)
        clauses.append(f"(cardinality(v.grades) = 0 OR {p_grade}::int = ANY(v.grades))")
    if campus is not None:
        p_campus = params.add(campus)
        clauses.append(f"(cardinality(v.campuses) = 0 OR {p_campus}::text = ANY(v.campuses))")
    return " AND ".join(clauses)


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
) -> list[EvidenceCandidate]:
    """向量路余弦相似度召回：严格限定相同 embedding_model 空间。"""

    vec_literal = "[" + ",".join(f"{float(x):.8f}" for x in query_vector) + "]"
    params = _Params([vec_literal, model_id, similarity_threshold])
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
        SELECT {_SELECT_COLUMNS},
               NULL AS fulltext_score,
               (1 - (c.embedding <=> $1::text::vector)) AS vector_score
        FROM public.chunks AS c
        JOIN public.document_versions AS v
          ON v.document_id = c.document_id AND v.version_no = c.version_no
        JOIN public.documents AS d ON d.id = c.document_id
        WHERE {where_sql}
          AND c.embedding IS NOT NULL
          AND c.embedding_model = $2
          AND (1 - (c.embedding <=> $1::text::vector)) >= $3
        ORDER BY c.embedding <=> $1::text::vector ASC, c.id ASC
        LIMIT {p_limit}
    """
    rows = await conn.fetch(sql, *params.values)
    items = [EvidenceCandidate.from_row(row) for row in rows]
    for rank, item in enumerate(items, start=1):
        item.vector_rank = rank
    return items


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
    """全文路 tsvector 召回（simple 配置 + ts_rank_cd 排序）。"""

    tokens = tokenize_query(query_text)
    if not tokens:
        return []
    tsq = " | ".join(f"'{tok}'" for tok in tokens)
    params = _Params([tsq])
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
            SELECT to_tsquery('simple', $1::text) AS query
        )
        SELECT {_SELECT_COLUMNS},
               NULL AS vector_score,
               ts_rank_cd(c.search_vector, q.query, 32) AS fulltext_score
        FROM public.chunks AS c
        JOIN public.document_versions AS v
          ON v.document_id = c.document_id AND v.version_no = c.version_no
        JOIN public.documents AS d ON d.id = c.document_id
        CROSS JOIN q
        WHERE {where_sql} AND c.search_vector @@ q.query
        ORDER BY fulltext_score DESC, c.id ASC
        LIMIT {p_limit}
    """
    rows = await conn.fetch(sql, *params.values)
    items = [EvidenceCandidate.from_row(row) for row in rows]
    for rank, item in enumerate(items, start=1):
        item.fulltext_rank = rank
    return items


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
