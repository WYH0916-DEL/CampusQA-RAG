"""g5a_eval_core.py 单元测试（合成 synthetic 数据，仅标准库 + pytest，无网络/DB）。

所有题面、金标与评分均为本测试自构造的 synthetic 样例，不对应任何真实盲题或评测结果。
"""

from __future__ import annotations

import ast
import csv
import importlib.util
import json
import math
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "scripts"


def _load_core() -> ModuleType:
    spec = importlib.util.spec_from_file_location("g5a_eval_core_under_test", SCRIPTS_DIR / "g5a_eval_core.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


g = _load_core()


def _run(item_key: str, arm: str, **kw) -> dict:
    base = {
        "runFingerprint": "fp-synthetic-1",
        "itemKey": item_key,
        "arm": arm,
        "status": "succeeded",
        "success": True,
        "outcome": "answered",
        "visibleAnswer": f"SYNTHETIC_ANSWER_SECRET_{item_key}_{arm}",
        "question": f"SYNTHETIC_QUESTION_SECRET_{item_key}",
        "latencyMs": 1000,
        "usage": {"promptTokens": 100, "completionTokens": 20, "totalTokens": 120},
        "costAmount": 0.001,
        "synthetic": True,
    }
    base.update(kw)
    return base


# ---------------------------------------------------------------------------
# 纯标准库与常量对齐
# ---------------------------------------------------------------------------

def test_core_imports_only_stdlib():
    tree = ast.parse((SCRIPTS_DIR / "g5a_eval_core.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module.split(".")[0]]
        else:
            continue
        for n in names:
            assert n in sys.stdlib_module_names, f"非标准库依赖：{n}"


def test_verdict_enum_matches_backend_constants():
    src = (ROOT / "Backend/ctr-client/app/modules/experiments/constants.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    found = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "VERDICTS":
            found = ast.literal_eval(node.value)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "VERDICTS" for t in node.targets):
            found = ast.literal_eval(node.value)
    assert found == g.VERDICTS == ("correct", "partial", "incorrect", "ungrounded")


def test_arm_configs_locked_to_baseline_58_table():
    baseline = (ROOT / "docs/CampusQA-RAG-企业级软件开发基线-v1.0.md").read_text(encoding="utf-8")
    sec = baseline[baseline.index("### 5.8 回答质量优化与评估方式"):baseline.index("### 5.9 检索与问答诊断")]
    rows = {line.split("|")[1].strip(): line for line in sec.splitlines() if line.startswith("| ") and line.split("|")[1].strip() in g.ARM_ORDER}
    assert set(rows) == set(g.ARM_ORDER)

    a = g.ARM_CONFIGS["A"]
    assert a["offlineOnly"] is True and a["retrievalEnabled"] is False
    assert a["retrievalMetricsApplicable"] is False and a["evidenceTopK"] == 0
    assert "只允许离线运行" in rows["A"]

    b = g.ARM_CONFIGS["B"]
    assert b["recallRoutes"] == ["fulltext"] and b["fulltextCandidateLimit"] == 50
    assert b["vectorCandidateLimit"] is None and b["rerankExecuted"] is False and b["evidenceTopK"] == 5
    assert "50" in rows["B"] and "前 5" in rows["B"]

    c = g.ARM_CONFIGS["C"]
    assert c["recallRoutes"] == ["vector"] and c["vectorCandidateLimit"] == 50
    assert c["similarityThreshold"] == 0.45 and c["evidenceTopK"] == 5
    assert "0.45" in rows["C"]

    d = g.ARM_CONFIGS["D"]
    assert d["rrfK"] == 60 and d["fusionLimit"] == 20 and d["evidenceTopK"] == 5 and d["rerankExecuted"] is False
    assert "k=60" in rows["D"] and "前 20" in rows["D"]

    e = g.ARM_CONFIGS["E"]
    assert e["rerankExecuted"] is True and e["rerankThreshold"] == 0.35 and e["evidenceTopK"] == 5
    assert e["verifySentences"] is False and "0.35" in rows["E"]

    f = g.ARM_CONFIGS["F"]
    assert f["rerankExecuted"] is True and f["verifySentences"] is True and f["refusalPolicy"] == "full"

    for cfg in g.ARM_CONFIGS.values():
        assert cfg["faqDirectEnabled"] is False and cfg["faqShortcutEnabled"] is False
        assert cfg["answerCacheEnabled"] is False and cfg["sharedCacheEnabled"] is False
        assert cfg["recommendationEnabled"] is False


# ---------------------------------------------------------------------------
# P50/P95 含 +∞ 口径
# ---------------------------------------------------------------------------

def test_latency_percentile_single_and_rank_rule():
    s = g.compute_latency_stats([_run("i1", "B", latencyMs=42)])
    assert s["p50Ms"] == 42 and s["p95Ms"] == 42 and s["p95IsInfinite"] is False
    assert s["failureCount"] == 0 and s["failureRate"] == 0.0

    runs20 = [_run(f"i{k}", "B", latencyMs=k) for k in range(1, 21)]
    s20 = g.compute_latency_stats(runs20)
    assert s20["p95Ms"] == 19  # ceil(0.95*20)=19 升序第 19 个

    runs100 = [_run(f"i{k}", "B", latencyMs=k * 10) for k in range(1, 101)]
    s100 = g.compute_latency_stats(runs100)
    assert s100["p95Ms"] == 950 and s100["p50Ms"] == 500  # 100 个升序取第 95 个


def test_latency_p95_plus_infinity_exact_boundary_n100():
    # 5 次失败：95 个成功占 1..95 位，第 95 位仍有限
    runs5 = [_run(f"s{k}", "B", latencyMs=k) for k in range(1, 96)] + [
        _run(f"f{k}", "B", status="failed", success=False, errorCode="TIMEOUT", latencyMs=50)
        for k in range(5)
    ]
    s5 = g.compute_latency_stats(runs5)
    assert s5["p95IsInfinite"] is False and s5["p95Ms"] == 95
    assert s5["failureCount"] == 5 and s5["failureRate"] == 0.05

    # 6 次失败：94 个成功占 1..94 位，第 95 位落入 +∞ 区间
    runs6 = runs5[:94] + [
        _run(f"f{k}", "B", status="failed", success=False, errorCode="TIMEOUT", latencyMs=50)
        for k in range(6)
    ]
    s6 = g.compute_latency_stats(runs6)
    assert s6["p95IsInfinite"] is True and s6["p95Ms"] is None
    assert s6["successOnlyP95Ms"] == 90  # 仅 94 个成功样本：ceil(0.95*94)=90 位
    json.dumps(s6, allow_nan=False)  # 不得出现非标准 Infinity


def test_latency_all_failed_cancelled_and_missing_latency():
    all_fail = [_run(f"f{k}", "C", status="failed", success=False) for k in range(3)]
    s = g.compute_latency_stats(all_fail)
    assert s["p50IsInfinite"] and s["p95IsInfinite"]
    assert s["p50Ms"] is None and s["p95Ms"] is None
    assert s["successOnlyP50Ms"] is None and s["successOnlyP95Ms"] is None

    cancelled = [
        _run("ok", "B", latencyMs=10),
        _run("cx", "B", status="cancelled", success=False, outcome=None),
        _run("nolat", "B", latencyMs=None),
    ]
    s2 = g.compute_latency_stats(cancelled)
    assert s2["failureCount"] == 2 and s2["sampleCount"] == 3  # 无耗时绝不剔除

    empty = g.compute_latency_stats([])
    assert empty["p95Ms"] is None and empty["p95IsInfinite"] is False and empty["failureRate"] is None


# ---------------------------------------------------------------------------
# Hit@5 / Hit@20 / 引用指标与金标锁
# ---------------------------------------------------------------------------

def _synthetic_gold() -> dict:
    return {
        "Q1": g.normalize_gold_item({"itemKey": "Q1", "goldEvidenceGroups": [["c1", "c1_eq"], ["c2"]], "answerable": True}),
        "Q2": g.normalize_gold_item({"itemKey": "Q2", "gold_chunk_ids": ["c9"], "answerable": True}),
        "Q3": g.normalize_gold_item({"itemKey": "Q3", "gold_chunk_ids": ["c5"], "answerable": True}),
        "NA1": g.normalize_gold_item({"itemKey": "NA1", "answerable": False, "questionType": "no_answer"}),
    }


def test_gold_locked_and_arm_a_not_applicable():
    runs = [
        _run("Q1", "A", citations=[{"chunkId": "c1", "documentId": "d1"}]),
        _run("Q1", "B"),
    ]
    s = g.summarize_runs(runs, gold_by_key=_synthetic_gold(), with_gold=False)
    assert s["groups"]["A"]["goldMetrics"]["hitAt5"] is None
    assert s["groups"]["A"]["goldMetrics"]["hitAt5Label"] == "N/A（无检索基线）"
    assert s["groups"]["B"]["goldMetrics"]["hitAt5"] is None
    assert s["groups"]["B"]["goldMetrics"]["goldStatus"] == "locked"
    assert s["groups"]["B"]["goldMetrics"]["hitAt5Label"] == "locked"


def test_hit5_denominator_preserved_for_failures_and_topk_cut():
    # 可答且有证据题 Q1/Q2/Q3 共 3 题分母；A 组以外 Q3 失败仍计分母 0 命中；NA1 无答案题不进 Hit@5 分母
    runs = [
        _run("Q1", "B", inputEvidenceChunkIds=["c1_eq"], poolChunkIds=["c1_eq"]),
        _run("Q2", "B", inputEvidenceChunkIds=["c100", "c101"], poolChunkIds=["c100", "c9"] + [f"x{i}" for i in range(18)]),
        _run("Q3", "B", status="failed", success=False, errorCode="LLM_UNAVAILABLE"),
        _run("NA1", "B", outcome="refused"),
    ]
    gold = _synthetic_gold()
    # Q2 的 pool 中 c9 在 index 3（rank 4）但 inputEvidence 只取前 5 且不含 c9 -> Hit@5 不命中
    runs[1]["inputEvidenceChunkIds"] = ["c100", "c101", "c102", "c103", "c104"]
    s = g.summarize_runs(runs, gold_by_key=gold, with_gold=True)
    gm = s["groups"]["B"]["goldMetrics"]
    assert gm["hitAt5Denominator"] == 3
    assert gm["hitAt5Numerator"] == 1
    assert math.isclose(gm["hitAt5"], 1 / 3)
    # Q1 c1_eq 在池内，Q2 c9 在池内第 2 位（poolChunkIds 顺序） -> Hit@20 命中 2/3
    assert gm["hitAt20Numerator"] == 2 and gm["hitAt20Denominator"] == 3

    # A 臂即使给了 gold 也输出 N/A
    runs_a = [_run("Q1", "A")]
    sa = g.summarize_runs(runs_a, gold_by_key=gold, with_gold=True)
    assert sa["groups"]["A"]["goldMetrics"]["hitAt5"] is None
    assert sa["groups"]["A"]["goldMetrics"]["hitAt5Label"] == "N/A（无检索基线）"


def test_citations_gold_source_precision_and_zero_citation():
    gold = _synthetic_gold()
    runs = [
        _run("Q1", "F", inputEvidenceChunkIds=["c1"], citations=[
            {"chunkId": "c1_eq", "documentId": "d1"}, {"chunkId": "bad1", "documentId": "d9"}
        ]),
        _run("Q2", "F", inputEvidenceChunkIds=["c9"], citations=[]),
    ]
    s = g.summarize_runs(runs, gold_by_key=gold, with_gold=True)
    gm = s["groups"]["F"]["goldMetrics"]
    assert math.isclose(gm["citationSourcePrecision"], 0.5)
    assert gm["zeroCitationItemCount"] == 1

    s_lock = g.summarize_runs(runs, with_gold=False)
    assert s_lock["groups"]["F"]["goldMetrics"]["citationSourcePrecision"] is None
    assert s_lock["groups"]["F"]["goldMetrics"]["citationGoldHitRate"] is None


# ---------------------------------------------------------------------------
# 盲测封存技术锁
# ---------------------------------------------------------------------------

def test_blind_sealed_input_rejects_gold_and_answer_fields(tmp_path):
    good = [{"itemKey": "SYN-Q1", "question": "合成问题示例一？"}]
    g.validate_sealed_items(good)

    for bad_key in ("goldAnswer", "gold_chunk_ids", "GOLD_DOC_IDS", "answer", "requiredPoints"):
        with pytest.raises(g.BlindIsolationError):
            g.validate_sealed_items([{"itemKey": "SYN-Q1", "question": "合成问题", bad_key: "x"}])

    bad_dir = tmp_path / "blind_input"
    bad_dir.mkdir()
    (bad_dir / "items.jsonl").write_text(json.dumps(good[0]) + "\n", encoding="utf-8")
    assert len(g.load_sealed_items(bad_dir)) == 1

    (bad_dir / "gold-secret.jsonl").write_text(
        json.dumps({"itemKey": "SYN-Q1", "goldAnswer": "x"}) + "\n", encoding="utf-8"
    )
    with pytest.raises(g.BlindIsolationError):
        g.load_sealed_items(bad_dir)


def test_blind_sealed_cli_never_reads_gold(tmp_path):
    items_file = tmp_path / "runs.jsonl"
    items_file.write_text(json.dumps(_run("Q1", "B")) + "\n", encoding="utf-8")
    gold_that_must_not_be_read = tmp_path / "nonexistent-or-forbidden-gold.jsonl"
    rc = g.main([
        "summarize", "--runs", str(items_file), "--blind-sealed",
        "--with-gold", "--gold", str(gold_that_must_not_be_read),
    ])
    assert rc == 2

    # runs 里偷塞 gold 字段同样拒绝
    items_file.write_text(json.dumps(_run("Q1", "B", gold_chunk_ids=["c1"])) + "\n", encoding="utf-8")
    rc2 = g.main(["summarize", "--runs", str(items_file), "--blind-sealed", "--summary-only"])
    assert rc2 == 2


def test_summary_only_contains_no_per_item_text():
    runs = [_run("Q1", "B"), _run("Q1", "C", status="failed", success=False, errorCode="LLM_UNAVAILABLE")]
    s = g.summarize_runs(runs, summary_only=True)
    text = json.dumps(s, ensure_ascii=False, allow_nan=False)
    assert "SYNTHETIC_ANSWER_SECRET" not in text
    assert "SYNTHETIC_QUESTION_SECRET" not in text
    assert "itemDetails" not in text


def test_blind_group_summary_anonymous_until_both_flags(tmp_path):
    runs = [
        _run("Q1", None, blindGroup="Group-01"),
        _run("Q2", None, blindGroup="Group-01"),
        _run("Q1", None, blindGroup="Group-02"),
    ]
    for r in runs:
        r.pop("arm", None)
    umap = {"Group-01": "A", "Group-02": "F"}

    s_anon = g.summarize_runs(runs, blind_sealed=True, unblind_map=umap, allow_unblind=False)
    assert set(s_anon["groups"].keys()) == {"Group-01", "Group-02"}
    assert s_anon["unblinded"] is False

    s_reveal = g.summarize_runs(runs, blind_sealed=True, unblind_map=umap, allow_unblind=True)
    assert set(s_reveal["groups"].keys()) == {"A", "F"}
    assert s_reveal["groups"]["A"]["goldMetrics"]["hitAt5Label"] == "N/A（无检索基线）"


# ---------------------------------------------------------------------------
# 双人盲评、去重/冲突、仲裁、κ、Wilson 与解封锁
# ---------------------------------------------------------------------------

def _review(item_id: str, reviewer: str, verdict: str, **kw) -> dict:
    r = {"itemId": item_id, "reviewerId": reviewer, "verdict": verdict, "reason": f"reason-{reviewer}"}
    r.update(kw)
    return r


def test_blind_review_dedup_conflict_and_verdict_enum():
    rows = [
        _review("c1", "revA", "correct", blindGroup="Group-01"),
        _review("c1", "revA", "correct", blindGroup="Group-01"),  # TC59 幂等重复
        _review("c1", "revB", "correct", blindGroup="Group-01"),
    ]
    s = g.summarize_blind_reviews(rows)
    assert s["fullyDoubleRatedCards"] == 1 and s["decidedCards"] == 1
    # 两位评审都 correct 只计 1 张卡（仲裁后单标签），分母不翻倍
    assert s["groups"]["Group-01"]["correctCount"] == 1
    assert s["groups"]["Group-01"]["decidedCount"] == 1

    with pytest.raises(ValueError):
        g.summarize_blind_reviews(rows + [_review("c1", "revA", "incorrect")])
    with pytest.raises(ValueError):
        g.summarize_blind_reviews([_review("c1", "revA", "good")])
    with pytest.raises(ValueError):
        g.summarize_blind_reviews([
            _review("c1", "r1", "correct"), _review("c1", "r2", "correct"), _review("c1", "r3", "correct")
        ])


def test_blind_review_pending_second_and_arbitration_flow():
    rows = [
        _review("card-1", "revA", "correct", blindGroup="Group-01"),
        _review("card-1", "revB", "correct", blindGroup="Group-01"),
        # 分歧未仲裁
        _review("card-2", "revA", "correct", blindGroup="Group-01"),
        _review("card-2", "revB", "incorrect", blindGroup="Group-01"),
        # 只一人评分
        _review("card-3", "revA", "partial", blindGroup="Group-02"),
    ]
    s = g.summarize_blind_reviews(rows, arbitrator_ids=["revC"])
    assert s["pendingSecondRatingCount"] == 1
    assert s["pendingSecondRating"][0]["itemId"] == "card-3"
    assert s["pendingArbitrationCount"] == 1
    pa = s["pendingArbitration"][0]
    assert pa["itemId"] == "card-2" and pa["blindGroup"] == "Group-01"
    assert "revA" not in json.dumps(pa) and "revB" not in json.dumps(pa)

    rows_with_arb = rows + [
        _review("card-2", "revC", "partial", blindGroup="Group-01", ratingType="arbitration")
    ]
    s2 = g.summarize_blind_reviews(rows_with_arb, arbitrator_ids=["revC"])
    assert s2["pendingArbitrationCount"] == 0 and s2["pendingSecondRatingCount"] == 1
    assert s2["arbitrationDecidedCards"] == 1 and s2["decidedCards"] == 2
    # card-1 一致 correct + card-2 仲裁 partial -> correct 仅 1 张，verdict 分布含 partial
    assert s2["groups"]["Group-01"]["correctCount"] == 1
    assert s2["groups"]["Group-01"]["verdictDistribution"]["partial"] == 1


def test_cohens_kappa_and_wilson_exact_values():
    # 手工可核算：3 对 (correct,correct), (correct,incorrect), (partial,partial) -> 实际一致 2/3
    pairs = [("correct", "correct"), ("correct", "incorrect"), ("partial", "partial")]
    k = g.cohens_kappa(pairs)
    # rater1: correct 2/3, partial 1/3; rater2: correct 1/3, partial 1/3, incorrect 1/3
    pe = (2 / 3) * (1 / 3) + (1 / 3) * (1 / 3)
    expected = ((2 / 3) - pe) / (1 - pe)
    assert math.isclose(k["kappa"], expected, rel_tol=1e-12)
    assert math.isclose(k["rawAgreementRate"], 2 / 3)

    deg = g.cohens_kappa([("correct", "correct"), ("correct", "correct")])
    assert deg["kappa"] is None and deg["rawAgreementRate"] == 1.0
    assert g.wilson_95_interval(0, 0) is None
    w = g.wilson_95_interval(8, 10)
    assert w is not None and 0.45 < w["low"] < 0.52 and 0.92 < w["high"] < 0.97


def test_blind_review_unblind_requires_map_and_flag():
    rows = [
        _review("Q1", "rA", "correct", blindGroup="Group-01"),
        _review("Q1", "rB", "correct", blindGroup="Group-01"),
        _review("Q1", "rA", "incorrect", blindGroup="Group-02"),
        _review("Q1", "rB", "incorrect", blindGroup="Group-02"),
    ]
    umap = {"Group-01": "F", "Group-02": "A"}
    s_map_only = g.summarize_blind_reviews(rows, unblind_map=umap, allow_unblind=False)
    assert set(s_map_only["groups"]) == {"Group-01", "Group-02"} and s_map_only["unblinded"] is False

    s_both = g.summarize_blind_reviews(rows, unblind_map=umap, allow_unblind=True)
    assert set(s_both["groups"]) == {"F", "A"} and s_both["unblinded"] is True
    assert s_both["groups"]["F"]["correctRate"] == 1.0
    assert s_both["groups"]["A"]["correctRate"] == 0.0

    with pytest.raises(g.BlindIsolationError):
        g.summarize_blind_reviews(rows, unblind_map={"Group-01": "F"}, allow_unblind=True)


def test_blind_review_csv_and_report_pending_lists(tmp_path):
    csv_path = tmp_path / "ratings.csv"
    csv_path.write_text(
        "itemId,reviewerId,verdict,reason,ratingType,blindGroup\n"
        "card-1,revA,correct,ok,review,Group-01\n"
        "card-1,revB,incorrect,no,review,Group-01\n",
        encoding="utf-8",
    )
    rows = g.load_ratings_file(csv_path)
    s = g.summarize_blind_reviews(rows, expected_cards=10)
    # 10 张预期卡片中 card-1 已有评分（待仲裁），其余 9 张完全未覆盖：
    # notCovered(9) + pendingArb(1) + pendingSecond(0) + decided(0) == 10
    assert s["notCoveredCards"] == 9 and s["pendingArbitrationCount"] == 1


# ---------------------------------------------------------------------------
# Markdown 报告渲染：无假数、+∞、N/A、locked 与明细开关
# ---------------------------------------------------------------------------

def test_markdown_report_rendering_rules(tmp_path):
    runs = [
        _run("SECRET_ITEM_1", "A", latencyMs=800),
        _run("SECRET_ITEM_1", "B", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
        _run("SECRET_ITEM_1", "C", status="failed", success=False, errorCode="TIMEOUT"),
    ]
    s = g.summarize_runs(runs, with_gold=False, partial_sample=True)
    md = g.build_markdown_report(s, include_item_details=False)
    assert "+∞" in md and "Infinity" not in md
    assert "N/A（无检索基线）" in md
    assert "locked" in md
    assert "未执行/未提供实测数据" in md
    assert "SYNTHETIC" in md
    assert "partialSample = true" in md
    # 默认不放 itemKey 与答案正文
    assert "SECRET_ITEM_1" not in md
    assert "SYNTHETIC_ANSWER_SECRET" not in md

    # C 组 N=8 其中 7 失败 -> P95 必为 +∞；summary-only 也无泄漏
    s_c = s["groups"]["C"]["latency"]
    assert s_c["p95IsInfinite"] is True and s_c["p95Ms"] is None

    s_detail = g.summarize_runs(runs, include_item_details=True)
    md_detail = g.build_markdown_report(s_detail, include_item_details=True)
    assert "SECRET_ITEM_1" in md_detail and "TIMEOUT" in md_detail
    assert "SYNTHETIC_ANSWER_SECRET" not in md_detail and "SYNTHETIC_QUESTION_SECRET" not in md_detail

    out_md = tmp_path / "report.md"
    rc = g.main(["report", "--summary", _write_tmp_json(tmp_path / "s.json", s), "--out", str(out_md)])
    assert rc == 0 and out_md.read_text(encoding="utf-8").startswith("# G5-A")


def _write_tmp_json(p: Path, data) -> str:
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(p)


def test_export_scorecards_and_unblinded_hit5_and_transitions(tmp_path):
    # 构造带 blindGroup 的封存 runs（无 arm 字段），覆盖 2 题 × 2 组（示意 D 与 B 的匿名标签）
    runs = [
        _run("Q1", None, blindGroup="Group-01", inputEvidenceChunkIds=["c1"]),
        _run("Q2", None, blindGroup="Group-01", inputEvidenceChunkIds=["c2"]),
        _run("Q1", None, blindGroup="Group-02", inputEvidenceChunkIds=["cx"]),
        _run("Q2", None, blindGroup="Group-02", inputEvidenceChunkIds=["c2"]),
    ]
    for r in runs:
        r.pop("arm", None)

    cards = g.export_scorecards(runs, seed=99)
    assert len(cards) == 4
    assert len({c["itemId"] for c in cards}) == 4
    assert all("gold" not in k.lower() and k != "arm" for k in cards[0])
    csv_path = tmp_path / "scorecards.csv"
    g.write_scorecards_csv(cards, csv_path)
    loaded = list(csv.DictReader(csv_path.open("r", encoding="utf-8-sig")))
    assert len(loaded) == 4 and "visibleAnswer" in loaded[0]

    # 未解封 summarize：只按 Group-XX 聚合；解封 + allow_unblind + with_gold 后映射 A/B 并计算 Hit@5
    umap = {"Group-01": "B", "Group-02": "D"}
    gold = {
        "Q1": g.normalize_gold_item({"itemKey": "Q1", "gold_chunk_ids": ["c1"]}),
        "Q2": g.normalize_gold_item({"itemKey": "Q2", "gold_chunk_ids": ["c2"]}),
    }
    s_unblind = g.summarize_runs(
        runs, blind_sealed=False, unblind_map=umap, allow_unblind=True,
        with_gold=True, gold_by_key=gold,
    )
    assert s_unblind["groups"]["B"]["goldMetrics"]["hitAt5"] == 1.0
    assert s_unblind["groups"]["D"]["goldMetrics"]["hitAt5"] == 0.5

    # 评分 CSV 带 questionRef：双人一致判定后解封 -> 计算 D→B / B→D 配对转化
    rating_rows = []
    # B(Group-01)：Q1 correct, Q2 correct；D(Group-02)：Q1 incorrect, Q2 correct
    verdict_map = {("Q1", "Group-01"): "correct", ("Q2", "Group-01"): "correct",
                   ("Q1", "Group-02"): "incorrect", ("Q2", "Group-02"): "correct"}
    for c in cards:
        v = verdict_map[(c["questionRef"], c["blindGroup"])]
        rating_rows.append(_review(c["itemId"], "rA", v, blindGroup=c["blindGroup"], questionRef=c["questionRef"]))
        rating_rows.append(_review(c["itemId"], "rB", v, blindGroup=c["blindGroup"], questionRef=c["questionRef"]))

    bs = g.summarize_blind_reviews(rating_rows, unblind_map=umap, allow_unblind=True)
    # 无 D_vs_B 在结果中？有 B→D（Group-01=B, Group-02=D -> from B to D）
    bd = bs["pairwiseTransitions"]["D_vs_B"]
    assert bd["fromArm"] == "B" and bd["toArm"] == "D"
    assert bd["pairedItems"] == 2 and bd["correctToIncorrect"] == 1 and bd["incorrectToCorrect"] == 0
