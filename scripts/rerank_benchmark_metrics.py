#!/usr/bin/env python3
"""四臂重排对比指标汇总模块（纯 Python 标准库，兼容系统 Python 3.12+）。

P50/P95 直接复用同目录 `g5a_eval_core.py` 的最近秩（nearest-rank）实现：
失败/异常/缺题/无有效耗时一律记为 +∞，升序排列后取第 ceil(q*N) 个。
当 P95 为 +∞ 时 JSON 输出 `p95Ms: null, p95IsInfinite: true`，Markdown 显示 `+∞`。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import sys
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from g5a_eval_core import compute_latency_stats, percentile_nearest_rank  # noqa: E402

EXPECTED_DATASET_SHA256 = "8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8"
EXPECTED_CANDIDATES_SHA256 = "20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6"
EXPECTED_FULL_ITEM_COUNT = 44
MAIN_ARMS: tuple[str, ...] = ("E1", "E2", "E3", "E4")
DEFAULT_EXTRA_ARMS: tuple[str, ...] = ("E4-pool20",)
TOP_K = 5
POOL20_RECALL_DECLARATION = "44/44 = 100%（固定共享候选池实测 chunk 级 Recall@20）"
LIMITATION_TEXT = (
    "本对比在统一测试机的本地 CPU 环境下横向比较重排阶段，候选池为固定前 20/10 条；"
    "绝对耗时随硬件变化，**不等同于线上 2 核服务器的端到端延迟**，选型后需在目标线上环境实测复核绝对延迟；"
    "E4 为本仓库自实现的原型 Late Interaction 打分，非官方 PLAID 索引"
)
ARM_LABELS: dict[str, str] = {
    "E1": "E1 现行线上基线（reranker-v2-m3，300字截断，512 token，微批4并发2）",
    "E2": "E2 token 预算+长度分桶（reranker-v2-m3，256 token 预算+分桶，其余对齐 E1）",
    "E3": "E3 轻量模型替换（bge-reranker-base，其余参数与 E1 完全一致）",
    "E4": "E4 Late Interaction MaxSim（BGE-M3 多向量，池前 10）",
    "E4-pool20": "E4-pool20 扩展观察（同 E4 打分，候选池全部 20 条）",
}


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            stripped = line.strip()
            if not stripped:
                continue
            obj = json.loads(stripped)
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{line_no} 非 JSON 对象")
            rows.append(obj)
    return rows


def build_chunk_doc_map(candidates_items: list[dict[str, Any]]) -> dict[int, int]:
    mapping: dict[int, int] = {}
    for item in candidates_items:
        for cand in item.get("candidates", []):
            cid = int(cand["chunkId"])
            did = int(cand["documentId"])
            prev = mapping.get(cid)
            if prev is not None and prev != did:
                raise ValueError(f"chunkId={cid} 对应多个 documentId：{prev} vs {did}")
            mapping[cid] = did
    return mapping


def is_row_success(row: dict[str, Any]) -> bool:
    if row.get("error") is not None:
        return False
    val = row.get("latencyMs")
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val) and val >= 0


def align_arm_rows(
    arm: str,
    rows: list[dict[str, Any]],
    expected_item_keys: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    expected_set = set(expected_item_keys)
    by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row.get("itemKey")
        if key not in expected_set:
            raise ValueError(f"臂 {arm} 含未知 itemKey：{key!r}（不在当前评测题目集合内）")
        if key in by_key:
            raise ValueError(f"臂 {arm} 含重复 itemKey：{key!r}")
        by_key[key] = row
    missing = [k for k in expected_item_keys if k not in by_key]
    aligned: list[dict[str, Any]] = []
    for key in expected_item_keys:
        if key in by_key:
            aligned.append(by_key[key])
        else:
            aligned.append({
                "arm": arm,
                "itemKey": key,
                "topChunkIds": [],
                "latencyMs": None,
                "error": "MISSING_ITEM",
            })
    return aligned, missing


def compute_arm_metrics(
    arm: str,
    rows: list[dict[str, Any]],
    dataset_items: list[dict[str, Any]],
    chunk_to_doc: dict[int, int],
    e1_top5_by_key: dict[str, list[int]] | None = None,
    top_k: int = TOP_K,
) -> dict[str, Any]:
    expected_keys = [str(d["itemKey"]) for d in dataset_items]
    aligned, missing = align_arm_rows(arm, rows, expected_keys)
    total = len(expected_keys)

    hit_chunk = 0
    hit_doc = 0
    rr_sum = 0.0
    overlap_sum = 0.0
    jaccard_sum = 0.0
    adapted_latency_records: list[dict[str, Any]] = []
    error_items: list[dict[str, Any]] = []

    for row, item in zip(aligned, dataset_items):
        key = str(item["itemKey"])
        raw_top = row.get("topChunkIds") or []
        top = [int(c) for c in raw_top[:top_k]] if isinstance(raw_top, list) else []
        gold_chunks = {int(c) for c in item.get("goldChunkIds", [])}
        gold_docs = {int(d) for d in item.get("goldDocIds", [])}
        if gold_chunks.intersection(top):
            hit_chunk += 1
        hit_ranks = [
            rank for rank, cid in enumerate(top, 1)
            if chunk_to_doc.get(cid) in gold_docs
        ]
        if hit_ranks:
            hit_doc += 1
            rr_sum += 1.0 / hit_ranks[0]

        if e1_top5_by_key is not None:
            e1_set = set((e1_top5_by_key.get(key) or [])[:top_k])
            cur_set = set(top)
            overlap_sum += len(e1_set & cur_set)
            union = e1_set | cur_set
            jaccard_sum += (len(e1_set & cur_set) / len(union)) if union else 1.0

        ok = is_row_success(row)
        adapted_latency_records.append({
            "status": "succeeded" if ok else "failed",
            "latencyMs": row.get("latencyMs"),
        })
        if not ok:
            error_items.append({
                "itemKey": key,
                "error": row.get("error") or ("latencyMs 缺失/非法" if row.get("latencyMs") is None else "latencyMs 非法"),
            })

    lat = compute_latency_stats(adapted_latency_records, "latencyMs")
    success_only_p50 = lat["successOnlyP50Ms"]
    success_only_p95 = lat["successOnlyP95Ms"]
    return {
        "arm": arm,
        "label": ARM_LABELS.get(arm, arm),
        "totalCount": total,
        "successCount": lat["successSampleCount"],
        "failureCount": lat["failureCount"],
        "hitAt5Chunk": round(hit_chunk * 100.0 / total, 2) if total else 0.0,
        "hitAt5ChunkHits": hit_chunk,
        "hitAt5Doc": round(hit_doc * 100.0 / total, 2) if total else 0.0,
        "hitAt5DocHits": hit_doc,
        "mrrAt5Doc": round(rr_sum / total, 6) if total else 0.0,
        "top5OverlapWithE1": round(overlap_sum / total, 4) if (total and e1_top5_by_key is not None) else None,
        "top5MeanJaccardWithE1": round(jaccard_sum / total, 4) if (total and e1_top5_by_key is not None) else None,
        "p50Ms": lat["p50Ms"],
        "p50IsInfinite": lat["p50IsInfinite"],
        "p95Ms": lat["p95Ms"],
        "p95IsInfinite": lat["p95IsInfinite"],
        "successOnlyP50Ms": success_only_p50,
        "successOnlyP95Ms": success_only_p95,
        "missingCount": len(missing),
        "missingItemKeys": missing,
        "errorItems": error_items,
    }


def _fmt_ms(value: Any, is_inf: bool = False) -> str:
    if is_inf:
        return "+∞"
    if value is None:
        return "N/A"
    return f"{float(value):.2f}"


def _fmt_pct(value: float, hits: int, total: int) -> str:
    return f"{value:.2f}% ({hits}/{total})"


def _fmt_ms_cell(value: Any, is_inf: bool = False) -> str:
    return "+∞" if is_inf else (f"{float(value):.2f}" if value is not None else "N/A")


def _metrics_table_rows(metrics: list[dict[str, Any]], include_overlap: bool = True) -> str:
    headers = ["臂", "Hit@5 Chunk", "Hit@5 Doc", "MRR@5 Doc"]
    if include_overlap:
        headers += ["与 E1 重合均值(0~5)", "与 E1 平均 Jaccard"]
    headers += ["P50(ms)", "P95(ms)", "失败/总数", "成功样本 P50(ms，仅参考)"]

    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for m in metrics:
        cells = [
            m["arm"],
            _fmt_pct(m["hitAt5Chunk"], m["hitAt5ChunkHits"], m["totalCount"]),
            _fmt_pct(m["hitAt5Doc"], m["hitAt5DocHits"], m["totalCount"]),
            f"{m['mrrAt5Doc']:.4f}",
        ]
        if include_overlap:
            cells += [
                f"{m['top5OverlapWithE1']:.4f}" if m["top5OverlapWithE1"] is not None else "N/A",
                f"{m['top5MeanJaccardWithE1']:.4f}" if m["top5MeanJaccardWithE1"] is not None else "N/A",
            ]
        cells += [
            _fmt_ms_cell(m["p50Ms"], m["p50IsInfinite"]),
            _fmt_ms_cell(m["p95Ms"], m["p95IsInfinite"]),
            f"{m['failureCount']}/{m['totalCount']}",
            _fmt_ms_cell(m["successOnlyP50Ms"]),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _default_environment() -> dict[str, Any]:
    try:
        ort_version = importlib.metadata.version("onnxruntime")
    except importlib.metadata.PackageNotFoundError:
        ort_version = "未安装/未记录"
    return {
        "cpuModel": platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER", "未知"),
        "logicalCores": os.cpu_count(),
        "system": f"{platform.system()} {platform.release()}",
        "pythonVersion": platform.python_version(),
        "onnxruntimeVersion": ort_version,
        "intraOpNumThreads": None,
        "interOpNumThreads": 1,
        "providers": ["CPUExecutionProvider"],
        "graphOptimizationLevel": "ORT_ENABLE_ALL",
        "startedAt": None,
        "finishedAt": None,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    env = summary["environment"]
    inp = summary["inputs"]
    main_metrics = summary["mainArms"]
    extra_metrics = summary["extraArms"]
    pre = summary["e4Precompute"]

    sha_ds_status = "一致 ✅" if inp["datasetSha256Match"] else "不一致 ❌"
    sha_cand_status = "一致 ✅" if inp["candidatesSha256Match"] else "不一致 ❌"

    lines = [
        "# 四臂重排本地对比报告" + ("（Smoke 子集验证，非正式全量结果）" if inp["limit"] is not None else ""),
        "",
        "> 由 `scripts/rerank_benchmark_metrics.py` 自动生成。",
        "",
        "## 1. 对比环境",
        "",
        "| 项目 | 值 |",
        "|---|---|",
        f"| CPU 型号 | {env.get('cpuModel')} |",
        f"| 逻辑核数 | {env.get('logicalCores')} |",
        f"| 操作系统 | {env.get('system')} |",
        f"| Python 版本 | {env.get('pythonVersion')} |",
        f"| ONNX Runtime 版本 | {env.get('onnxruntimeVersion')} |",
        f"| `intra_op_num_threads` | {env.get('intraOpNumThreads')} |",
        f"| `inter_op_num_threads` | {env.get('interOpNumThreads')} |",
        f"| Execution Providers | {env.get('providers')} |",
        f"| 图优化级别 | {env.get('graphOptimizationLevel')} |",
        f"| 运行开始时间 | {env.get('startedAt') or '未记录'} |",
        f"| 运行结束时间 | {env.get('finishedAt') or '未记录'} |",
        "",
        "## 2. 固定输入与候选池",
        "",
        f"- 数据集题目总数：**{inp['datasetTotalItemCount']}** 题；本次评测对齐题数：**{inp['evaluatedItemCount']}** 题"
        + (f"（`--limit {inp['limit']}` 子集 smoke 模式）" if inp["limit"] is not None else "（全量）") + "。",
        f"- 来源说明：{inp['sourceDescription']}",
        f"- `dataset.jsonl` SHA256：`{inp['datasetSha256']}`（期望 `{inp['expectedDatasetSha256']}`，断言{sha_ds_status}）",
        f"- `candidates.jsonl` SHA256：`{inp['candidatesSha256']}`（期望 `{inp['expectedCandidatesSha256']}`，断言{sha_cand_status}）",
        f"- 共享候选池 Recall@20：**{inp['poolRecallAt20']}**。",
        f"- 公平口径：主表 E1/E2/E3/E4 精排池统一取各题固定候选的前 **10** 条（`candidates[:10]`），输出 topK=**{inp['topK']}**；E4-pool20 单独观察全 20 池。",
        "",
        "## 3. 主四臂对比表（E1 / E2 / E3 / E4）",
        "",
        _metrics_table_rows(main_metrics, include_overlap=True),
        "",
        "> 注：Hit@5 Chunk / Hit@5 Doc 的分母均为全部对齐题目数（失败题计为未命中），百分比保留 2 位小数；MRR@5 Doc 为前 5 个结果中首个命中 `goldDocIds` 的名次倒数均值（未命中记 0）。",
        "",
        "## 4. 扩展观察：池大小对 Late Interaction 的影响",
        "",
    ]

    if extra_metrics:
        e4_map = {m["arm"]: m for m in main_metrics}
        obs_lines = [_metrics_table_rows(extra_metrics, include_overlap=True), ""]
        for em in extra_metrics:
            if em["arm"] == "E4-pool20" and "E4" in e4_map:
                base = e4_map["E4"]
                p50_b = f"{_fmt_ms(base['p50Ms'], base['p50IsInfinite'])}" + ("" if base["p50IsInfinite"] else " ms")
                p50_e = f"{_fmt_ms(em['p50Ms'], em['p50IsInfinite'])}" + ("" if em["p50IsInfinite"] else " ms")
                p95_b = f"{_fmt_ms(base['p95Ms'], base['p95IsInfinite'])}" + ("" if base["p95IsInfinite"] else " ms")
                p95_e = f"{_fmt_ms(em['p95Ms'], em['p95IsInfinite'])}" + ("" if em["p95IsInfinite"] else " ms")
                obs_lines.append(
                    f"- E4-pool20 vs E4：Hit@5 Chunk 从 {base['hitAt5Chunk']:.2f}% 变为 {em['hitAt5Chunk']:.2f}%，"
                    f"P50 从 {p50_b} 变为 {p50_e}，P95 从 {p95_b} 变为 {p95_e}。"
                )
        lines.extend(obs_lines)
    else:
        lines.extend(["未提供 `E4-pool20` 运行结果（`runs-E4-pool20.jsonl` 不存在或未运行）。", ""])

    lines.extend([
        "## 5. E4 离线预计算耗时记录",
        "",
        f"- 预计算总耗时：**{pre.get('precomputeMsText', '未记录')}**（不计入在线查询延迟）。",
        f"- 预编码知识块数（全部候选去重后的 chunk 数）：**{pre.get('passageCount', '未记录')}**；token 向量形状：每块 `(num_tokens, {pre.get('vectorDim', '未记录')})`，float32，已逐 token L2 归一化。",
        f"- ColBERT 投影矩阵 `W` 形状：`{pre.get('colbertWeightShape', '未记录')}`，存储精度 `{pre.get('storageDtype', '未记录')}`，含 bias 偏置：`{pre.get('biasIncluded', '未记录')}`（`colbert_linear.pt` 纯标准库 zip + 受限 Unpickler 解析 `data.pkl` 真实形状）。",
        "",
        "## 6. 指标与统计口径说明",
        "",
        "- **P50/P95 口径**：直接复用 `scripts/g5a_eval_core.py` 的最近秩算法，升序取第 `ceil(q*N)` 个（N 为对齐题目总数）；失败（`error != null`）、`latencyMs is None`、缺题一律记为 `+∞` 参与排序。P95 为 `+∞` 时 JSON 写 `p95Ms: null, p95IsInfinite: true`，上表显示 `+∞`。",
        "- **successOnlyP50Ms / successOnlyP95Ms**：仅统计成功样本的分位数，**仅成功样本参考，不作主判据**。",
        "- **top5OverlapWithE1**：逐题计算 `|Top5(当前臂) ∩ Top5(E1)|` 后对所有对齐题目取算术平均（范围 0~5，重合个数均值）；同时报告平均 Jaccard `mean(|∩| / |∪|)`。",
        "- **缺题/重复/未知 itemKey 处理**：未知 itemKey 或同一臂内重复 itemKey 视为文件损坏直接抛 `ValueError`；缺题（某期望 itemKey 在 `runs-<ARM>.jsonl` 无行，或臂子进程超时被杀导致部分题未产出）补齐为失败行（`error=\"MISSING_ITEM\"`、`latencyMs=None`），计入 `failureCount` 并参与 `+∞` P95。",
        "",
        "## 7. 各臂子进程状态与异常明细",
        "",
        "| 臂 | 子进程/汇总状态 | 返回码 | 超时杀死 | 子进程耗时(s) | 预计算耗时(ms) | 缺失题数 |",
        "|---|---|---|---|---|---|---|",
    ])
    for arm in summary["allArms"]:
        st = summary["armStatus"].get(arm, {})
        lines.append(
            f"| {arm} | {st.get('armStatus', '未记录')} | {st.get('returnCode', 'N/A')} "
            f"| {st.get('timedOut', False)} | {st.get('durationSeconds', 'N/A')} "
            f"| {st.get('precomputeMs', 'N/A')} | {st.get('missingCount', 0)} |"
        )
    lines.append("")
    has_errors = False
    for m in main_metrics + extra_metrics:
        if m["errorItems"]:
            has_errors = True
            preview = ", ".join(f"{e['itemKey']}({str(e['error'])[:80]})" for e in m["errorItems"][:8])
            more = f" 等共 {len(m['errorItems'])} 条" if len(m["errorItems"]) > 8 else ""
            lines.append(f"- **{m['arm']}** 失败/异常题：{preview}{more}")
    if not has_errors:
        lines.append("- 本次汇总无失败题记录（若子进程整体失败，请同时核对上方状态列与 `runs-*.jsonl` 行数）。")

    lines.extend([
        "",
        "## 8. 局限性说明",
        "",
        LIMITATION_TEXT + "。",
        "",
    ])
    return "\n".join(lines)


def summarize_benchmark(
    runs_dir: Path | str,
    dataset_path: Path | str,
    candidates_path: Path | str,
    limit: int | None = None,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    runs_dir = Path(runs_dir)
    dataset_path = Path(dataset_path)
    candidates_path = Path(candidates_path)
    out_dir = Path(output_dir) if output_dir is not None else runs_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    all_dataset = load_jsonl(dataset_path)
    all_candidates = load_jsonl(candidates_path)
    dataset_items = all_dataset[:limit] if limit is not None else all_dataset
    chunk_to_doc = build_chunk_doc_map(all_candidates)

    ds_sha = sha256_file(dataset_path)
    cand_sha = sha256_file(candidates_path)

    available_arms: set[str] = set()
    for p in runs_dir.glob("runs-*.jsonl"):
        name = p.name[len("runs-"):-len(".jsonl")]
        if name:
            available_arms.add(name)

    main_arm_names = list(MAIN_ARMS)
    extra_arm_names = list(dict.fromkeys(
        a for a in (list(DEFAULT_EXTRA_ARMS) + sorted(available_arms)) if a not in MAIN_ARMS
    ))

    all_arm_names = main_arm_names + extra_arm_names
    rows_by_arm: dict[str, list[dict[str, Any]]] = {}
    meta_by_arm: dict[str, dict[str, Any]] = {}
    for arm in all_arm_names:
        fpath = runs_dir / f"runs-{arm}.jsonl"
        rows_by_arm[arm] = load_jsonl(fpath) if fpath.exists() else []
        mpath = runs_dir / f"meta-{arm}.json"
        if mpath.exists():
            meta_by_arm[arm] = json.loads(mpath.read_text(encoding="utf-8"))

    e1_raw = rows_by_arm.get("E1", [])
    e1_by_key = {r.get("itemKey"): (r.get("topChunkIds") or []) for r in e1_raw}
    has_e1 = bool(e1_by_key)

    main_metrics = [
        compute_arm_metrics(arm, rows_by_arm[arm], dataset_items, chunk_to_doc, e1_by_key if has_e1 else None)
        for arm in main_arm_names
    ]
    extra_metrics = [
        compute_arm_metrics(arm, rows_by_arm[arm], dataset_items, chunk_to_doc, e1_by_key if has_e1 else None)
        for arm in extra_arm_names
    ]

    arm_status: dict[str, dict[str, Any]] = {}
    metric_by_arm = {m["arm"]: m for m in main_metrics + extra_metrics}
    for arm in all_arm_names:
        meta = meta_by_arm.get(arm, {})
        fpath = runs_dir / f"runs-{arm}.jsonl"
        if not fpath.exists():
            st_label = "缺失运行文件（全题按失败计入）"
        else:
            st_label = meta.get("armStatus", "已完成（无额外元数据）")
        arm_status[arm] = {
            "armStatus": st_label,
            "returnCode": meta.get("returnCode", "N/A"),
            "timedOut": meta.get("timedOut", False),
            "durationSeconds": meta.get("durationSeconds", "N/A"),
            "precomputeMs": meta.get("precomputeMs"),
            "missingCount": metric_by_arm[arm]["missingCount"],
        }

    env: dict[str, Any] | None = None
    for arm in all_arm_names:
        cand_env = meta_by_arm.get(arm, {}).get("environment")
        if isinstance(cand_env, dict) and cand_env:
            env = dict(cand_env)
            break
    if env is None:
        env = _default_environment()
    else:
        for k, v in _default_environment().items():
            env.setdefault(k, v)

    started_vals = [
        meta_by_arm[a]["environment"]["startedAt"]
        for a in all_arm_names
        if isinstance(meta_by_arm.get(a, {}).get("environment"), dict) and meta_by_arm[a]["environment"].get("startedAt")
    ]
    finished_vals = [
        meta_by_arm[a]["environment"]["finishedAt"]
        for a in all_arm_names
        if isinstance(meta_by_arm.get(a, {}).get("environment"), dict) and meta_by_arm[a]["environment"].get("finishedAt")
    ]
    if started_vals:
        env["startedAt"] = min(started_vals)
    if finished_vals:
        env["finishedAt"] = max(finished_vals)

    e4_meta = meta_by_arm.get("E4", {})
    pre_ms = e4_meta.get("precomputeMs")
    precompute = {
        "precomputeMs": pre_ms,
        "precomputeMsText": f"{float(pre_ms):.2f} ms（{float(pre_ms)/1000.0:.3f} s）" if isinstance(pre_ms, (int, float)) else "未记录",
        "passageCount": e4_meta.get("precomputedChunkCount", "未记录"),
        "vectorDim": e4_meta.get("colbertVectorDim", "未记录"),
        "colbertWeightShape": e4_meta.get("colbertWeightShape", "未记录"),
        "storageDtype": e4_meta.get("colbertStorageDtype", "未记录"),
        "biasIncluded": e4_meta.get("colbertBiasIncluded", "未记录"),
    }

    summary = {
        "schemaVersion": 1,
        "environment": env,
        "inputs": {
            "datasetTotalItemCount": len(all_dataset),
            "evaluatedItemCount": len(dataset_items),
            "limit": limit,
            "sourceDescription": (
                "基于生产已发布的公开制度块由 DeepSeek 改写生成并机械校验 answerFacts 逐字出现在来源块中"
                "（与 80 道封存盲题完全无关）；候选为生产真实向量+全文+RRF 混合检索只读事务产出的固定前 20 候选。"
            ),
            "datasetSha256": ds_sha,
            "expectedDatasetSha256": EXPECTED_DATASET_SHA256,
            "datasetSha256Match": ds_sha == EXPECTED_DATASET_SHA256,
            "candidatesSha256": cand_sha,
            "expectedCandidatesSha256": EXPECTED_CANDIDATES_SHA256,
            "candidatesSha256Match": cand_sha == EXPECTED_CANDIDATES_SHA256,
            "poolRecallAt20": POOL20_RECALL_DECLARATION,
            "mainPoolSize": 10,
            "extensionPoolSize": 20,
            "topK": TOP_K,
        },
        "allArms": all_arm_names,
        "mainArms": main_metrics,
        "extraArms": extra_metrics,
        "armStatus": arm_status,
        "e4Precompute": precompute,
        "limitation": LIMITATION_TEXT,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "summary.md").write_text(render_markdown(summary), encoding="utf-8")
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    repo_root = Path(__file__).resolve().parents[1]
    default_input_dir = repo_root / "docs" / "rerank-benchmark-inputs"
    p = argparse.ArgumentParser(description="汇总四臂重排对比结果（纯标准库）")
    p.add_argument("--runs-dir", required=True, help="存放 runs-<ARM>.jsonl 与 meta-<ARM>.json 的目录")
    p.add_argument("--dataset", default=str(default_input_dir / "dataset.jsonl"))
    p.add_argument("--candidates", default=str(default_input_dir / "candidates.jsonl"))
    p.add_argument("--limit", type=int, default=None, help="仅对齐前 N 题（用于 --limit smoke 测试）")
    p.add_argument("--output-dir", default=None, help="summary.json / summary.md 输出目录（默认 runs-dir）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    summary = summarize_benchmark(
        args.runs_dir,
        args.dataset,
        args.candidates,
        limit=args.limit,
        output_dir=args.output_dir,
    )
    out_dir = Path(args.output_dir) if args.output_dir else Path(args.runs_dir)
    print(f"已生成 {out_dir / 'summary.json'} 与 {out_dir / 'summary.md'}")
    for m in summary["mainArms"] + summary["extraArms"]:
        print(
            f"{m['arm']}: Hit@5Chunk={m['hitAt5Chunk']}% Hit@5Doc={m['hitAt5Doc']}% "
            f"MRR@5Doc={m['mrrAt5Doc']} P50={_fmt_ms(m['p50Ms'], m['p50IsInfinite'])} "
            f"P95={_fmt_ms(m['p95Ms'], m['p95IsInfinite'])} 失败={m['failureCount']}/{m['totalCount']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
