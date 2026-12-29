"""Issue #115：已发布 FAQ 的精确/向量近似匹配与引用块读取。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any

import asyncpg
from campusqa_platform.questions import normalize_question_key

from app.rag.turn.contracts import EvidenceCandidate, SemanticFrame
from app.rag.turn.policy import BasicPolicyJudge

_FAQ_BASE = """
    SELECT f.id, f.question, f.answer, f.topic_id, f.document_id, f.version_no,
           f.chunk_ids, f.normalized_key, f.embedding IS NOT NULL AS has_embedding,
           v.title, v.policy_no, v.audiences, v.grades, v.campuses,
           v.valid_from, v.valid_to, v.doc_kind, v.issuer
    FROM public.faqs AS f
    JOIN public.documents AS d ON d.id = f.document_id
    JOIN public.document_versions AS v
      ON v.document_id = f.document_id AND v.version_no = f.version_no
    WHERE f.status = 'published' AND f.enabled = true AND f.deleted_at IS NULL
      AND d.publish_status = 'published' AND d.current_version = f.version_no
      AND v.status = 'ready' AND v.chunk_count > 0
      AND (v.valid_from IS NULL OR v.valid_from <= $1::date)
      AND (v.valid_to IS NULL OR v.valid_to >= $1::date)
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
        """,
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


async def find_faq_match(
    conn: asyncpg.Connection,
    *,
    question: str,
    topic_id: int | None,
    frame: SemanticFrame,
    today: date,
    threshold: float,
    embedder: Any,
) -> FaqMatchResult | None:
    trace: dict[str, Any] = {
        "status": "miss",
        "exact": "miss",
        "semantic": "skipped",
    }
    try:
        key = normalize_question_key(question)
    except ValueError:
        return None

    exact_rows = await conn.fetch(
        f"{_FAQ_BASE} AND f.normalized_key = $3 "
        "ORDER BY f.updated_at DESC, f.id ASC LIMIT 10",
        today,
        topic_id,
        key,
    )
    chosen: Any | None = None
    match_type = "exact"
    score: float | None = 1.0
    for row in exact_rows:
        if _policy_allows(row, frame, today):
            chosen = row
            break
    if chosen is not None:
        trace["exact"] = "hit"
    else:
        if exact_rows:
            trace["exact"] = "policy_filtered"
        try:
            query_vec = await embedder.embed_query(question)
        except Exception:  # noqa: BLE001 - FAQ 故障不得拖垮主链
            trace["semantic"] = "skipped_embedding_unavailable"
            trace["status"] = "miss"
            return None
        vector_literal = json.dumps([float(v) for v in query_vec], separators=(",", ":"))
        semantic_rows = await conn.fetch(
            """
            SELECT f.id, f.question, f.answer, f.topic_id, f.document_id, f.version_no,
                   f.chunk_ids, f.normalized_key, f.embedding IS NOT NULL AS has_embedding,
                   v.title, v.policy_no, v.audiences, v.grades, v.campuses,
                   v.valid_from, v.valid_to, v.doc_kind, v.issuer,
                   (1 - (f.embedding <=> $3::text::vector)) AS similarity
            FROM public.faqs AS f
            JOIN public.documents AS d ON d.id = f.document_id
            JOIN public.document_versions AS v
              ON v.document_id = f.document_id AND v.version_no = f.version_no
            WHERE f.status = 'published' AND f.enabled = true AND f.deleted_at IS NULL
              AND d.publish_status = 'published' AND d.current_version = f.version_no
              AND v.status = 'ready' AND v.chunk_count > 0
              AND (v.valid_from IS NULL OR v.valid_from <= $1::date)
              AND (v.valid_to IS NULL OR v.valid_to >= $1::date)
              AND ($2::bigint IS NULL OR f.topic_id = $2::bigint)
              AND f.embedding IS NOT NULL
              AND (1 - (f.embedding <=> $3::text::vector)) >= $4
            ORDER BY f.embedding <=> $3::text::vector ASC, f.id ASC
            LIMIT 10
            """,
            today,
            topic_id,
            vector_literal,
            threshold,
        )
        match_type = "semantic"
        score = None
        for row in semantic_rows:
            if _policy_allows(row, frame, today):
                chosen = row
                score = float(row["similarity"])
                break
        if chosen is not None:
            trace["semantic"] = "hit"
        elif semantic_rows:
            trace["semantic"] = "policy_filtered"
        else:
            trace["semantic"] = "below_threshold_or_miss"
    if chosen is None:
        return None
    candidates = await _load_candidates(conn, row=chosen, frame=frame, today=today)
    if not candidates:
        trace["status"] = "stale_chunks"
        return None
    trace["status"] = "hit"
    trace["matchType"] = match_type
    trace["score"] = score
    trace["faqId"] = str(chosen["id"])
    trace["sourceVersionNo"] = int(chosen["version_no"])
    return FaqMatchResult(
        faq_id=int(chosen["id"]),
        answer=str(chosen["answer"]),
        candidates=candidates,
        match_type=match_type,
        score=score,
        trace=trace,
    )
