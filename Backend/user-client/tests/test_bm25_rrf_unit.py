"""#198 阶段 A：bm25_rrf 纯标准库单元测试（T-F01~F06 的纯单元部分）。"""

from __future__ import annotations

from typing import Any

import pytest
from campusqa_shared.rag.config import RAG_CONFIG_KEYS, RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.rerank import RerankDegradedFailure, apply_rerank
from pydantic import ValidationError

from app.core.config import Settings


def _bm25() -> Any:
    from campusqa_shared.rag import bm25

    return bm25


def _cand(
    chunk_id: int,
    content: str = "每季度开展双人检查，并进行清洁消毒。",
    *,
    rrf_score: float = 0.02,
    doc_id: int | None = None,
    title: str = "实验室医药箱管理规定",
) -> EvidenceCandidate:
    return EvidenceCandidate(
        chunk_id=chunk_id,
        document_id=doc_id if doc_id is not None else 10 + chunk_id,
        version_no=1,
        doc_title=title,
        section_title="第七条",
        page_no=1,
        page_end=1,
        content=content,
        rrf_score=rrf_score,
    )


class _ForbiddenReranker:
    def __init__(self) -> None:
        self.calls = 0

    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        self.calls += 1
        raise AssertionError("bm25_rrf 正常路径不得调用 reranker.score_pairs")


class _RecordingReranker:
    def __init__(self, logits: list[float] | Exception) -> None:
        self.logits = logits
        self.calls: list[tuple[str, list[str]]] = []

    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        self.calls.append((query, list(passages)))
        if isinstance(self.logits, Exception):
            raise self.logits
        return list(self.logits)


def test_t_f01_search_tokens_and_bm25_pool_scores() -> None:
    bm25 = _bm25()
    assert bm25.search_tokens("实验报告2024") == ["实验", "验报", "报告", "2024"]
    assert bm25.search_tokens("A08_USER 研究生体育") == [
        "a08_user",
        "研究",
        "究生",
        "生体",
        "体育",
    ]
    assert bm25.search_tokens("年") == ["年"]
    assert bm25.search_tokens("  ，。！？ ") == []

    scores = bm25.bm25_pool_scores(
        "每季度检查",
        ["每季度开展双人检查", "宿舍门禁时间规定"],
    )
    assert len(scores) == 2
    assert scores[0] > scores[1] and scores[1] == 0.0
    assert bm25.bm25_pool_scores("", ["每季度开展双人检查"]) == [0.0]
    assert bm25.bm25_pool_scores("检查", []) == []
    assert bm25.bm25_pool_scores("检查", ["x", "y"], k1=1.2, b=0.5) == [0.0, 0.0]


async def test_t_f02_bm25_rrf_max_norm_no_threshold_and_fields() -> None:
    # max 归一：BM25 最大值在 c1，rrf 最大值在 c2；alpha=.1。
    c1 = _cand(1, "每季度开展双人检查", rrf_score=0.005)
    c2 = _cand(2, "宿舍门禁时间规定", rrf_score=0.03)
    reranker = _ForbiddenReranker()
    res = await apply_rerank(
        "每季度检查",
        [c1, c2],
        config=RagConfig.model_validate({"topK": 2, "rerankThreshold": 0.35}),
        reranker=reranker,
        score_kind="bm25_rrf",
        bm25_alpha=0.1,
    )
    # fused(c1)=.1*1+.9*(.005/.03)=.25 < .35 仍必须保留：不套 0.35 阈值。
    # fused(c2)=.1*0+.9*1=.9。
    assert [c.chunk_id for c in res.candidates] == [2, 1]
    assert res.candidates[0].rerank_score == pytest.approx(0.9)
    assert res.candidates[1].rerank_score == pytest.approx(0.25)
    assert all(c.rerank_logit is None for c in res.candidates)
    assert res.candidate_logits == {}
    assert res.candidate_scores_all == pytest.approx({1: 0.25, 2: 0.9})
    assert res.score_source == "bm25_rrf_fusion"
    assert res.score_kind == "bm25_rrf"
    assert res.score_threshold_version == "bm25-rrf-v1"
    assert res.ran_rerank_stage is True
    assert res.degraded is False and res.rerank_skipped_by_config is False
    assert res.engine_attempted == "bm25_rrf" and res.engine_used == "bm25_rrf"
    assert res.fusion_alpha == pytest.approx(0.1)
    assert reranker.calls == 0


async def test_t_f02_bm25_rrf_tie_break_chunk_id_ascending() -> None:
    # 同内容/同 rrf -> 同融合分，按 chunk_id 升序稳定。
    cands = [
        _cand(30, "相同内容", rrf_score=0.02),
        _cand(10, "相同内容", rrf_score=0.02),
        _cand(20, "相同内容", rrf_score=0.02),
    ]
    res = await apply_rerank(
        "相同内容",
        cands,
        config=RagConfig(topK=2),
        reranker=_ForbiddenReranker(),
        score_kind="bm25_rrf",
    )
    assert [c.chunk_id for c in res.candidates] == [10, 20]


@pytest.mark.parametrize(
    ("pool_n", "top_k", "expected"),
    [(1, 5, 1), (3, 5, 3), (5, 5, 5), (10, 5, 5), (3, 1, 1), (5, 20, 5)],
)
async def test_t_f04_min_candidates_no_empty(
    pool_n: int, top_k: int, expected: int
) -> None:
    cands = [
        _cand(i + 1, f"第{i + 1}条规定 每季度开展双人检查", rrf_score=0.01 * (i + 1))
        for i in range(pool_n)
    ]
    res = await apply_rerank(
        "每季度检查",
        cands,
        config=RagConfig.model_validate({"topK": top_k, "rerankThreshold": 0.99}),
        reranker=_ForbiddenReranker(),
        score_kind="bm25_rrf",
        bm25_alpha=0.3,
    )
    assert len(res.candidates) == expected
    assert res.candidates
    assert all(c.rerank_score is not None for c in res.candidates)


async def test_t_f03_candidate_limit_applies_to_bm25_rrf() -> None:
    cands = [
        _cand(1, "每季度开展双人检查", rrf_score=0.01),
        _cand(2, "每季度检查并清洁", rrf_score=0.02),
        _cand(3, "每季度检查后签字", rrf_score=0.03),
    ]
    res = await apply_rerank(
        "每季度检查",
        cands,
        config=RagConfig(topK=5),
        reranker=_ForbiddenReranker(),
        candidate_limit=2,
        score_kind="bm25_rrf",
        bm25_alpha=0.3,
    )
    assert len(res.candidates) == 2
    assert set(res.candidate_scores_all) <= {1, 2}


@pytest.mark.parametrize(
    "bad_alpha", [-0.01, 1.01, float("nan"), float("inf"), float("-inf"), True, False, "0.3", None]
)
async def test_t_f04_invalid_bm25_alpha_raises_before_scoring(bad_alpha: Any) -> None:
    reranker = _RecordingReranker([4.0])
    with pytest.raises(ValueError):
        await apply_rerank(
            "每季度检查",
            [_cand(1)],
            config=RagConfig(),
            reranker=reranker,
            score_kind="bm25_rrf",
            bm25_alpha=bad_alpha,
        )
    assert reranker.calls == []


async def test_t_f05_no_lexical_terms_falls_back_to_bge_path() -> None:
    cand = _cand(1, "完全无关的普通说明文字")
    reranker = _RecordingReranker([3.0])
    res = await apply_rerank(
        "！！！",
        [cand],
        config=RagConfig.model_validate({"topK": 5, "rerankThreshold": 0.35}),
        reranker=reranker,
        score_kind="bm25_rrf",
        bm25_alpha=0.3,
    )
    assert len(reranker.calls) == 1
    assert reranker.calls[0][0] == "！！！"
    assert res.score_kind == "sigmoid"
    assert res.score_source == "rerank_sigmoid"
    assert res.engine_attempted == "bm25_rrf"
    assert res.engine_used == "bge_reranker_v2_m3"
    assert res.degrade_reason == "no_lexical_terms"
    assert len(res.candidates) == 1
    assert res.candidates[0].rerank_score == pytest.approx(0.952574, abs=1e-4)
    assert res.candidates[0].rerank_logit == pytest.approx(3.0)


async def test_t_f05_all_zero_bm25_falls_back_to_bge_path() -> None:
    cand = _cand(1, "完全无关的普通说明文字")
    reranker = _RecordingReranker([2.0])
    res = await apply_rerank(
        "ZZZZQQQ无匹配事项",
        [cand],
        config=RagConfig(),
        reranker=reranker,
        score_kind="bm25_rrf",
        bm25_alpha=0.3,
    )
    assert len(reranker.calls) == 1
    assert res.score_kind == "sigmoid"
    assert res.engine_attempted == "bm25_rrf"
    assert res.degrade_reason == "no_lexical_terms"


async def test_t_f05_bge_fallback_failure_uses_d12_without_recursion() -> None:
    reranker = _RecordingReranker(TimeoutError("bge timeout"))
    with pytest.raises(RerankDegradedFailure):
        await apply_rerank(
            "！！！",
            [_cand(1, "完全无关的普通说明文字")],
            config=RagConfig(),
            reranker=reranker,
            score_kind="bm25_rrf",
            bm25_alpha=0.3,
        )
    assert len(reranker.calls) == 1


async def test_t_f04_rerank_disabled_skips_bm25_and_reranker() -> None:
    reranker = _RecordingReranker([4.0])
    cands = [_cand(1, "检查内容一"), _cand(2, "检查内容二")]
    res = await apply_rerank(
        "检查",
        cands,
        config=RagConfig.model_validate({"topK": 1, "rerankEnabled": False}),
        reranker=reranker,
        score_kind="bm25_rrf",
        bm25_alpha=0.3,
    )
    assert reranker.calls == []
    assert res.ran_rerank_stage is False
    assert res.rerank_skipped_by_config is True
    assert res.score_source == "fusion_only_rerank_disabled"
    assert res.score_kind == "bm25_rrf"
    assert len(res.candidates) == 1 and res.candidates[0].rerank_score is None


def test_t_f06_settings_engine_literal_alpha_and_seven_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RERANK_ENGINE", raising=False)
    monkeypatch.delenv("BM25_ALPHA", raising=False)
    default = Settings(_env_file=None)
    assert default.rerank_engine == "bge_reranker_v2_m3"
    assert default.bm25_alpha == pytest.approx(0.3)
    assert Settings(_env_file=None, rerank_engine="bm25_rrf").rerank_engine == "bm25_rrf"
    for bad_engine in ("e4_maxsim", "e4_maxsim_bm25_rrf", "unknown", ""):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, rerank_engine=bad_engine)  # type: ignore[arg-type]
    for bad_alpha in (-0.01, 1.01, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, bm25_alpha=bad_alpha)

    assert set(RAG_CONFIG_KEYS) == {
        "topK",
        "similarityThreshold",
        "rerankThreshold",
        "rerankEnabled",
        "faqHitThreshold",
        "contextTurns",
        "temperature",
    }
    assert set(RagConfig().model_dump(by_alias=True)) == set(RAG_CONFIG_KEYS)
    assert RagConfig().rerank_threshold == pytest.approx(0.35)
