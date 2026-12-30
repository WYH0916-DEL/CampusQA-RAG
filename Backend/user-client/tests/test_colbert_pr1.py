"""E4 ColBERT PR-1：纯核心库（colbert.py）与 apply_rerank score_kind 语义切片测试。"""

from __future__ import annotations

import base64
import hashlib
import importlib
import io
import math
import pickle
import random
import struct
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from campusqa_shared.rag import rerank as rerank_mod
from campusqa_shared.rag.config import (
    RAG_CONFIG_KEYS,
    RagConfig,
    parse_rag_config_submission,
)
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.rerank import (
    RerankDegradedFailure,
    RerankResult,
    RerankUnavailableError,
    apply_rerank,
)
from pydantic import ValidationError


def _colbert() -> Any:
    return importlib.import_module("campusqa_shared.rag.colbert")


def _cand(chunk_id: int, content: str | None = None) -> EvidenceCandidate:
    return EvidenceCandidate(
        chunk_id=chunk_id,
        document_id=1,
        version_no=1,
        doc_title="学生手册",
        section_title=None,
        page_no=1,
        page_end=1,
        content=content if content is not None else f"候选 {chunk_id} 的测试正文内容",
    )


def _maxsim_pure(query_vecs: list[list[float]], doc_vecs: list[list[float]]) -> float:
    if not query_vecs or not doc_vecs:
        return 0.0
    total = 0.0
    for qv in query_vecs:
        best = max(
            sum(float(a) * float(b) for a, b in zip(qv, dv, strict=True))
            for dv in doc_vecs
        )
        total += best
    return float(total)


def _binunicode(text: str) -> bytes:
    raw = text.encode("utf-8")
    return b"X" + struct.pack("<I", len(raw)) + raw


def _binint(value: int) -> bytes:
    return b"J" + struct.pack("<i", value)


def _tensor_reduce_bytes(
    *,
    storage_key: str,
    storage_type: str,
    numel: int,
    size: tuple[int, ...],
    stride: tuple[int, ...],
    offset: int = 0,
) -> bytes:
    pid = b"(" + b"".join(
        [
            _binunicode("storage"),
            _binunicode(storage_type),
            _binunicode(storage_key),
            _binunicode("cpu"),
            _binint(numel),
        ]
    ) + b"tQ"
    size_b = b"(" + b"".join(_binint(s) for s in size) + b"t"
    stride_b = b"(" + b"".join(_binint(s) for s in stride) + b"t"
    args = b"(" + pid + _binint(offset) + size_b + stride_b + b"\x88N" + b"t"
    return b"c" + b"torch._utils\n_rebuild_tensor_v2\n" + args + b"R"


def _make_colbert_pt_bytes(
    *,
    weight_shape: tuple[int, ...] = (1024, 1024),
    bias_shape: tuple[int, ...] = (1024,),
    storage_type: str = "HalfStorage",
    weight_raw_override: bytes | None = None,
    bias_raw_override: bytes | None = None,
    extra_op_bytes: bytes | None = None,
) -> bytes:
    w_numel = math.prod(weight_shape)
    b_numel = math.prod(bias_shape)
    dtype = np.dtype("<f2") if storage_type == "HalfStorage" else np.dtype("<f4")
    w_arr = np.full(w_numel, 0.25, dtype=dtype)
    b_arr = np.zeros(b_numel, dtype=dtype)
    w_raw = weight_raw_override if weight_raw_override is not None else w_arr.tobytes()
    b_raw = bias_raw_override if bias_raw_override is not None else b_arr.tobytes()
    pkl = (
        b"\x80\x02}"
        + b"("
        + _binunicode("weight")
        + _tensor_reduce_bytes(
            storage_key="0",
            storage_type=storage_type,
            numel=w_numel,
            size=weight_shape,
            stride=(1,) if len(weight_shape) == 1 else (weight_shape[1], 1),
        )
        + _binunicode("bias")
        + _tensor_reduce_bytes(
            storage_key="1",
            storage_type=storage_type,
            numel=b_numel,
            size=bias_shape,
            stride=(1,) if len(bias_shape) == 1 else (1, 1),
        )
        + (extra_op_bytes or b"")
        + b"u."
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("colbert_linear/data.pkl", pkl)
        zf.writestr("colbert_linear/data/0", w_raw)
        zf.writestr("colbert_linear/data/1", b_raw)
        zf.writestr("colbert_linear/version", b"3\n")
    return buf.getvalue()


class _FakeReranker:
    def __init__(
        self,
        scores: list[float] | None = None,
        exc: BaseException | None = None,
    ) -> None:
        self._scores = scores or []
        self._exc = exc
        self.calls: list[tuple[str, list[str]]] = []

    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        self.calls.append((query, list(passages)))
        if self._exc is not None:
            raise self._exc
        return list(self._scores)


def test_t01_maxsim_matches_pure_python_50_seeds() -> None:
    colbert = _colbert()
    for seed in range(50):
        rng = random.Random(seed)
        nq = rng.randint(1, 12)
        nd = rng.randint(1, 30)
        dim = rng.choice([4, 16, 64, 128])
        q = [[rng.uniform(-3, 3) for _ in range(dim)] for _ in range(nq)]
        d = [[rng.uniform(-3, 3) for _ in range(dim)] for _ in range(nd)]
        expected = _maxsim_pure(q, d)
        actual = colbert.maxsim_score(q, d)
        assert isinstance(actual, float)
        assert abs(actual - expected) <= 1e-6
        assert abs(actual - expected) <= 1e-9


def test_t01_maxsim_empty_and_dim_mismatch() -> None:
    colbert = _colbert()
    assert colbert.maxsim_score([], [[1.0, 2.0]]) == 0.0
    assert colbert.maxsim_score([[1.0, 2.0]], []) == 0.0
    assert colbert.maxsim_score([], []) == 0.0
    with pytest.raises(ValueError):
        colbert.maxsim_score([[1.0, 2.0]], [[1.0, 2.0, 3.0]])
    with pytest.raises(ValueError):
        colbert.maxsim_score([1.0, 2.0], [[1.0, 2.0]])  # type: ignore[list-item]


def test_t01_maxsim_batch_consistency() -> None:
    colbert = _colbert()
    rng = random.Random(123)
    q = [[rng.uniform(-1, 1) for _ in range(32)] for _ in range(7)]
    docs = [
        [[rng.uniform(-1, 1) for _ in range(32)] for _ in range(rng.randint(1, 25))]
        for _ in range(10)
    ]
    batch = colbert.maxsim_scores_batch(q, docs)
    assert isinstance(batch, list) and len(batch) == 10
    for got, doc in zip(batch, docs, strict=True):
        assert abs(got - colbert.maxsim_score(q, doc)) <= 1e-12
        assert abs(got - _maxsim_pure(q, doc)) <= 1e-6
    assert colbert.maxsim_scores_batch(q, []) == []


def test_t02_read_colbert_linear_bytes_valid(tmp_path: Path) -> None:
    colbert = _colbert()
    pt_bytes = _make_colbert_pt_bytes()
    weights = colbert.read_colbert_linear_bytes(pt_bytes)
    assert weights.weight.shape == (1024, 1024)
    assert weights.bias.shape == (1024,)
    assert weights.weight.dtype.name == "float32"
    assert weights.bias.dtype.name == "float32"
    assert weights.weight_sha256 == hashlib.sha256(pt_bytes).hexdigest()
    assert float(weights.weight[0, 0]) == pytest.approx(0.25)
    assert float(weights.bias[0]) == pytest.approx(0.0)

    pt_file = tmp_path / "colbert_linear.pt"
    pt_file.write_bytes(pt_bytes)
    from_file = colbert.read_colbert_linear_file(pt_file)
    assert from_file.weight.shape == (1024, 1024)
    assert from_file.bias.shape == (1024,)
    assert from_file.weight_sha256 == weights.weight_sha256
    assert from_file.weight.tobytes() == weights.weight.tobytes()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"weight_shape": (512, 1024)},
        {"weight_shape": (1024, 512)},
        {"weight_shape": (1024,)},
        {"bias_shape": (512,)},
        {"bias_shape": (1, 1024)},
        {"weight_raw_override": b"\x00" * 100},
        {"weight_raw_override": b"\x00" * (1024 * 1024 * 2 - 2)},
        {"bias_raw_override": b"\x00" * 1024},
        {"bias_raw_override": b"\x00" * 2050},
        {"storage_type": "FloatStorage"},
    ],
)
def test_t02_read_colbert_linear_rejects_bad_shape_or_bytes(kwargs: dict[str, Any]) -> None:
    colbert = _colbert()
    pt_bytes = _make_colbert_pt_bytes(**kwargs)
    with pytest.raises(ValueError):
        colbert.read_colbert_linear_bytes(pt_bytes)


def test_t02_read_colbert_linear_rejects_non_whitelist_global() -> None:
    colbert = _colbert()
    evil_pkl = b"\x80\x02cos\nsystem\nX\x08\x00\x00\x00echo pwnR."
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("archive/data.pkl", evil_pkl)
        zf.writestr("archive/data/0", b"\x00" * (1024 * 1024 * 2))
        zf.writestr("archive/data/1", b"\x00" * 2048)
    with pytest.raises((ValueError, pickle.UnpicklingError)):
        colbert.read_colbert_linear_bytes(buf.getvalue())


def test_t02_read_colbert_linear_rejects_bad_zip() -> None:
    colbert = _colbert()
    with pytest.raises(ValueError):
        colbert.read_colbert_linear_bytes(b"not a zip file")


def test_t03_extract_token_multi_vec_keeps_sep() -> None:
    colbert = _colbert()
    rng = np.random.default_rng(42)
    weight = (rng.normal(0, 0.05, size=(1024, 1024))).astype(np.float32)
    bias = rng.normal(0, 0.01, size=(1024,)).astype(np.float32)
    weights = colbert.ColbertLinearWeights(weight=weight, bias=bias, weight_sha256="a" * 64)

    hidden = rng.normal(0, 1, size=(5, 1024)).astype(np.float32)
    token_ids = [101, 2201, 3302, 102, 4403]  # index 0=CLS, index 3=SEP, index 4 mask=0
    attention_mask = [1, 1, 1, 1, 0]
    out = colbert.extract_token_multi_vec(hidden, token_ids, attention_mask, weights)
    assert isinstance(out, np.ndarray)
    assert out.dtype == np.float32
    assert out.shape == (3, 1024)

    h_expected = hidden[[1, 2, 3], :]
    proj = h_expected @ weight.T + bias
    expected = (proj / np.maximum(np.linalg.norm(proj, axis=1, keepdims=True), 1e-12)).astype(
        np.float32
    )
    np.testing.assert_allclose(out, expected, rtol=1e-5, atol=1e-6)
    norms = np.linalg.norm(out, axis=1)
    for n in norms:
        assert abs(float(n) - 1.0) < 1e-5

    out_list_input = colbert.extract_token_multi_vec(
        hidden.tolist(), token_ids, attention_mask, weights
    )
    np.testing.assert_allclose(out_list_input, expected, rtol=1e-5, atol=1e-6)


def test_t03_extract_token_multi_vec_all_masked_fallback_cls() -> None:
    colbert = _colbert()
    rng = np.random.default_rng(7)
    weight = rng.normal(0, 0.02, size=(1024, 1024)).astype(np.float32)
    bias = rng.normal(0, 0.01, size=(1024,)).astype(np.float32)
    weights = colbert.ColbertLinearWeights(weight=weight, bias=bias, weight_sha256="b" * 64)
    hidden = rng.normal(0, 1, size=(4, 1024)).astype(np.float32)
    out = colbert.extract_token_multi_vec(hidden, [101, 11, 102, 12], [0, 0, 0, 0], weights)
    assert out.shape == (1, 1024)
    proj = hidden[0:1, :] @ weight.T + bias
    expected = (proj / np.maximum(np.linalg.norm(proj, axis=1, keepdims=True), 1e-12)).astype(
        np.float32
    )
    np.testing.assert_allclose(out, expected, rtol=1e-5, atol=1e-6)


@pytest.mark.parametrize(
    "bad_case",
    ["wrong_dim", "ids_len", "mask_len", "empty_seq", "bad_weight"],
)
def test_t03_extract_token_multi_vec_invalid_inputs(bad_case: str) -> None:
    colbert = _colbert()
    weight = np.eye(1024, dtype=np.float32)
    bias = np.zeros(1024, dtype=np.float32)
    weights = colbert.ColbertLinearWeights(weight=weight, bias=bias, weight_sha256="c" * 64)
    hidden = np.ones((4, 1024), dtype=np.float32)
    ids = [101, 2, 3, 102]
    mask = [1, 1, 1, 1]
    with pytest.raises(ValueError):
        if bad_case == "wrong_dim":
            colbert.extract_token_multi_vec(np.ones((4, 512)), ids, mask, weights)
        elif bad_case == "ids_len":
            colbert.extract_token_multi_vec(hidden, ids[:3], mask, weights)
        elif bad_case == "mask_len":
            colbert.extract_token_multi_vec(hidden, ids, mask[:3], weights)
        elif bad_case == "empty_seq":
            colbert.extract_token_multi_vec(np.zeros((0, 1024)), [], [], weights)
        else:
            bad_weights = colbert.ColbertLinearWeights(
                weight=np.eye(10, dtype=np.float32), bias=bias, weight_sha256="d" * 64
            )
            colbert.extract_token_multi_vec(hidden, ids, mask, bad_weights)


async def test_maxsim_raw_filters_and_sorts_without_sigmoid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sigmoid_calls: list[float] = []

    def spy_sigmoid(x: float) -> float:
        sigmoid_calls.append(x)
        return 0.99

    monkeypatch.setattr(rerank_mod, "_sigmoid", spy_sigmoid)
    raw_scores = [6.2306, 8.5, 12.0, 19.43, 3.2]
    cands = [_cand(101 + i) for i in range(5)]
    reranker = _FakeReranker(scores=raw_scores)
    result = await apply_rerank(
        "借书期限",
        cands,
        config=RagConfig(topK=5, rerankThreshold=0.35),
        reranker=reranker,
        score_kind="maxsim_raw",
        applied_score_threshold=9.0,
        score_threshold_version="e4-v1-grid44",
    )
    assert isinstance(result, RerankResult)
    assert sigmoid_calls == []
    assert reranker.calls == [("借书期限", [c.content for c in cands])]
    assert [c.chunk_id for c in result.candidates] == [104, 103]
    assert result.candidates[0].rerank_score == pytest.approx(19.43)
    assert result.candidates[1].rerank_score == pytest.approx(12.0)
    for c in result.candidates:
        assert c.rerank_logit is None
    assert result.ran_rerank_stage is True
    assert result.degraded is False
    assert result.candidate_logits == {}
    assert result.score_source == "colbert_maxsim"
    assert result.score_kind == "maxsim_raw"
    assert result.score_threshold_version == "e4-v1-grid44"
    assert result.candidate_scores_all == {
        101: 6.2306,
        102: 8.5,
        103: 12.0,
        104: 19.43,
        105: 3.2,
    }


async def test_maxsim_raw_tie_break_and_top_n() -> None:
    cands = [_cand(30), _cand(10), _cand(20), _cand(40)]
    reranker = _FakeReranker(scores=[15.0, 15.0, 15.0, 2.0])
    result = await apply_rerank(
        "q",
        cands,
        config=RagConfig(topK=2),
        reranker=reranker,
        score_kind="maxsim_raw",
        applied_score_threshold=9.0,
    )
    assert [c.chunk_id for c in result.candidates] == [10, 20]
    assert result.score_threshold_version is None


async def test_maxsim_raw_candidate_limit_and_rerank_disabled() -> None:
    cands = [_cand(1), _cand(2), _cand(3), _cand(4)]
    reranker = _FakeReranker(scores=[1.0, 20.0])
    result = await apply_rerank(
        "q",
        cands,
        config=RagConfig(topK=5),
        reranker=reranker,
        candidate_limit=2,
        score_kind="maxsim_raw",
        applied_score_threshold=0.0,
    )
    assert len(reranker.calls[0][1]) == 2
    assert result.candidate_scores_all == {1: 1.0, 2: 20.0}

    disabled_reranker = _FakeReranker(scores=[99.0])
    disabled = await apply_rerank(
        "q",
        cands,
        config=RagConfig(topK=3, rerankEnabled=False),
        reranker=disabled_reranker,
        score_kind="maxsim_raw",
        applied_score_threshold=9.0,
        score_threshold_version="e4-v1",
    )
    assert disabled_reranker.calls == []
    assert disabled.ran_rerank_stage is False
    assert disabled.rerank_skipped_by_config is True
    assert disabled.score_source == "fusion_only_rerank_disabled"
    assert [c.chunk_id for c in disabled.candidates] == [1, 2, 3]
    assert disabled.score_kind == "maxsim_raw"
    assert disabled.score_threshold_version == "e4-v1"


@pytest.mark.parametrize(
    "bad_threshold",
    [None, float("nan"), float("inf"), float("-inf"), True, False, "9.0"],
)
async def test_maxsim_raw_invalid_threshold_raises_before_call(bad_threshold: Any) -> None:
    reranker = _FakeReranker(scores=[10.0, 11.0])
    with pytest.raises(ValueError):
        await apply_rerank(
            "q",
            [_cand(1), _cand(2)],
            config=RagConfig(),
            reranker=reranker,
            score_kind="maxsim_raw",
            applied_score_threshold=bad_threshold,
        )
    assert reranker.calls == []


@pytest.mark.parametrize("bad_kind", ["unknown", "SIGMOID", "", "logit", None, 123])
async def test_apply_rerank_unknown_score_kind_raises(bad_kind: Any) -> None:
    reranker = _FakeReranker(scores=[1.0])
    with pytest.raises(ValueError):
        await apply_rerank(
            "q",
            [_cand(1)],
            config=RagConfig(),
            reranker=reranker,
            score_kind=bad_kind,  # type: ignore[arg-type]
            applied_score_threshold=9.0,
        )
    assert reranker.calls == []


@pytest.mark.parametrize(
    "exc",
    [
        RerankUnavailableError("backend down"),
        TimeoutError("timeout"),
        OSError("socket error"),
        ConnectionError("reset"),
    ],
)
async def test_maxsim_raw_service_errors_raise_unavailable_not_degraded(
    exc: BaseException,
) -> None:
    # 构造具备独立条款号佐证的 query：若误走 D-12 会返回 degraded 而非抛错
    cands = [
        _cand(1, "第十二条 图书馆借阅期限为三十天。"),
        _cand(2, "第十三条 续借规则另行规定。"),
    ]
    reranker = _FakeReranker(exc=exc)
    with pytest.raises(RerankUnavailableError):
        await apply_rerank(
            "第十二条和第十三条怎么规定",
            cands,
            config=RagConfig(),
            reranker=reranker,
            score_kind="maxsim_raw",
            applied_score_threshold=9.0,
        )
    assert len(reranker.calls) == 1


@pytest.mark.parametrize(
    "bad_scores",
    [
        [1.0],  # 长度不符
        [1.0, float("nan")],
        [1.0, float("inf")],
        [1.0, float("-inf")],
        [1.0, None],
        [1.0, True],
    ],
)
async def test_maxsim_raw_bad_scores_raise_unavailable(bad_scores: list[Any]) -> None:
    reranker = _FakeReranker(scores=bad_scores)  # type: ignore[arg-type]
    with pytest.raises(RerankUnavailableError):
        await apply_rerank(
            "q",
            [_cand(1), _cand(2)],
            config=RagConfig(),
            reranker=reranker,
            score_kind="maxsim_raw",
            applied_score_threshold=0.0,
        )


async def test_default_sigmoid_unchanged_and_threshold_version() -> None:
    logits = [0.2, 3.0, -1.0, 8.5]
    config = RagConfig(topK=2, rerankThreshold=0.5)
    c1 = [_cand(5), _cand(2), _cand(9), _cand(1)]
    c2 = [_cand(5), _cand(2), _cand(9), _cand(1)]
    r_implicit = await apply_rerank("q", c1, config=config, reranker=_FakeReranker(logits))
    r_explicit = await apply_rerank(
        "q",
        c2,
        config=config,
        reranker=_FakeReranker(logits),
        score_kind="sigmoid",
        score_threshold_version="bge-v2026",
    )
    assert r_implicit.candidates == r_explicit.candidates
    assert [c.chunk_id for c in r_implicit.candidates] == [1, 2]
    assert r_implicit.candidate_logits == r_explicit.candidate_logits
    assert r_implicit.candidate_scores_all == r_explicit.candidate_scores_all
    assert r_implicit.score_source == r_explicit.score_source == "rerank_sigmoid"
    assert r_implicit.score_kind == "sigmoid"
    assert r_implicit.score_threshold_version is None
    assert r_explicit.score_threshold_version == "bge-v2026"
    assert r_implicit.degraded is False


async def test_default_sigmoid_d12_degradation_unchanged() -> None:
    config = RagConfig(topK=5, rerankThreshold=0.35)
    cands = [_cand(1, "第十二条 借阅期限为三十天。"), _cand(2, "无关内容")]
    r = await apply_rerank(
        "第十二条怎么规定",
        cands,
        config=config,
        reranker=_FakeReranker(exc=TimeoutError("t")),
    )
    assert r.degraded is True and r.rerank_skipped_due_to_error is True
    assert r.score_kind == "sigmoid"
    cands_no_corr = [_cand(3, "毫无关系的正文xyz")]
    with pytest.raises(RerankDegradedFailure):
        await apply_rerank(
            "第三条abc",
            cands_no_corr,
            config=config,
            reranker=_FakeReranker(exc=TimeoutError("t")),
        )


def test_fp16_vectors_roundtrip() -> None:
    colbert = _colbert()
    rng = np.random.default_rng(99)
    vecs = rng.uniform(0.0, 20.0, size=(11, 1024)).astype(np.float32)
    data_b64 = colbert.encode_fp16_vectors(vecs)
    assert isinstance(data_b64, str)
    expected_bytes = 11 * 1024 * 2
    assert len(base64.b64decode(data_b64)) == expected_bytes
    decoded = colbert.decode_fp16_vectors(data_b64, token_count=11)
    assert isinstance(decoded, np.ndarray)
    assert decoded.dtype == np.float32
    assert decoded.shape == (11, 1024)
    assert float(np.max(np.abs(decoded - vecs))) < 0.01


@pytest.mark.parametrize(
    "args",
    [
        ("not-base64!!!", 1, 1024),
        (base64.b64encode(b"\x00" * 2046).decode(), 1, 1024),
        (base64.b64encode(b"\x00" * 2048).decode(), 2, 1024),
        (base64.b64encode(b"").decode(), 1, 1024),
        (base64.b64encode(b"\x00" * 16).decode(), 2.0, 4),
        (base64.b64encode(b"\x00" * 16).decode(), True, 4),
        (base64.b64encode(b"\x00" * 16).decode(), -2, 4),
        (base64.b64encode(b"\x00" * 16).decode(), 2, -4),
        (base64.b64encode(b"\x00" * 16).decode(), 2, 4.5),
    ],
)
def test_fp16_decode_validation(args: tuple[Any, Any, Any]) -> None:
    colbert = _colbert()
    data_b64, token_count, dim = args
    with pytest.raises(ValueError):
        colbert.decode_fp16_vectors(data_b64, token_count, dim)


def test_t08_seven_keys_unchanged() -> None:
    assert len(RAG_CONFIG_KEYS) == 7
    valid_payload = {
        "topK": 5,
        "similarityThreshold": 0.45,
        "rerankThreshold": 0.35,
        "rerankEnabled": True,
        "faqHitThreshold": 0.92,
        "contextTurns": 5,
        "temperature": 0.2,
    }
    parsed = parse_rag_config_submission(valid_payload)
    assert parsed.top_k == 5
    with pytest.raises((ValueError, ValidationError)):
        parse_rag_config_submission({**valid_payload, "e4ScoreThreshold": 9.0})
