"""#192 本机验证脚本纯单测（stdllib + pytest，零外部依赖/零在线调用）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().with_name("rag_optimization_bench.py")
_spec = importlib.util.spec_from_file_location("rag_optimization_bench", SCRIPT)
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
sys.modules["rag_optimization_bench"] = mod
_spec.loader.exec_module(mod)


def test_quantile_and_timing_stats_infinite_p95() -> None:
    assert mod.quantile([10.0, 20.0, 30.0, 40.0], 0.5) == 20.0
    assert mod.quantile([], 0.95) == float("inf")
    st = mod.timing_stats([1.0, 2.0, 3.0], failures=3)
    assert st["p95IsInfinite"] is True and st["p95_ms"] is None and st["failures"] == 3
    assert mod.timing_stats([1.0, 2.0], failures=0)["p95_ms"] == 2.0


def test_evaluate_rankings_hit_mrr_and_empty() -> None:
    mod._CID_TO_DOC.clear()
    mod._CID_TO_DOC.update({1: 10, 2: 11, 3: 12})
    gold = {"q1": {"goldChunkIds": [1], "goldDocIds": [10]}, "q2": {"goldChunkIds": [99], "goldDocIds": [98]}}
    m = mod.evaluate_rankings({"q1": [2, 1], "q2": []}, gold)
    assert m["hit5_chunk"] == 1 and m["hit5_doc"] == 1
    assert m["mrr5_doc"] == pytest.approx(0.25)  # rank 2 -> 1/2, /2 questions
    assert m["empty_evidence_items"] == 1


def test_bigrams_and_query_expansion() -> None:
    bg = mod.bigrams("请问缓考怎么申请？")
    assert "缓考" in bg and "请问" not in bg
    expanded = mod.expand_query_terms("宿舍医药箱多久检查一次")
    assert "周期" in "".join(expanded) or "频率" in "".join(expanded)


def test_bm25_and_adaptive_cutoff() -> None:
    pool = [
        {"chunkId": 1, "documentId": 10, "content": "每季度开展双人检查", "rrfScore": 0.01},
        {"chunkId": 2, "documentId": 11, "content": "宿舍门禁时间规定", "rrfScore": 0.03},
    ]
    scores = mod.bm25_scores("医药箱多久检查", pool)
    assert scores[0] > scores[1]
    gold = {"q": {"goldChunkIds": [1], "goldDocIds": [10]}}
    mod._CID_TO_DOC.clear()
    mod._CID_TO_DOC.update({1: 10, 2: 11})
    assert mod.evaluate_rankings({"q": [1, 2]}, gold)["hit5_chunk"] == 1
    adapt = mod.candidate_a_adaptive_cutoff(
        gold,
        {"E4": {"q": {"topScores": [10.0, 1.0], "topChunkIds": [1, 2]}}},
        "E4",
    )
    assert adapt[0]["method"] == "A-E4-fixed_threshold" and adapt[0]["avg_selected"] == 2.0
    ratio = next(r for r in adapt if r["method"] == "A-E4-top1_ratio_0.95")
    assert ratio["avg_selected"] == 1 and ratio["hit5_chunk_pct"] == 100.0


def test_dry_run_and_pure_stdlib_imports() -> None:
    import ast

    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in sys.stdlib_module_names
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            assert node.module.split(".")[0] in sys.stdlib_module_names
    assert mod.main(["--dry-run"]) == 0
