"""#198 阶段 A：ctr QA trace 对 bm25_rrf 新可选字段的纯单测（T-F08）。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.modules.qa_trace.mapper import build_trace_response

_NOW = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)


def _row(trace: Mapping[str, Any] | None) -> dict[str, Any]:
    return {
        "message_id": 601,
        "question_id": 600,
        "session_id": 99,
        "status": "done",
        "outcome": "answered",
        "faq_id": None,
        "error_code": None,
        "latency_ms": 1200,
        "first_token_ms": 300,
        "created_at": _NOW,
        "finished_at": _NOW + timedelta(seconds=2),
        "trace_json": json.dumps(trace if trace is not None else {}, ensure_ascii=False),
        "frame_effective_json": None,
        "session_deleted": False,
    }


def _trace() -> dict[str, Any]:
    return {
        "path": "rag",
        "llmCalled": False,
        "configSnapshot": {
            "topK": 5,
            "similarityThreshold": 0.45,
            "rerankThreshold": 0.35,
            "rerankEnabled": True,
            "faqHitThreshold": 0.92,
            "contextTurns": 5,
            "temperature": 0.2,
        },
        "retrieval": {"vectorCount": 1, "fulltextCount": 1},
        "rerank": {
            "degraded": False,
            "rerankSkippedDueToError": False,
            "rerankSkippedByConfig": False,
            "scoreSource": "bm25_rrf_fusion",
            "selectedCount": 1,
            "rerankThreshold": None,
            "scoreThresholdApplied": False,
            "appliedScoreThreshold": None,
            "scoreKind": "bm25_rrf",
            "engineAttempted": "bm25_rrf",
            "engineUsed": "bm25_rrf",
            "bm25Alpha": 0.3,
        },
        "verify": {},
        "stageTimingsMs": {"rerank": 5},
    }


def test_fusion_trace_threshold_null_not_backfilled_by_config_snapshot() -> None:
    out = build_trace_response(_row(_trace()), [])
    rerank = out.rerank
    assert rerank.rerank_threshold is None
    assert rerank.score_threshold_applied is False
    assert rerank.applied_score_threshold is None
    assert rerank.score_kind == "bm25_rrf"
    assert rerank.engine_attempted == "bm25_rrf"
    assert rerank.engine_used == "bm25_rrf"
    assert rerank.bm25_alpha == pytest.approx(0.3)
    # 七键快照中的原 0.35 仍在，但不会被映射成融合路径的生效阈值。
    assert out.config_snapshot is not None
    assert out.config_snapshot["rerankThreshold"] == pytest.approx(0.35)


def test_explicit_zero_threshold_is_not_falsy_fallback() -> None:
    trace = _trace()
    trace["rerank"] = {
        "degraded": False,
        "rerankSkippedDueToError": False,
        "rerankSkippedByConfig": False,
        "scoreSource": "rerank_sigmoid",
        "selectedCount": 1,
        "rerankThreshold": 0.0,
        "scoreThresholdApplied": True,
        "appliedScoreThreshold": 0.0,
        "scoreKind": "sigmoid",
    }
    out = build_trace_response(_row(trace), [])
    assert out.rerank.rerank_threshold == pytest.approx(0.0)
    assert out.rerank.score_threshold_applied is True
    assert out.rerank.applied_score_threshold == pytest.approx(0.0)


def test_old_trace_without_trace_threshold_falls_back_to_snapshot() -> None:
    trace = _trace()
    trace["rerank"] = {
        "degraded": False,
        "rerankSkippedDueToError": False,
        "rerankSkippedByConfig": False,
        "scoreSource": "rerank_sigmoid",
        "selectedCount": 1,
    }
    out = build_trace_response(_row(trace), [])
    # 旧记录兼容：trace.rerank 无 rerankThreshold 键 -> 才回退 configSnapshot。
    assert out.rerank.rerank_threshold == pytest.approx(0.35)


def test_score_threshold_applied_false_forces_none_even_without_trace_threshold() -> None:
    trace = _trace()
    trace["rerank"] = {
        "degraded": False,
        "rerankSkippedDueToError": False,
        "rerankSkippedByConfig": False,
        "scoreSource": "bm25_rrf_fusion",
        "selectedCount": 1,
        "scoreThresholdApplied": False,
    }
    out = build_trace_response(_row(trace), [])
    assert out.rerank.rerank_threshold is None
    assert out.rerank.score_threshold_applied is False


def test_bge_fallback_trace_fields_keep_035() -> None:
    trace = _trace()
    trace["rerank"] = {
        "degraded": False,
        "rerankSkippedDueToError": False,
        "rerankSkippedByConfig": False,
        "scoreSource": "rerank_sigmoid",
        "selectedCount": 1,
        "rerankThreshold": 0.35,
        "scoreThresholdApplied": True,
        "appliedScoreThreshold": 0.35,
        "scoreKind": "sigmoid",
        "engineAttempted": "bm25_rrf",
        "engineUsed": "bge_reranker_v2_m3",
        "degradeReason": "no_lexical_terms",
        "bm25Alpha": 0.3,
    }
    out = build_trace_response(_row(trace), [])
    rerank = out.rerank
    assert rerank.rerank_threshold == pytest.approx(0.35)
    assert rerank.score_threshold_applied is True
    assert rerank.applied_score_threshold == pytest.approx(0.35)
    assert rerank.score_kind == "sigmoid"
    assert rerank.engine_attempted == "bm25_rrf"
    assert rerank.engine_used == "bge_reranker_v2_m3"
    assert rerank.degrade_reason == "no_lexical_terms"
    assert rerank.bm25_alpha == pytest.approx(0.3)
