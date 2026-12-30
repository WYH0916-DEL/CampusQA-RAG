"""#222 切片 1：同文补段按相关性选块与送模/逐句核验 trace 诊断回归。"""

from __future__ import annotations

import html
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_chat_ask_contract import (
    FakeModelProvider,
    FakeRouter,
    _candidate,
    _make_ask_data,
    _parse_sse,
    _patch_service_db,
)

from app.core.config import Settings
from app.modules.chat import ask_service as ask_mod
from app.modules.chat.ask_service import ChatAskService, supplement_sibling_candidates


def test_supplement_sibling_selects_by_pool_relevance_before_display_sort() -> None:
    # 复现块 850 场景：846–849 因 chunk_id 更小先占名额，融合排名更高的 850 被跳过。
    c846 = _candidate(846, "社区规定条款 846", document_id=97, page_no=4)
    c847 = _candidate(847, "社区规定条款 847", document_id=97, page_no=4)
    c848 = _candidate(848, "社区规定条款 848", document_id=97, page_no=4)
    c849 = _candidate(849, "社区规定条款 849", document_id=97, page_no=4)
    c850 = _candidate(850, "宿舍内禁止酗酒规定 850", document_id=97, page_no=4)
    pool = [c846, c850, c849, c847, c848]

    result = supplement_sibling_candidates([c846], pool, max_per_document=2)

    # 按 pool 相关性优先补入 850，展示顺序仍按页码/chunk_id 升序。
    assert [item.chunk_id for item in result] == [846, 850]


def test_supplement_sibling_relevance_top2_and_clean_display_order() -> None:
    pool = [
        _candidate(849, "第 849 条", document_id=97, page_no=4),
        _candidate(850, "第 850 条", document_id=97, page_no=4),
        _candidate(847, "第 847 条", document_id=97, page_no=4),
        _candidate(848, "第 848 条", document_id=97, page_no=4),
        _candidate(846, "第 846 条", document_id=97, page_no=4),
    ]
    selected = [pool[-1]]

    result = supplement_sibling_candidates(selected, pool, max_per_document=3)

    assert [item.chunk_id for item in result] == [846, 849, 850]


async def test_stream_trace_records_prompt_chunk_ids_and_blocked_units_without_raw_text(
    monkeypatch,
) -> None:
    mocks = _patch_service_db(monkeypatch)
    c101 = _candidate(101, "社区管理总则适用于全体学生。", document_id=97, page_no=4)
    c102 = _candidate(102, "奖学金申请截止时间为 3 月 10 日。", document_id=97, page_no=4)
    c103 = _candidate(103, "其他补充说明。", document_id=97, page_no=4)
    candidates = [c101, c102, c103]
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=candidates))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=candidates))

    class FakeRR:
        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            scores = {
                "社区管理总则适用于全体学生。": 5.0,
                "奖学金申请截止时间为 3 月 10 日。": 4.0,
                "其他补充说明。": -4.0,
            }
            return [scores[text] for text in p]

    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="社区管理总则适用于学生。[1]",
            ),
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="这一句话故意不带任何角标。",
            ),
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="办理截止时间为 9 月 20 日。[2]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    prompt_evidence_ids: list[list[str]] = []
    real_build_prompt = ask_mod.build_prompt_messages

    def _spy_build_prompt(*args, **kwargs):
        prompt_evidence_ids.append([str(c.chunk_id) for c in kwargs["evidence"]])
        return real_build_prompt(*args, **kwargs)

    monkeypatch.setattr(ask_mod, "build_prompt_messages", _spy_build_prompt)
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=FakeRR()
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="社区规定与截止时间")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="trace-slice1-1")]
    )

    assert events[-1][0] == "done"
    trace = mocks["done"].await_args.kwargs["trace"]
    rerank_trace = trace["rerank"]
    assert rerank_trace["selectedChunkIds"] == ["101", "102"]
    assert rerank_trace["promptCandidateChunkIds"] == ["101", "102", "103"]
    assert rerank_trace["promptChunkIds"] == ["101", "102", "103"]
    assert rerank_trace["promptSubmitted"] is True
    assert rerank_trace["promptNotSentReason"] is None
    assert prompt_evidence_ids == [["101", "102", "103"]]
    # 直接核对 router 实际收到的 prompt 中 <evidence> 块顺序与 promptChunkIds 一一对应。
    blocks = re.findall(
        r'<evidence index="\d+"[^>]*>(.*?)</evidence>',
        router.last_messages[-1]["content"],
        flags=re.S,
    )
    assert len(blocks) == len(rerank_trace["promptChunkIds"])
    by_content = {html.escape(c.content): str(c.chunk_id) for c in candidates}
    assert [by_content[html.unescape(b)] for b in blocks] == rerank_trace["promptChunkIds"]
    assert rerank_trace["siblingSupplementChunkIds"] == ["103"]
    assert rerank_trace["selectedCount"] == 2
    assert rerank_trace["promptCandidateCount"] == 3

    verify = trace["verify"]
    assert verify["blockedReasons"] == {
        "missing_label": 1,
        "unsupported_number": 1,
    }
    units = verify["blockedUnits"]
    assert len(units) == 2
    assert units[0]["reason"] == "missing_label"
    assert units[0]["labelIndices"] == []
    assert units[0]["evidenceChunkIds"] == []
    assert units[1]["reason"] == "unsupported_number"
    assert units[1]["labelIndices"] == [2]
    assert units[1]["evidenceChunkIds"] == ["102"]
    dumped = json.dumps(units, ensure_ascii=False)
    assert "故意不带" not in dumped
    assert "9 月 20 日" not in dumped


async def test_stream_trace_policy_conflict_early_return_leaves_prompt_unsent(
    monkeypatch,
) -> None:
    mocks = _patch_service_db(monkeypatch)
    c101 = _candidate(101, "奖学金每年限额 1000 元整。", document_id=97, page_no=4)
    c102 = _candidate(102, "奖学金每年限额 2000 元整。", document_id=97, page_no=4)
    candidates = [c101, c102]
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=candidates))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=candidates))

    class HighScoreRR:
        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            return [5.0 for _ in p]

    monkeypatch.setattr(
        ask_mod,
        "assess_conflicts",
        lambda selected: SimpleNamespace(
            has_verifiable_conflict=True,
            details="limit",
            sources=((1, "每年限额 1000 元整"), (2, "每年限额 2000 元整")),
        ),
    )
    build_calls: list[int] = []
    real_build_prompt = ask_mod.build_prompt_messages

    def _spy_build_prompt(*args, **kwargs):
        build_calls.append(1)
        return real_build_prompt(*args, **kwargs)

    monkeypatch.setattr(ask_mod, "build_prompt_messages", _spy_build_prompt)
    router = FakeRouter([ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED)])
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=HighScoreRR()
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="奖学金限额是多少")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="trace-conflict-early")]
    )

    assert events[-1][0] == "done"
    assert router.calls == 0
    assert build_calls == []
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["llmCalled"] is False
    assert trace["policyConflict"]["kind"] == "limit"
    rerank_trace = trace["rerank"]
    assert rerank_trace["promptCandidateChunkIds"] == ["101", "102"]
    assert rerank_trace["promptChunkIds"] == []
    assert rerank_trace["promptSubmitted"] is False
    assert rerank_trace["promptNotSentReason"] == "policy_conflict"
    # 冲突引用仍对应原始冲突块（101、102），不受未送模影响。
    assert [d["chunkId"] for name, d in events if name == "citation"] == ["101", "102"]
    full_text = "".join(d["delta"] for name, d in events if name == "token")
    assert "[1]" in full_text and "[2]" in full_text


async def test_stream_trace_all_below_threshold_early_return_leaves_prompt_unsent(
    monkeypatch,
) -> None:
    mocks = _patch_service_db(monkeypatch)
    candidates = [
        _candidate(101, "不相关说明一", document_id=97, page_no=4),
        _candidate(102, "不相关说明二", document_id=97, page_no=4),
    ]
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=candidates))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=candidates))

    class LowScoreRR:
        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            return [-9.0 for _ in p]

    monkeypatch.setattr(ask_mod, "supplement_sibling_candidates", lambda *_a, **_k: [])

    router = FakeRouter([ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED)])
    service = ChatAskService(
        Settings(), model_provider=FakeModelProvider(router), rerank_port=LowScoreRR()
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="社区规定")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="trace-empty-early")]
    )

    assert events[-1][0] == "done"
    assert router.calls == 0
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["llmCalled"] is False
    rerank_trace = trace["rerank"]
    assert rerank_trace["promptCandidateChunkIds"] == []
    assert rerank_trace["promptChunkIds"] == []
    assert rerank_trace["promptSubmitted"] is False
    assert rerank_trace["promptNotSentReason"] == "no_candidates_after_rerank"
