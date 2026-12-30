"""用户端 chat_messages.trace 写入增强测试：候选快照纯函数与 stream_turn 打点组装。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_shared.llm.llm_types import LlmAttemptRecord, LlmUsage

from app.core.config import Settings
from app.modules.chat import ask_repository, repository
from app.modules.chat import ask_service as ask_mod
from app.modules.chat.ask_schemas import AskRequest
from app.modules.chat.ask_service import ChatAskService, RegisteredTurn, _StreamState
from app.rag.turn.contracts import EvidenceCandidate, RagConfigSnapshot
from app.rag.turn.retrieve import rrf_fuse
from app.rag.turn.trace_summary import (
    build_candidate_snapshots,
    compute_rrf_order,
    snapshot_route_hits,
)
from app.schemas.rag_config import RagConfig

NOW = datetime(2026, 12, 24, 2, 0, 0, tzinfo=UTC)


def _cand(chunk_id: int, content: str, **kw: Any) -> EvidenceCandidate:
    base: dict[str, Any] = {
        "chunk_id": chunk_id,
        "document_id": 10,
        "version_no": 1,
        "doc_title": "奖学金管理办法",
        "section_title": "第三条",
        "page_no": 1,
        "page_end": None,
        "content": content,
        "audiences": (),
    }
    base.update(kw)
    return EvidenceCandidate(**base)


def test_snapshot_rrf_order_and_fuse_agree_and_track_cutoffs() -> None:
    vec = [_cand(i, f"块{i}") for i in range(1, 26)]
    ft = [_cand(i, f"块{i}") for i in range(20, 45)]
    for rank, item in enumerate(vec, start=1):
        item.vector_rank = rank
        item.vector_score = 0.9 - rank * 0.01
    for rank, item in enumerate(ft, start=1):
        item.fulltext_rank = rank
        item.fulltext_score = 0.8 - rank * 0.01

    snapshot = snapshot_route_hits(vec, ft)
    assert len(snapshot) == 44
    fused_raw = rrf_fuse(vec, ft)
    order = compute_rrf_order(snapshot)
    assert [(cid, round(score, 12)) for cid, score, _ in order[:20]] == [
        (int(c.chunk_id), round(c.rrf_score, 12)) for c in fused_raw
    ]
    assert [r for _, _, r in order[:20]] == list(range(1, 21))

    policy_kept = {int(c.chunk_id) for c in fused_raw[1:]}
    selected = [fused_raw[1]]
    selected[0].rerank_score = 0.81
    snaps = build_candidate_snapshots(
        snapshot,
        fused_raw=fused_raw,
        policy_kept_ids=policy_kept,
        selected=selected,
        rerank_skipped_by_config=False,
    )
    assert len(snaps) == 44
    by_id = {item["chunkId"]: item for item in snaps}
    dropped_policy = by_id[str(int(fused_raw[0].chunk_id))]
    assert dropped_policy["policyExcluded"] is True
    assert dropped_policy["dropReason"] == "policy_filter" and dropped_policy["kept"] is False

    kept_item = by_id[str(int(selected[0].chunk_id))]
    assert kept_item["kept"] is True and kept_item["rerankRank"] == 1
    assert kept_item["rerankScore"] == pytest.approx(0.81) and kept_item["dropReason"] is None

    beyond_cutoff = [s for s in snaps if s["rrfRank"] > 20]
    assert beyond_cutoff and all(s["fusionKept"] is False for s in beyond_cutoff)
    assert all(s["dropReason"] == "fusion_top20_cutoff" for s in beyond_cutoff)
    assert all(s["rrfScore"] is not None and s["rrfScore"] > 0 for s in beyond_cutoff)

    # 仅全文路候选向量名次为 None 不被 rrf_fuse 原地合并污染；NaN 分数清洗为 None。
    ft_only = next(iter(by_id[str(int(c.chunk_id))] for c in ft if c.chunk_id > 25))
    assert ft_only["vecRank"] is None and ft_only["vecScore"] is None
    assert isinstance(ft_only["textRank"], int)

    bad_vec = [_cand(99, "异常分", vector_score=float("nan"))]
    nan_snap = snapshot_route_hits(bad_vec, [])
    assert nan_snap[99]["vecScore"] is None


def test_build_candidate_snapshots_caps_100_and_override_reason() -> None:
    many = [_cand(i, "内容") for i in range(1, 121)]
    snap = snapshot_route_hits(many, [])
    out = build_candidate_snapshots(
        snap,
        fused_raw=(),
        policy_kept_ids=set(),
        selected=(),
        rerank_skipped_by_config=False,
        drop_override="clarify_short_circuit",
    )
    # 全部不在 fused_raw 中时优先标记 fusion_top20_cutoff（未进融合前 20 的真实事实）。
    assert len(out) == 100
    assert all(item["dropReason"] == "fusion_top20_cutoff" for item in out)

    in_fused = many[:10]
    override_out = build_candidate_snapshots(
        snap,
        fused_raw=in_fused,
        policy_kept_ids={int(c.chunk_id) for c in in_fused},
        selected=(),
        rerank_skipped_by_config=False,
        drop_override="clarify_short_circuit",
    )
    fused_items = [x for x in override_out if x["fusionKept"]]
    assert len(fused_items) == 10
    assert all(x["dropReason"] == "clarify_short_circuit" for x in fused_items)


class _FakeTx:
    async def __aenter__(self) -> _FakeTx:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _FakeConn:
    def transaction(self, **kwargs: Any) -> _FakeTx:
        return _FakeTx()


class FakeModelProvider:
    def __init__(self, router: Any | None) -> None:
        self.router = router

    async def acquire_router(self) -> tuple[Any, str | None]:
        return self.router, None if self.router is not None else "unavailable"


class FakeRouter:
    def __init__(self, events: list[Any]) -> None:
        self.events = events
        self.closed = False
        self.calls = 0

    async def stream_events(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls += 1
        for ev in self.events:
            yield ev

    async def aclose(self) -> None:
        self.closed = True


def _fake_citation_row(*args: Any, **call: Any) -> dict[str, Any]:
    return {
        "id": 900 + int(call["rank"]),
        "message_id": int(call["message_id"]),
        "chunk_id": call["chunk_id"],
        "document_id": int(call["document_id"]),
        "version_no": int(call["version_no"]),
        "doc_title": call["doc_title"],
        "section_title": call["section_title"],
        "page_no": call["page_no"],
        "page_end": call["page_end"],
        "excerpt": call["excerpt"],
        "rank": int(call["rank"]),
        "score": call["score"],
    }


def _patch_db(
    monkeypatch: pytest.MonkeyPatch, cfg: RagConfig | None = None
) -> dict[str, AsyncMock]:
    @asynccontextmanager
    async def fake_db(
        settings: Any, *, isolation: str = "read committed", readonly: bool = False
    ) -> AsyncIterator[_FakeConn]:
        yield _FakeConn()

    monkeypatch.setattr(repository, "_chat_db", fake_db)
    snapshot = RagConfigSnapshot(config=cfg or RagConfig(), version_no=3, source="database")
    mocks = {
        "lock_session": AsyncMock(return_value={"id": 5, "title": "新会话"}),
        "touch_turn": AsyncMock(return_value={"id": 5}),
        "load_cfg": AsyncMock(return_value=snapshot),
        "user_identity": AsyncMock(return_value="undergraduate"),
        "topic_by_id": AsyncMock(return_value={"id": 2, "name": "奖学金"}),
        "topic_by_name": AsyncMock(return_value=2),
        "find_existing": AsyncMock(return_value=None),
        "find_streaming": AsyncMock(return_value=None),
        "reap": AsyncMock(return_value=True),
        "clarify_ok": AsyncMock(return_value=True),
        "max_seq": AsyncMock(return_value=0),
        "insert_u": AsyncMock(return_value={"id": 10, "seq_no": 1, "created_at": NOW}),
        "insert_a": AsyncMock(return_value={"id": 11, "seq_no": 2, "created_at": NOW}),
        "base_frame": AsyncMock(return_value=None),
        "ctx_rows": AsyncMock(return_value=[]),
        "lock_sid": AsyncMock(return_value=5),
        "done": AsyncMock(return_value={"id": 11}),
        "err": AsyncMock(return_value=True),
        "cancel": AsyncMock(return_value=True),
        "ins_cit": AsyncMock(side_effect=_fake_citation_row),
        "touch_hb": AsyncMock(return_value=None),
        "msg_status": AsyncMock(return_value="streaming"),
    }
    monkeypatch.setattr(repository, "lock_owned_session", mocks["lock_session"])
    monkeypatch.setattr(repository, "touch_session_for_turn", mocks["touch_turn"])
    mapping = {
        "load_rag_config_snapshot": mocks["load_cfg"],
        "load_user_identity": mocks["user_identity"],
        "get_enabled_topic": mocks["topic_by_id"],
        "get_topic_id_by_name": mocks["topic_by_name"],
        "find_by_client_request": mocks["find_existing"],
        "find_streaming_message": mocks["find_streaming"],
        "reap_stale_message": mocks["reap"],
        "is_valid_clarify_target": mocks["clarify_ok"],
        "get_max_seq_no": mocks["max_seq"],
        "insert_user_message": mocks["insert_u"],
        "insert_assistant_placeholder": mocks["insert_a"],
        "load_base_frame_row": mocks["base_frame"],
        "load_recent_context_rows": mocks["ctx_rows"],
        "lock_session_row_by_id": mocks["lock_sid"],
        "finalize_done": mocks["done"],
        "finalize_error": mocks["err"],
        "finalize_cancelled": mocks["cancel"],
        "insert_citation": mocks["ins_cit"],
        "touch_streaming_latency": mocks["touch_hb"],
        "get_message_status": mocks["msg_status"],
    }
    for attr, mock_obj in mapping.items():
        monkeypatch.setattr(ask_repository, attr, mock_obj)
    monkeypatch.setattr(ask_mod, "record_auto_gap_event_safe", AsyncMock(return_value=None))
    return mocks


def _ask_data(content: str = "蓝桥奖申请条件是什么") -> AskRequest:
    return AskRequest.model_validate({"clientRequestId": str(uuid4()), "content": content})


def test_build_trace_preserves_existing_keys_and_adds_new_ones() -> None:
    cfg = RagConfig()
    snapshot = RagConfigSnapshot(config=cfg, version_no=9, source="database")
    router = FakeRouter([])
    reg = RegisteredTurn(
        session_id=5,
        user_id=7,
        assistant_id=11,
        user_message_id=10,
        client_request_id="cr-1",
        content="测试问题",
        explicit_topic_id=None,
        as_of=None,
        clarifies_message_id=None,
        user_identity="undergraduate",
        router=router,  # type: ignore[arg-type]
        config_snapshot=snapshot,
    )
    state = _StreamState(start_monotonic=0.0, last_touch_monotonic=0.0)
    state.path = "rag"
    state.llm_called = True
    state.stage_timings_ms.update({"rewrite": 5, "retrieve": 20})
    state.candidate_snapshots = [{"chunkId": "1", "kept": True}]
    state.policy_filter = {"inputCount": 1, "excludedCount": 0}
    service = ChatAskService(Settings(), model_provider=FakeModelProvider(None))
    trace = service._build_trace(state, reg, {})
    assert trace["configVersionNo"] == 9 and trace["promptVersion"]
    assert trace["llmCalled"] is True and trace["stageTimingsMs"] == {"rewrite": 5, "retrieve": 20}
    assert trace["candidates"] == [{"chunkId": "1", "kept": True}]
    # 原 state 后续变化不影响已拷贝快照。
    state.stage_timings_ms["rewrite"] = 999
    assert trace["stageTimingsMs"]["rewrite"] == 5
    json.dumps(trace, ensure_ascii=False, allow_nan=False)


async def test_stream_turn_enhanced_trace_normal_rerank_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mocks = _patch_db(monkeypatch)
    ev1 = _cand(101, "蓝桥奖申请绩点不低于 3.0。")
    ev2 = _cand(102, "其他补充说明条款")
    ev3 = _cand(103, "另一项补充规定")
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=[ev1, ev2]))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[ev1, ev3]))

    class FixedRR:
        async def score_pairs(self, q: str, p: Any) -> list[float]:
            return [4.0 if i == 0 else -6.0 for i in range(len(p))]

    finish = ask_mod.LlmStreamEvent(
        type=ask_mod.LlmStreamEventType.FINISHED,
        attempts=(
            LlmAttemptRecord(
                attempt_no=1,
                route_name="r1",
                model="m1",
                ok=True,
                category="ok",
                latency_ms=40,
                usage=LlmUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
            ),
        ),
        usage=LlmUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
    )
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.DELTA, delta="蓝桥奖申请绩点"),
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA, delta="不低于 3.0 可申请。[1]"
            ),
            finish,
        ]
    )
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=FixedRR()
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_ask_data())
    raw = [chunk async for chunk in service.stream_turn(reg, request_id="req-trace-1")]
    assert b"event: done" in b"".join(raw)

    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["path"] == "rag" and trace["llmCalled"] is True
    timings = trace["stageTimingsMs"]
    for key in ("rewrite", "retrieve", "rerank", "generate", "verify"):
        assert isinstance(timings[key], int) and timings[key] >= 0
    assert trace["policyFilter"] == {
        "inputCount": 3,
        "excludedCount": 0,
        "excludedReasons": {"policy_conditions": 0},
    }
    by_chunk = {item["chunkId"]: item for item in trace["candidates"]}
    assert set(by_chunk) == {"101", "102", "103"}
    assert by_chunk["101"]["kept"] is True and by_chunk["101"]["vecRank"] is not None
    assert by_chunk["101"]["rerankScore"] == pytest.approx(0.98201379, rel=1e-4)
    for other in ("102", "103"):
        assert by_chunk[other]["kept"] is False
        assert by_chunk[other]["dropReason"] == "rerank_threshold_or_topk_cutoff"
    assert trace["upstreamUsage"]["totalTokens"] == 30


async def test_stream_turn_enhanced_trace_rerank_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = RagConfig.model_validate({"rerankEnabled": False, "topK": 1})
    mocks = _patch_db(monkeypatch, cfg=cfg)
    ev1 = _cand(101, "蓝桥奖申请绩点不低于 3.0。")
    ev2 = _cand(102, "其他补充说明条款")
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=[ev1, ev2]))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class NeverRR:
        async def score_pairs(self, q: str, p: Any) -> list[float]:
            raise AssertionError("重排关闭时不应调用重排服务")

    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.DELTA, delta="蓝桥奖申请绩点"),
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA, delta="不低于 3.0 可申请。[1]"
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=NeverRR()
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_ask_data())
    _ = [chunk async for chunk in service.stream_turn(reg, request_id="req-trace-2")]

    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["rerank"]["rerankSkippedByConfig"] is True
    assert "rerank" not in trace["stageTimingsMs"]
    assert "retrieve" in trace["stageTimingsMs"] and "generate" in trace["stageTimingsMs"]
    assert all(item["rerankScore"] is None for item in trace["candidates"])


async def test_stream_turn_enhanced_trace_d12_failure_records_degraded_without_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mocks = _patch_db(monkeypatch)
    ev1 = _cand(101, "完全不同的普通说明文字")
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=[ev1]))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class BrokenRR:
        async def score_pairs(self, q: str, p: Any) -> list[float]:
            raise TimeoutError("rerank timeout")

    router = FakeRouter([])
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=BrokenRR()
    )
    reg = await service.register_turn(session_id=5, user_id=7, data=_ask_data("普通事项流程咨询"))
    _ = [chunk async for chunk in service.stream_turn(reg, request_id="req-trace-3")]

    assert router.calls == 0 and mocks["err"].await_count == 1
    trace = mocks["err"].await_args.kwargs["trace"]
    assert trace["rerank"]["rerankSkippedDueToError"] is True
    assert trace["llmCalled"] is False
    assert isinstance(trace["stageTimingsMs"]["rerank"], int)
    assert "generate" not in trace["stageTimingsMs"]


def test_snapshot_fusion_none_threshold_no_typeerror_and_no_rerank_passed() -> None:
    c1 = _cand(1, "每季度开展双人检查。")
    c2 = _cand(2, "宿舍门禁时间规定。")
    for rank, cand in enumerate((c1, c2), start=1):
        cand.vector_rank = rank
        cand.vector_score = 0.9 - 0.1 * rank
        cand.fulltext_rank = rank
        cand.fulltext_score = 0.8 - 0.1 * rank
    snapshot = snapshot_route_hits([c1, c2], [c1, c2])
    fused = rrf_fuse([c1, c2], [c1, c2])
    selected = fused[:1]
    selected[0].rerank_score = 0.75
    scores_all = {int(c.chunk_id): 0.75 for c in fused}
    snaps = build_candidate_snapshots(
        snapshot,
        fused_raw=fused,
        policy_kept_ids={int(c.chunk_id) for c in fused},
        selected=selected,
        rerank_skipped_by_config=False,
        rerank_logits={},
        rerank_scores_all=scores_all,
        rerank_threshold=None,
    )
    assert snaps[0]["kept"] is True and snaps[0]["rerankScore"] == pytest.approx(0.75)
    assert all(item["rerankPassed"] is None for item in snaps)
    assert all(item["rerankLogit"] is None for item in snaps)
