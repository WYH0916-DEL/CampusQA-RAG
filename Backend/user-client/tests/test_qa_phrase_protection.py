"""#222 切片 1.5：原词精确短语保护——精排预算硬上限内的替换式保护回归。"""

from __future__ import annotations

from unittest.mock import AsyncMock

from campusqa_shared.rag.contracts import PolicyVerdict
from campusqa_shared.rag.retrieve import rrf_fuse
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


def _make_17_pool() -> list:
    base10 = [
        _candidate(100 + i, f"违纪处分总则通用说明第 {i} 项内容", document_id=200 + i)
        for i in range(10)
    ]
    tail_other = [_candidate(120 + i, f"其他纪律程序条款补充说明第 {i} 项") for i in range(6)]
    c225 = _candidate(225, "学生违纪处分办法 第二十条 （五）嫖娼、卖淫的，给予记过以上处分。")
    return base10 + tail_other + [c225]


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


def test_phrase_guard_swaps_tail_into_limit_budget_without_expanding_pool() -> None:
    pool = _make_17_pool()
    rerank_pool, protected_ids, replaced_ids = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗",
        candidates=pool,
        limit=10,
    )

    assert protected_ids == ["225"]
    assert replaced_ids == ["109"]
    assert len(rerank_pool) == 10  # 严格不超 candidate_limit=10
    assert [c.chunk_id for c in rerank_pool] == [*range(100, 109), 225]

    # 同文档冗余优先替换：105 与 100 同文档，优先于排名更靠后的不同文档 109。
    pool_dup = list(pool)
    pool_dup[5] = _candidate(
        105, "违纪处分总则通用说明第 5 项内容", document_id=pool[0].document_id
    )
    _, _, rep_dup = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗", candidates=pool_dup, limit=10
    )
    assert rep_dup == ["105"]

    # base 尾部自身含原词短语的候选受保护不被替换（改替换相邻槽位）。
    pool_self = list(pool)
    pool_self[9] = _candidate(109, "含嫖娼原词的另一相关条款", document_id=999)
    _, _, rep_self = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗", candidates=pool_self, limit=10
    )
    assert rep_self == ["108"]
    assert 109 in [
        c.chunk_id
        for c in build_phrase_protected_pool(
            original_query="嫖娼会被学校处分吗", candidates=pool_self, limit=10
        )[0]
    ]


def test_phrase_guard_limit_0_1_and_no_hit_and_max_replace() -> None:
    pool = _make_17_pool()

    # limit=0：不截断原样返回，不替换。
    full_pool, p0, r0 = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗", candidates=pool, limit=0
    )
    assert [c.chunk_id for c in full_pool] == [c.chunk_id for c in pool]
    assert p0 == [] and r0 == []

    # limit=1：预算只有 1 时，池长严格 1，原泛词候选被保护块替换。
    one_pool, p1, r1 = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗", candidates=pool, limit=1
    )
    assert [c.chunk_id for c in one_pool] == [225]
    assert p1 == ["225"] and r1 == ["100"]

    # limit=1 且原 base[0] 自身命中原词短语：不替换。
    pool_head_hit = [pool[-1]] + pool[:-1]
    head_pool, ph1, rh1 = build_phrase_protected_pool(
        original_query="嫖娼会被学校处分吗", candidates=pool_head_hit, limit=1
    )
    assert [c.chunk_id for c in head_pool] == [225]
    assert ph1 == [] and rh1 == []

    # limit=1 尾部多命中也不超 1。
    tail_more = [
        _candidate(300 + i, f"独特原词{w}条款")
        for i, w in enumerate(["魑魅魍魉", "饕餮大餐", "凤毛麟角", "昙花一现"])
    ]
    cap_pool, _, _ = build_phrase_protected_pool(
        original_query="魑魅魍魉饕餮大餐凤毛麟角昙花一现怎么处分",
        candidates=[pool[0]] + tail_more,
        limit=1,
    )
    assert len(cap_pool) == 1

    # max_replace 上限生效。
    two_pool, p_two, _ = build_phrase_protected_pool(
        original_query="魑魅魍魉和饕餮大餐怎么处分",
        candidates=[pool[0], pool[1], pool[2]]
        + [
            _candidate(310, "魑魅魍魉专门规定"),
            _candidate(311, "饕餮大餐专门规定"),
        ],
        limit=3,
        max_replace=1,
    )
    assert len(two_pool) == 3 and len(p_two) == 1

    # 普通旧题无命中：池与 fused[:limit] 完全一致。
    plain_pool, plain_p, plain_r = build_phrase_protected_pool(
        original_query="图书馆几点开门", candidates=pool, limit=10
    )
    assert plain_p == [] and plain_r == []
    assert [c.chunk_id for c in plain_pool] == [c.chunk_id for c in pool[:10]]


async def test_stream_phrase_guard_swaps_within_budget_and_scores_protected(
    monkeypatch,
) -> None:
    mocks = _patch_service_db(monkeypatch)
    vec_hits = _make_17_pool()
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class FakeRR:
        def __init__(self) -> None:
            self.batches: list[list[str]] = []

        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            self.batches.append(list(p))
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
    service = ChatAskService(
        Settings(rerank_candidate_limit=10),
        model_provider=FakeModelProvider(router),
        rerank_port=rr,
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-budget-1")]
    )

    assert events[-1][0] == "done"
    # 真实打分输入总数严格等于硬上限 10（不是旧的 13，也不是扩池后的 11）。
    assert [len(b) for b in rr.batches] == [10]
    assert any("嫖娼" in text for batch in rr.batches for text in batch)
    assert "嫖娼、卖淫" in router.last_messages[-1]["content"]
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["retrieval"]["phraseProtectedChunkIds"] == ["225"]
    assert trace["retrieval"]["phraseReplacedChunkIds"] == ["109"]
    assert trace["rerank"]["rerankPoolLimit"] == 10


async def test_stream_phrase_guard_limit_0_and_1_real_score_input_counts(monkeypatch) -> None:
    for limit, expected_count in ((0, 17), (1, 1)):
        mocks = _patch_service_db(monkeypatch)
        vec_hits = _make_17_pool()
        monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
        monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

        class FakeRR:
            def __init__(self) -> None:
                self.batches: list[list[str]] = []

            async def score_pairs(self, q: str, p: list[str]) -> list[float]:
                self.batches.append(list(p))
                return [9.0 if "嫖娼" in text else 1.0 for text in p]

        rr = FakeRR()
        router = FakeRouter(
            [
                ask_mod.LlmStreamEvent(
                    type=ask_mod.LlmStreamEventType.DELTA,
                    delta="根据规定，嫖娼会受到处分。[1]",
                ),
                ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
            ]
        )
        service = ChatAskService(
            Settings(rerank_candidate_limit=limit),
            model_provider=FakeModelProvider(router),
            rerank_port=rr,
        )
        reg = await service.register_turn(
            session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
        )
        events, _ = _parse_sse(
            [chunk async for chunk in service.stream_turn(reg, request_id=f"phrase-lim-{limit}")]
        )
        assert events[-1][0] == "done"
        assert [len(b) for b in rr.batches] == [expected_count]
        assert "嫖娼、卖淫" in router.last_messages[-1]["content"]
        trace = mocks["done"].await_args.kwargs["trace"]
        if limit == 0:
            assert "phraseProtectedChunkIds" not in trace["retrieval"]
        else:
            assert trace["retrieval"]["phraseProtectedChunkIds"] == ["225"]
        monkeypatch.undo()


async def test_stream_phrase_guard_old_query_without_hit_identical_to_baseline(monkeypatch) -> None:
    _patch_service_db(monkeypatch)
    vec_hits = [_candidate(200 + i, f"图书馆开放时间与借阅规则说明第 {i} 条") for i in range(14)]
    expected_fused = rrf_fuse(vec_hits, [])
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class FakeRR:
        def __init__(self) -> None:
            self.batches: list[list[str]] = []

        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            self.batches.append(list(p))
            return [4.0 for _ in p]

    rr = FakeRR()
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="图书馆开放时间为每天八点半到二十二点。[1]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    service = ChatAskService(
        Settings(rerank_candidate_limit=10),
        model_provider=FakeModelProvider(router),
        rerank_port=rr,
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="图书馆几点开门")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-old-query")]
    )
    assert events[-1][0] == "done"
    assert rr.batches == [[c.content for c in expected_fused[:10]]]


async def test_stream_phrase_guard_does_not_bypass_rerank_threshold(monkeypatch) -> None:
    mocks = _patch_service_db(monkeypatch)
    vec_hits = _make_17_pool()
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class LowScoreRR:
        def __init__(self) -> None:
            self.batches: list[list[str]] = []

        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            self.batches.append(list(p))
            return [-5.0 if "嫖娼" in text else 4.0 for text in p]

    rr = LowScoreRR()
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="根据通用违纪处分程序办理。[1]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    service = ChatAskService(
        Settings(rerank_candidate_limit=10),
        model_provider=FakeModelProvider(router),
        rerank_port=rr,
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-low-score")]
    )

    assert events[-1][0] == "done"
    assert [len(b) for b in rr.batches] == [10]
    trace = mocks["done"].await_args.kwargs["trace"]
    assert trace["retrieval"]["phraseProtectedChunkIds"] == ["225"]
    assert "嫖娼、卖淫" not in router.last_messages[-1]["content"]


async def test_stream_phrase_guard_timeout_degradation_keeps_limit_budget(monkeypatch) -> None:
    # 场景 A：超时且无独立佐证降级候选 -> RerankDegradedFailure 错误收敛，打分输入严格 10。
    for with_corroboration in (False, True):
        mocks = _patch_service_db(monkeypatch)
        vec_hits = _make_17_pool()
        monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=vec_hits))
        monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

        class TimeoutRR:
            def __init__(self) -> None:
                self.batches: list[list[str]] = []

            async def score_pairs(self, q: str, p: list[str]) -> list[float]:
                self.batches.append(list(p))
                raise TimeoutError("simulated rerank timeout")

        rr = TimeoutRR()
        router = FakeRouter(
            [
                ask_mod.LlmStreamEvent(
                    type=ask_mod.LlmStreamEventType.DELTA,
                    delta="按通用程序办理。[1]",
                ),
                ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
            ]
        )
        if with_corroboration:
            import campusqa_shared.rag.rerank as rerank_mod

            monkeypatch.setattr(rerank_mod, "has_independent_corroboration", lambda _q, _c: True)

        service = ChatAskService(
            Settings(rerank_candidate_limit=10),
            model_provider=FakeModelProvider(router),
            rerank_port=rr,
        )
        reg = await service.register_turn(
            session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
        )
        events, _ = _parse_sse(
            [
                chunk
                async for chunk in service.stream_turn(
                    reg, request_id=f"timeout-{with_corroboration}"
                )
            ]
        )
        assert [len(b) for b in rr.batches] == [10]
        assert max(len(b) for b in rr.batches) <= 10
        if with_corroboration:
            trace = mocks["done"].await_args.kwargs["trace"]
            assert trace["rerank"]["rerankSkippedDueToError"] is True
            assert trace["rerank"]["degraded"] is True
        else:
            assert events[-1][0] == "error"
            trace = mocks["err"].await_args.kwargs["trace"]
            assert trace["rerank"]["rerankSkippedDueToError"] is True
        monkeypatch.undo()


async def test_stream_phrase_guard_never_protects_policy_filtered_candidate(monkeypatch) -> None:
    mocks = _patch_service_db(monkeypatch)
    pool = _make_17_pool()
    pool[-1] = _candidate(
        225,
        "学生违纪处分办法 第二十条 （五）嫖娼、卖淫的，给予记过以上处分。",
        audiences=("staff",),
    )
    monkeypatch.setattr(ask_mod, "vector_search", AsyncMock(return_value=pool))
    monkeypatch.setattr(ask_mod, "fulltext_search", AsyncMock(return_value=[]))

    class StaffBlockJudge:
        def check_policy_conditions(self, *, meta, frame, on_date):
            blocked = bool(meta.get("audiences"))
            return PolicyVerdict(not blocked, "audience_mismatch" if blocked else None)

    class FakeRR:
        def __init__(self) -> None:
            self.scored_texts: list[str] = []

        async def score_pairs(self, q: str, p: list[str]) -> list[float]:
            self.scored_texts.extend(p)
            return [4.0 for _ in p]

    rr = FakeRR()
    router = FakeRouter(
        [
            ask_mod.LlmStreamEvent(
                type=ask_mod.LlmStreamEventType.DELTA,
                delta="按通用规定办理。[1]",
            ),
            ask_mod.LlmStreamEvent(type=ask_mod.LlmStreamEventType.FINISHED),
        ]
    )
    service = ChatAskService(
        Settings(rerank_candidate_limit=10),
        model_provider=FakeModelProvider(router),
        rerank_port=rr,
        policy_judge=StaffBlockJudge(),
    )
    reg = await service.register_turn(
        session_id=5, user_id=7, data=_make_ask_data(content="嫖娼会被学校处分吗")
    )
    events, _ = _parse_sse(
        [chunk async for chunk in service.stream_turn(reg, request_id="phrase-perm")]
    )
    assert events[-1][0] == "done"
    assert len(rr.scored_texts) == 10
    assert not any("嫖娼" in text for text in rr.scored_texts)
    assert "嫖娼、卖淫" not in router.last_messages[-1]["content"]
    trace = mocks["done"].await_args.kwargs["trace"]
    assert "phraseProtectedChunkIds" not in trace["retrieval"]
