"""FR-A12 trace 白名单投影与阶段推导纯函数（不读当前配置、不补造未采集事实）。"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.modules.qa_trace.schemas import (
    CandidateSource,
    TraceCandidateOut,
    TraceCitationOut,
    TraceCompleteness,
    TraceContextOut,
    TraceModelAttemptOut,
    TraceOut,
    TracePath,
    TraceRerankOut,
    TraceRetrievalOut,
    TraceStageOut,
    TraceUsageOut,
    TraceVerifyOut,
)
from app.schemas.rag_config import RAG_CONFIG_KEYS

_SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9_.]{1,64}$")
_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,79}$")
_REASON_KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_CONFIG_SOURCE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ALLOWED_DROP_REASONS = frozenset(
    {
        "fusion_top20_cutoff",
        "policy_filter",
        "rerank_disabled_topk_cutoff",
        "rerank_threshold_or_topk_cutoff",
        "clarify_short_circuit",
        "no_fused_candidates",
    }
)
_ALLOWED_CANCEL_REASONS = frozenset(
    {"user_cancel", "user_cancel_api", "cancel_during_error", "client_disconnect"}
)
_RRF_K = 60
_FUSION_LIMIT = 20
_MAX_CANDIDATES = 100
_MAX_ATTEMPTS = 20


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    data: Any = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
    return dict(data) if isinstance(data, dict) else {}


def _safe_code(value: Any, pattern: re.Pattern[str] = _SAFE_CODE_RE) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _safe_text(value: Any, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _safe_nonneg_int(value: Any) -> int | None:
    result = _safe_int(value)
    return result if result is not None and result >= 0 else None


def _safe_pos_int(value: Any) -> int | None:
    result = _safe_int(value)
    return result if result is not None and result > 0 else None


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _safe_id_str(value: Any) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isdigit() and not value.startswith("0"):
        return value
    return None


def _safe_seq_list(value: Any, *, positive: bool) -> list[int]:
    if not isinstance(value, list):
        return []
    result: list[int] = []
    for item in value:
        parsed = _safe_pos_int(item) if positive else _safe_nonneg_int(item)
        if parsed is not None and parsed not in result:
            result.append(parsed)
        if len(result) >= 50:
            break
    return result


def _project_config_snapshot(raw: Any) -> dict[str, int | float | bool] | None:
    if not isinstance(raw, dict):
        return None
    result: dict[str, int | float | bool] = {}
    for key in RAG_CONFIG_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key == "rerankEnabled":
            if isinstance(value, bool):
                result[key] = value
        elif not isinstance(value, bool) and isinstance(value, (int, float)):
            if math.isfinite(float(value)):
                result[key] = value
    return result


def _project_frame_effective(raw: Any) -> dict[str, object] | None:
    if not isinstance(raw, dict):
        return None
    result: dict[str, object] = {}
    as_of = _safe_text(raw.get("asOf"), 32)
    if as_of is not None:
        result["asOf"] = as_of
    topic_id = _safe_id_str(raw.get("topicId"))
    if topic_id is not None:
        result["topicId"] = topic_id
    audience = _safe_text(raw.get("audience"), 40)
    if audience is not None:
        result["audience"] = audience
    grade = _safe_int(raw.get("grade"))
    if grade is not None:
        result["grade"] = grade
    campus = _safe_text(raw.get("campus"), 40)
    if campus is not None:
        result["campus"] = campus
    return result or None


def _project_attempts(raw: Any) -> list[TraceModelAttemptOut]:
    if not isinstance(raw, list):
        return []
    items: list[TraceModelAttemptOut] = []
    for entry in raw[:_MAX_ATTEMPTS]:
        if not isinstance(entry, dict):
            continue
        status = _safe_int(entry.get("status"))
        if status is not None and not (100 <= status <= 599):
            status = None
        items.append(
            TraceModelAttemptOut(
                routeName=_safe_text(entry.get("routeName"), 80),
                model=_safe_text(entry.get("model"), 120),
                ok=entry.get("ok") is True,
                category=_safe_code(entry.get("category")),
                status=status,
                latencyMs=_safe_nonneg_int(entry.get("latencyMs")),
                promptTokens=_safe_nonneg_int(entry.get("promptTokens")),
                completionTokens=_safe_nonneg_int(entry.get("completionTokens")),
                totalTokens=_safe_nonneg_int(entry.get("totalTokens")),
                selected=entry.get("selected") is True,
            )
        )
    return items


def _select_model(attempts: Sequence[TraceModelAttemptOut]) -> tuple[str | None, str | None]:
    chosen: TraceModelAttemptOut | None = None
    for item in attempts:
        if item.selected:
            chosen = item
    if chosen is None:
        for item in reversed(attempts):
            if item.ok:
                chosen = item
                break
    if chosen is None:
        return None, None
    return chosen.model, chosen.route_name


def _is_faq(row: Mapping[str, Any], trace: Mapping[str, Any]) -> bool:
    return row.get("faq_id") is not None or trace.get("path") == "faq_direct"


def _path_of(row: Mapping[str, Any], trace: Mapping[str, Any], is_faq: bool) -> TracePath:
    if is_faq:
        return "faq_direct"
    has_retrieval = isinstance(trace.get("retrieval"), dict)
    if trace.get("path") == "unsupported_scope" or (
        row.get("outcome") == "unsupported" and not has_retrieval
    ):
        return "scope_guard"
    return "rag"


def _completeness(trace: Mapping[str, Any], status: str, invalid_json: bool) -> TraceCompleteness:
    if invalid_json or not trace:
        return "minimal"
    if status == "streaming" or not isinstance(trace.get("stageTimingsMs"), dict):
        return "partial"
    return "full"


def _invalid_trace_payload(raw: Any, parsed: Mapping[str, Any]) -> bool:
    return isinstance(raw, str) and raw.strip() not in ("", "{}") and not parsed


def summarize_trace_audit(
    row: Mapping[str, Any], citations: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """生成 trace 访问审计的轻量计数摘要（不含问题/回答/检索词原文）。"""

    raw_trace = row.get("trace_json")
    trace = _parse_json_dict(raw_trace)
    invalid_json = _invalid_trace_payload(raw_trace, trace)
    status = str(row.get("status") or "")
    raw_candidates = trace.get("candidates")
    is_faq = _is_faq(row, trace)
    if isinstance(raw_candidates, list):
        candidate_count = len(raw_candidates[:_MAX_CANDIDATES])
    elif is_faq:
        candidate_count = 0
    else:
        candidate_count = len(
            {r.get("chunk_id") for r in citations if r.get("chunk_id") is not None}
        )
    return {
        "outcome": row.get("outcome") if isinstance(row.get("outcome"), str) else None,
        "completeness": _completeness(trace, status, invalid_json),
        "candidateCount": candidate_count,
        "citationCount": len(citations),
    }


def _timing(timings: Mapping[str, Any], key: str) -> int | None:
    return _safe_nonneg_int(timings.get(key))


def _build_stages(
    *,
    trace: dict[str, Any],
    row: Mapping[str, Any],
    is_faq: bool,
    path: TracePath,
) -> list[TraceStageOut]:
    if not trace:
        return [
            TraceStageOut(
                stage=name, status="unknown", ms=None, degraded=False, reason="trace_not_recorded"
            )
            for name in ("rewrite", "retrieve", "rerank", "generate", "verify")
        ]
    timings_raw = trace.get("stageTimingsMs")
    timings: Mapping[str, Any] = timings_raw if isinstance(timings_raw, dict) else {}
    status = str(row.get("status") or "")
    outcome = row.get("outcome") if isinstance(row.get("outcome"), str) else None
    error_code = _safe_code(row.get("error_code"), _ERROR_CODE_RE)
    context = trace.get("context") if isinstance(trace.get("context"), dict) else None
    retrieval = trace.get("retrieval") if isinstance(trace.get("retrieval"), dict) else None
    rerank = trace.get("rerank") if isinstance(trace.get("rerank"), dict) else None
    verify = trace.get("verify") if isinstance(trace.get("verify"), dict) else None
    config_snapshot = _project_config_snapshot(trace.get("configSnapshot")) or {}
    has_retrieval = retrieval is not None

    vec_deg = bool(retrieval and retrieval.get("vectorDegraded") is True)
    ft_deg = bool(retrieval and retrieval.get("fulltextDegraded") is True)
    skipped_by_config = bool(rerank and rerank.get("rerankSkippedByConfig") is True)
    if (
        rerank is None
        and config_snapshot.get("rerankEnabled") is False
        and outcome
        in (
            "answered",
            "partial",
        )
    ):
        skipped_by_config = True

    raw_attempts = trace.get("modelAttempts")
    has_attempts = isinstance(raw_attempts, list) and len(raw_attempts) > 0
    verify_passed = _safe_nonneg_int(verify.get("passedCount")) if verify else None
    verify_blocked = _safe_nonneg_int(verify.get("blockedCount")) if verify else None
    ran_verify = bool((verify_passed or 0) + (verify_blocked or 0) > 0) or (
        _timing(timings, "verify") is not None
    )
    if "llmCalled" in trace and isinstance(trace["llmCalled"], bool):
        llm_called = trace["llmCalled"]
    else:
        llm_called = (
            has_attempts
            or bool((verify_passed or 0) + (verify_blocked or 0) > 0)
            or trace.get("partialContent") is True
        )

    stages: list[TraceStageOut] = []

    # 1. rewrite（含上下文窗口装载）
    if is_faq and context is None:
        stages.append(
            TraceStageOut(
                stage="rewrite",
                status="skipped",
                ms=None,
                degraded=False,
                reason="faq_direct_answer",
            )
        )

    else:
        ms = _timing(timings, "rewrite")
        stages.append(
            TraceStageOut(
                stage="rewrite",
                status="completed",
                ms=ms,
                degraded=False,
                reason=None if ms is not None else "timing_not_recorded",
            )
        )

    # 2. retrieve
    ms_ret = _timing(timings, "retrieve")
    if is_faq and not has_retrieval:
        stages.append(
            TraceStageOut(
                stage="retrieve",
                status="skipped",
                ms=None,
                degraded=False,
                reason="faq_direct_answer",
            )
        )
    elif has_retrieval:
        if vec_deg and ft_deg:
            stages.append(
                TraceStageOut(
                    stage="retrieve",
                    status="error",
                    ms=ms_ret,
                    degraded=True,
                    reason="both_routes_failed",
                )
            )
        elif vec_deg or ft_deg:
            stages.append(
                TraceStageOut(
                    stage="retrieve",
                    status="degraded",
                    ms=ms_ret,
                    degraded=True,
                    reason="partial_route_degraded",
                )
            )
        else:
            stages.append(
                TraceStageOut(
                    stage="retrieve",
                    status="completed",
                    ms=ms_ret,
                    degraded=False,
                    reason=None if ms_ret is not None else "timing_not_recorded",
                )
            )
    elif path == "scope_guard":
        stages.append(
            TraceStageOut(
                stage="retrieve",
                status="skipped",
                ms=None,
                degraded=False,
                reason="unsupported_scope_short_circuit",
            )
        )
    elif status == "cancelled":
        stages.append(
            TraceStageOut(
                stage="retrieve",
                status="cancelled",
                ms=None,
                degraded=False,
                reason="turn_cancelled",
            )
        )
    else:
        stages.append(
            TraceStageOut(
                stage="retrieve",
                status="unknown",
                ms=None,
                degraded=False,
                reason="trace_not_recorded",
            )
        )

    # 3. rerank
    ms_rr = _timing(timings, "rerank")
    rrf_top = _safe_nonneg_int(retrieval.get("rrfTopCount")) if retrieval else None
    if is_faq and rerank is None:
        stages.append(
            TraceStageOut(
                stage="rerank",
                status="skipped",
                ms=None,
                degraded=False,
                reason="faq_direct_answer",
            )
        )
    elif rerank is not None:
        if rerank.get("rerankSkippedByConfig") is True:
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="skipped",
                    ms=None,
                    degraded=False,
                    reason="rerank_disabled_by_config",
                )
            )
        elif rerank.get("rerankSkippedDueToError") is True:
            reason = _safe_code(rerank.get("reason")) or "rerank_degraded_no_corroboration"
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="error" if status == "error" else "degraded",
                    ms=ms_rr,
                    degraded=True,
                    reason=reason,
                )
            )
        else:
            degraded_flag = bool(rerank.get("degraded")) is True
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="degraded" if degraded_flag else "completed",
                    ms=ms_rr,
                    degraded=degraded_flag,
                    reason=None if ms_rr is not None else "timing_not_recorded",
                )
            )
    elif path == "scope_guard":
        stages.append(
            TraceStageOut(
                stage="rerank",
                status="skipped",
                ms=None,
                degraded=False,
                reason="unsupported_scope_short_circuit",
            )
        )
    elif status == "cancelled":
        stages.append(
            TraceStageOut(
                stage="rerank", status="skipped", ms=None, degraded=False, reason="turn_cancelled"
            )
        )
    elif skipped_by_config:
        stages.append(
            TraceStageOut(
                stage="rerank",
                status="skipped",
                ms=None,
                degraded=False,
                reason="rerank_disabled_by_config",
            )
        )
    elif retrieval is not None:
        if outcome == "clarify":
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="skipped",
                    ms=None,
                    degraded=False,
                    reason="clarify_short_circuit",
                )
            )
        elif outcome == "refused" and rrf_top == 0:
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="skipped",
                    ms=None,
                    degraded=False,
                    reason="no_fused_candidates",
                )
            )

        else:
            stages.append(
                TraceStageOut(
                    stage="rerank",
                    status="unknown",
                    ms=None,
                    degraded=False,
                    reason="trace_not_recorded",
                )
            )
    else:
        stages.append(
            TraceStageOut(
                stage="rerank",
                status="unknown",
                ms=None,
                degraded=False,
                reason="trace_not_recorded",
            )
        )

    # 4. generate
    ms_gen = _timing(timings, "generate")
    if is_faq and not llm_called:
        stages.append(
            TraceStageOut(
                stage="generate",
                status="skipped",
                ms=None,
                degraded=False,
                reason="faq_direct_answer",
            )
        )
    elif not llm_called:
        if status == "cancelled":
            stages.append(
                TraceStageOut(
                    stage="generate",
                    status="skipped",
                    ms=None,
                    degraded=False,
                    reason="turn_cancelled",
                )
            )
        elif (
            status == "error" or outcome in ("clarify", "unsupported", "refused") or outcome is None
        ):
            controlled = outcome in ("clarify", "unsupported", "refused") and status == "done"
            stages.append(
                TraceStageOut(
                    stage="generate",
                    status="skipped",
                    ms=None,
                    degraded=False,
                    reason="controlled_reply_no_llm" if controlled else "stage_not_executed",
                )
            )
        else:
            stages.append(
                TraceStageOut(
                    stage="generate",
                    status="unknown",
                    ms=None,
                    degraded=False,
                    reason="trace_not_recorded",
                )
            )
    elif status == "error":
        stages.append(
            TraceStageOut(
                stage="generate",
                status="error",
                ms=ms_gen,
                degraded=True,
                reason=error_code or "llm_stream_failed",
            )
        )
    elif status == "cancelled":
        stages.append(
            TraceStageOut(
                stage="generate",
                status="cancelled",
                ms=ms_gen,
                degraded=False,
                reason="turn_cancelled",
            )
        )
    else:
        stages.append(
            TraceStageOut(
                stage="generate",
                status="completed",
                ms=ms_gen,
                degraded=False,
                reason=None if ms_gen is not None else "timing_not_recorded",
            )
        )

    # 5. verify
    ms_ver = _timing(timings, "verify")
    if ran_verify:
        stages.append(
            TraceStageOut(
                stage="verify",
                status="cancelled" if status == "cancelled" else "completed",
                ms=ms_ver,
                degraded=False,
                reason="turn_cancelled"
                if status == "cancelled"
                else (None if ms_ver is not None else "timing_not_recorded"),
            )
        )

    elif is_faq and not has_retrieval:
        stages.append(
            TraceStageOut(
                stage="verify",
                status="skipped",
                ms=None,
                degraded=False,
                reason="faq_direct_answer",
            )
        )
    elif path == "scope_guard" or (
        not llm_called and outcome in ("clarify", "refused", "unsupported")
    ):
        stages.append(
            TraceStageOut(
                stage="verify",
                status="skipped",
                ms=None,
                degraded=False,
                reason="controlled_reply_no_llm",
            )
        )
    elif status == "cancelled":
        stages.append(
            TraceStageOut(
                stage="verify", status="skipped", ms=None, degraded=False, reason="turn_cancelled"
            )
        )
    elif status == "error":
        stages.append(
            TraceStageOut(
                stage="verify",
                status="skipped",
                ms=None,
                degraded=False,
                reason="no_verified_output_before_terminal",
            )
        )
    else:
        stages.append(
            TraceStageOut(
                stage="verify",
                status="unknown",
                ms=None,
                degraded=False,
                reason="trace_not_recorded",
            )
        )

    return stages


def _build_candidates_and_citations(
    trace: dict[str, Any],
    citations: Sequence[Mapping[str, Any]],
    skipped_by_config: bool,
    is_faq: bool,
) -> tuple[list[TraceCandidateOut], list[TraceCitationOut], list[str], int, CandidateSource]:
    citation_items = [
        TraceCitationOut(
            id=str(item["id"]),
            chunkId=_safe_id_str(item.get("chunk_id")),
            documentId=str(item["document_id"]),
            versionNo=int(item["version_no"]),
            docTitle=str(item["doc_title"])[:200],
            sectionTitle=(str(item["section_title"])[:200] if item.get("section_title") else None),
            pageStart=int(item["page_no"]) if item.get("page_no") is not None else None,
            pageEnd=int(item["page_end"]) if item.get("page_end") is not None else None,
            rank=int(item["rank"]),
            score=_safe_float(item.get("score")),
        )
        for item in citations
    ]
    citation_ids = [item.id for item in citation_items]

    by_chunk: dict[int, list[Mapping[str, Any]]] = {}
    for row in citations:
        cid = row.get("chunk_id")
        if isinstance(cid, int) and not isinstance(cid, bool):
            by_chunk.setdefault(int(cid), []).append(row)

    raw_candidates = trace.get("candidates")
    candidates: list[TraceCandidateOut] = []
    linked_citation_ids: set[str] = set()

    if isinstance(raw_candidates, list):
        candidate_source: CandidateSource = "trace_snapshot"
        for entry in raw_candidates[:_MAX_CANDIDATES]:
            if not isinstance(entry, dict):
                continue
            chunk_id = _safe_id_str(entry.get("chunkId"))
            matched = by_chunk.get(int(chunk_id), []) if chunk_id is not None else []
            matched_ids = [str(r["id"]) for r in matched]
            linked_citation_ids.update(matched_ids)
            rerank_score = None if skipped_by_config else _safe_float(entry.get("rerankScore"))
            drop_reason = entry.get("dropReason")
            candidates.append(
                TraceCandidateOut(
                    chunkId=chunk_id,
                    documentId=_safe_id_str(entry.get("documentId")),
                    docTitle=_safe_text(entry.get("docTitle"), 200),
                    vecRank=_safe_pos_int(entry.get("vecRank")),
                    vecScore=_safe_float(entry.get("vecScore")),
                    textRank=_safe_pos_int(entry.get("textRank")),
                    textScore=_safe_float(entry.get("textScore")),
                    rrfScore=_safe_float(entry.get("rrfScore")),
                    rrfRank=_safe_pos_int(entry.get("rrfRank")),
                    rerankScore=rerank_score,
                    rerankRank=_safe_pos_int(entry.get("rerankRank")),
                    rerankLogit=_safe_float(entry.get("rerankLogit")),
                    rerankPassed=(
                        entry.get("rerankPassed")
                        if isinstance(entry.get("rerankPassed"), bool)
                        else None
                    ),
                    kept=entry.get("kept") is True,
                    cited=bool(matched_ids),
                    citationIds=matched_ids,
                    citationRanks=[int(r["rank"]) for r in matched],
                    fusionKept=entry.get("fusionKept") is True,
                    policyExcluded=entry.get("policyExcluded") is True,
                    dropReason=drop_reason if drop_reason in _ALLOWED_DROP_REASONS else None,
                )
            )
    elif citations and not is_faq:
        candidate_source = "citations_fallback"
        for cid in sorted(by_chunk):
            rows = by_chunk[cid]
            matched_ids = [str(r["id"]) for r in rows]
            linked_citation_ids.update(matched_ids)
            candidates.append(
                TraceCandidateOut(
                    chunkId=str(cid),
                    documentId=str(rows[0]["document_id"]),
                    docTitle=str(rows[0]["doc_title"])[:200],
                    rerankScore=None if skipped_by_config else _safe_float(rows[0].get("score")),
                    kept=True,
                    cited=True,
                    citationIds=matched_ids,
                    citationRanks=[int(r["rank"]) for r in rows],
                    fusionKept=False,
                    policyExcluded=False,
                )
            )
    else:
        candidate_source = "none"

    def _sort_key(item: TraceCandidateOut) -> tuple[int, int, int]:
        return (
            item.rrf_rank if item.rrf_rank is not None else 1_000_000,
            0 if item.kept else 1,
            int(item.chunk_id) if item.chunk_id is not None else 2**62,
        )

    candidates.sort(key=_sort_key)
    unmatched = sum(1 for cid in citation_ids if cid not in linked_citation_ids)
    return candidates, citation_items, citation_ids, unmatched, candidate_source


def build_trace_response(
    row: Mapping[str, Any], citations: Sequence[Mapping[str, Any]]
) -> TraceOut:
    """由助手消息行与真实引用行构造白名单 TraceOut（纯函数）。"""

    raw_trace = row.get("trace_json")
    trace = _parse_json_dict(raw_trace)
    invalid_json = _invalid_trace_payload(raw_trace, trace)
    status = str(row["status"])
    outcome = row.get("outcome") if isinstance(row.get("outcome"), str) else None
    is_faq = _is_faq(row, trace)
    path = _path_of(row, trace, is_faq)

    context_raw = trace.get("context") if isinstance(trace.get("context"), dict) else {}
    retrieval_raw = trace.get("retrieval") if isinstance(trace.get("retrieval"), dict) else {}
    rerank_raw = trace.get("rerank") if isinstance(trace.get("rerank"), dict) else None
    verify_raw = trace.get("verify") if isinstance(trace.get("verify"), dict) else {}
    config_snapshot = _project_config_snapshot(trace.get("configSnapshot"))
    policy_filter = trace.get("policyFilter") if isinstance(trace.get("policyFilter"), dict) else {}

    stages = _build_stages(trace=trace, row=row, is_faq=is_faq, path=path)
    rerank_stage = next(s for s in stages if s.stage == "rerank")
    skipped_by_config = rerank_stage.reason == "rerank_disabled_by_config"
    rerank_skipped_err = bool(rerank_raw and rerank_raw.get("rerankSkippedDueToError") is True)
    rerank_executed = bool(
        rerank_raw and not skipped_by_config and rerank_raw.get("rerankSkippedByConfig") is not True
    )

    candidates, citation_items, citation_ids, unmatched, candidate_source = (
        _build_candidates_and_citations(trace, citations, skipped_by_config, is_faq)
    )

    attempts = _project_attempts(trace.get("modelAttempts"))
    model_name, model_route_name = _select_model(attempts)
    usage_raw = trace.get("upstreamUsage") if isinstance(trace.get("upstreamUsage"), dict) else {}

    blocked_reasons_raw = verify_raw.get("blockedReasons")
    blocked_reasons: dict[str, int] = {}
    if isinstance(blocked_reasons_raw, dict):
        for key in sorted(blocked_reasons_raw)[:20]:
            if isinstance(key, str) and _REASON_KEY_RE.fullmatch(key):
                count = _safe_nonneg_int(blocked_reasons_raw[key])
                if count is not None:
                    blocked_reasons[key] = count

    rerank_enabled_raw = (
        config_snapshot.get("rerankEnabled") if isinstance(config_snapshot, dict) else None
    )
    rerank_threshold_applied: bool | None = None
    if isinstance(rerank_raw, dict):
        raw_threshold_applied = rerank_raw.get("scoreThresholdApplied")
        if isinstance(raw_threshold_applied, bool):
            rerank_threshold_applied = raw_threshold_applied
    rerank_threshold: float | None = (
        _safe_float(config_snapshot.get("rerankThreshold"))
        if isinstance(config_snapshot, dict)
        else None
    )
    if isinstance(rerank_raw, dict) and "rerankThreshold" in rerank_raw:
        # 键存在时严格采用 trace 值（可为 None）；禁止用 or 回退覆盖 0/None。
        rerank_threshold = _safe_float(rerank_raw.get("rerankThreshold"))
    if rerank_threshold_applied is False:
        rerank_threshold = None
    top_k = (
        _safe_pos_int(config_snapshot.get("topK")) if isinstance(config_snapshot, dict) else None
    )
    if isinstance(rerank_raw, dict) and isinstance(rerank_raw.get("topK"), int):
        top_k = _safe_pos_int(rerank_raw.get("topK")) or top_k

    cancel_reason: str | None = None
    if status == "cancelled":
        raw_cancel = trace.get("cancelReason")
        cancel_reason = raw_cancel if raw_cancel in _ALLOWED_CANCEL_REASONS else "user_cancel"

    config_source_raw = trace.get("configSource")
    config_source = (
        config_source_raw
        if isinstance(config_source_raw, str) and _CONFIG_SOURCE_RE.fullmatch(config_source_raw)
        else None
    )
    error_code = _safe_code(row.get("error_code"), _ERROR_CODE_RE)

    return TraceOut(
        messageId=str(row["message_id"]),
        questionId=str(row["question_id"]),
        sessionId=str(row["session_id"]),
        status=status,
        outcome=outcome,
        errorCode=error_code,
        cancelReason=cancel_reason,
        sessionDeleted=bool(row["session_deleted"]),
        faqId=str(row["faq_id"]) if row.get("faq_id") is not None else None,
        path=path,
        completeness=_completeness(trace, status, invalid_json),
        candidateSource=candidate_source,
        messageCreatedAt=row["created_at"],
        finishedAt=row.get("finished_at"),
        generatedAt=datetime.now(UTC),
        rewrittenQuery=_safe_text(context_raw.get("rewrittenQuery"), 300),
        context=TraceContextOut(
            contextTurns=_safe_nonneg_int(context_raw.get("contextTurns")),
            usedTurnSeqs=_safe_seq_list(context_raw.get("usedTurnSeqs"), positive=True),
            droppedTurnSeqs=_safe_seq_list(context_raw.get("droppedTurnSeqs"), positive=True),
            baseAssistantMessageId=_safe_id_str(context_raw.get("baseAssistantMessageId")),
        ),
        configVersionNo=_safe_pos_int(trace.get("configVersionNo")),
        configSource=config_source,
        configSnapshot=config_snapshot,
        clarifyRuleVersion=_safe_text(trace.get("clarifyRuleVersion"), 64),
        frameEffective=_project_frame_effective(
            _parse_json_dict(row.get("frame_effective_json"))
            if row.get("frame_effective_json") is not None
            else trace.get("frame_effective")
        ),
        stages=stages,
        retrieval=TraceRetrievalOut(
            vectorCount=_safe_nonneg_int(retrieval_raw.get("vectorCount")),
            fulltextCount=_safe_nonneg_int(retrieval_raw.get("fulltextCount")),
            vectorDegraded=retrieval_raw.get("vectorDegraded") is True,
            fulltextDegraded=retrieval_raw.get("fulltextDegraded") is True,
            vectorErrorCategory=_safe_code(retrieval_raw.get("vectorErrorCategory")),
            fulltextErrorCategory=_safe_code(retrieval_raw.get("fulltextErrorCategory")),
            embeddingModelId=_safe_text(retrieval_raw.get("embeddingModelId"), 80),
            rrfTopCount=_safe_nonneg_int(retrieval_raw.get("rrfTopCount")),
            rrfK=_RRF_K,
            fusionLimit=_FUSION_LIMIT,
            policyExcludedCount=_safe_nonneg_int(policy_filter.get("excludedCount")),
            degraded=(
                retrieval_raw.get("degraded") is True
                or retrieval_raw.get("vectorDegraded") is True
                or retrieval_raw.get("fulltextDegraded") is True
            ),
            vectorExpanded=retrieval_raw.get("vectorExpanded") is True,
        ),
        rerank=TraceRerankOut(
            rerankEnabled=rerank_enabled_raw if isinstance(rerank_enabled_raw, bool) else None,
            executed=rerank_executed,
            skippedByConfig=skipped_by_config,
            skippedDueToError=rerank_skipped_err,
            degraded=bool(rerank_raw and rerank_raw.get("degraded") is True),
            scoreSource=_safe_code(rerank_raw.get("scoreSource")) if rerank_raw else None,
            rerankThreshold=rerank_threshold,
            topK=top_k,
            selectedCount=_safe_nonneg_int(rerank_raw.get("selectedCount")) if rerank_raw else None,
            reason=rerank_stage.reason,
            rerankModelId=_safe_text(rerank_raw.get("rerankModelId"), 80) if rerank_raw else None,
            scoreKind=_safe_code(rerank_raw.get("scoreKind")) if rerank_raw else None,
            scoreThresholdApplied=rerank_threshold_applied,
            appliedScoreThreshold=(
                _safe_float(rerank_raw.get("appliedScoreThreshold")) if rerank_raw else None
            ),
            engineAttempted=(
                _safe_code(rerank_raw.get("engineAttempted")) if rerank_raw else None
            ),
            engineUsed=_safe_code(rerank_raw.get("engineUsed")) if rerank_raw else None,
            bm25Alpha=_safe_float(rerank_raw.get("bm25Alpha")) if rerank_raw else None,
            degradeReason=(
                _safe_code(rerank_raw.get("degradeReason")) if rerank_raw else None
            ),
        ),
        candidates=candidates,
        citations=citation_items,
        citationIds=citation_ids,
        unmatchedCitationCount=unmatched,
        verify=TraceVerifyOut(
            passedCount=_safe_nonneg_int(verify_raw.get("passedCount")),
            blockedCount=_safe_nonneg_int(verify_raw.get("blockedCount")),
            blockedReasons=blocked_reasons,
        ),
        model=model_name,
        modelRouteName=model_route_name,
        modelAttempts=attempts,
        latencyMs=_safe_nonneg_int(row.get("latency_ms")),
        firstTokenMs=_safe_nonneg_int(row.get("first_token_ms")),
        firstRawTokenMs=_safe_nonneg_int(trace.get("firstRawTokenMs")),
        tokenCount=_safe_nonneg_int(usage_raw.get("totalTokens")),
        usage=TraceUsageOut(
            promptTokens=_safe_nonneg_int(usage_raw.get("promptTokens")),
            completionTokens=_safe_nonneg_int(usage_raw.get("completionTokens")),
            totalTokens=_safe_nonneg_int(usage_raw.get("totalTokens")),
        ),
    )
