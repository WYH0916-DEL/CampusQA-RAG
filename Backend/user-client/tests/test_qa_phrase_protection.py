"""#222 切片 1.5：原词精确短语保护——稀有原词候选进入精排池回归。"""

from __future__ import annotations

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
from app.modules.chat.ask_service import ChatAskService
from app.rag.turn.phrase_protection import (
    build_phrase_protected_pool,
    extract_original_phrases,
)


def test_extract_original_phrases_keeps_distinctive_segments() -> None:
    phrases = extract_original_phrases("嫖娼会被学校处分吗")
    assert "嫖娼" in phrases
    assert "学校处分" in phrases

    phrases2 = extract_original_phrases("那宿舍能不能喝酒")
    assert "喝酒" in phrases2
    assert "宿舍" in phrases2

    quoted = extract_original_phrases("“嫖娼”会怎么处理，第二十条适用吗？")
    assert "嫖娼" in quoted
    assert "第二十条" in quoted


def test_phrase_protected_pool_adds_rank17_rare_phrase_without_dropping_top10() -> None:
    # 复现 #222 块 225：向量第 6、融合第 17，精排 candidate_limit=10 使其从未被精排打分。
    base10 = [_candidate(100 + i, f"学生违纪处分一般程序说明第 {i} 条") for i in range(10)]
    tail_other = [_candidate(120 + i, f"宿舍管理规定补充说明第 {i} 条") for i in range(6)]
    c225 = _candidate(225, "第二十条 （五）嫖娼、卖淫的，给予记过以上处分。")
    pool = base10 + tail_other + [c225]

    rerank_pool, protected_ids = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗",
        candidates=pool,
        limit=10,
    )

    assert protected_ids == ["225"]
    assert [c.chunk_id for c in rerank_pool[:10]] == [c.chunk_id for c in base10]
    assert 225 in [c.chunk_id for c in rerank_pool]
    assert len(rerank_pool) == 11


def test_phrase_protected_pool_caps_extra_and_keeps_unchanged_when_no_hit() -> None:
    generic = [_candidate(200 + i, f"学校处分程序通用说明第 {i} 条") for i in range(8)]
    phrases_tail = [
        _candidate(320 + i, f"专门规定含独特原词{w}")
        for i, w in enumerate(["魑魅魍魉", "饕餮大餐", "凤毛麟角", "昙花一现", "醍醐灌顶"])
    ]
    pool = generic + phrases_tail

    # 最多追加 max_extra 个额外保护候选，且不挤掉原 top-limit 任何位置。
    rerank_pool, protected_ids = build_phrase_protected_pool(
        original_query="魑魅魍魉和饕餮大餐和凤毛麟角和昙花一现和醍醐灌顶怎么办",
        candidates=pool,
        limit=8,
        max_extra=3,
    )
    assert len(protected_ids) == 3
    assert len(rerank_pool) == 11
    assert [c.chunk_id for c in rerank_pool[:8]] == [c.chunk_id for c in generic]

    # 无命中时不改变原有截断结果
    plain_pool, plain_ids = build_phrase_protected_pool(
        original_query="图书馆几点开门",
        candidates=pool,
        limit=8,
    )
    assert plain_ids == []
    assert [c.chunk_id for c in plain_pool] == [c.chunk_id for c in pool[:8]]

    # limit<=0 表示不截断，原样返回
    no_limit_pool, no_limit_ids = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗",
        candidates=pool,
        limit=0,
    )
    assert no_limit_ids == []
    assert len(no_limit_pool) == len(pool)


async def test_stream_phrase_guard_scores_protected_candidate_into_prompt(
    monkeypatch,
) -> None:
    mocks = _patch_service_db(monkeypatch)
    base10 = [_candidate(100 + i, f"违纪处分总则通用说明第 {i} 项内容") for i in range(10)]
    tail_other = [_candidate(120 + i, f"其他纪律程序条款补充说明第 {i} 项") for i in range(6)]
    c225 = _candidate(225, "学生违纪处分办法 第二十条 （五）嫖娼、卖淫的，给予记过以上处分。")
    vec_hits = base10 + tail_other + [c225]
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class FakeRR:
        def __init__(self) -> None:
            self.scored_texts: list[str] = []

        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            self.scored_texts.extend(p)
            return [9.0 if "嫖娼" in text else 1.0 for text in p]

    rr = FakeRR()
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="根据学生违纪处分办法，嫖娼行为会受到记过以上处分。[1]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    settings = Settings(rerank_candidate_limit=10)
    service = ChatAskService(settings, model_provider=FakeModelProvider(router), rerank_port=rr)
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-guard-1")]
    )

    assert events[-1][0] == "done"
    # 块 225 内容实际送进精排打分器，并进入最终送模 prompt。
    assert any("嫖娼" in text for text in rr.scored_texts)
    assert "嫖娼" in router.last_messages[-1]["content"]
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["retrieval"]["phraseProtectedChunkIds"] == ["225"]


async def test_stream_phrase_guard_does_not_bypass_rerank_threshold(monkeypatch) -> None:
    mocks = _patch_service_db(monkeypatch)
    base10 = [_candidate(100 + i, f"违纪处分总则通用说明第 {i} 项内容") for i in range(10)]
    tail_other = [_candidate(120 + i, f"其他纪律程序条款补充说明第 {i} 项") for i in range(6)]
    c225 = _candidate(225, "学生违纪处分办法 第二十条 （五）嫖娼、卖淫的，给予记过以上处分。")
    vec_hits = base10 + tail_other + [c225]
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class LowScoreRR:
        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            return [-5.0 if "嫖娼" in text else 4.0 for text in p]

    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="根据通用违纪处分程序办理。[1]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    settings = Settings(rerank_candidate_limit=10)
    service = ChatAskService(
        settings, model_provider=FakeModelProvider(router), rerank_port=LowScoreRR()
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-guard-2")]
    )

    assert events[-1][0] == "done"
    trace = mocks["done"].await_args.kwargs["trace"]
    # 虽然被保护进精排池打了分，但精排分低于阈值仍被正常淘汰、不进送模证据。
    assert trace["retrieval"]["phraseProtectedChunkIds"] == ["225"]
    assert "嫖娼、卖淫" not in router.last_messages[-1]["content"]
