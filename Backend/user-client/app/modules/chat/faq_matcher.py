"""Issue #115：已发布 FAQ 的精确/向量近似匹配与引用块读取。"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date
from typing import Any

import asyncpg
from campusqa_platform.questions import normalize_question_key
from campusqa_shared.rag.embeddings import LocalHashEmbedding

from app.rag.turn.contracts import EvidenceCandidate, SemanticFrame
from app.rag.turn.policy import BasicPolicyJudge

_FAQ_BASE = """
    SELECT f.id, f.revision, f.answer, f.document_id, f.version_no, f.chunk_ids,
           v.title, v.policy_no, v.audiences, v.grades, v.campuses,
           v.valid_from, v.valid_to, v.doc_kind, v.issuer
    FROM public.faqs AS f
    JOIN public.documents AS d ON d.id = f.document_id
    JOIN public.document_versions AS v
      ON v.document_id = f.document_id AND v.version_no = f.version_no
    WHERE f.status = 'published' AND f.enabled = true AND f.deleted_at IS NULL
      AND f.reviewed_by IS NOT NULL AND f.reviewed_at IS NOT NULL
      AND d.publish_status = 'published' AND d.current_version = f.version_no
      AND v.status = 'ready' AND v.chunk_count > 0
      AND (v.valid_from IS NULL OR v.valid_from <= $1::date)
      AND (v.valid_to IS NULL OR v.valid_to >= $1::date)
      AND (v.valid_from IS NULL OR v.valid_from <= (now() AT TIME ZONE 'Asia/Shanghai')::date)
      AND (v.valid_to IS NULL OR v.valid_to >= (now() AT TIME ZONE 'Asia/Shanghai')::date)
      AND ($2::bigint IS NULL OR f.topic_id = $2::bigint)
"""


@dataclass(slots=True)
class FaqMatchResult:
    faq_id: int
    answer: str
    candidates: list[EvidenceCandidate]
    match_type: str
    score: float | None
    trace: dict[str, Any]
    revision: int = 0


def _policy_allows(row: Any, frame: SemanticFrame, today: date) -> bool:
    verdict = BasicPolicyJudge().check_policy_conditions(
        meta={
            "audiences": row["audiences"] or (),
            "grades": row["grades"] or (),
            "campuses": row["campuses"] or (),
            "valid_from": row["valid_from"],
            "valid_to": row["valid_to"],
        },
        frame=frame,
        on_date=today,
    )
    return bool(verdict.allowed)


async def _load_candidates(
    conn: asyncpg.Connection,
    *,
    row: Any,
    frame: SemanticFrame,
    today: date,
    lock: bool = False,
) -> list[EvidenceCandidate] | None:
    chunk_ids = [int(value) for value in (row["chunk_ids"] or ())]
    if not chunk_ids:
        return None
    rows = await conn.fetch(
        """
        SELECT c.id AS chunk_id, c.document_id, c.version_no, c.section_title,
               c.page_no, c.page_end, c.content, v.title AS doc_title,
               v.policy_no, v.audiences, v.grades, v.campuses, v.topic_id,
               v.valid_from, v.valid_to, v.doc_kind, v.issuer
        FROM public.chunks AS c
        JOIN public.document_versions AS v
          ON v.document_id = c.document_id AND v.version_no = c.version_no
        WHERE c.id = ANY($1::bigint[]) AND c.document_id = $2
          AND c.version_no = $3 AND c.is_deleted = false
        """ + (" FOR SHARE OF c" if lock else ""),
        chunk_ids,
        int(row["document_id"]),
        int(row["version_no"]),
    )
    by_id = {int(item["chunk_id"]): item for item in rows}
    candidates: list[EvidenceCandidate] = []
    for chunk_id in chunk_ids:
        item = by_id.get(chunk_id)
        if item is None:
            return None
        if not _policy_allows(item, frame, today):
            return None
        candidates.append(
            EvidenceCandidate(
                chunk_id=chunk_id,
                document_id=int(item["document_id"]),
                version_no=int(item["version_no"]),
                doc_title=str(item["doc_title"]),
                section_title=(
                    str(item["section_title"]) if item["section_title"] is not None else None
                ),
                page_no=int(item["page_no"]) if item["page_no"] is not None else None,
                page_end=int(item["page_end"]) if item["page_end"] is not None else None,
                content=str(item["content"]),
                policy_no=(str(item["policy_no"]) if item["policy_no"] is not None else None),
                audiences=tuple(str(x) for x in (item["audiences"] or ())),
                grades=tuple(int(x) for x in (item["grades"] or ())),
                campuses=tuple(str(x) for x in (item["campuses"] or ())),
                topic_id=(int(item["topic_id"]) if item["topic_id"] is not None else None),
                doc_kind=str(item["doc_kind"] or "policy"),
                issuer=(str(item["issuer"]) if item["issuer"] is not None else None),
            )
        )
    return candidates


async def _select_match(
    conn: asyncpg.Connection,
    *,
    rows: list[asyncpg.Record],
    frame: SemanticFrame,
    today: date,
    match_type: str,
    trace: dict[str, Any],
) -> FaqMatchResult | None:
    allowed = [row for row in rows if _policy_allows(row, frame, today)]
    if not allowed:
        if rows:
            trace[match_type] = "policy_filtered"
        return None
    chosen = allowed[0]
    exact = match_type == "exact"
    score = 1.0 if exact else float(chosen["similarity"])
    if len(allowed) > 1 and (exact or float(allowed[1]["similarity"]) == score):
        reason = "ambiguous_exact" if exact else "ambiguous_semantic"
        trace.update(status="miss", reason=reason)
        trace[match_type] = "ambiguous"
        return None
    candidates = await _load_candidates(conn, row=chosen, frame=frame, today=today)
    if not candidates:
        trace.update(status="stale", reason="stale_chunks")
        return None
    trace[match_type] = "hit"
    trace.update(
        status="hit",
        matchType=match_type,
        score=score,
        faqId=str(chosen["id"]),
        sourceVersionNo=int(chosen["version_no"]),
    )
    return FaqMatchResult(
        faq_id=int(chosen["id"]),
        revision=int(chosen["revision"]),
        answer=str(chosen["answer"]),
        candidates=candidates,
        match_type=match_type,
        score=score,
        trace=trace,
    )


async def find_faq_match(
    db: Callable[[], AbstractAsyncContextManager[asyncpg.Connection]],
    *,
    question: str,
    topic_id: int | None,
    frame: SemanticFrame,
    today: date,
    threshold: float,
    embedder: Any,
    trace: dict[str, Any],
    active_model_id: str | None = None,
) -> FaqMatchResult | None:
    trace.update(status="miss", exact="miss", semantic="skipped")
    try:
        key = normalize_question_key(question)
    except ValueError:
        return None

    async with db() as conn:
        rows = await conn.fetch(
            f"{_FAQ_BASE} AND f.normalized_key = $3", today, topic_id, key
        )
        if rows:
            return await _select_match(
                conn, rows=rows, frame=frame, today=today, match_type="exact", trace=trace
            )

    if embedder is None or embedder.model_id == LocalHashEmbedding.model_id:
        trace.update(status="skipped", reason="embedding_unavailable")
        return None
    model_id = embedder.model_id
    if active_model_id is not None and model_id != active_model_id:
        trace.update(status="skipped", reason="model_mismatch")
        return None
    # 精确查询事务已结束，推理期间不占用数据库连接。
    try:
        vector = await embedder.embed_query(question)
        literal = json.dumps(vector, allow_nan=False, separators=(",", ":"))
    except Exception:  # noqa: BLE001 - 嵌入失败仅跳过 FAQ 近似匹配
        trace.update(status="skipped", reason="embedding_unavailable")
        return None

    async with db() as conn:
        rows = await conn.fetch(
            f"""
            SELECT scored.* FROM (
                SELECT eligible.*, 1 - (f.embedding <=> $3::text::vector) AS similarity
                FROM ({_FAQ_BASE}) AS eligible
                JOIN public.faqs AS f ON f.id = eligible.id
                WHERE f.embedding IS NOT NULL AND f.embedding_model = $5
                  AND (NOT $6::boolean OR EXISTS (
                    SELECT 1 FROM public.embedding_space_state
                    WHERE id=1 AND active_model_id=$5
                  ))
            ) AS scored
            WHERE similarity >= $4
            ORDER BY similarity DESC, id
            """,
            today, topic_id, literal, threshold, model_id, active_model_id is not None,
        )
        trace["semantic"] = "miss"
        return await _select_match(
            conn, rows=rows, frame=frame, today=today, match_type="semantic", trace=trace
        )


async def is_current(
    conn: asyncpg.Connection, result: FaqMatchResult, frame: SemanticFrame, today: date
) -> bool:
    """终态事务内锁定待提交的审核修订与来源，重新比较引用快照。"""
    row = await conn.fetchrow(
        f"{_FAQ_BASE} AND f.id=$3 AND f.revision=$4 FOR SHARE OF d, v, f",
        today, frame.topic_id, result.faq_id, result.revision,
    )
    if row is None or row["answer"] != result.answer or not _policy_allows(row, frame, today):
        return False
    candidates = await _load_candidates(conn, row=row, frame=frame, today=today, lock=True)
    return candidates == result.candidates
