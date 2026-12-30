#!/usr/bin/env python3
"""#192 阶段2：E4 MaxSim + BM25 离线融合重排对照实验（纯标准库）。

输入（全部公开非盲）：
- docs/rerank-benchmark-inputs/{dataset,candidates,holdout}.jsonl
- E4 全 386 块 MaxSim 分数（由 e4_maxsim_local.py 本机生成）
输出：
- fusion_result.json（主表、冻结权重、全网格与敏感性）

重要口径：
- 44 题主表 = 固定前 10 候选池（与阶段一可比）；另报 44 题全 386 块敏感性。
- 40 题留出集 = 全 386 个公开唯一块（非盲留出集；候选池按构造 Recall=100%，只衡量排序）。
- BM25 分词与生产 `search_tokens` 等价（ASCII 词元 + 中文二元），k1=1.5, b=0.75，全语料 IDF。
- 融合权重只在 44 题固定前 10 池上选择，随后冻结在留出集评估；留出集权重表仅作敏感性。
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
EXPECTED_SHA = {
    "dataset.jsonl": "8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8",
    "candidates.jsonl": "20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6",
    "holdout.jsonl": "0fa390ed72a6f93eba50a83267d676014121825cb169b5087e79e1be3f7652ad",
}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+")
WEIGHT_GRID = [round(i * 0.1, 1) for i in range(11)]
RRF_K_GRID = [10, 30, 60, 100]
BM25_K1 = 1.5
BM25_B = 0.75
RRF_K_DEFAULT = 60
PHASE1_ALPHA = 0.3


def search_tokens(text: str) -> list[str]:
    """与 Backend/ctr-client/app/modules/documents/parsing.py::search_tokens 等价。"""
    features: list[str] = []
    for token in _TOKEN_RE.findall(text.lower()):
        if ord(token[0]) < 128 or len(token) == 1:
            features.append(token)
        else:
            features.extend(token[i : i + 2] for i in range(len(token) - 1))
    return features


class BM25Index:
    """全语料 BM25；文档长度、df/idf 预计算，查询时只做打分。"""

    def __init__(self, chunks: dict[int, str], k1: float = BM25_K1, b: float = BM25_B) -> None:
        self.cids = sorted(chunks)
        self.k1, self.b = k1, b
        self.tf: dict[int, Counter[str]] = {}
        self.doc_len: dict[int, int] = {}
        df: Counter[str] = Counter()
        for cid in self.cids:
            toks = search_tokens(chunks[cid])
            counter = Counter(toks)
            self.tf[cid] = counter
            self.doc_len[cid] = len(toks)
            for term in counter:
                df[term] += 1
        self.n = len(self.cids)
        self.avgdl = sum(self.doc_len.values()) / self.n if self.n else 1.0
        self.idf = {
            term: math.log(1.0 + (self.n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def scores(self, query: str) -> dict[int, float]:
        terms = search_tokens(query)
        out: dict[int, float] = {}
        for cid in self.cids:
            tf = self.tf[cid]
            dl = self.doc_len[cid]
            total = 0.0
            for term in terms:
                f = tf.get(term, 0)
                if f:
                    denom = f + self.k1 * (1.0 - self.b + self.b * dl / self.avgdl)
                    total += self.idf[term] * (f * (self.k1 + 1.0)) / denom
            out[cid] = total
        return out


def bm25_pool_local_scores(
    query: str, contents: list[str], k1: float = BM25_K1, b: float = BM25_B
) -> list[float]:
    """候选池内局部 BM25（IDF/avgdl 仅由本池计算，生产轻量重排无需全库词索引）。"""
    terms = search_tokens(query)
    docs = [search_tokens(text) for text in contents]
    docs_tf = [Counter(tokens) for tokens in docs]
    doc_lens = [len(tokens) for tokens in docs]
    n = len(contents)
    avgdl = sum(doc_lens) / n if n else 1.0
    df: Counter[str] = Counter()
    for tf in docs_tf:
        for term in tf:
            df[term] += 1
    out: list[float] = []
    for tf, dl in zip(docs_tf, doc_lens, strict=True):
        total = 0.0
        for term in terms:
            f = tf.get(term, 0)
            if f:
                idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
                total += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
        out.append(total)
    return out


def quantile(values: list[float], q: float) -> float:
    if not values:
        return float("inf")
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def timing_stats(elapsed_ms: list[float], failures: int = 0) -> dict[str, Any]:
    vals = list(elapsed_ms) + [float("inf")] * failures
    p50, p95 = quantile(vals, 0.50), quantile(vals, 0.95)
    return {
        "p50_ms": round(p50, 3) if math.isfinite(p50) else None,
        "p95_ms": round(p95, 3) if math.isfinite(p95) else None,
        "p95IsInfinite": not math.isfinite(p95),
        "failures": failures,
    }


def load_jsonl(path: Path, expected_sha: str) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected_sha:
        raise ValueError(f"{path.name} SHA-256 不符：{actual} != {expected_sha}")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def rank_desc(scores: dict[int, float], cids: list[int]) -> list[int]:
    return sorted(cids, key=lambda cid: (-scores[cid], cid))


def top_k(scores: dict[int, float], cids: list[int], k: int = 5) -> list[int]:
    return rank_desc(scores, cids)[:k]


def normalize_ranks(rank_map: dict[int, int], cids: list[int]) -> dict[int, float]:
    n = len(cids)
    if n <= 1:
        return {cid: 1.0 for cid in cids}
    return {cid: (n - rank_map[cid]) / (n - 1) for cid in cids}


def minmax_norm(scores: dict[int, float], cids: list[int]) -> dict[int, float]:
    vals = [scores[cid] for cid in cids]
    lo, hi = min(vals), max(vals)
    span = hi - lo
    if span <= 0:
        return {cid: 0.0 for cid in cids}
    return {cid: (scores[cid] - lo) / span for cid in cids}


def zscore_norm(scores: dict[int, float], cids: list[int]) -> dict[int, float]:
    vals = [scores[cid] for cid in cids]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    std = math.sqrt(var)
    if std <= 0:
        return {cid: 0.0 for cid in cids}
    return {cid: (scores[cid] - mean) / std for cid in cids}


def fused_score(
    family: str,
    e4_scores: dict[int, float],
    bm_scores: dict[int, float],
    cids: list[int],
    *,
    weight_e4: float = 0.5,
    rrf_k: int = RRF_K_DEFAULT,
) -> dict[int, float]:
    if family == "rrf":
        e_rank = {cid: i + 1 for i, cid in enumerate(rank_desc(e4_scores, cids))}
        b_rank = {cid: i + 1 for i, cid in enumerate(rank_desc(bm_scores, cids))}
        return {cid: 1.0 / (rrf_k + e_rank[cid]) + 1.0 / (rrf_k + b_rank[cid]) for cid in cids}
    if family == "weighted_rank":
        e_rank = {cid: i + 1 for i, cid in enumerate(rank_desc(e4_scores, cids))}
        b_rank = {cid: i + 1 for i, cid in enumerate(rank_desc(bm_scores, cids))}
        e_n = normalize_ranks(e_rank, cids)
        b_n = normalize_ranks(b_rank, cids)
        return {cid: weight_e4 * e_n[cid] + (1.0 - weight_e4) * b_n[cid] for cid in cids}
    if family == "minmax":
        e_n, b_n = minmax_norm(e4_scores, cids), minmax_norm(bm_scores, cids)
        return {cid: weight_e4 * e_n[cid] + (1.0 - weight_e4) * b_n[cid] for cid in cids}
    if family == "zscore":
        e_n, b_n = zscore_norm(e4_scores, cids), zscore_norm(bm_scores, cids)
        return {cid: weight_e4 * e_n[cid] + (1.0 - weight_e4) * b_n[cid] for cid in cids}
    raise ValueError(f"未知融合族：{family}")


_CID_TO_DOC: dict[int, int] = {}


def evaluate_rankings(
    rankings: dict[str, list[int]], gold: dict[str, dict[str, Any]], k: int = 5
) -> dict[str, Any]:
    hit_chunk = hit_doc = empty = 0
    mrr = 0.0
    for key, ids in rankings.items():
        g = gold[key]
        g_chunks, g_docs = set(g["goldChunkIds"]), set(g["goldDocIds"])
        top = ids[:k]
        if not top:
            empty += 1
        if g_chunks & set(top):
            hit_chunk += 1
        for rank, cid in enumerate(top, start=1):
            if _CID_TO_DOC.get(cid) in g_docs:
                hit_doc += 1
                mrr += 1.0 / rank
                break
    n = len(gold)
    return {
        "n": n,
        "hit5_chunk": hit_chunk,
        "hit5_chunk_pct": round(100.0 * hit_chunk / n, 2),
        "hit5_doc": hit_doc,
        "hit5_doc_pct": round(100.0 * hit_doc / n, 2),
        "mrr5_doc": round(mrr / n, 4),
        "empty_evidence_items": empty,
    }


def build_items(
    split: str,
    mode: str,
    gold_rows: list[dict[str, Any]],
    bm25: BM25Index,
    candidates_map: dict[str, dict[str, Any]],
    e4_rows: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """组装每题评估上下文并实测 BM25 单题打分耗时（全语料 386 块）。"""
    all_cids = bm25.cids
    items: list[dict[str, Any]] = []
    for qrow in gold_rows:
        key = qrow["itemKey"]
        e4 = e4_rows[key]
        if e4["question"] != qrow["question"]:
            raise ValueError(f"{key} E4 score 题面不一致")
        pool_ids = (
            [int(c["chunkId"]) for c in candidates_map[key]["candidates"][:10]]
            if mode == "pool10"
            else list(all_cids)
        )
        t0 = time.perf_counter()
        bm_all = bm25.scores(qrow["question"])
        bm25_ms = (time.perf_counter() - t0) * 1000.0
        e4_dict = {int(k): float(v) for k, v in e4["scores"].items()}
        e4_scores = {cid: e4_dict[cid] for cid in pool_ids}
        bm_scores = {cid: bm_all[cid] for cid in pool_ids}
        if mode == "pool10":
            e4_lat = float(e4["queryEncodeMs"]) + float(e4.get("pool10MaxsimRerankMs", 0.0))
        else:
            e4_lat = float(e4["totalMs"])
        items.append(
            {
                "split": split,
                "itemKey": key,
                "question": qrow["question"],
                "pool_ids": pool_ids,
                "e4_scores": e4_scores,
                "bm_scores": bm_scores,
                "e4_lat_ms": e4_lat,
                "bm25_lat_ms": bm25_ms,
            }
        )
    return items


def eval_family(
    items: list[dict[str, Any]],
    gold: dict[str, dict[str, Any]],
    *,
    family: str,
    params: dict[str, Any],
    base: str,
) -> dict[str, Any]:
    """base: e4 | bm25 | none；返回指标+实测延迟。"""
    rankings: dict[str, list[int]] = {}
    elapsed: list[float] = []
    for it in items:
        cids = it["pool_ids"]
        t0 = time.perf_counter()
        if family == "e4_only":
            scores = dict(it["e4_scores"])
        elif family == "bm25_only":
            scores = dict(it["bm_scores"])
        elif family == "bm25_rrf_phase1":
            alpha = float(params["alpha"])
            bm = it["bm_scores"]
            bm_max = max(bm.values()) if bm else 0.0
            rrf_max = max((float(c) for c in it["rrf_raw"]), default=0.0)
            fused = {
                cid: alpha * (bm[cid] / bm_max if bm_max > 0 else 0.0)
                + (1.0 - alpha) * (float(rrf_score) / rrf_max if rrf_max > 0 else 0.0)
                for cid, rrf_score in zip(cids, it["rrf_raw"])
            }
            scores = fused
        else:
            scores = fused_score(
                family,
                it["e4_scores"],
                it["bm_scores"],
                cids,
                weight_e4=float(params.get("weight_e4", 0.5)),
                rrf_k=int(params.get("rrf_k", RRF_K_DEFAULT)),
            )
        rankings[it["itemKey"]] = top_k(scores, cids, 5)
        fusion_ms = (time.perf_counter() - t0) * 1000.0
        base_ms = 0.0
        if base in ("e4", "both"):
            base_ms += it["e4_lat_ms"]
        if base in ("bm25", "both"):
            base_ms += it["bm25_lat_ms"]
        elapsed.append(base_ms + fusion_ms)
    m = evaluate_rankings(rankings, gold)
    m.update(timing_stats(elapsed))
    if m["empty_evidence_items"] != 0:
        raise AssertionError(f"{family} 出现空证据题：{m['empty_evidence_items']}")
    return m


def add_row(
    rows: list[dict[str, Any]],
    *,
    split: str,
    universe: str,
    family: str,
    params: dict[str, Any],
    base: str,
    items: list[dict[str, Any]],
    gold: dict[str, dict[str, Any]],
    exploratory: bool = False,
) -> dict[str, Any]:
    m = eval_family(items, gold, family=family, params=params, base=base)
    row = {
        "split": split,
        "universe": universe,
        "method": family,
        "params": params,
        "base_latency": base,
        "exploratory_on_holdout": exploratory,
        **m,
    }
    rows.append(row)
    return row


def select_best(rows: list[dict[str, Any]], family: str, *, param_name: str) -> dict[str, Any]:
    candidates = [r for r in rows if r["method"] == family]
    if not candidates:
        raise ValueError(f"没有 {family} 结果")
    if param_name == "weight_e4":
        best = max(
            candidates,
            key=lambda r: (
                r["mrr5_doc"],
                r["hit5_chunk_pct"],
                r["hit5_doc_pct"],
                -float(r["params"]["weight_e4"]),
            ),
        )
    else:
        best = max(
            candidates,
            key=lambda r: (
                r["mrr5_doc"],
                r["hit5_chunk_pct"],
                r["hit5_doc_pct"],
                -abs(int(r["params"]["rrf_k"]) - RRF_K_DEFAULT),
            ),
        )
    return best


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#192 阶段2 E4+BM25 离线融合对照实验")
    parser.add_argument("--e4-scores", required=True)
    parser.add_argument("--e4-meta", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    tracemalloc.start()

    dataset = load_jsonl(INPUTS / "dataset.jsonl", EXPECTED_SHA["dataset.jsonl"])
    candidates_rows = load_jsonl(INPUTS / "candidates.jsonl", EXPECTED_SHA["candidates.jsonl"])
    holdout = load_jsonl(INPUTS / "holdout.jsonl", EXPECTED_SHA["holdout.jsonl"])
    candidates_map = {r["itemKey"]: r for r in candidates_rows}
    chunks: dict[int, tuple[int, str]] = {}
    for row in candidates_rows:
        for c in row["candidates"]:
            cid, doc_id = int(c["chunkId"]), int(c["documentId"])
            if cid in chunks and chunks[cid][0] != doc_id:
                raise ValueError(f"chunkId {cid} 文档映射冲突")
            chunks[cid] = (doc_id, str(c["content"]))
    _CID_TO_DOC.clear()
    _CID_TO_DOC.update({cid: doc for cid, (doc, _txt) in chunks.items()})
    chunk_text = {cid: txt for cid, (_doc, txt) in chunks.items()}
    gold_tune = {r["itemKey"]: r for r in dataset}
    gold_hold = {r["itemKey"]: r for r in holdout}
    if not args.e4_scores or not Path(args.e4_scores).is_file():
        raise FileNotFoundError(f"缺少 E4 分数文件：{args.e4_scores}")
    e4_path = Path(args.e4_scores)
    e4_list = [json.loads(line) for line in e4_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    e4_tune = {r["itemKey"]: r for r in e4_list if r["split"] == "tune"}
    e4_hold = {r["itemKey"]: r for r in e4_list if r["split"] == "holdout"}
    if set(e4_tune) != set(gold_tune) or set(e4_hold) != set(gold_hold):
        raise ValueError("E4 分数 itemKey 与 44+40 题不一致")
    if args.dry_run:
        print(
            f"DRY_RUN_OK tune={len(dataset)} holdout={len(holdout)} chunks={len(chunks)} "
            f"e4_rows={len(e4_list)}"
        )
        return 0

    bm25 = BM25Index(chunk_text)
    tune_pool = build_items("tune", "pool10", dataset, bm25, candidates_map, e4_tune)
    tune_all = build_items("tune", "all386", dataset, bm25, candidates_map, e4_tune)
    hold_all = build_items("holdout", "all386", holdout, bm25, candidates_map, e4_hold)
    for it, qrow in zip(tune_pool, dataset):
        it["rrf_raw"] = [
            float(c["rrfScore"]) for c in candidates_map[qrow["itemKey"]]["candidates"][:10]
        ]

    def run_grid(
        items: list[dict[str, Any]],
        gold: dict[str, dict[str, Any]],
        *,
        split: str,
        universe: str,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for it in items:
            it.setdefault("rrf_raw", [])
        add_row(rows, split=split, universe=universe, family="e4_only", params={}, base="e4", items=items, gold=gold)
        add_row(rows, split=split, universe=universe, family="bm25_only", params={}, base="bm25", items=items, gold=gold)
        for k in RRF_K_GRID:
            add_row(rows, split=split, universe=universe, family="rrf", params={"rrf_k": k}, base="both", items=items, gold=gold)
        for w in WEIGHT_GRID:
            for family in ("weighted_rank", "minmax", "zscore"):
                add_row(
                    rows,
                    split=split,
                    universe=universe,
                    family=family,
                    params={"weight_e4": w},
                    base="both",
                    items=items,
                    gold=gold,
                )
        return rows

    main_rows: list[dict[str, Any]] = []
    # 调参集固定前 10 池（选权主口径）+ 原始 RRF 基线 + 阶段1 风格 BM25+RRF 对照
    tune_pool_rows = run_grid(tune_pool, gold_tune, split="tune", universe="fixed_pool10")
    # 基线：原 RRF top5（直接取原候选顺序前 5）
    base_rank = {
        key: [int(c["chunkId"]) for c in row["candidates"][:5]] for key, row in candidates_map.items()
    }
    base_metrics = evaluate_rankings(base_rank, gold_tune)
    base_metrics.update(timing_stats([0.0] * len(dataset)))
    main_rows.append(
        {
            "split": "tune",
            "universe": "fixed_pool10",
            "method": "original_rrf_top5",
            "params": {},
            "base_latency": "none",
            "exploratory_on_holdout": False,
            **base_metrics,
        }
    )
    # 阶段1 风格 BM25+原 RRF（alpha=0.3，固定池内 BM25 归一 -> 此处置为全语料 BM25 归一）
    for alpha in (0.3, 0.5, 0.7):
        add_row(
            main_rows,
            split="tune",
            universe="fixed_pool10",
            family="bm25_rrf_phase1",
            params={"alpha": alpha},
            base="bm25",
            items=tune_pool,
            gold=gold_tune,
        )
    # 生产可行的候选池内局部 BM25（无全库词索引）：仅 44 题固定前 10 池可复算；
    # 留出集评估池即全 386 块，局部 BM25 与全语料 BM25 等价。
    for alpha in (0.3, 0.5, 0.7, 1.0):
        rankings_local: dict[str, list[int]] = {}
        elapsed_local: list[float] = []
        for qrow in dataset:
            key = qrow["itemKey"]
            pool = candidates_map[key]["candidates"][:10]
            cids = [int(c["chunkId"]) for c in pool]
            t0 = time.perf_counter()
            bm = bm25_pool_local_scores(qrow["question"], [str(c["content"]) for c in pool])
            bm_max = max(bm) if bm else 0.0
            rrf_vals = [float(c["rrfScore"]) for c in pool]
            rrf_max = max(rrf_vals) if rrf_vals else 0.0
            fused = {
                cid: alpha * (b / bm_max if bm_max > 0 else 0.0)
                + (1.0 - alpha) * (r / rrf_max if rrf_max > 0 else 0.0)
                for cid, b, r in zip(cids, bm, rrf_vals, strict=True)
            }
            rankings_local[key] = top_k(fused, cids, 5)
            elapsed_local.append((time.perf_counter() - t0) * 1000.0)
        m_local = evaluate_rankings(rankings_local, gold_tune)
        m_local.update(timing_stats(elapsed_local))
        main_rows.append(
            {
                "split": "tune",
                "universe": "fixed_pool10",
                "method": "bm25_pool_local",
                "params": {"alpha_bm25_vs_original_rrf": alpha, "pool_local_idf": True},
                "base_latency": "none",
                "exploratory_on_holdout": False,
                **m_local,
            }
        )
    # 调参全 386（敏感性）
    tune_all_rows = run_grid(tune_all, gold_tune, split="tune", universe="all386")
    # 选权：仅在调参集固定前 10 池上按 MRR > Hit@5 Chunk > Hit@5 Doc 选，平局取较小 E4 权重 / 更接近 k=60
    chosen: dict[str, dict[str, Any]] = {}
    for family, param in (("rrf", "rrf_k"), ("weighted_rank", "weight_e4"), ("minmax", "weight_e4"), ("zscore", "weight_e4")):
        best = select_best(tune_pool_rows, family, param_name=param)
        chosen[family] = best
    # 留出集：用冻结参数主评；全网格只作敏感性（exploratory_on_holdout=True）
    holdout_main_rows: list[dict[str, Any]] = []
    for row_def in (
        ("e4_only", {}, "e4"),
        ("bm25_only", {}, "bm25"),
    ):
        add_row(
            holdout_main_rows,
            split="holdout",
            universe="all386",
            family=row_def[0],
            params=row_def[1],
            base=row_def[2],
            items=hold_all,
            gold=gold_hold,
        )
    for family, best in chosen.items():
        params = dict(best["params"])
        add_row(
            holdout_main_rows,
            split="holdout",
            universe="all386",
            family=family,
            params=params,
            base="both",
            items=hold_all,
            gold=gold_hold,
        )
    # 留出集全网格（只作敏感性，不用于选权）
    holdout_grid = run_grid(hold_all, gold_hold, split="holdout", universe="all386")
    for r in holdout_grid:
        r["exploratory_on_holdout"] = True
        r["note"] = "留出集全网格仅作事后敏感性，不用于选权"
    for r in tune_pool_rows:
        r["exploratory_on_holdout"] = False
    for r in tune_all_rows:
        r["exploratory_on_holdout"] = True
    # main_rows: 汇总 tune fixed 主表（base+phase1） + 冻结配置的留出主表 + tune all 冻结
    main_rows.extend(holdout_main_rows)
    # 额外：冻结配置在 44 题全 386 上的结果（从 tune_all_rows 摘匹配的参数行）
    for family, best in chosen.items():
        match = next(
            (
                r
                for r in tune_all_rows
                if r["method"] == family and r["params"] == best["params"]
            ),
            None,
        )
        if match is not None:
            copy_row = dict(match)
            copy_row["exploratory_on_holdout"] = True
            main_rows.append(copy_row)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    e4_meta = None
    if args.e4_meta and Path(args.e4_meta).is_file():
        e4_meta = json.loads(Path(args.e4_meta).read_text(encoding="utf-8"))

    report = {
        "seed": 20261230,
        "inputs_sha256": EXPECTED_SHA,
        "e4_scores_sha256": hashlib.sha256(e4_path.read_bytes()).hexdigest(),
        "e4_meta": e4_meta,
        "tokenizer": "与生产 search_tokens 等价（ASCII 词元 + 中文二元）；BM25 k1=1.5, b=0.75, 全语料 IDF",
        "fusion_peak_memory_mb": round(peak / (1024 * 1024), 2),
        "selection_rule": "仅在 tune/fixed_pool10 上按 MRR@5 Doc > Hit@5 Chunk% > Hit@5 Doc% 选优；权重平局取较小 E4 权重，RRF k 平局取更接近 60",
        "weight_grid": WEIGHT_GRID,
        "rrf_k_grid": RRF_K_GRID,
        "chosen": {
            family: {
                "params": best["params"],
                "tune_fixed_pool10": {
                    "mrr5_doc": best["mrr5_doc"],
                    "hit5_chunk_pct": best["hit5_chunk_pct"],
                    "hit5_doc_pct": best["hit5_doc_pct"],
                    "p50_ms": best["p50_ms"],
                    "p95_ms": best["p95_ms"],
                },
            }
            for family, best in chosen.items()
        },
        "main_results": main_rows,
        "all_grid": {
            "tune_fixed_pool10": tune_pool_rows,
            "tune_all386": tune_all_rows,
            "holdout_all386_sensitivity": holdout_grid,
        },
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
