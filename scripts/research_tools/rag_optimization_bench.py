#!/usr/bin/env python3
"""#192 RAG 优化候选本机验证脚本（纯标准库，公开非盲 44 题，零在线 LLM/付费 API）。

严禁读取 G5-A 封存盲题、金标、runs 或组名映射。只使用：
- docs/rerank-benchmark-inputs/dataset.jsonl (SHA 8e2d35d3...)
- docs/rerank-benchmark-inputs/candidates.jsonl (SHA 20820dd8...)
- docs/rerank-benchmark-results/runs-E1.jsonl / runs-E4.jsonl

候选方法：
  A. 自适应重排截断（相对 top1 比例 + min_k=1 fail-open）
  B. 同文档惩罚多样性重排（Small-to-Big / Parent-Document 视角）
  C. 纯词法 BM25 + 混合 RRF/BM25 重排（零 LLM 离线查询扩展）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ROOT / "docs" / "rerank-benchmark-inputs"
RESULTS = ROOT / "docs" / "rerank-benchmark-results"
EXPECTED_SHA = {
    "dataset.jsonl": "8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8",
    "candidates.jsonl": "20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6",
}
SEED = 20261230
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_STOP_BIGRAMS = frozenset({"请问", "什么", "怎么", "如何", "哪些", "可以", "需要", "一下", "是否", "的吗", "我们", "学校"})
# 通用校园中文问法同义扩展（仅由公开问句句式构造，不含任何金标/答案词）
_QUERY_SYNONYMS = {
    "多久": ("周期", "频率", "时间"),
    "多长时间": ("周期", "频率"),
    "多少次": ("次数", "频率"),
    "怎么申请": ("办理", "提交", "流程"),
    "如何申请": ("办理", "提交", "流程"),
    "怎么办": ("办理", "流程"),
    "多少": ("金额", "标准"),
    "在哪": ("地点", "位置"),
    "什么时候": ("时间", "日期"),
}


def load_jsonl(path: Path, expected_sha: str | None = None) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    if expected_sha and hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError(f"输入 SHA-256 不匹配：{path}")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def quantile(values: list[float], q: float) -> float:
    if not values:
        return float("inf")
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def evaluate_rankings(
    rankings: dict[str, list[int]],
    gold: dict[str, dict[str, Any]],
    *,
    k: int = 5,
) -> dict[str, Any]:
    """Hit@K Chunk/Doc、MRR@K Doc、空证据题数、Recall@pool。"""
    hit_chunk = 0
    hit_doc = 0
    mrr_doc = 0.0
    empty = 0
    for item_key, ids in rankings.items():
        g = gold[item_key]
        g_chunks = set(g["goldChunkIds"])
        g_docs = set(g["goldDocIds"])
        top = ids[:k]
        if not top:
            empty += 1
        if g_chunks & set(top):
            hit_chunk += 1
        doc_hit = 0
        for rank, cid in enumerate(top, start=1):
            doc_id = cid_to_doc(cid, item_key)
            if doc_id in g_docs and doc_hit == 0:
                hit_doc += 1
                mrr_doc += 1.0 / rank
                doc_hit = 1
    n = len(gold)
    return {
        "n": n,
        "hit5_chunk": hit_chunk,
        "hit5_chunk_pct": round(100.0 * hit_chunk / n, 2),
        "hit5_doc": hit_doc,
        "hit5_doc_pct": round(100.0 * hit_doc / n, 2),
        "mrr5_doc": round(mrr_doc / n, 4),
        "empty_evidence_items": empty,
    }


def pool_recall(
    cand_map: dict[str, list[dict[str, Any]]], gold: dict[str, dict[str, Any]]
) -> dict[str, float]:
    """固定候选池 Recall@10/20（chunk/doc 级），标明候选池上限。"""
    out: dict[str, int] = {f"recall{k}_{t}": 0 for k in (10, 20) for t in ("chunk", "doc")}
    for key, row in cand_map.items():
        g = gold[key]
        g_chunks, g_docs = set(g["goldChunkIds"]), set(g["goldDocIds"])
        for k in (10, 20):
            pool = row["candidates"][:k]
            if g_chunks & {int(c["chunkId"]) for c in pool}:
                out[f"recall{k}_chunk"] += 1
            if g_docs & {int(c["documentId"]) for c in pool}:
                out[f"recall{k}_doc"] += 1
    n = len(gold)
    return {k: round(100.0 * v / n, 2) for k, v in out.items()}


_CID_TO_DOC: dict[int, int] = {}


def cid_to_doc(cid: int, _item_key: str = "") -> int | None:
    return _CID_TO_DOC.get(cid)


def build_cid_map(candidates_rows: list[dict[str, Any]]) -> None:
    _CID_TO_DOC.clear()
    for row in candidates_rows:
        for c in row["candidates"]:
            cid, doc_id = int(c["chunkId"]), int(c["documentId"])
            prev = _CID_TO_DOC.get(cid)
            if prev is not None and prev != doc_id:
                raise ValueError(f"chunkId 全局映射冲突：{cid} -> {prev} vs {doc_id}")
            _CID_TO_DOC[cid] = doc_id


def timing_stats(elapsed_ms: list[float], failures: int = 0) -> dict[str, Any]:
    """失败/异常计 +∞，与 summary.md 分位数口径一致（写 p95IsInfinite）。"""
    vals = list(elapsed_ms) + [float("inf")] * failures
    p50 = quantile(vals, 0.50)
    p95 = quantile(vals, 0.95)
    return {
        "p50_ms": round(p50, 3) if math.isfinite(p50) else None,
        "p95_ms": round(p95, 3) if math.isfinite(p95) else None,
        "p95IsInfinite": not math.isfinite(p95),
        "failures": failures,
    }


def load_inputs() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    ds = load_jsonl(INPUTS / "dataset.jsonl", EXPECTED_SHA["dataset.jsonl"])
    cands = load_jsonl(INPUTS / "candidates.jsonl", EXPECTED_SHA["candidates.jsonl"])
    gold = {row["itemKey"]: row for row in ds}
    cand_map = {row["itemKey"]: row for row in cands}
    build_cid_map(cands)
    runs = {
        arm: {row["itemKey"]: row for row in load_jsonl(RESULTS / f"runs-{arm}.jsonl")}
        for arm in ("E1", "E4")
    }
    return ds, cands, gold, cand_map, runs


def candidate_a_adaptive_cutoff(gold: dict[str, dict[str, Any]], runs: dict[str, dict[str, Any]], arm: str) -> list[dict[str, Any]]:
    """A：相对 top1 分数截断，min_k=1 保证不空证据。"""
    rows = runs[arm]
    out: list[dict[str, Any]] = []
    baselines = {"E1": 0.35, "E4": 0.0}
    configs: list[tuple[str, Any]] = [("fixed_threshold", baselines[arm])]
    configs += [(f"top1_ratio_{alpha}", alpha) for alpha in (0.35, 0.5, 0.7, 0.85, 0.95)]
    for name, param in configs:
        rankings: dict[str, list[int]] = {}
        selected_total = 0
        for key, row in rows.items():
            scores = row["topScores"]
            ids = row["topChunkIds"]
            if not scores:
                rankings[key] = []
                continue
            top1 = max(scores)
            if name == "fixed_threshold":
                keep = [cid for cid, s in zip(ids, scores) if s >= param]
            else:
                keep = [cid for cid, s in zip(ids, scores) if s >= param * top1]
            if not keep:
                keep = [ids[0]]  # min_k=1 fail-open
            rankings[key] = keep
            selected_total += len(keep)
        m = evaluate_rankings(rankings, gold)
        m.update({
            "method": f"A-{arm}-{name}",
            "param": param,
            "avg_selected": round(selected_total / len(rows), 2),
            "compute_cost_ms": 0.0,  # 纯阈值判断，相对已算分数零额外开销
        })
        out.append(m)
    return out


def candidate_b_diversity(gold: dict[str, dict[str, Any]], cand_map: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """B：同文档惩罚（parent-document 多样性），从固定 top10 池降序取 top5。"""
    out: list[dict[str, Any]] = []
    for penalty in (0.0, 0.1, 0.2, 0.3, 0.5, 0.8):
        rankings: dict[str, list[int]] = {}
        elapsed: list[float] = []
        for key, row in cand_map.items():
            t0 = time.perf_counter()
            pool = row["candidates"][:10]
            seen_docs: Counter[int] = Counter()
            ordered: list[tuple[float, int]] = []
            for c in pool:
                score = float(c["rrfScore"]) / (1.0 + penalty * seen_docs[int(c["documentId"])])
                ordered.append((score, int(c["chunkId"])))
                seen_docs[int(c["documentId"])] += 1
            ordered.sort(key=lambda pair: (-pair[0], pair[1]))
            rankings[key] = [cid for _s, cid in ordered[:5]]
            elapsed.append((time.perf_counter() - t0) * 1000.0)
        m = evaluate_rankings(rankings, gold)
        m.update({"method": "B-doc-diversity", "param": penalty, **timing_stats(elapsed)})
        out.append(m)
    return out


def bigrams(text: str) -> list[str]:
    out: list[str] = []
    for seg in _CJK_RE.findall(text.lower()):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _STOP_BIGRAMS:
                out.append(bg)
    return out


def expand_query_terms(query: str) -> list[str]:
    terms = bigrams(query)
    for src, extras in _QUERY_SYNONYMS.items():
        if src in query:
            terms.extend(bigrams("".join(extras)))
    return terms


def bm25_scores(query: str, pool: list[dict[str, Any]], *, expand: bool = False) -> list[float]:
    """纯词法 BM25（k1=1.5, b=0.75）在固定池内打分，零外部模型。"""
    terms = expand_query_terms(query) if expand else bigrams(query)
    if not terms:
        return [0.0] * len(pool)
    docs = [bigrams(str(c["content"])) for c in pool]
    doc_lens = [len(d) for d in docs]
    avg_len = sum(doc_lens) / len(doc_lens) or 1.0
    df = Counter()
    for d in docs:
        for t in set(d):
            df[t] += 1
    n = len(pool)
    k1, b = 1.5, 0.75
    scores: list[float] = []
    for d, dl in zip(docs, doc_lens):
        tf = Counter(d)
        total = 0.0
        for t in terms:
            f = tf.get(t, 0)
            if not f:
                continue
            idf = math.log(1.0 + (n - df[t] + 0.5) / (df[t] + 0.5))
            total += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avg_len))
        scores.append(total)
    return scores


def candidate_c_bm25(gold: dict[str, dict[str, Any]], cand_map: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """C：纯词法 BM25 / RRF 混合 / 同义扩展（零 LLM）。"""
    out: list[dict[str, Any]] = []
    configs = [("bm25_only", 1.0, False)] + [(f"hybrid_{alpha}", alpha, False) for alpha in (0.3, 0.5, 0.7)] + [("hybrid_0.5_expanded", 0.5, True)]
    for name, alpha, expand in configs:
        rankings: dict[str, list[int]] = {}
        elapsed: list[float] = []
        for key, row in cand_map.items():
            t0 = time.perf_counter()
            pool = row["candidates"][:10]
            bm = bm25_scores(row["question"], pool, expand=expand)
            max_bm = max(bm) if bm else 0.0
            max_rrf = max(float(c["rrfScore"]) for c in pool) if pool else 0.0
            norm_bm = [s / max_bm if max_bm > 0 else 0.0 for s in bm]
            norm_rrf = [float(c["rrfScore"]) / max_rrf if max_rrf > 0 else 0.0 for c in pool]
            fused = [
                (alpha * b + (1.0 - alpha) * r, int(c["chunkId"]))
                for b, r, c in zip(norm_bm, norm_rrf, pool)
            ]
            fused.sort(key=lambda pair: (-pair[0], pair[1]))
            rankings[key] = [cid for _s, cid in fused[:5]]
            elapsed.append((time.perf_counter() - t0) * 1000.0)
        m = evaluate_rankings(rankings, gold)
        m.update({"method": f"C-{name}", "param": alpha, "expand": expand, **timing_stats(elapsed)})
        out.append(m)
    return out


def run_all() -> dict[str, Any]:
    tracemalloc.start()
    _ds, _cands, gold, cand_map, runs = load_inputs()
    baseline_rrf = {
        key: [int(c["chunkId"]) for c in row["candidates"][:5]]
        for key, row in cand_map.items()
    }
    b_metrics = evaluate_rankings(baseline_rrf, gold)
    b_metrics["method"] = "baseline-RRF-top5"
    b_metrics["compute_cost_ms"] = 0.0
    rows: list[dict[str, Any]] = [b_metrics]
    rows += candidate_a_adaptive_cutoff(gold, runs, "E1")
    rows += candidate_a_adaptive_cutoff(gold, runs, "E4")
    rows += candidate_b_diversity(gold, cand_map)
    rows += candidate_c_bm25(gold, cand_map)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "seed": SEED,
        "dataset_sha256": EXPECTED_SHA["dataset.jsonl"],
        "candidates_sha256": EXPECTED_SHA["candidates.jsonl"],
        "pool_recall_pct": pool_recall(cand_map, gold),
        "peak_memory_mb": round(peak / (1024 * 1024), 2),
        "results": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#192 RAG 优化候选本机验证")
    parser.add_argument("--out", default="", help="JSON 结果输出路径")
    parser.add_argument("--dry-run", action="store_true", help="只校验输入 SHA 与加载数量")
    args = parser.parse_args(argv)
    if args.dry_run:
        ds, cands, _gold, _cand_map, runs = load_inputs()
        print(f"DRY_RUN_OK dataset={len(ds)} candidates={len(cands)} E1={len(runs['E1'])} E4={len(runs['E4'])}")
        return 0
    report = run_all()
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
