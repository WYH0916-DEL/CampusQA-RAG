"""scripts/rerank_benchmark_metrics.py 单元测试（纯标准库 + pytest，无需 numpy/onnxruntime）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from rerank_benchmark_metrics import (  # noqa: E402
    EXPECTED_CANDIDATES_SHA256,
    EXPECTED_DATASET_SHA256,
    build_chunk_doc_map,
    compute_arm_metrics,
    load_jsonl,
    render_markdown,
    sha256_file,
    summarize_benchmark,
)

REAL_DATASET = ROOT / "docs" / "rerank-benchmark-inputs" / "dataset.jsonl"
REAL_CANDIDATES = ROOT / "docs" / "rerank-benchmark-inputs" / "candidates.jsonl"

CHUNK_TO_DOC = {
    101: 11, 102: 12, 103: 13,
    104: 21, 105: 22, 106: 23, 107: 24, 108: 25, 109: 26, 110: 27,
    111: 11,  # 与 101 同属 goldDoc 11 的另一 chunk，用于验证 doc 级映射
}


def _dataset3() -> list[dict]:
    return [
        {"itemKey": "K1", "question": "q1", "goldChunkIds": [101], "goldDocIds": [11]},
        {"itemKey": "K2", "question": "q2", "goldChunkIds": [102], "goldDocIds": [12]},
        {"itemKey": "K3", "question": "q3", "goldChunkIds": [103], "goldDocIds": [13]},
    ]


def _row(arm: str, key: str, top: list[int] | None = None, ms: float | None = 100.0, error: str | None = None) -> dict:
    return {
        "arm": arm, "itemKey": key, "topChunkIds": list(top or []),
        "latencyMs": ms, "error": error,
    }


def _e1_rows() -> list[dict]:
    return [
        _row("E1", "K1", [104, 101, 105, 106, 107], 100.0),  # chunk 命中, doc 第2名命中 rr=0.5
        _row("E1", "K2", [104, 105, 106, 107, 108], 200.0),  # 全 miss
        _row("E1", "K3", [108, 102, 103, 104, 105], 300.0),  # chunk 103 命中, doc 13 第3名 rr=1/3
    ]


def test_hand_computed_hit_mrr_latency_e1() -> None:
    m = compute_arm_metrics("E1", _e1_rows(), _dataset3(), CHUNK_TO_DOC)
    assert m["hitAt5Chunk"] == 66.67
    assert m["hitAt5ChunkHits"] == 2
    assert m["hitAt5Doc"] == 66.67
    assert m["hitAt5DocHits"] == 2
    assert m["mrrAt5Doc"] == round((0.5 + 0.0 + 1.0 / 3.0) / 3.0, 6)
    assert m["totalCount"] == 3 and m["successCount"] == 3 and m["failureCount"] == 0
    assert m["p50Ms"] == 200.0 and m["p50IsInfinite"] is False
    assert m["p95Ms"] == 300.0 and m["p95IsInfinite"] is False


def test_hand_computed_3_arms_overlap_jaccard() -> None:
    e1 = {r["itemKey"]: r["topChunkIds"] for r in _e1_rows()}
    e2_rows = [
        _row("E2", "K1", [101, 104, 105, 106, 107], 50.0),
        _row("E2", "K2", [102, 104, 105, 106, 107], 60.0),
        _row("E2", "K3", [104, 105, 106, 107, 108], 70.0),
    ]
    e3_rows = [
        _row("E3", "K1", [101, 104, 105, 106, 107], 80.0),
        _row("E3", "K2", [102, 104, 105, 106, 107], 80.0),
        _row("E3", "K3", [103, 104, 105, 106, 107], 80.0),
    ]
    m1 = compute_arm_metrics("E1", _e1_rows(), _dataset3(), CHUNK_TO_DOC, e1)
    m2 = compute_arm_metrics("E2", e2_rows, _dataset3(), CHUNK_TO_DOC, e1)
    m3 = compute_arm_metrics("E3", e3_rows, _dataset3(), CHUNK_TO_DOC, e1)
    assert m1["top5OverlapWithE1"] == 5.0 and m1["top5MeanJaccardWithE1"] == 1.0
    # K1 重合5, K2 重合4, K3 重合3 -> 均值 4.0
    assert m2["top5OverlapWithE1"] == 4.0
    # Jaccard: 1, 4/6, 3/7 -> mean 44/63
    assert m2["top5MeanJaccardWithE1"] == round(44.0 / 63.0, 4)
    assert m3["hitAt5Chunk"] == 100.0 and m3["hitAt5Doc"] == 100.0 and m3["mrrAt5Doc"] == 1.0


def test_chunk_to_doc_mapping_doc_hit_without_chunk_hit() -> None:
    cmap = build_chunk_doc_map([
        {"itemKey": "K1", "candidates": [{"chunkId": 111, "documentId": 11}, {"chunkId": 101, "documentId": 11}]},
        {"itemKey": "K2", "candidates": [{"chunkId": 102, "documentId": 12}]},
    ])
    assert cmap[111] == 11 and cmap[102] == 12
    rows = [
        _row("E1", "K1", [111, 104, 105, 106, 107]),
        _row("E1", "K2", [104, 105, 106, 107, 108]),
        _row("E1", "K3", [104, 105, 106, 107, 108]),
    ]
    m = compute_arm_metrics("E1", rows, _dataset3(), cmap)
    assert m["hitAt5Chunk"] == 0.0
    assert m["hitAt5Doc"] == pytest.approx(33.33)


def test_p95_nearest_rank_zero_failures() -> None:
    rows = [_row("E1", f"I{i:02d}", ms=float(i)) for i in range(1, 21)]
    items = [{"itemKey": f"I{i:02d}", "goldChunkIds": [], "goldDocIds": []} for i in range(1, 21)]
    m = compute_arm_metrics("E1", rows, items, {})
    assert m["p50Ms"] == 10.0 and m["p95Ms"] == 19.0
    assert m["p95IsInfinite"] is False and m["p50IsInfinite"] is False


def test_p95_infinite_with_single_failure_small_n() -> None:
    items = [{"itemKey": f"I{i:02d}", "goldChunkIds": [], "goldDocIds": []} for i in range(1, 11)]
    rows = [_row("E1", f"I{i:02d}", ms=float(i)) for i in range(1, 10)]
    rows.append(_row("E1", "I10", top=[], ms=None, error="TimeoutError: boom"))
    m = compute_arm_metrics("E1", rows, items, {})
    assert m["failureCount"] == 1 and m["successCount"] == 9
    assert m["p95IsInfinite"] is True and m["p95Ms"] is None
    assert m["p50IsInfinite"] is False and m["p50Ms"] == 5.0
    assert m["successOnlyP50Ms"] == 5.0


def test_p95_matches_g5a_rule_for_44_items_one_failure_finite() -> None:
    # 与 g5a_eval_core 一致：N=44 时 ceil(0.95*44)=42，第 42 个仍是有限值，P95 不无限。
    items = [{"itemKey": f"I{i:02d}", "goldChunkIds": [], "goldDocIds": []} for i in range(44)]
    rows = [_row("E1", f"I{i:02d}", ms=float(i)) for i in range(43)]
    rows.append(_row("E1", "I43", top=[], ms=None, error="err"))
    m = compute_arm_metrics("E1", rows, items, {})
    assert m["p95IsInfinite"] is False and m["p95Ms"] == 41.0


def test_error_nonnull_with_latency_counts_failure() -> None:
    rows = [_row("E1", k, ms=10.0, error="RuntimeError: x") for k in ("K1", "K2", "K3")]
    m = compute_arm_metrics("E1", rows, _dataset3(), CHUNK_TO_DOC)
    assert m["failureCount"] == 3 and m["successCount"] == 0
    assert m["p50IsInfinite"] is True and m["p50Ms"] is None
    assert m["p95IsInfinite"] is True and m["p95Ms"] is None
    assert m["successOnlyP50Ms"] is None


def test_missing_item_counted_as_failure_and_hit_denominator_kept() -> None:
    rows = [_row("E1", "K1", [101], 50.0), _row("E1", "K2", [102], 60.0)]  # 缺 K3
    m = compute_arm_metrics("E1", rows, _dataset3(), CHUNK_TO_DOC)
    assert m["totalCount"] == 3 and m["failureCount"] == 1 and m["missingCount"] == 1
    assert m["missingItemKeys"] == ["K3"]
    # N=3 时 ceil(0.95*3)=3，第 3 个为缺题的 +∞
    assert m["p95IsInfinite"] is True and m["p95Ms"] is None
    # K3 未命中计入分母：Hit@5 Chunk 2/3，MRR 不除成功数
    assert m["hitAt5Chunk"] == 66.67


def test_duplicate_item_key_raises_value_error() -> None:
    rows = [_row("E1", "K1"), _row("E1", "K1")]
    with pytest.raises(ValueError, match="重复 itemKey"):
        compute_arm_metrics("E1", rows, _dataset3(), CHUNK_TO_DOC)


def test_unknown_item_key_raises_value_error() -> None:
    rows = _e1_rows() + [_row("E1", "UNKNOWN_KEY")]
    with pytest.raises(ValueError, match="未知 itemKey"):
        compute_arm_metrics("E1", rows, _dataset3(), CHUNK_TO_DOC)


def test_hit_percentage_rounded_two_decimals_and_mrr_rank() -> None:
    items = [
        {"itemKey": "A", "goldChunkIds": [1], "goldDocIds": [10]},
        {"itemKey": "B", "goldChunkIds": [2], "goldDocIds": [20]},
        {"itemKey": "C", "goldChunkIds": [3], "goldDocIds": [30]},
    ]
    cmap = {1: 10, 2: 20, 3: 30, 9: 90}
    rows = [
        _row("E1", "A", [9, 99, 1]),     # rank 3 命中 chunk/doc -> rr=1/3
        _row("E1", "B", [9, 99, 2]),     # rank 3 命中
        _row("E1", "C", [9, 99, 99]),    # miss
    ]
    m = compute_arm_metrics("E1", rows, items, cmap)
    assert m["hitAt5Chunk"] == 66.67 and m["hitAt5Doc"] == 66.67
    assert m["mrrAt5Doc"] == round((1.0 / 3.0 + 1.0 / 3.0) / 3.0, 6)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def test_end_to_end_summary_files_and_markdown_sections(tmp_path: Path) -> None:
    ds = _dataset3()
    cands = [
        {"itemKey": d["itemKey"], "candidates": [{"chunkId": cid, "documentId": doc} for cid, doc in CHUNK_TO_DOC.items()]}
        for d in ds
    ]
    ds_p = tmp_path / "dataset.jsonl"
    cand_p = tmp_path / "candidates.jsonl"
    _write_jsonl(ds_p, ds)
    _write_jsonl(cand_p, cands)
    runs = tmp_path / "runs"
    for arm in ("E1", "E2", "E3", "E4"):
        _write_jsonl(runs / f"runs-{arm}.jsonl", _e1_rows())
    # E4-pool20 少写一行，验证缺题自动补齐为失败
    _write_jsonl(runs / "runs-E4-pool20.jsonl", _e1_rows()[:2])
    (runs / "meta-E4.json").write_text(json.dumps({
        "precomputeMs": 12345.6, "precomputedChunkCount": 880,
        "colbertWeightShape": [128, 1024], "armStatus": "completed",
        "environment": {"cpuModel": "Test CPU", "logicalCores": 8, "system": "TestOS", "pythonVersion": "3.12.10",
                        "onnxruntimeVersion": "1.20.0", "intraOpNumThreads": 4},
    }), encoding="utf-8")

    summary = summarize_benchmark(runs, ds_p, cand_p)
    assert (runs / "summary.json").exists() and (runs / "summary.md").exists()
    loaded = json.loads((runs / "summary.json").read_text(encoding="utf-8"))
    assert loaded["e4Precompute"]["precomputeMs"] == 12345.6
    assert loaded["e4Precompute"]["passageCount"] == 880
    e4p20 = [m for m in loaded["extraArms"] if m["arm"] == "E4-pool20"][0]
    assert e4p20["failureCount"] == 1 and e4p20["p95IsInfinite"] is True and e4p20["p95Ms"] is None

    md = (runs / "summary.md").read_text(encoding="utf-8")
    assert "## 1. 对比环境" in md and "## 2. 固定输入与候选池" in md
    assert "## 3. 主四臂对比表（E1 / E2 / E3 / E4）" in md
    assert "## 4. 扩展观察：池大小对 Late Interaction 的影响" in md
    assert "## 5. E4 离线预计算耗时记录" in md and "12345.60" in md
    assert "+∞" in md and "仅成功样本参考，不作主判据" in md
    assert "不等同于线上 2 核服务器的端到端延迟" in md
    assert "非官方 PLAID 索引" in md
    # render_markdown 幂等可独立调用
    assert render_markdown(loaded).startswith("# 四臂重排本地对比报告")


def test_limit_mode_aligns_only_first_n_items(tmp_path: Path) -> None:
    ds = _dataset3()
    ds_p = tmp_path / "dataset.jsonl"
    cand_p = tmp_path / "candidates.jsonl"
    _write_jsonl(ds_p, ds)
    _write_jsonl(cand_p, [{"itemKey": d["itemKey"], "candidates": []} for d in ds])
    runs = tmp_path / "runs"
    for arm in ("E1", "E2"):
        _write_jsonl(runs / f"runs-{arm}.jsonl", [
            _row(arm, "K1", [101], 10.0), _row(arm, "K2", [102], 20.0),
        ])
    summary = summarize_benchmark(runs, ds_p, cand_p, limit=2)
    assert summary["inputs"]["evaluatedItemCount"] == 2 and summary["inputs"]["limit"] == 2
    for m in summary["mainArms"]:
        assert m["totalCount"] == 2
        if m["arm"] in ("E1", "E2"):
            assert m["failureCount"] == 0
        else:
            # 未提供运行文件的臂按全部缺题失败计入（不伪造分数）
            assert m["failureCount"] == 2 and m["p95IsInfinite"] is True
    assert "Smoke 子集验证" in summary_markdown_text(runs)


def summary_markdown_text(runs: Path) -> str:
    return (runs / "summary.md").read_text(encoding="utf-8")


def test_real_frozen_inputs_sha256_and_recall20_integrity() -> None:
    assert sha256_file(REAL_DATASET) == EXPECTED_DATASET_SHA256
    assert sha256_file(REAL_CANDIDATES) == EXPECTED_CANDIDATES_SHA256
    for p in (REAL_DATASET, REAL_CANDIDATES):
        raw = p.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw
    ds = load_jsonl(REAL_DATASET)
    cands = load_jsonl(REAL_CANDIDATES)
    assert len(ds) == 44 and len(cands) == 44
    cand_map = {c["itemKey"]: c["candidates"] for c in cands}
    hits = 0
    for item in ds:
        clist = cand_map[item["itemKey"]]
        assert len(clist) == 20
        assert [c["rank"] for c in clist] == list(range(1, 21))
        pool_cids = {c["chunkId"] for c in clist[:20]}
        if pool_cids.intersection(item["goldChunkIds"]):
            hits += 1
    assert hits == 44
