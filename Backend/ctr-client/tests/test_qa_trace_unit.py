"""API-052 检索过程诊断纯单测：阶段状态机、FAQ/重排跳过、候选对齐与白名单脱敏。"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import create_app
from app.modules.qa_trace.mapper import build_trace_response, summarize_trace_audit
from app.modules.qa_trace.repository import (
    TraceBundle,
    TraceMessageNotFoundError,
    TraceStoreError,
)
from app.modules.qa_trace.router import get_qa_trace_service
from app.modules.qa_trace.service import QaTraceService, parse_message_id

ADMIN_ID = 881001
PLAIN_ID = 881002
_NOW = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)


def _row(trace: Mapping[str, Any] | None, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "message_id": 501,
        "question_id": 500,
        "session_id": 88,
        "status": "done",
        "outcome": "answered",
        "faq_id": None,
        "error_code": None,
        "latency_ms": 1400,
        "first_token_ms": 320,
        "created_at": _NOW,
        "finished_at": _NOW + timedelta(seconds=2),
        "trace_json": json.dumps(trace if trace is not None else {}, ensure_ascii=False),
        "frame_effective_json": None,
        "session_deleted": False,
    }
    base.update(overrides)
    return base


def _cit(cid: int, rank: int, chunk_id: int | None, score: float | None = 0.7) -> dict[str, Any]:
    return {
        "id": cid,
        "chunk_id": chunk_id,
        "document_id": 31,
        "version_no": 2,
        "doc_title": "缓考管理办法",
        "section_title": "第三条",
        "page_no": 1,
        "page_end": 1,
        "rank": rank,
        "score": score,
    }


def test_internal_rerank_pool_limit_not_projected_into_api052_whitelist() -> None:
    trace = _full_trace()
    trace["rerank"]["rerankPoolLimit"] = 10
    out = build_trace_response(_row(trace), [])
    assert "rerankPoolLimit" not in out.rerank.model_dump()


def _stage_map(out: Any) -> dict[str, Any]:
    return {item.stage: item for item in out.stages}


def _full_trace() -> dict[str, Any]:
    return {
        "path": "rag",
        "llmCalled": True,
        "configVersionNo": 4,
        "configSource": "database",
        "configSnapshot": {
            "topK": 5,
            "similarityThreshold": 0.45,
            "rerankThreshold": 0.35,
            "rerankEnabled": True,
            "faqHitThreshold": 0.92,
            "contextTurns": 5,
            "temperature": 0.2,
        },
        "clarifyRuleVersion": "clarify-v1",
        "context": {
            "usedTurnSeqs": [2],
            "droppedTurnSeqs": [1],
            "rewrittenQuery": "本科生缓考申请条件",
            "contextTurns": 5,
            "baseAssistantMessageId": "399",
        },
        "retrieval": {
            "vectorCount": 2,
            "fulltextCount": 1,
            "vectorDegraded": False,
            "fulltextDegraded": False,
            "embeddingModelId": "local-hash-v1",
            "rrfTopCount": 2,
        },
        "policyFilter": {"inputCount": 3, "excludedCount": 1},
        "rerank": {
            "degraded": False,
            "rerankSkippedDueToError": False,
            "rerankSkippedByConfig": False,
            "scoreSource": "rerank_sigmoid",
            "selectedCount": 1,
        },
        "verify": {"passedCount": 1, "blockedCount": 1, "blockedReasons": {"number_mismatch": 1}},
        "upstreamUsage": {"promptTokens": 100, "completionTokens": 30, "totalTokens": 130},
        "stageTimingsMs": {
            "rewrite": 40,
            "retrieve": 90,
            "rerank": 55,
            "generate": 800,
            "verify": 15,
        },
        "modelAttempts": [
            {
                "routeName": "primary",
                "model": "deepseek-chat",
                "ok": True,
                "latencyMs": 790,
                "selected": True,
                "totalTokens": 130,
            }
        ],
        "candidates": [
            {
                "chunkId": "101",
                "documentId": "31",
                "docTitle": "缓考管理办法",
                "vecRank": 1,
                "vecScore": 0.81,
                "textRank": 3,
                "textScore": 0.22,
                "rrfScore": 0.032,
                "rrfRank": 1,
                "rerankScore": 0.77,
                "rerankRank": 1,
                "kept": True,
                "fusionKept": True,
                "policyExcluded": False,
                "dropReason": None,
            },
            {
                "chunkId": "102",
                "documentId": "31",
                "docTitle": "缓考管理办法",
                "vecRank": 2,
                "vecScore": 0.61,
                "textRank": None,
                "textScore": None,
                "rrfScore": 0.016,
                "rrfRank": 2,
                "rerankScore": None,
                "rerankRank": None,
                "kept": False,
                "fusionKept": True,
                "policyExcluded": False,
                "dropReason": "rerank_threshold_or_topk_cutoff",
            },
        ],
    }


def test_full_enhanced_trace_maps_stages_and_db_citations() -> None:
    trace = _full_trace()
    # trace 中伪造的引用关联字段不得覆盖数据库真实引用行。
    trace["candidates"][0]["citationIds"] = ["99999"]
    trace["candidates"][0]["cited"] = False
    out = build_trace_response(_row(trace), [_cit(901, 1, 101), _cit(902, 2, 101)])
    assert out.completeness == "full"
    assert out.candidate_source == "trace_snapshot"
    assert out.citation_ids == ["901", "902"]
    assert out.token_count == 130 and out.usage.prompt_tokens == 100
    assert out.model == "deepseek-chat" and out.model_route_name == "primary"
    stages = _stage_map(out)
    assert len(out.stages) == 5
    assert stages["retrieve"].ms == 90 and stages["rerank"].status == "completed"
    c0 = out.candidates[0]
    assert c0.chunk_id == "101" and c0.cited is True
    assert c0.citation_ids == ["901", "902"] and c0.citation_ranks == [1, 2]
    c1 = out.candidates[1]
    assert c1.cited is False and c1.drop_reason == "rerank_threshold_or_topk_cutoff"
    assert out.verify.blocked_reasons == {"number_mismatch": 1}
    assert summarize_trace_audit(_row(trace), [_cit(901, 1, 101)])["candidateCount"] == 2


def test_ac_a12_01_rerank_disabled_shows_skipped_and_null_scores() -> None:
    trace = _full_trace()
    trace["configSnapshot"]["rerankEnabled"] = False
    trace["rerank"] = {
        "degraded": True,
        "rerankSkippedDueToError": False,
        "rerankSkippedByConfig": True,
        "scoreSource": "fusion_only_rerank_disabled",
        "selectedCount": 1,
    }
    # 即使写入端异常混入分数或耗时，关闭重排时读取端也强制清空。
    trace["stageTimingsMs"]["rerank"] = 0
    trace["candidates"][0]["rerankScore"] = 0.99
    out = build_trace_response(_row(trace), [_cit(901, 1, 101, 0.99)])
    rerank_stage = _stage_map(out)["rerank"]
    assert rerank_stage.status == "skipped"
    assert rerank_stage.ms is None and rerank_stage.degraded is False
    assert rerank_stage.reason == "rerank_disabled_by_config"
    assert out.rerank.skipped_by_config is True and out.rerank.executed is False
    assert all(c.rerank_score is None for c in out.candidates)


def test_d12_rerank_error_and_unsafe_reason_sanitized() -> None:
    trace = _full_trace()
    trace["rerank"]["rerankSkippedDueToError"] = True
    trace["rerank"]["reason"] = "RerankUnavailableError"
    trace["rerank"]["scoreSource"] = "degraded_fusion_no_rerank_score"
    out = build_trace_response(_row(trace), [_cit(901, 1, 101)])
    st = _stage_map(out)["rerank"]
    assert st.status == "degraded" and st.degraded is True
    assert st.reason == "RerankUnavailableError"

    trace["rerank"]["reason"] = "bad reason; DROP TABLE users; CANARY_SQL"
    out2 = build_trace_response(_row(trace), [])
    assert "CANARY_SQL" not in out2.model_dump_json(by_alias=True)
    assert _stage_map(out2)["rerank"].reason == "rerank_degraded_no_corroboration"

    trace["rerank"]["reason"] = "RerankUnavailableError"
    row_err = _row(trace, status="error", outcome=None, error_code="UNAVAILABLE")
    out3 = build_trace_response(row_err, [])
    assert _stage_map(out3)["rerank"].status == "error"
    assert out3.outcome is None and out3.error_code == "UNAVAILABLE"


def test_ac_a12_03_faq_direct_has_no_fabricated_candidates() -> None:
    trace = {
        "context": {"rewrittenQuery": None, "contextTurns": 5},
        "llmCalled": False,
        "verify": {"passedCount": 0, "blockedCount": 0},
    }
    citations = [_cit(950, 1, 201), _cit(951, 2, None)]
    out = build_trace_response(_row(trace, faq_id=77), citations)
    assert out.path == "faq_direct" and out.faq_id == "77"
    stages = _stage_map(out)
    assert stages["retrieve"].status == "skipped" and stages["retrieve"].ms is None
    assert stages["retrieve"].reason == "faq_direct_answer"
    assert stages["rerank"].status == "skipped" and stages["rerank"].reason == "faq_direct_answer"
    assert stages["generate"].reason == "faq_direct_answer"
    assert out.candidates == [] and out.candidate_source == "none"
    assert out.citation_ids == ["950", "951"] and len(out.citations) == 2
    assert out.unmatched_citation_count == 2
    audit = summarize_trace_audit(_row(trace, faq_id=77), citations)
    assert audit["candidateCount"] == 0 and audit["citationCount"] == 2


def test_short_circuit_and_real_zero_result_stages_distinguished() -> None:
    clarify_trace = {
        "llmCalled": False,
        "retrieval": {"vectorCount": 3, "fulltextCount": 2, "rrfTopCount": 4},
        "verify": {"passedCount": 0, "blockedCount": 0},
        "stageTimingsMs": {"rewrite": 10, "retrieve": 30},
    }
    out_c = build_trace_response(_row(clarify_trace, outcome="clarify"), [])
    stages_c = _stage_map(out_c)
    assert stages_c["retrieve"].status == "completed" and stages_c["retrieve"].ms == 30
    assert stages_c["rerank"].status == "skipped"
    assert stages_c["rerank"].reason == "clarify_short_circuit"
    assert stages_c["generate"].status == "skipped"
    assert stages_c["generate"].reason == "controlled_reply_no_llm"
    assert stages_c["verify"].status == "skipped"

    zero_trace = {
        "llmCalled": False,
        "retrieval": {"vectorCount": 0, "fulltextCount": 0, "rrfTopCount": 0},
        "verify": {"passedCount": 0, "blockedCount": 0},
        "stageTimingsMs": {"rewrite": 5, "retrieve": 20},
    }
    out_z = build_trace_response(_row(zero_trace, outcome="refused"), [])
    stages_z = _stage_map(out_z)
    # 真实零结果 retrieve 仍为 completed，与跳过区分。
    assert stages_z["retrieve"].status == "completed" and stages_z["retrieve"].ms == 20
    assert out_z.retrieval.vector_count == 0 and out_z.retrieval.rrf_top_count == 0
    assert stages_z["rerank"].reason == "no_fused_candidates"

    scope_trace = {
        "path": "unsupported_scope",
        "llmCalled": False,
        "stageTimingsMs": {"rewrite": 8},
    }
    out_s = build_trace_response(_row(scope_trace, outcome="unsupported"), [])
    assert out_s.path == "scope_guard"
    assert _stage_map(out_s)["retrieve"].reason == "unsupported_scope_short_circuit"


def test_legacy_trace_fallback_and_minimal_unrecorded_fields() -> None:
    legacy_trace = {
        "retrieval": {"vectorCount": 4, "fulltextCount": 3, "rrfTopCount": 5},
        "configSnapshot": {"topK": 5, "rerankEnabled": True},
    }
    out_l = build_trace_response(_row(legacy_trace), [_cit(1, 1, 10, 0.66), _cit(2, 2, None)])
    assert out_l.completeness == "partial"
    assert out_l.candidate_source == "citations_fallback"
    assert len(out_l.candidates) == 1
    cand = out_l.candidates[0]
    assert cand.chunk_id == "10" and cand.rerank_score == pytest.approx(0.66)
    assert cand.vec_rank is None and cand.text_rank is None and cand.rrf_score is None
    assert out_l.unmatched_citation_count == 1
    assert all(s.ms is None for s in out_l.stages)
    assert out_l.rerank.rerank_threshold is None  # 历史快照缺该键时不补当前默认 0.35

    out_m = build_trace_response(_row({}, outcome="refused"), [])
    assert out_m.completeness == "minimal"
    assert all(s.status == "unknown" and s.ms is None for s in out_m.stages)
    assert all(s.reason == "trace_not_recorded" for s in out_m.stages)
    assert out_m.token_count is None


def test_security_whitelist_never_leaks_prompt_cot_or_secrets() -> None:
    trace = _full_trace()
    trace.update(
        {
            "systemPrompt": "SYS_PROMPT_CANARY_001",
            "reasoningContent": "HIDDEN_COT_CANARY_002",
            "apiKey": "sk-CANARY_SECRET_003",
            "prompt": "FULL_PROMPT_CANARY_004",
            "frame_effective": {"userIdentity": "PRIVATE_ID_CANARY_005", "asOf": "2026-12-20"},
        }
    )
    trace["configSnapshot"]["evilExtraKey"] = "EVIL_KEY_CANARY_006"
    trace["frame_effective"] = {"userIdentity": "PRIVATE_ID_CANARY_005", "asOf": "2026-12-20"}
    trace["modelAttempts"][0]["apiKey"] = "sk-INNER_KEY_CANARY_007"
    trace["modelAttempts"][0]["headers"] = {"Authorization": "Bearer HEADER_TOK_CANARY_008"}
    trace["verify"]["blockedReasons"] = {"number_mismatch": 1, "BAD KEY CANARY": 2}
    row = _row(
        trace,
        frame_effective_json=json.dumps(
            {"userIdentity": "PRIVATE_ID_CANARY_005", "asOf": "2026-12-20", "campus": "松山湖"},
            ensure_ascii=False,
        ),
    )
    out = build_trace_response(row, [_cit(1, 1, 101)])
    dumped = out.model_dump_json(by_alias=True)
    for canary in (
        "SYS_PROMPT_CANARY_001",
        "HIDDEN_COT_CANARY_002",
        "CANARY_SECRET_003",
        "FULL_PROMPT_CANARY_004",
        "PRIVATE_ID_CANARY_005",
        "EVIL_KEY_CANARY_006",
        "INNER_KEY_CANARY_007",
        "HEADER_TOK_CANARY_008",
        "BAD KEY CANARY",
        "systemPrompt",
        "apiKey",
        "headers",
    ):
        assert canary not in dumped, canary
    assert set(out.config_snapshot or {}) <= set(_full_trace()["configSnapshot"].keys())
    assert out.frame_effective == {"asOf": "2026-12-20", "campus": "松山湖"}
    assert out.verify.blocked_reasons == {"number_mismatch": 1}
    assert out.token_count == 130

    # 未知 token 用量为 null 而非 0。
    trace_no_usage = _full_trace()
    trace_no_usage["upstreamUsage"] = {
        "promptTokens": None,
        "completionTokens": None,
        "totalTokens": None,
    }
    out_no_usage = build_trace_response(_row(trace_no_usage), [])
    assert out_no_usage.token_count is None and out_no_usage.usage.total_tokens is None


def test_message_id_validation_and_error_codes() -> None:
    for bad in ("0", "01", "abc", "-1", " 12", "12.0", str(2**63)):
        with pytest.raises(AppError) as exc_info:
            parse_message_id(bad)
        assert exc_info.value.status_code == 404
        assert exc_info.value.code == "TRACE_NOT_FOUND"
    assert parse_message_id("501") == 501


class _FakeTraceRepo:
    def __init__(self, bundle: TraceBundle | None = None, error: Exception | None = None) -> None:
        self.bundle = bundle
        self.error = error
        self.calls: list[int] = []

    async def get_trace_bundle(
        self, *, message_id: int, actor_id: int, request_id: str
    ) -> TraceBundle:
        self.calls.append(message_id)
        if self.error is not None:
            raise self.error
        assert self.bundle is not None
        return self.bundle


@pytest.fixture
def trace_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _trace_client(repo: _FakeTraceRepo, role: str = "admin") -> TestClient:
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)

    def _resolve(uid: int, _jti: Any) -> User:
        is_admin = int(uid) == ADMIN_ID and role == "admin"
        return User(
            id=int(uid), username=f"u{uid}", role="admin" if is_admin else "user", nickname="测试"
        )

    store.resolve.side_effect = _resolve
    test_app.state.auth_store = store
    test_app.dependency_overrides[get_qa_trace_service] = lambda: QaTraceService(repo)
    now = datetime.now(UTC).replace(microsecond=0)
    uid = ADMIN_ID if role == "admin" else PLAIN_ID
    token = encode_access_token(
        user=User(
            id=uid, username=f"u{uid}", role="admin" if uid == ADMIN_ID else "user", nickname="测"
        ),
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=get_settings().jwt_secret.get_secret_value(),
    )
    return TestClient(test_app, headers={"Authorization": f"Bearer {token}"})


def test_trace_http_success_audit_request_and_errors(trace_env: None) -> None:
    bundle = TraceBundle(message=_row(_full_trace()), citations=[_cit(1, 1, 101)])
    repo = _FakeTraceRepo(bundle=bundle)
    with _trace_client(repo) as client:
        resp = client.get("/api/v1/admin/qa-records/501/trace")
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    assert resp.json()["messageId"] == "501" and resp.json()["citationIds"] == ["1"]
    assert repo.calls == [501]

    not_found_repo = _FakeTraceRepo(error=TraceMessageNotFoundError("404"))
    with _trace_client(not_found_repo) as client:
        nf = client.get("/api/v1/admin/qa-records/999999/trace")
        second_nf = client.get("/api/v1/admin/qa-records/502/trace")
        bad_param = client.get("/api/v1/admin/qa-records/501/trace?foo=1")
    assert nf.status_code == 404 and nf.json()["code"] == "TRACE_NOT_FOUND"
    assert second_nf.status_code == 404 and second_nf.json()["code"] == "TRACE_NOT_FOUND"
    assert bad_param.status_code == 422 and bad_param.json()["code"] == "VALIDATION_ERROR"

    fail_repo = _FakeTraceRepo(error=TraceStoreError("dsn password CANARY_TRACE_DB_PW"))
    with _trace_client(fail_repo) as client:
        fail_resp = client.get("/api/v1/admin/qa-records/501/trace")
    assert fail_resp.status_code == 503 and fail_resp.json()["code"] == "UNAVAILABLE"
    assert "CANARY_TRACE_DB_PW" not in fail_resp.text


def test_trace_auth_matrix_ac_a12_04(trace_env: None) -> None:
    bundle = TraceBundle(message=_row(_full_trace()), citations=[_cit(1, 1, 101)])
    client = _trace_client(_FakeTraceRepo(bundle=bundle), role="user")
    plain = TestClient(client.app)
    unauth = plain.get("/api/v1/admin/qa-records/501/trace")
    forbidden = client.get("/api/v1/admin/qa-records/501/trace")
    assert unauth.status_code == 401 and unauth.json()["code"] == "AUTH_EXPIRED"
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "FORBIDDEN"
