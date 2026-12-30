#!/usr/bin/env python3
"""#192 阶段2：本机 E4（BGE-M3 + colbert_linear）MaxSim 离线打分工具。

- 输入：公开非盲 docs/rerank-benchmark-inputs/{dataset,candidates}.jsonl 与我方新建的公开非盲 holdout.jsonl。
- 计算：对 386 个公开唯一块离线预编码，对 44 调参题 + 留出题编码 query，并与全部 386 块计算 MaxSim；
  另对调参题原固定前 10 候选池计算 MaxSim，与 docs/rerank-benchmark-results/runs-E4.jsonl 做 top5 一致性 sanity。
- 依赖：numpy / onnxruntime / tokenizers（仅本机实验 venv，不写入业务依赖）；本脚本不修改在线代码。
- 模型目录要求：models_dir/bge_m3/{model_int8.onnx,tokenizer.json} + models_dir/colbert_linear.pt。
- 输出：<out-dir>/e4_scores.jsonl（每题全 386 块分数与耗时）与 e4_meta.json（环境、预编码耗时、sanity）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ROOT / "docs" / "rerank-benchmark-inputs"
RESULTS = ROOT / "docs" / "rerank-benchmark-results"
BENCH_TOOLS = ROOT / "scripts" / "benchmark_tools"
sys.path.insert(0, str(BENCH_TOOLS))
import run_rerank_models_local as proto


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _sorted_top(scores: dict[int, float], k: int = 5) -> list[int]:
    return [cid for cid, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]]


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return float("inf")
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def load_questions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tune = _read_jsonl(INPUTS / "dataset.jsonl")
    holdout = _read_jsonl(INPUTS / "holdout.jsonl")
    tune_keys = {r["itemKey"] for r in tune}
    tune_q = {r["question"].strip() for r in tune}
    hold_keys = {r["itemKey"] for r in holdout}
    hold_q = {r["question"].strip() for r in holdout}
    if tune_keys & hold_keys:
        raise ValueError(f"itemKey 重叠：{tune_keys & hold_keys}")
    if tune_q & hold_q:
        raise ValueError(f"题面重叠：{tune_q & hold_q}")
    return tune, holdout


def main() -> int:
    parser = argparse.ArgumentParser(description="#192 阶段2 E4 MaxSim 本机离线打分")
    parser.add_argument("--models-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--tag", default="e4")
    args = parser.parse_args()

    import numpy as np
    import onnxruntime as ort

    models_dir = Path(args.models_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model_dir = models_dir / "bge_m3"
    colbert_pt = models_dir / "colbert_linear.pt"
    for p in (model_dir / "model_int8.onnx", model_dir / "tokenizer.json", colbert_pt):
        if not p.is_file():
            raise FileNotFoundError(f"缺少模型文件：{p}")

    tune, holdout = load_questions()
    if args.limit:
        tune = tune[: args.limit]
    candidates_rows = _read_jsonl(INPUTS / "candidates.jsonl")
    cand_map = {r["itemKey"]: r for r in candidates_rows}
    # 公开唯一块全集（按 chunkId 升序）
    unique_chunks: dict[int, str] = {}
    for row in candidates_rows:
        for c in row["candidates"]:
            cid = int(c["chunkId"])
            text = str(c["content"])
            if cid in unique_chunks and unique_chunks[cid] != text:
                raise ValueError(f"chunkId {cid} 内容不一致")
            unique_chunks[cid] = text
    # 预编码顺序与阶段一 scripts/benchmark_tools/run_rerank_models_local.py 一致：
    # candidates.jsonl 中首次出现顺序（同一 batch 组成 -> 同 padding 长度 -> 可复现阶段一分数）。
    precompute_ids = list(unique_chunks)
    chunk_ids = sorted(unique_chunks)
    print(f"chunks={len(chunk_ids)} tune={len(tune)} holdout={len(holdout)}", flush=True)

    # 延迟加载重依赖（本文件导入本身不要求 numpy/onnxruntime）
    tok = proto._make_tokenizer(model_dir / "tokenizer.json", 512, with_padding=True)
    sess = proto._make_session(model_dir / "model_int8.onnx", args.threads)
    out_idx = proto.select_last_hidden_output_index(
        [(o.name, o.shape) for o in sess.get_outputs()], 1024
    )
    lin_info = proto.read_colbert_linear(colbert_pt)
    out_dim, in_dim = lin_info["weightShape"]
    w_matrix = (
        np.frombuffer(lin_info["weightBytes"], dtype=lin_info["weightFormat"])
        .astype(np.float32)
        .reshape(out_dim, in_dim)
    )
    bias_vec = None
    if lin_info["biasBytes"] is not None:
        bias_vec = (
            np.frombuffer(lin_info["biasBytes"], dtype=lin_info["weightFormat"])
            .astype(np.float32)
            .reshape(out_dim)
        )
    if in_dim != 1024:
        raise RuntimeError(f"colbert_linear 输入维异常：{w_matrix.shape}")

    # 1) 386 块离线预编码
    passage_vecs: dict[int, Any] = {}
    t_pre = time.perf_counter()
    for start in range(0, len(precompute_ids), args.batch_size):
        batch_ids = precompute_ids[start : start + args.batch_size]
        vecs = proto._extract_multi_vec(
            sess,
            tok,
            [unique_chunks[cid] for cid in batch_ids],
            out_idx,
            w_matrix,
            bias_vec,
        )
        for cid, vec in zip(batch_ids, vecs):
            passage_vecs[cid] = vec
        if start == 0 or (start // args.batch_size) % 10 == 0 or start + args.batch_size >= len(precompute_ids):
            print(f"precompute {min(start + args.batch_size, len(precompute_ids))}/{len(precompute_ids)}", flush=True)
    precompute_ms = round((time.perf_counter() - t_pre) * 1000.0, 3)
    print(f"precompute done {precompute_ms/1000:.1f}s", flush=True)

    # 2) 逐题编码 query + 对全部 386 块 MaxSim，另对调参原前 10 池复算
    tune_runs = {r["itemKey"]: r for r in _read_jsonl(RESULTS / "runs-E4.jsonl")}
    out_path = out_dir / f"{args.tag}_scores.jsonl"
    sanity: list[dict[str, Any]] = []
    tune_total_ms: list[float] = []
    hold_total_ms: list[float] = []
    encode_ms_all: list[float] = []
    search386_ms_all: list[float] = []
    pool10_ms_all: list[float] = []
    all_rows: list[dict[str, Any]] = []
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        items = [("tune", r) for r in tune] + [("holdout", r) for r in holdout]
        for split, item in items:
            key, question = item["itemKey"], item["question"]
            t0 = time.perf_counter()
            q_vec = proto._extract_multi_vec(
                sess, tok, [question], out_idx, w_matrix, bias_vec
            )[0]
            t_enc = time.perf_counter()
            scores: dict[int, float] = {}
            for cid in chunk_ids:
                sim = q_vec @ passage_vecs[cid].T
                scores[cid] = float(sim.max(axis=1).sum())
            t_search = time.perf_counter()
            enc_ms = round((t_enc - t0) * 1000.0, 3)
            search_ms = round((t_search - t_enc) * 1000.0, 3)
            total_ms = round((t_search - t0) * 1000.0, 3)
            encode_ms_all.append(enc_ms)
            search386_ms_all.append(search_ms)
            (tune_total_ms if split == "tune" else hold_total_ms).append(total_ms)
            top5 = _sorted_top(scores, 5)
            row: dict[str, Any] = {
                "split": split,
                "itemKey": key,
                "question": question,
                "queryEncodeMs": enc_ms,
                "search386Ms": search_ms,
                "totalMs": total_ms,
                "top5ChunkIds": top5,
                "top5Scores": [round(scores[cid], 6) for cid in top5],
                "scores": {str(cid): round(scores[cid], 6) for cid in chunk_ids},
            }
            # 调参题原固定前 10 池（如池内也整体一致）
            if split == "tune" and key in cand_map:
                pool_ids = [int(c["chunkId"]) for c in cand_map[key]["candidates"][:10]]
                pool_scores = {cid: scores[cid] for cid in pool_ids}
                pool_top = _sorted_top(pool_scores, 5)
                row["pool10Top5ChunkIds"] = pool_top
                ref = tune_runs.get(key, {})
                ref_top = [int(x) for x in ref.get("topChunkIds", [])]
                same = pool_top == ref_top
                sanity.append(
                    {
                        "itemKey": key,
                        "exactTop5Match": same,
                        "ours": pool_top,
                        "reference": ref_top,
                        "overlap": len(set(pool_top) & set(ref_top)),
                    }
                )
                # 真实池内 MaxSim 重排耗时：重算 q_vec @ d_mat.T（不含 query 编码）
                tp1 = time.perf_counter()
                for cid in pool_ids:
                    sim = q_vec @ passage_vecs[cid].T
                    _ = float(sim.max(axis=1).sum())
                pool_real_ms = round((time.perf_counter() - tp1) * 1000.0, 3)
                row["pool10MaxsimRerankMs"] = pool_real_ms
                pool10_ms_all.append(pool_real_ms)
            all_rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(
                f"[{key}] enc={enc_ms}ms search386={search_ms}ms top5={top5}",
                flush=True,
            )

    exact = sum(1 for s in sanity if s["exactTop5Match"])
    meta = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "pythonVersion": platform.python_version(),
        "onnxruntimeVersion": ort.__version__,
        "numpyVersion": np.__version__,
        "platform": platform.platform(),
        "logicalCores": __import__("os").cpu_count(),
        "threads": args.threads,
        "precomputeBatchSize": args.batch_size,
        "precomputeChunkOrder": "first-appearance in candidates.jsonl (matches scripts/benchmark_tools)",
        "model": {
            "name": "BGE-M3 ONNX int8 + colbert_linear.pt (MaxSim)",
            "modelInt8Size": (model_dir / "model_int8.onnx").stat().st_size,
            "tokenizerSize": (model_dir / "tokenizer.json").stat().st_size,
            "colbertLinearSize": colbert_pt.stat().st_size,
            "filesSha256": {
                "model_int8.onnx": _file_sha256(model_dir / "model_int8.onnx"),
                "tokenizer.json": _file_sha256(model_dir / "tokenizer.json"),
                "colbert_linear.pt": _file_sha256(colbert_pt),
            },
            "colbertWeightShape": [int(out_dim), int(in_dim)],
            "colbertWeightDtype": lin_info["weightDtype"],
            "colbertBiasIncluded": bias_vec is not None,
            "lastHiddenOutputIndex": int(out_idx),
        },
        "precomputeMs": precompute_ms,
        "precomputedChunkCount": len(chunk_ids),
        "tuneCount": len(tune),
        "holdoutCount": len(holdout),
        "sanityAgainstRunsE4": {
            "checked": len(sanity),
            "exactTop5Matches": exact,
            "details": sanity,
        },
        "timingMs": {
            "queryEncode": {
                "p50": round(_quantile(encode_ms_all, 0.5), 3),
                "p95": round(_quantile(encode_ms_all, 0.95), 3),
            },
            "searchAll386MaxSim": {
                "p50": round(_quantile(search386_ms_all, 0.5), 3),
                "p95": round(_quantile(search386_ms_all, 0.95), 3),
            },
            "queryPlusSearchAll386": {
                "tune": {
                    "p50": round(_quantile(tune_total_ms, 0.5), 3),
                    "p95": round(_quantile(tune_total_ms, 0.95), 3),
                },
                "holdout": {
                    "p50": round(_quantile(hold_total_ms, 0.5), 3),
                    "p95": round(_quantile(hold_total_ms, 0.95), 3),
                },
            },
            "pool10MaxsimRerankOnly": {
                "p50": round(_quantile(pool10_ms_all, 0.5), 3),
                "p95": round(_quantile(pool10_ms_all, 0.95), 3),
            },
        },
        "scoresFilePath": str(out_path),
        "scoresFileSha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
    }
    (out_dir / f"{args.tag}_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"DONE rows={len(all_rows)} sanityExact={exact}/{len(sanity)} "
        f"precomputeMs={precompute_ms} out={out_path}",
        flush=True,
    )
    return 0 if exact == len(sanity) else 2


if __name__ == "__main__":
    raise SystemExit(main())
