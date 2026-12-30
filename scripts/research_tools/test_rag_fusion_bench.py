"""#192 阶段2 融合评估脚本纯单测（stdlib + pytest，零外部依赖/零在线调用）。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().with_name("rag_fusion_bench.py")
_spec = importlib.util.spec_from_file_location("rag_fusion_bench", SCRIPT)
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
sys.modules["rag_fusion_bench"] = mod
_spec.loader.exec_module(mod)


def test_search_tokens_matches_production_semantics() -> None:
    assert mod.search_tokens("实验报告2024") == ["实验", "验报", "报告", "2024"]
    assert mod.search_tokens("A08_USER 研究生体育") == ["a08_user", "研究", "究生", "生体", "体育"]
    assert mod.search_tokens("年") == ["年"]


def test_bm25_scores_rank_relevant_chunk_first() -> None:
    idx = mod.BM25Index(
        {
            1: "每季度开展双人检查",
            2: "宿舍门禁时间规定",
            3: "每季度实验室检查",
        }
    )
    scores = idx.scores("每季度检查")
    assert scores[1] > scores[2] and scores[3] > scores[2]
    assert scores[2] == 0.0
    assert idx.n == 3 and idx.avgdl > 0


def test_normalizers_and_fusions() -> None:
    cids = [1, 2, 3]
    e4 = {1: 10.0, 2: 9.0, 3: 1.0}
    bm = {1: 1.0, 2: 9.0, 3: 10.0}
    mm = mod.minmax_norm(e4, cids)
    assert mm[1] == 1.0 and mm[3] == 0.0
    assert mod.minmax_norm({1: 5.0, 2: 5.0}, [1, 2]) == {1: 0.0, 2: 0.0}
    zz = mod.zscore_norm({1: 5.0, 2: 5.0}, [1, 2])
    assert zz == {1: 0.0, 2: 0.0}
    z = mod.zscore_norm(e4, cids)
    assert sum(z.values()) == pytest.approx(0.0)
    assert sum(v * v for v in z.values()) / len(cids) == pytest.approx(1.0)
    # weighted rank：E4 第 1/2/3 与 BM25 第 3/2/1，w=0.5 时三者同分，按 chunkId 升序稳定
    wr = mod.fused_score("weighted_rank", e4, bm, cids, weight_e4=0.5)
    assert mod.rank_desc(wr, cids) == [1, 2, 3]
    # minmax：中间块两边都是 8/9，最高
    mn = mod.fused_score("minmax", e4, bm, cids, weight_e4=0.5)
    assert mod.rank_desc(mn, cids)[0] == 2
    # RRF 无权重：两端块同分（1/61+1/63），略高于中间块的 2/62；同分按 chunkId 稳定
    rr = mod.fused_score("rrf", e4, bm, cids, rrf_k=60)
    assert mod.rank_desc(rr, cids) == [1, 3, 2]
    assert rr[1] == pytest.approx(1.0 / 61 + 1.0 / 63)
    assert rr[3] == pytest.approx(rr[1]) and rr[1] > rr[2]
    # w=0 等价纯 BM25，w=1 等价纯 E4
    assert mod.rank_desc(mod.fused_score("zscore", e4, bm, cids, weight_e4=0.0), cids) == [3, 2, 1]
    assert mod.rank_desc(mod.fused_score("zscore", e4, bm, cids, weight_e4=1.0), cids) == [1, 2, 3]


def test_evaluate_rankings_hit_mrr_and_empty() -> None:
    mod._CID_TO_DOC.clear()
    mod._CID_TO_DOC.update({1: 10, 2: 11, 3: 12})
    gold = {
        "q1": {"goldChunkIds": [1], "goldDocIds": [10]},
        "q2": {"goldChunkIds": [99], "goldDocIds": [98]},
    }
    m = mod.evaluate_rankings({"q1": [2, 1], "q2": []}, gold)
    assert m["n"] == 2 and m["hit5_chunk"] == 1 and m["hit5_doc"] == 1
    assert m["mrr5_doc"] == pytest.approx(0.25)
    assert m["empty_evidence_items"] == 1


def test_select_best_tie_breaks() -> None:
    rows = [
        {"method": "weighted_rank", "params": {"weight_e4": 0.7}, "mrr5_doc": 0.9, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
        {"method": "weighted_rank", "params": {"weight_e4": 0.3}, "mrr5_doc": 0.9, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
        {"method": "weighted_rank", "params": {"weight_e4": 0.5}, "mrr5_doc": 0.8, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
    ]
    assert mod.select_best(rows, "weighted_rank", param_name="weight_e4")["params"]["weight_e4"] == 0.3
    rrf_rows = [
        {"method": "rrf", "params": {"rrf_k": 10}, "mrr5_doc": 0.8, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
        {"method": "rrf", "params": {"rrf_k": 60}, "mrr5_doc": 0.8, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
        {"method": "rrf", "params": {"rrf_k": 30}, "mrr5_doc": 0.7, "hit5_chunk_pct": 100.0, "hit5_doc_pct": 100.0},
    ]
    assert mod.select_best(rrf_rows, "rrf", param_name="rrf_k")["params"]["rrf_k"] == 60


def test_dry_run_and_end_to_end_on_synthetic_e4_scores(tmp_path: Path) -> None:
    dataset = [json.loads(l) for l in (mod.INPUTS / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    holdout = [json.loads(l) for l in (mod.INPUTS / "holdout.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    cand_rows = [json.loads(l) for l in (mod.INPUTS / "candidates.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    cids = sorted({int(c["chunkId"]) for row in cand_rows for c in row["candidates"]})
    e4_file = tmp_path / "synthetic_e4.jsonl"
    with open(e4_file, "w", encoding="utf-8", newline="\n") as f:
        for split, rows in (("tune", dataset), ("holdout", holdout)):
            for i, row in enumerate(rows):
                scores = {str(cid): float((cid * 37 + i * 13) % 101) for cid in cids}
                f.write(
                    json.dumps(
                        {
                            "split": split,
                            "itemKey": row["itemKey"],
                            "question": row["question"],
                            "queryEncodeMs": 1.0,
                            "pool10MaxsimRerankMs": 0.5,
                            "totalMs": 2.0,
                            "scores": scores,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
    out = tmp_path / "fusion.json"
    assert mod.main(["--e4-scores", str(e4_file), "--dry-run"]) == 0
    assert mod.main(["--e4-scores", str(e4_file), "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert set(report["chosen"]) == {"rrf", "weighted_rank", "minmax", "zscore"}
    assert all(r["empty_evidence_items"] == 0 for r in report["main_results"])
    assert report["inputs_sha256"]["holdout.jsonl"] == mod.EXPECTED_SHA["holdout.jsonl"]
    assert {r["split"] for r in report["main_results"]} == {"tune", "holdout"}
    assert any(r["universe"] == "all386" and r["split"] == "holdout" for r in report["main_results"])
