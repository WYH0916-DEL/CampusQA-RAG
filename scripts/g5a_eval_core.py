#!/usr/bin/env python3
"""G5-A 离线 A～F 指标、盲测技术锁、盲评统计与 Markdown 报告核心模块。

纯 Python 标准库实现（兼容系统 Python 3.12+），不依赖第三方包、网络或数据库。
本模块绝不读取盲题封存库本身；所有输入均为调用方显式传入的文件/目录与字典。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
ARM_ORDER: tuple[str, ...] = ("A", "B", "C", "D", "E", "F")
VERDICTS: tuple[str, ...] = ("correct", "partial", "incorrect", "ungrounded")
OUTCOMES: tuple[str, ...] = ("answered", "partial", "clarify", "refused", "unsupported")
ANONYMOUS_GROUP_PREFIX = "Group-"
NOT_MEASURED = "未执行/未提供实测数据"
NA_NO_RETRIEVAL = "N/A（无检索基线）"
LOCKED = "locked"

_ARM_SPECS: dict[str, dict[str, Any]] = {
    "A": {
        "label": "A 组 · 仅模型直答（离线归档）",
        "baselineDescription": "仅 DeepSeek 直接生成，不提供检索资料（只允许离线运行）",
        "comparisonFocus": "无检索基线；无检索指标标不适用",
        "offlineOnly": True,
        "retrievalEnabled": False,
        "retrievalMetricsApplicable": False,
        "recallRoutes": [],
        "fulltextCandidateLimit": None,
        "vectorCandidateLimit": None,
        "similarityThreshold": None,
        "fusionMethod": None,
        "rrfK": None,
        "fusionLimit": None,
        "rerankExecuted": False,
        "rerankThreshold": None,
        "evidenceTopK": 0,
        "verifySentences": False,
        "refusalPolicy": "direct_no_evidence",
    },
    "B": {
        "label": "B 组 · 仅全文检索",
        "baselineDescription": "仅全文路：候选最多 50，按相关性取前 5 入模",
        "comparisonFocus": "纯关键词/全文基线；B 的前 20 取单路名次并注明",
        "offlineOnly": False,
        "retrievalEnabled": True,
        "retrievalMetricsApplicable": True,
        "recallRoutes": ["fulltext"],
        "fulltextCandidateLimit": 50,
        "vectorCandidateLimit": None,
        "similarityThreshold": None,
        "fusionMethod": None,
        "rrfK": None,
        "fusionLimit": None,
        "rerankExecuted": False,
        "rerankThreshold": None,
        "evidenceTopK": 5,
        "verifySentences": False,
        "refusalPolicy": "empty_evidence_only",
    },
    "C": {
        "label": "C 组 · 仅向量检索",
        "baselineDescription": "仅向量路：BGE-M3 最多 50 候选且余弦分 ≥0.45，取前 5 入模（不强凑）",
        "comparisonFocus": "纯语义检索基线；C 的前 20 取单路名次并注明",
        "offlineOnly": False,
        "retrievalEnabled": True,
        "retrievalMetricsApplicable": True,
        "recallRoutes": ["vector"],
        "fulltextCandidateLimit": None,
        "vectorCandidateLimit": 50,
        "similarityThreshold": 0.45,
        "fusionMethod": None,
        "rrfK": None,
        "fusionLimit": None,
        "rerankExecuted": False,
        "rerankThreshold": None,
        "evidenceTopK": 5,
        "verifySentences": False,
        "refusalPolicy": "empty_evidence_only",
    },
    "D": {
        "label": "D 组 · 混合检索不重排",
        "baselineDescription": "两路各 ≤50 → RRF（k=60）前 20 → 取前 5 入模（不重排）",
        "comparisonFocus": "混合检索与融合增益",
        "offlineOnly": False,
        "retrievalEnabled": True,
        "retrievalMetricsApplicable": True,
        "recallRoutes": ["vector", "fulltext"],
        "fulltextCandidateLimit": 50,
        "vectorCandidateLimit": 50,
        "similarityThreshold": 0.45,
        "fusionMethod": "RRF",
        "rrfK": 60,
        "fusionLimit": 20,
        "rerankExecuted": False,
        "rerankThreshold": None,
        "evidenceTopK": 5,
        "verifySentences": False,
        "refusalPolicy": "empty_evidence_only",
    },
    "E": {
        "label": "E 组 · 混合检索加重排",
        "baselineDescription": "两路 → RRF 前 20 → 重排按 0.35 过滤并最多取 5 入模",
        "comparisonFocus": "重排增益",
        "offlineOnly": False,
        "retrievalEnabled": True,
        "retrievalMetricsApplicable": True,
        "recallRoutes": ["vector", "fulltext"],
        "fulltextCandidateLimit": 50,
        "vectorCandidateLimit": 50,
        "similarityThreshold": 0.45,
        "fusionMethod": "RRF",
        "rrfK": 60,
        "fusionLimit": 20,
        "rerankExecuted": True,
        "rerankThreshold": 0.35,
        "evidenceTopK": 5,
        "verifySentences": False,
        "refusalPolicy": "empty_evidence_only",
    },
    "F": {
        "label": "F 组 · 完整主链方案",
        "baselineDescription": "E + 服务端句级证据校验、拒答策略与引用快照（完整目标主链）",
        "comparisonFocus": "完整安全链路与端到端效果；F 的 80 题作为离线通过判定的主口径",
        "offlineOnly": False,
        "retrievalEnabled": True,
        "retrievalMetricsApplicable": True,
        "recallRoutes": ["vector", "fulltext"],
        "fulltextCandidateLimit": 50,
        "vectorCandidateLimit": 50,
        "similarityThreshold": 0.45,
        "fusionMethod": "RRF",
        "rrfK": 60,
        "fusionLimit": 20,
        "rerankExecuted": True,
        "rerankThreshold": 0.35,
        "evidenceTopK": 5,
        "verifySentences": True,
        "refusalPolicy": "full",
    },
}

_COMMON_ARM_FLAGS: dict[str, bool] = {
    "faqDirectEnabled": False,
    "faqShortcutEnabled": False,
    "answerCacheEnabled": False,
    "sharedCacheEnabled": False,
    "recommendationEnabled": False,
}

ARM_CONFIGS: dict[str, dict[str, Any]] = {
    code: {**spec, **_COMMON_ARM_FLAGS, "rankKind": (
        "not_applicable" if code == "A"
        else "single_fulltext" if code == "B"
        else "single_vector" if code == "C"
        else "fusion_rrf"
    )}
    for code, spec in _ARM_SPECS.items()
}

# 基线 5.8 验收目标（规范阈值，不是实测值）
BASELINE_TARGETS: dict[str, str] = {
    "hitAt5": "≥85% 且至少 58/68（F 主口径）",
    "hitAt20": "≥92% 且至少 63/68（诊断项）",
    "correctRate": "≥85% 且至少 58/68（有答案 68 题）",
    "wrongRefusalRate": "≤10% 且最多 6/68（有答案 68 题）",
    "noAnswerRefusalRate": "≥85% 且至少 11/12（无答案 12 题）",
    "manualCitationAccuracy": "≥90% 且零引用不可判通过（人工全量核验引用对）",
    "firstSentenceP95": "≤8 秒（PT01/PT02：在线 5 会话×20 首句、10 预热、关 FAQ、禁缓存）",
}

SEALED_ALLOWED_ITEM_KEYS = frozenset({
    "itemkey", "itemid", "question", "fixedturns", "history",
    "context", "asof", "topicid", "identitymode", "baseframe",
})


class BlindIsolationError(ValueError):
    """盲测封存隔离或解封规则被违反。"""


def _norm_key(key: Any) -> str:
    return "".join(ch for ch in str(key).lower() if ch.isalnum())


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def compute_config_hash(config: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(config)).hexdigest()


def compute_run_fingerprint(
    *,
    arm_configs: Mapping[str, Any],
    model_name: str | None,
    prompt_version: str | None,
    corpus_snapshot_id: str | None,
    embedding_model_id: str | None = None,
    freeze_hash: str | None = None,
) -> str:
    payload = {
        "armConfigs": {k: arm_configs[k] for k in sorted(arm_configs)},
        "modelName": model_name,
        "promptVersion": prompt_version,
        "corpusSnapshotId": corpus_snapshot_id,
        "embeddingModelId": embedding_model_id,
        "freezeHash": freeze_hash,
    }
    return compute_config_hash(payload)


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# 输入读取与盲测封存锁
# ---------------------------------------------------------------------------

def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    out: list[dict[str, Any]] = []
    with p.open("r", encoding="utf-8-sig") as f:
        for lineno, line in enumerate(f, 1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{p} 第 {lineno} 行不是合法 JSON：{exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{p} 第 {lineno} 行必须是 JSON 对象")
            out.append(row)
    return out


def load_items_source(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    if p.is_dir():
        items: list[dict[str, Any]] = []
        files = sorted(list(p.glob("*.jsonl")) + list(p.glob("*.json")))
        for f in files:
            items.extend(load_items_source(f))
        return items
    if p.suffix.lower() == ".jsonl":
        return load_jsonl(p)
    with p.open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict) and isinstance(data.get("items"), list):
        rows = data["items"]
    else:
        raise ValueError(f"{p} 必须是 JSON 数组、含 items 数组的对象或 JSONL 文件")
    if not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{p} 题目记录必须为 JSON 对象")
    return rows


def validate_sealed_items(items: Sequence[Mapping[str, Any]]) -> None:
    """严格白名单校验盲题题面：拒绝一切 gold_* 与答案/要点类字段。"""
    seen_keys: set[str] = set()
    for idx, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            raise BlindIsolationError(f"盲题第 {idx} 条不是 JSON 对象")
        offending = [
            str(k) for k in item.keys() if _norm_key(k) not in SEALED_ALLOWED_ITEM_KEYS
        ]
        gold_like = [k for k in offending if _norm_key(k).startswith("gold")]
        if gold_like:
            raise BlindIsolationError(
                f"盲测封存模式拒绝含金标字段的题目（第 {idx} 条含 {gold_like}），"
                "疑似金标混入调参输入，已中止"
            )
        if offending:
            raise BlindIsolationError(
                f"盲测封存模式第 {idx} 条只允许题面与固定上下文白名单字段，"
                f"发现不允许字段 {offending}"
            )
        item_key = item.get("itemKey") or item.get("item_id") or item.get("itemId")
        question = item.get("question")
        if not isinstance(item_key, str) or not item_key.strip():
            raise BlindIsolationError(f"盲题第 {idx} 条缺少非空 itemKey")
        if item_key in seen_keys:
            raise BlindIsolationError(f"盲题 itemKey 重复：{item_key}")
        seen_keys.add(item_key)
        if not isinstance(question, str) or not question.strip():
            raise BlindIsolationError(f"盲题 {item_key} 的 question 为空或不是字符串")


def load_sealed_items(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    if p.is_dir():
        for f in sorted(p.iterdir()):
            if f.is_file() and (
                "gold" in f.name.lower() or "金标" in f.name or "答案" in f.name
            ):
                raise BlindIsolationError(
                    f"盲测输入目录中存在疑似金标文件 {f.name}，已拒绝读取并中止"
                )
    items = load_items_source(p)
    validate_sealed_items(items)
    return items


# ---------------------------------------------------------------------------
# P50/P95（失败/取消/无有效耗时记 +∞，升序取第 ceil(p*N) 个）
# ---------------------------------------------------------------------------

def percentile_nearest_rank(sorted_values: Sequence[float], q: float) -> float | None:
    if not sorted_values:
        return None
    n = len(sorted_values)
    rank = max(1, min(n, math.ceil(q * n)))
    return float(sorted_values[rank - 1])


def is_success_run(record: Mapping[str, Any]) -> bool:
    status = record.get("status")
    if status in ("failed", "cancelled"):
        return False
    if status == "succeeded":
        return True
    return record.get("success") is True


def compute_latency_stats(
    records: Sequence[Mapping[str, Any]], latency_field: str = "latencyMs"
) -> dict[str, Any]:
    finite: list[float] = []
    failure_count = 0
    for r in records:
        val: Any = r.get(latency_field)
        if val is None and latency_field == "latencyMs":
            sm = r.get("stageMetrics") or r.get("stage_metrics") or {}
            if isinstance(sm, Mapping):
                val = sm.get("latencyMs")
        ok = is_success_run(r)
        if ok and isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
            finite.append(float(val))
        else:
            failure_count += 1
    finite.sort()
    n = len(finite) + failure_count
    if n == 0:
        return {
            "latencyField": latency_field,
            "sampleCount": 0,
            "successSampleCount": 0,
            "failureCount": 0,
            "failureRate": None,
            "p50Ms": None,
            "p50IsInfinite": False,
            "p95Ms": None,
            "p95IsInfinite": False,
            "successOnlyP50Ms": None,
            "successOnlyP95Ms": None,
            "rule": "无样本；非空样本失败/取消/缺失耗时记 +∞，升序第 ceil(q*N) 个",
        }
    p50 = percentile_nearest_rank([*finite, *([math.inf] * failure_count)], 0.50)
    p95 = percentile_nearest_rank([*finite, *([math.inf] * failure_count)], 0.95)
    p50_inf = p50 is not None and math.isinf(p50)
    p95_inf = p95 is not None and math.isinf(p95)
    return {
        "latencyField": latency_field,
        "sampleCount": n,
        "successSampleCount": len(finite),
        "failureCount": failure_count,
        "failureRate": (failure_count / n) if n else None,
        "p50Ms": None if p50_inf else _clean_number(p50),
        "p50IsInfinite": p50_inf,
        "p95Ms": None if p95_inf else _clean_number(p95),
        "p95IsInfinite": p95_inf,
        "successOnlyP50Ms": _clean_number(
            percentile_nearest_rank(finite, 0.50) or 0.0
        ) if finite else None,
        "successOnlyP95Ms": _clean_number(
            percentile_nearest_rank(finite, 0.95) or 0.0
        ) if finite else None,
        "rule": "失败/取消/缺失耗时记 +∞；升序第 ceil(q*N) 个；successOnly* 仅参考不入主口径",
    }


def _clean_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(float(value), 6)


# ---------------------------------------------------------------------------
# 金标与 Hit@K / 引用金标指标
# ---------------------------------------------------------------------------

def normalize_gold_item(row: Mapping[str, Any]) -> dict[str, Any]:
    item_key = (
        row.get("itemKey") or row.get("item_key") or row.get("itemId") or row.get("id")
    )
    if item_key is None or not str(item_key).strip():
        raise ValueError("金标记录缺少 itemKey")
    groups_raw = row.get("goldEvidenceGroups") or row.get("gold_evidence_groups")
    chunk_groups: list[list[str]] = []
    if isinstance(groups_raw, list) and groups_raw:
        for g in groups_raw:
            if isinstance(g, Mapping):
                ids = g.get("chunkIds") or g.get("chunk_ids") or []
            else:
                ids = g if isinstance(g, (list, tuple)) else [g]
            cleaned = [str(x) for x in ids if x is not None and str(x).strip()]
            if cleaned:
                chunk_groups.append(sorted(set(cleaned)))
    if not chunk_groups:
        flat_chunks = row.get("goldChunkIds") or row.get("gold_chunk_ids") or []
        chunk_groups = [[str(c)] for c in flat_chunks if c is not None and str(c).strip()]

    doc_groups_raw = row.get("goldDocEvidenceGroups") or row.get("gold_doc_evidence_groups")
    doc_groups: list[list[str]] = []
    if isinstance(doc_groups_raw, list) and doc_groups_raw:
        for g in doc_groups_raw:
            ids = g if isinstance(g, (list, tuple)) else [g]
            cleaned = [str(x) for x in ids if x is not None and str(x).strip()]
            if cleaned:
                doc_groups.append(sorted(set(cleaned)))
    if not doc_groups:
        flat_docs = row.get("goldDocIds") or row.get("gold_doc_ids") or []
        doc_groups = [[str(d)] for d in flat_docs if d is not None and str(d).strip()]

    qtype = row.get("questionType") or row.get("question_type") or row.get("category") or row.get("kind")
    no_answer = (
        row.get("answerable") is False
        or row.get("isNoAnswer") is True
        or row.get("is_no_answer") is True
        or row.get("noAnswer") is True
        or (isinstance(qtype, str) and qtype.lower() in ("no_answer", "unanswerable", "无答案"))
    )
    return {
        "itemKey": str(item_key),
        "answerable": not no_answer,
        "chunkGroups": chunk_groups,
        "docGroups": doc_groups,
        "chunkGoldSet": {c for g in chunk_groups for c in g},
        "docGoldSet": {d for g in doc_groups for d in g},
        "hasEvidenceGold": bool(chunk_groups or doc_groups),
    }


def load_gold_file(path: Path | str) -> dict[str, dict[str, Any]]:
    rows = load_items_source(path)
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        norm = normalize_gold_item(r)
        if norm["itemKey"] in out:
            raise ValueError(f"金标 itemKey 重复：{norm['itemKey']}")
        out[norm["itemKey"]] = norm
    return out


def extract_input_candidates(run: Mapping[str, Any]) -> list[dict[str, str | None]]:
    explicit = run.get("inputEvidence") or run.get("input_evidence")
    if isinstance(explicit, list):
        return [_candidate_ids(x) for x in explicit]
    ids = run.get("inputEvidenceChunkIds") or run.get("input_evidence_chunk_ids")
    if isinstance(ids, list):
        doc_ids = run.get("inputEvidenceDocIds") or run.get("input_evidence_doc_ids") or []
        return [
            {
                "chunkId": str(c) if c is not None else None,
                "documentId": str(doc_ids[i]) if i < len(doc_ids) and doc_ids[i] is not None else None,
            }
            for i, c in enumerate(ids)
        ]
    cs = run.get("citationsSnapshot") or run.get("citations_snapshot") or {}
    cands = cs.get("candidates") if isinstance(cs, Mapping) else None
    if isinstance(cands, list):
        kept = [c for c in cands if isinstance(c, Mapping) and c.get("kept")]
        kept.sort(key=lambda c: (c.get("inputRank") or c.get("rank") or 10**6))
        return [_candidate_ids(c) for c in kept]
    return []


def extract_pool_candidates(run: Mapping[str, Any]) -> list[dict[str, Any]]:
    pool = run.get("poolCandidates") or run.get("pool_candidates")
    if isinstance(pool, list):
        return [dict(c) for c in pool if isinstance(c, Mapping)]
    cs = run.get("citationsSnapshot") or run.get("citations_snapshot") or {}
    cands = cs.get("candidates") if isinstance(cs, Mapping) else None
    if isinstance(cands, list):
        valid = [dict(c) for c in cands if isinstance(c, Mapping)]
        valid.sort(key=lambda c: (c.get("rank") or 10**6))
        return valid[:20]
    ids = run.get("poolChunkIds") or run.get("pool_chunk_ids")
    if isinstance(ids, list):
        return [{"chunkId": str(x), "documentId": None, "rank": i} for i, x in enumerate(ids[:20], 1)]
    return []


def _candidate_ids(c: Any) -> dict[str, str | None]:
    if isinstance(c, Mapping):
        cid = c.get("chunkId") or c.get("chunk_id") or c.get("id")
        did = c.get("documentId") or c.get("document_id")
        return {
            "chunkId": str(cid) if cid is not None else None,
            "documentId": str(did) if did is not None else None,
        }
    return {"chunkId": str(c), "documentId": None}


def extract_citations(run: Mapping[str, Any]) -> list[dict[str, str | None]]:
    cs = run.get("citationsSnapshot") or run.get("citations_snapshot") or {}
    raw = run.get("citations")
    if raw is None and isinstance(cs, Mapping):
        raw = cs.get("citations")
    if not isinstance(raw, list):
        return []
    return [_candidate_ids(c) for c in raw]


def _group_hit_count(
    candidates: Sequence[Mapping[str, Any]], gold: Mapping[str, Any]
) -> tuple[int, int]:
    chunk_groups = gold["chunkGroups"]
    doc_groups = gold["docGroups"]
    total_groups = len(chunk_groups) if chunk_groups else len(doc_groups)
    hit_groups = 0
    for g in (chunk_groups or doc_groups):
        target = set(g)
        matched = False
        for c in candidates:
            if chunk_groups:
                if c.get("chunkId") in target:
                    matched = True
                    break
            else:
                if c.get("documentId") in target:
                    matched = True
                    break
        if matched:
            hit_groups += 1
    return hit_groups, total_groups


def compute_gold_metrics_for_group(
    item_runs: Mapping[str, Mapping[str, Any] | None],
    gold_by_key: Mapping[str, Mapping[str, Any]] | None,
    *,
    is_arm_a: bool,
    include_citations: bool = True,
) -> dict[str, Any]:
    if is_arm_a:
        return {
            "goldStatus": "not_applicable",
            "hitAt5": None,
            "hitAt5Label": NA_NO_RETRIEVAL,
            "hitAt5Numerator": None,
            "hitAt5Denominator": None,
            "hitAt20": None,
            "hitAt20Label": NA_NO_RETRIEVAL,
            "hitAt20Numerator": None,
            "hitAt20Denominator": None,
            "evidenceRecallAt5": None,
            "fullEvidenceHitRateAt5": None,
            "citationGoldHitRate": None,
            "citationSourcePrecision": None,
            "zeroCitationItemCount": None,
        }
    if gold_by_key is None:
        return _empty_gold_metrics(LOCKED)

    answerable_golds = [
        g for g in gold_by_key.values() if g["answerable"] and g["hasEvidenceGold"]
    ]
    denom = len(answerable_golds)
    hit5 = 0
    hit20 = 0
    recall5_sum = 0.0
    full5 = 0
    cite_gold_hit = 0
    cited_pairs_total = 0
    cited_pairs_hit = 0
    zero_cit_items = 0

    for gold in answerable_golds:
        item_key = gold["itemKey"]
        run = item_runs.get(item_key)
        if run is None or not is_success_run(run):
            continue
        input_cands = extract_input_candidates(run)[:5]
        g5, t5 = _group_hit_count(input_cands, gold)
        if g5 > 0:
            hit5 += 1
        if t5 > 0:
            recall5_sum += g5 / t5
            if g5 == t5:
                full5 += 1
        pool_cands = extract_pool_candidates(run)[:20]
        g20, _ = _group_hit_count(pool_cands, gold)
        if g20 > 0:
            hit20 += 1
        cits = extract_citations(run)
        if not cits:
            zero_cit_items += 1
        else:
            matched_any = any(
                (c["chunkId"] in gold["chunkGoldSet"])
                or (c["documentId"] and c["documentId"] in gold["docGoldSet"])
                for c in cits
            )
            if matched_any:
                cite_gold_hit += 1
            for c in cits:
                cited_pairs_total += 1
                if (c["chunkId"] in gold["chunkGoldSet"]) or (
                    c["documentId"] and c["documentId"] in gold["docGoldSet"]
                ):
                    cited_pairs_hit += 1

    if denom == 0:
        return {
            "goldStatus": "unlocked_no_answerable_evidence_items",
            "hitAt5": None,
            "hitAt5Label": NOT_MEASURED,
            "hitAt5Numerator": 0,
            "hitAt5Denominator": 0,
            "hitAt20": None,
            "hitAt20Label": NOT_MEASURED,
            "hitAt20Numerator": 0,
            "hitAt20Denominator": 0,
            "evidenceRecallAt5": None,
            "fullEvidenceHitRateAt5": None,
            "citationGoldHitRate": None if not include_citations else None,
            "citationSourcePrecision": None,
            "zeroCitationItemCount": 0,
        }

    return {
        "goldStatus": "unlocked",
        "hitAt5": hit5 / denom,
        "hitAt5Label": "ok",
        "hitAt5Numerator": hit5,
        "hitAt5Denominator": denom,
        "hitAt20": hit20 / denom,
        "hitAt20Label": "ok",
        "hitAt20Numerator": hit20,
        "hitAt20Denominator": denom,
        "evidenceRecallAt5": recall5_sum / denom,
        "fullEvidenceHitRateAt5": full5 / denom,
        "citationGoldHitRate": (cite_gold_hit / denom) if include_citations else None,
        "citationSourcePrecision": (
            (cited_pairs_hit / cited_pairs_total) if cited_pairs_total > 0 else None
        ),
        "zeroCitationItemCount": zero_cit_items,
    }


def _empty_gold_metrics(status: str) -> dict[str, Any]:
    return {
        "goldStatus": status,
        "hitAt5": None,
        "hitAt5Label": LOCKED if status == LOCKED else NOT_MEASURED,
        "hitAt5Numerator": None,
        "hitAt5Denominator": None,
        "hitAt20": None,
        "hitAt20Label": LOCKED if status == LOCKED else NOT_MEASURED,
        "hitAt20Numerator": None,
        "hitAt20Denominator": None,
        "evidenceRecallAt5": None,
        "fullEvidenceHitRateAt5": None,
        "citationGoldHitRate": None,
        "citationSourcePrecision": None,
        "zeroCitationItemCount": None,
    }


# ---------------------------------------------------------------------------
# 分组汇总
# ---------------------------------------------------------------------------

def _token_usage(record: Mapping[str, Any]) -> Mapping[str, Any]:
    usage = record.get("usage")
    if isinstance(usage, Mapping):
        return usage
    sm = record.get("stageMetrics") or record.get("stage_metrics") or {}
    if isinstance(sm, Mapping) and isinstance(sm.get("usage"), Mapping):
        return sm["usage"]
    return {}


def _cost_amount(record: Mapping[str, Any]) -> float | None:
    val = record.get("costAmount")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    sm = record.get("stageMetrics") or record.get("stage_metrics") or {}
    cost = sm.get("cost") if isinstance(sm, Mapping) else None
    if isinstance(cost, Mapping) and isinstance(cost.get("amount"), (int, float)):
        return float(cost["amount"])
    return None


def _numeric_sum_stats(values: Sequence[Any]) -> dict[str, Any]:
    nums = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    valid = len(nums)
    return {
        "total": _clean_number(sum(nums)) if valid else None,
        "mean": (sum(nums) / valid) if valid else None,
        "validCount": valid,
        "missingCount": len(values) - valid,
    }


def _run_identity_key(record: Mapping[str, Any]) -> tuple[str, str, str]:
    fp = str(record.get("runFingerprint") or "")
    item_key = str(
        record.get("itemKey") or record.get("item_key") or record.get("itemId") or ""
    )
    group = record.get("blindGroup") or record.get("arm") or ""
    return (fp, item_key, str(group))


def summarize_runs(
    runs: Sequence[Mapping[str, Any]],
    *,
    gold_by_key: Mapping[str, Mapping[str, Any]] | None = None,
    with_gold: bool = False,
    blind_sealed: bool = False,
    summary_only: bool = False,
    include_item_details: bool = False,
    unblind_map: Mapping[str, str] | None = None,
    allow_unblind: bool = False,
    latency_field: str = "latencyMs",
    partial_sample: bool | None = None,
) -> dict[str, Any]:
    """汇总 runs 记录。

    - blind_sealed=True 时禁止传入金标或 --with-gold，也不读取记录中的 gold_* 字段。
    - summary_only=True 时输出绝不包含逐题正文、问题、引用明细或逐题失败清单。
    - 组名揭示仅在 unblind_map 非空且 allow_unblind=True 时发生。
    """
    if blind_sealed and (with_gold or gold_by_key):
        raise BlindIsolationError("blind-sealed 封存模式禁止 --with-gold 或传入金标")
    unblind = bool(unblind_map) and bool(allow_unblind)

    # 同 (runFingerprint, itemKey, 组) 多条尝试记录取文件顺序最后一条（--retry-failed 显式重跑结果）
    deduped: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    order_keys: list[tuple[str, str, str]] = []
    for r in runs:
        if blind_sealed and any(_norm_key(k).startswith("gold") for k in r):
            raise BlindIsolationError("blind-sealed 模式发现 runs 记录夹带 gold_* 字段，已拒绝")
        key = _run_identity_key(r)
        if key not in deduped:
            order_keys.append(key)
        deduped[key] = r
    effective_runs = [deduped[k] for k in order_keys]

    buckets: dict[str, list[Mapping[str, Any]]] = {}
    group_meta: dict[str, dict[str, Any]] = {}
    for r in effective_runs:
        raw_arm = r.get("arm") or r.get("groupCode")
        raw_arm = str(raw_arm) if raw_arm else None
        blind_group = r.get("blindGroup")
        blind_group = str(blind_group) if blind_group else None
        mapped_arm = None
        if unblind and unblind_map and blind_group:
            mapped_arm = unblind_map.get(blind_group)
            if mapped_arm is not None and mapped_arm not in ARM_ORDER:
                raise BlindIsolationError(f"unblind-map 中 {blind_group} 映射到非法臂 {mapped_arm}")
        elif unblind and unblind_map and raw_arm in ARM_ORDER:
            mapped_arm = raw_arm

        reveal_arm = (not blind_sealed and raw_arm is not None) or (unblind and mapped_arm is not None)
        effective_arm = (mapped_arm or raw_arm) if reveal_arm else None

        if effective_arm is not None:
            gkey = effective_arm
        elif blind_group:
            gkey = blind_group
        else:
            gkey = raw_arm or "UNGROUPED"
        buckets.setdefault(gkey, []).append(r)
        group_meta[gkey] = {
            "arm": effective_arm,
            "blindGroup": blind_group or (gkey if blind_group else None),
            "anonymous": effective_arm is None,
        }

    def _sort_key(gk: str) -> tuple[int, str]:
        if gk in ARM_ORDER:
            return (0, f"{ARM_ORDER.index(gk):02d}")
        return (1, gk)

    groups_out: dict[str, dict[str, Any]] = {}
    fingerprints: set[str] = set()
    models_req: set[str] = set()
    models_act: set[str] = set()
    corpus_ids: set[str] = set()
    prompt_versions: set[str] = set()
    partial_flags: list[bool] = []
    synthetic_flags: list[bool] = []
    all_starts: list[str] = []
    all_ends: list[str] = []

    for r in effective_runs:
        if r.get("runFingerprint"):
            fingerprints.add(str(r["runFingerprint"]))
        for target, key in (
            (models_req, "modelRequested"), (models_act, "modelActual"),
            (corpus_ids, "corpusSnapshotId"), (prompt_versions, "promptVersion"),
        ):
            val = r.get(key)
            if val is None and key == "modelRequested":
                sm = r.get("stageMetrics") or {}
                val = sm.get("modelRequested") if isinstance(sm, Mapping) else None
            if val:
                target.add(str(val))
        partial_flags.append(bool(r.get("partialSample")))
        synthetic_flags.append(bool(r.get("synthetic")))
        if r.get("startedAt"):
            all_starts.append(str(r["startedAt"]))
        if r.get("finishedAt"):
            all_ends.append(str(r["finishedAt"]))

    for gkey in sorted(buckets, key=_sort_key):
        records = buckets[gkey]
        meta = group_meta[gkey]
        arm_code = meta["arm"]
        succeeded = sum(1 for r in records if is_success_run(r))
        cancelled = sum(1 for r in records if r.get("status") == "cancelled")
        failed = sum(1 for r in records if not is_success_run(r) and r.get("status") != "cancelled")
        outcomes: dict[str, int] = {}
        error_codes: dict[str, int] = {}
        for r in records:
            oc = r.get("outcome")
            if oc:
                outcomes[str(oc)] = outcomes.get(str(oc), 0) + 1
            if not is_success_run(r) and r.get("errorCode"):
                ec = str(r["errorCode"])
                error_codes[ec] = error_codes.get(ec, 0) + 1

        lat = compute_latency_stats(records, latency_field=latency_field)
        first_sentence_lat = compute_latency_stats(records, latency_field="firstSentenceMs")

        usage_rows = [_token_usage(r) for r in records]
        prompt_t = _numeric_sum_stats([u.get("promptTokens") for u in usage_rows])
        comp_t = _numeric_sum_stats([u.get("completionTokens") for u in usage_rows])
        total_t = _numeric_sum_stats([u.get("totalTokens") for u in usage_rows])
        cost_s = _numeric_sum_stats([_cost_amount(r) for r in records])
        cost_currencies = {
            str((r.get("stageMetrics") or {}).get("cost", {}).get("currency"))
            for r in records
            if isinstance(r.get("stageMetrics"), Mapping)
            and isinstance(r["stageMetrics"].get("cost"), Mapping)
            and r["stageMetrics"]["cost"].get("currency")
        }

        corpus_drifted = sum(1 for r in records if (r.get("stageMetrics") or {}).get("corpusDrifted") is True)
        rerank_errors = 0
        verify_blocked_sum = 0
        stage_error_count = 0
        for r in records:
            sm = r.get("stageMetrics") or {}
            if not isinstance(sm, Mapping):
                continue
            rr = sm.get("rerank") or {}
            if isinstance(rr, Mapping) and rr.get("executed") and not is_success_run(r) and r.get("errorCode") == "RERANK_UNAVAILABLE":
                rerank_errors += 1
            vf = sm.get("verify") or {}
            if isinstance(vf, Mapping) and isinstance(vf.get("blockedCount"), int):
                verify_blocked_sum += int(vf["blockedCount"])
            stages = sm.get("stages") or []
            if isinstance(stages, list):
                stage_error_count += sum(
                    1 for s in stages if isinstance(s, Mapping) and s.get("status") == "error"
                )

        if arm_code == "A":
            gold_metrics = compute_gold_metrics_for_group({}, {}, is_arm_a=True)
        elif not with_gold or gold_by_key is None:
            gold_metrics = _empty_gold_metrics(LOCKED)
        else:
            gold_metrics = compute_gold_metrics_for_group(
                {str(r.get("itemKey") or r.get("item_key")): r for r in records},
                gold_by_key,
                is_arm_a=False,
            )

        group_entry: dict[str, Any] = {
            "groupKey": gkey,
            "arm": arm_code,
            "blindGroup": meta["blindGroup"],
            "anonymous": meta["anonymous"],
            "retrievalApplicable": (
                None if arm_code is None else arm_code != "A"
            ),
            "retrievalNote": (
                NA_NO_RETRIEVAL if arm_code == "A"
                else (None if arm_code is not None else "组名匿名，检索适用性未揭示")
            ),
            "runCount": len(records),
            "succeededCount": succeeded,
            "failedCount": failed,
            "cancelledCount": cancelled,
            "outcomes": outcomes,
            "errorCodeCounts": error_codes,
            "latency": lat,
            "firstSentenceLatency": first_sentence_lat,
            "tokens": {
                "prompt": prompt_t,
                "completion": comp_t,
                "total": total_t,
            },
            "cost": {
                "amount": cost_s,
                "currency": sorted(cost_currencies)[0] if len(cost_currencies) == 1 else (
                    "CNY" if not cost_currencies else None
                ),
            },
            "degradation": {
                "corpusDriftedCount": corpus_drifted,
                "rerankUnavailableFailureCount": rerank_errors,
                "verifyBlockedSentenceTotal": verify_blocked_sum,
                "stageErrorCount": stage_error_count,
            },
            "goldMetrics": gold_metrics,
            "rankKindNote": ARM_CONFIGS[arm_code]["rankKind"] if arm_code in ARM_CONFIGS else "anonymous",
        }
        if not summary_only and include_item_details and not blind_sealed:
            group_entry["itemDetails"] = [
                {
                    "itemKey": str(r.get("itemKey") or r.get("item_key") or ""),
                    "status": r.get("status"),
                    "outcome": r.get("outcome"),
                    "errorCode": r.get("errorCode"),
                    "latencyMs": r.get("latencyMs"),
                }
                for r in records
            ]
        groups_out[gkey] = group_entry

    if partial_sample is None:
        partial_sample = bool(partial_flags) and any(partial_flags)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": utc_now_iso(),
        "mode": "blind_sealed" if blind_sealed else "standard",
        "summaryOnly": bool(summary_only),
        "includeItemDetails": bool(include_item_details and not summary_only and not blind_sealed),
        "goldStatus": LOCKED if (blind_sealed or not with_gold or gold_by_key is None) else "unlocked",
        "unblinded": bool(unblind),
        "latencyField": latency_field,
        "partialSample": bool(partial_sample),
        "recordsRead": len(runs),
        "runsCounted": len(effective_runs),
        "supersededAttempts": len(runs) - len(effective_runs),
        "runFingerprints": sorted(fingerprints),
        "modelsRequested": sorted(models_req),
        "modelsActual": sorted(models_act),
        "corpusSnapshotIds": sorted(corpus_ids),
        "promptVersions": sorted(prompt_versions),
        "timeWindow": {
            "minStartedAt": min(all_starts) if all_starts else None,
            "maxFinishedAt": max(all_ends) if all_ends else None,
        },
        "synthetic": bool(synthetic_flags and all(synthetic_flags)),
        "syntheticMixed": bool(synthetic_flags and any(synthetic_flags) and not all(synthetic_flags)),
        "formalRunScaleNote": "正式离线盲测口径为 80 题 × 6 臂 = 480 次问答；partialSample=true 或非全量结果不得冒充正式全量成绩。",
        "groups": groups_out,
        "baselineTargets": dict(BASELINE_TARGETS),
    }


# ---------------------------------------------------------------------------
# 双人盲评、第三人仲裁、Cohen's κ 与 Wilson 95% CI
# ---------------------------------------------------------------------------

def wilson_95_interval(successes: int, n: int, z: float = 1.959963984540054) -> dict[str, Any] | None:
    if n <= 0:
        return None
    p = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))
    return {
        "low": max(0.0, center - half),
        "high": min(1.0, center + half),
        "x": successes,
        "n": n,
        "confidenceLevel": 0.95,
    }


def cohens_kappa(pairs: Sequence[tuple[str, str]], labels: Sequence[str] = VERDICTS) -> dict[str, Any]:
    label_list = list(labels)
    for a, b in pairs:
        if a not in label_list or b not in label_list:
            raise ValueError(f"非法 verdict（允许 {label_list}）：{a!r} / {b!r}")
    n = len(pairs)
    matrix = {l: {c: 0 for c in label_list} for l in label_list}
    for a, b in pairs:
        matrix[a][b] += 1
    if n == 0:
        return {
            "kappa": None,
            "pairsCount": 0,
            "rawAgreementRate": None,
            "agreedPairs": 0,
            "confusionMatrix": matrix,
            "note": "无双人配对评分，κ 不可计算",
        }
    agreed = sum(1 for a, b in pairs if a == b)
    p_o = agreed / n
    p_e = 0.0
    for l in label_list:
        row_n = sum(matrix[l].values())
        col_n = sum(matrix[l2][l] for l2 in label_list)
        p_e += (row_n / n) * (col_n / n)
    if 1.0 - p_e < 1e-12:
        kappa = None
        note = "边际分布退化（期望一致率=1），κ 数学上无定义"
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)
        note = "按 VERDICTS 四分类 correct/partial/incorrect/ungrounded 计算"
    return {
        "kappa": kappa,
        "pairsCount": n,
        "rawAgreementRate": p_o,
        "agreedPairs": agreed,
        "expectedAgreementRate": p_e,
        "confusionMatrix": matrix,
        "note": note,
    }


def _first(row: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in row and row[name] is not None and str(row[name]) != "":
            return row[name]
    return None


def _parse_optional_int(raw: Any) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    val = int(str(raw).strip())
    if val < 0:
        raise ValueError(f"分数量不能为负：{val}")
    return val


def load_ratings_file(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    if p.suffix.lower() == ".csv":
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            return [dict(r) for r in csv.DictReader(f)]
    return load_jsonl(p)


def _is_arbitration_row(row: Mapping[str, Any], arbitrator_ids: set[str]) -> bool:
    raw_type = str(_first(row, ("ratingType", "rating_type", "role", "reviewType")) or "review").strip().lower()
    flag = str(row.get("isArbitration") or row.get("is_arbitration") or "").strip().lower()
    reviewer = str(_first(row, ("reviewerId", "reviewer_id", "reviewer")) or "").strip()
    if raw_type in ("arbitration", "arbitrate", "arbiter", "third"):
        return True
    if flag in ("1", "true", "yes"):
        return True
    return reviewer in arbitrator_ids


def summarize_blind_reviews(
    rows: Sequence[Mapping[str, Any]],
    *,
    unblind_map: Mapping[str, str] | None = None,
    allow_unblind: bool = False,
    arbitrator_ids: Iterable[str] | None = None,
    expected_cards: int | None = None,
) -> dict[str, Any]:
    """按 itemId(+blindGroup) 配对双人独立评分，处理幂等去重、分歧仲裁、匿名解封锁。"""
    arb_ids = {str(x) for x in (arbitrator_ids or ())}
    cards: dict[tuple[str, str], dict[str, Any]] = {}
    item_groups_seen: dict[str, set[str]] = {}
    for idx, row in enumerate(rows, 1):
        item_id = _first(row, ("itemId", "item_id", "itemKey", "item_key"))
        reviewer = _first(row, ("reviewerId", "reviewer_id", "reviewer"))
        verdict = str(row.get("verdict") or "").strip()
        if item_id is None or not str(item_id).strip():
            raise ValueError(f"评分第 {idx} 行缺少 itemId")
        if reviewer is None or not str(reviewer).strip():
            raise ValueError(f"评分第 {idx} 行缺少 reviewerId")
        if verdict not in VERDICTS:
            raise ValueError(f"评分第 {idx} 行 verdict={verdict!r} 非法，须为 {list(VERDICTS)}")
        reason = str(_first(row, ("reason", "comment")) or "").strip()
        blind_group = _first(row, ("blindGroup", "blind_group", "groupAlias", "anonymousGroup"))
        bg = str(blind_group).strip() if blind_group is not None else ""
        item_s = str(item_id).strip()
        if bg:
            item_groups_seen.setdefault(item_s, set()).add(bg)
        elif len(item_groups_seen.get(item_s, ())) == 1:
            bg = next(iter(item_groups_seen[item_s]))
        elif len(item_groups_seen.get(item_s, ())) > 1:
            raise ValueError(
                f"itemId={item_s} 跨多个匿名组出现，评分行必须显式携带一致 blindGroup"
            )
        rev_s = str(reviewer).strip()
        arb = _is_arbitration_row(row, arb_ids)
        kind = "arbitration" if arb else "review"

        c_total = _parse_optional_int(_first(row, ("citationPairsTotal", "citation_pairs_total")))
        c_ok = _parse_optional_int(_first(row, ("citationPairsCorrect", "citation_pairs_correct")))
        if c_ok is not None and (c_total is None or c_ok > c_total):
            raise ValueError(f"评分第 {idx} 行 citationPairsCorrect 须 <= citationPairsTotal")

        entry = cards.setdefault((bg, item_s), {"review": {}, "arbitration": {}})
        qref_raw = _first(row, ("questionRef", "question_ref"))
        if qref_raw is not None and entry.get("questionRef") is None:
            entry["questionRef"] = str(qref_raw).strip()
        oc_raw = _first(row, ("outcome", "runOutcome"))
        if oc_raw is not None and entry.get("outcome") is None:
            entry["outcome"] = str(oc_raw).strip()
        ans_raw = _first(row, ("answerable", "isAnswerable", "is_answerable"))
        if ans_raw is not None and entry.get("answerable") is None:
            s_ans = str(ans_raw).strip().lower()
            if s_ans in ("1", "true", "yes"):
                entry["answerable"] = True
            elif s_ans in ("0", "false", "no"):
                entry["answerable"] = False
        prev = entry[kind].get(rev_s)
        if prev is not None:
            if prev["verdict"] == verdict and prev["reason"] == reason:
                continue  # 与 B.2/TC59 一致的同人同内容重复提交幂等忽略
            raise ValueError(
                f"同一复核人 reviewerId={rev_s} 对同一明细 itemId={item_s} 存在冲突重复评分，"
                "请先按版本规则定稿后导出评分 CSV"
            )
        entry[kind][rev_s] = {
            "verdict": verdict,
            "reason": reason,
            "citationPairsTotal": c_total,
            "citationPairsCorrect": c_ok,
        }

    pending_second: list[dict[str, Any]] = []
    pending_arb: list[dict[str, Any]] = []
    raw_pairs: list[tuple[str, str]] = []
    card_results: list[dict[str, Any]] = []
    warnings: list[str] = []
    citations_total_sum = 0
    citations_correct_sum = 0
    citations_scored_cards = 0

    for bg, item_id in sorted(cards.keys()):
        entry = cards[(bg, item_id)]
        prim = [entry["review"][k] for k in sorted(entry["review"])]
        arbs = [entry["arbitration"][k] for k in sorted(entry["arbitration"])]
        if len(prim) > 2:
            raise ValueError(
                f"明细 itemId={item_id}（blindGroup={bg or 'default'}）有 {len(prim)} 位主评复核人；"
                "第三人仲裁须使用 ratingType=arbitration 或 --arbitrator-ids 显式指定"
            )
        if len({a["verdict"] for a in arbs}) > 1:
            raise ValueError(f"明细 itemId={item_id} 存在多条不一致的仲裁结论")

        group_label = bg or "default"
        if len(prim) < 2:
            pending_second.append({
                "itemId": item_id,
                "blindGroup": group_label,
                "receivedRatings": len(prim),
            })
            continue

        v1, v2 = prim[0]["verdict"], prim[1]["verdict"]
        raw_pairs.append((v1, v2))
        chosen_row: Mapping[str, Any] | None = None
        if v1 == v2:
            final_verdict = v1
            source = "agreement"
            chosen_row = prim[0]
            if arbs:
                warnings.append(f"{item_id}: 双人一致但存在第三人仲裁行，按双人一致结论计")
        elif arbs:
            final_verdict = arbs[0]["verdict"]
            source = "arbitration"
            chosen_row = arbs[0]
        else:
            pending_arb.append({
                "itemId": item_id,
                "blindGroup": group_label,
                "verdicts": sorted([v1, v2]),
            })
            continue

        card_results.append({
            "itemId": item_id,
            "blindGroup": group_label,
            "finalVerdict": final_verdict,
            "decisionSource": source,
            "outcome": entry.get("outcome"),
            "answerable": entry.get("answerable"),
            "questionRef": entry.get("questionRef"),
        })
        if chosen_row and chosen_row.get("citationPairsTotal") is not None and chosen_row.get("citationPairsCorrect") is not None:
            citations_total_sum += int(chosen_row["citationPairsTotal"])
            citations_correct_sum += int(chosen_row["citationPairsCorrect"])
            citations_scored_cards += 1

    kappa_info = cohens_kappa(raw_pairs, VERDICTS)

    unblind = bool(unblind_map) and bool(allow_unblind)
    groups_bucket: dict[str, dict[str, Any]] = {}
    for cr in card_results:
        bg = cr["blindGroup"]
        if unblind and unblind_map:
            mapped = unblind_map.get(bg)
            if mapped is None:
                raise BlindIsolationError(f"unblind-map 缺少匿名组 {bg} 的映射，拒绝部分解封")
            if mapped not in ARM_ORDER:
                raise BlindIsolationError(f"unblind-map 非法臂映射：{bg} -> {mapped}")
            gkey = mapped
        else:
            gkey = bg
        gb = groups_bucket.setdefault(gkey, {
            "groupKey": gkey,
            "blindGroup": bg if cr["blindGroup"] != "default" else None,
            "decidedCount": 0,
            "correctCount": 0,
            "verdicts": {v: 0 for v in VERDICTS},
            "answerableDecidedCount": 0,
            "answerableWrongRefusalCount": 0,
            "noAnswerDecidedCount": 0,
            "noAnswerCorrectRefusalCount": 0,
        })
        v = cr["finalVerdict"]
        gb["decidedCount"] += 1
        gb["verdicts"][v] += 1
        if v == "correct":
            gb["correctCount"] += 1
        ans = cr["answerable"]
        oc = cr["outcome"]
        if ans is True:
            gb["answerableDecidedCount"] += 1
            if oc == "refused":
                gb["answerableWrongRefusalCount"] += 1
        elif ans is False:
            gb["noAnswerDecidedCount"] += 1
            if oc in ("refused", "unsupported") and v in ("correct", "partial"):
                gb["noAnswerCorrectRefusalCount"] += 1

    groups_out: dict[str, dict[str, Any]] = {}
    for gkey in sorted(groups_bucket, key=lambda k: (ARM_ORDER.index(k) if k in ARM_ORDER else 99, k)):
        gb = groups_bucket[gkey]
        decided = gb["decidedCount"]
        correct = gb["correctCount"]
        groups_out[gkey] = {
            "groupKey": gkey,
            "blindGroup": gb["blindGroup"] if unblind else None,
            "decidedCount": decided,
            "correctCount": correct,
            "correctRate": (correct / decided) if decided else None,
            "correctWilson95": wilson_95_interval(correct, decided),
            "verdictDistribution": gb["verdicts"],
            "wrongRefusalRateOnDecided": (
                gb["answerableWrongRefusalCount"] / gb["answerableDecidedCount"]
                if gb["answerableDecidedCount"] else None
            ),
            "wrongRefusalDenominatorDecided": gb["answerableDecidedCount"],
            "noAnswerRefusalRateOnDecided": (
                gb["noAnswerCorrectRefusalCount"] / gb["noAnswerDecidedCount"]
                if gb["noAnswerDecidedCount"] else None
            ),
            "noAnswerRefusalDenominatorDecided": gb["noAnswerDecidedCount"],
        }

    total_cards_seen = len(cards)
    decided_cards = len(card_results)
    distinct_reviewers = {
        r for entry in cards.values() for sub in ("review", "arbitration") for r in entry[sub]
    }
    pairwise_transitions: dict[str, Any] = {}
    if unblind:
        by_q_arm: dict[tuple[str, str], str] = {}
        for cr in card_results:
            bg = cr["blindGroup"]
            mapped_arm = unblind_map.get(bg) if unblind_map else None
            if mapped_arm and cr.get("questionRef"):
                by_q_arm[(str(cr["questionRef"]), mapped_arm)] = cr["finalVerdict"]
        for label, from_arm, to_arm in (
            ("D_vs_B", "B", "D"), ("D_vs_C", "C", "D"),
            ("E_vs_D", "D", "E"), ("F_vs_E", "E", "F"),
        ):
            c2i = i2c = paired_n = 0
            for q in sorted({k[0] for k in by_q_arm}):
                vf = by_q_arm.get((q, from_arm))
                vt = by_q_arm.get((q, to_arm))
                if vf is None or vt is None:
                    continue
                paired_n += 1
                if vf == "correct" and vt != "correct":
                    c2i += 1
                elif vf != "correct" and vt == "correct":
                    i2c += 1
            pairwise_transitions[label] = {
                "fromArm": from_arm, "toArm": to_arm, "pairedItems": paired_n,
                "correctToIncorrect": c2i, "incorrectToCorrect": i2c,
            }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": utc_now_iso(),
        "unblinded": bool(unblind),
        "groupsRevealed": bool(unblind),
        "verdictLabels": list(VERDICTS),
        "distinctReviewersCount": len(distinct_reviewers),
        "totalCardsWithAnyRating": total_cards_seen,
        "expectedCards": expected_cards,
        "notCoveredCards": (
            max(0, expected_cards - total_cards_seen) if expected_cards is not None else None
        ),
        "fullyDoubleRatedCards": len(raw_pairs),
        "decidedCards": decided_cards,
        "agreementDecidedCards": sum(1 for c in card_results if c["decisionSource"] == "agreement"),
        "arbitrationDecidedCards": sum(1 for c in card_results if c["decisionSource"] == "arbitration"),
        "pendingSecondRatingCount": len(pending_second),
        "pendingSecondRating": pending_second,
        "pendingArbitrationCount": len(pending_arb),
        "pendingArbitration": pending_arb,
        "agreement": kappa_info,
        "manualCitationPairs": {
            "citationPairsTotal": citations_total_sum if citations_scored_cards else None,
            "citationPairsCorrect": citations_correct_sum if citations_scored_cards else None,
            "manualCitationAccuracy": (
                citations_correct_sum / citations_total_sum
                if citations_total_sum > 0 else None
            ),
            "zeroCitationCannotPass": citations_total_sum == 0,
            "scoredCards": citations_scored_cards,
            "note": "人工标注引用对口径：逐卡取最终裁定来源行（仲裁行优先，否则评审甲行）汇总；非自动 NLI",
        },
        "groups": groups_out,
        "pairwiseTransitions": pairwise_transitions,
        "warnings": warnings,
        "unblindWarning": (
            "盲评尚未完成全部双人评分或仲裁即揭示组名" if (unblind and (pending_second or pending_arb)) else None
        ),
    }


# ---------------------------------------------------------------------------
# Markdown 报告生成器
# ---------------------------------------------------------------------------

def _cell(text: Any) -> str:
    s = str(text) if text is not None else NOT_MEASURED
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _fmt_ms(val: Any, infinite: bool = False) -> str:
    if infinite:
        return "+∞"
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{val:.1f}" if isinstance(val, float) else str(val)
    return NOT_MEASURED


def _fmt_pct(val: Any, num: Any = None, den: Any = None) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        s = f"{val * 100:.2f}%"
        if num is not None and den is not None:
            s += f"（{num}/{den}）"
        return s
    return NOT_MEASURED


def _fmt_ratio(val: Any, digits: int = 3) -> str:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{val:.{digits}f}"
    return NOT_MEASURED


def _fmt_ci(ci: Mapping[str, Any] | None) -> str:
    if not isinstance(ci, Mapping):
        return NOT_MEASURED
    lo, hi = ci.get("low"), ci.get("high")
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
        return NOT_MEASURED
    return f"[{lo * 100:.2f}%, {hi * 100:.2f}%]"


def _fmt_list_or_missing(vals: Any) -> str:
    if isinstance(vals, list) and vals:
        return ", ".join(f"`{_cell(v)}`" for v in vals)
    return NOT_MEASURED


def build_markdown_report(
    summary: Mapping[str, Any],
    *,
    blind_summary: Mapping[str, Any] | None = None,
    freeze_manifest: Mapping[str, Any] | None = None,
    notes: str | None = None,
    include_item_details: bool = False,
) -> str:
    fm = freeze_manifest or {}
    lines: list[str] = []
    lines.append("# G5-A 离线 A～F 评测报告（统计片段）")
    lines.append("")
    lines.append(
        f"> 生成时间：{summary.get('generatedAt') or fm.get('generatedAt') or NOT_MEASURED}  "
    )
    lines.append(
        "> 口径声明：本报告由 `scripts/g5a_eval_core.py` 依据实测 runs/盲评输入生成；"
        "未提供或锁定的实测项一律标注“未执行/未提供实测数据”或 `locked`，不填入示例数字。"
        "基线目标列仅为规范阈值，不代表当前实测达标。"
    )
    if summary.get("synthetic") or summary.get("syntheticMixed"):
        lines.append("")
        if summary.get("syntheticMixed"):
            lines.append("> **警告：输入混有 `synthetic=true` 合成样例与真实记录，严禁作为正式评测成绩引用。**")
        else:
            lines.append(
                "> **数据性质：SYNTHETIC 合成样例（自构造假数据）——仅用于工具链验证，"
                "与学校正式评测完全无关，不代表真实模型/语料水平。**"
            )
    if summary.get("partialSample"):
        lines.append("")
        lines.append(
            "> **partialSample = true**：本次包含 `--limit` 试跑或非全量样本，"
            "不是 80 题盲测 × 6 臂 = 480 次正式全量结果，不得外推为正式验收成绩。"
        )
    if not (summary.get("unblinded") or (blind_summary and blind_summary.get("unblinded"))):
        lines.append("")
        lines.append("> **盲评/匿名状态：组号处于匿名封存态，未揭示 A～F 真实组名映射。**")

    # 1. 环境与冻结信息
    lines.append("")
    lines.append("## 1. 运行环境与冻结条件")
    lines.append("")
    lines.append("| 项目 | 值 |")
    lines.append("|---|---|")
    model_req = summary.get("modelsRequested") or (
        [fm["model"]] if fm.get("model") else []
    )
    model_act = summary.get("modelsActual") or []
    rows_env = [
        ("模型标识（请求 / 实际返回）", f"{_fmt_list_or_missing(model_req)} / {_fmt_list_or_missing(model_act)}"),
        ("配置哈希 / runFingerprint", _fmt_list_or_missing(
            [fm["configHash"]] if fm.get("configHash") else summary.get("runFingerprints")
        )),
        ("语料快照 snapshotId", _fmt_list_or_missing(
            [fm["corpusSnapshotId"]] if fm.get("corpusSnapshotId") else summary.get("corpusSnapshotIds")
        )),
        ("向量空间 / 嵌入模型", _cell(fm.get("embeddingModelId")) if fm.get("embeddingModelId") else (
            f"corpus 快照内声明（未单独导出）" if summary.get("corpusSnapshotIds") else NOT_MEASURED
        )),
        ("Prompt 版本", _fmt_list_or_missing(
            [fm["promptVersion"]] if fm.get("promptVersion") else summary.get("promptVersions")
        )),
        ("A07 配置版本号 configVersionNo", _cell(
            fm.get("configVersionNo") if fm.get("configVersionNo") is not None else NOT_MEASURED
        )),
        ("知识库基准日期 asOf", _cell(fm.get("asOf") if fm.get("asOf") else NOT_MEASURED)),
        ("时间窗（首条开始 ~ 末条完成）", (
            f"{summary['timeWindow']['minStartedAt']} ~ {summary['timeWindow']['maxFinishedAt']}"
            if summary.get("timeWindow", {}).get("minStartedAt") and summary.get("timeWindow", {}).get("maxFinishedAt")
            else NOT_MEASURED
        )),
        ("跑批并发 / 单题超时", f"{fm.get('concurrency', NOT_MEASURED)} / {fm.get('timeoutSeconds', NOT_MEASURED)}"),
        ("通用强制开关", "关闭 FAQ 直答（faqDirect=false）、禁用答案缓存与跨组共享缓存（answerCache=false）、关闭推荐"),
        ("语料 doc_kind 过滤", "继承共享检索 `_BASE_FILTERS`（仅 policy/guide/reference，form 不进检索；0015 已合入）"),
    ]
    for k, v in rows_env:
        lines.append(f"| {_cell(k)} | {_cell(v)} |")

    # 2. 指标总表
    lines.append("")
    lines.append("## 2. A～F 指标总表（实测值 vs 基线目标）")
    lines.append("")
    lines.append(f"延迟统计字段：`{summary.get('latencyField') or 'latencyMs'}`（单调时钟毫秒）。")
    lines.append("")
    lines.append(
        "| 组别 | 运行数 | 成功/失败/取消 | P50 (ms) | P95 主口径 (ms) | 记+∞失败数 / 失败率 | "
        "Hit@5 | Hit@20 | 金标引用源精度* | 人工正确率（Wilson 95% CI） |"
    )
    lines.append("|---|---:|---|---:|---|---|---|---|---|---")
    b_groups = (blind_summary or {}).get("groups") or {}

    def _lookup_b_group(gkey: str, g: Mapping[str, Any]) -> Mapping[str, Any]:
        if gkey in b_groups:
            return b_groups[gkey]
        bg = g.get("blindGroup")
        for bk, bv in b_groups.items():
            if bg and (bv.get("blindGroup") == bg or bk == bg):
                return bv
        return {}

    sorted_groups = list((summary.get("groups") or {}).values())
    sorted_groups.sort(key=lambda g: (
        ARM_ORDER.index(g["arm"]) if g.get("arm") in ARM_ORDER else 99,
        str(g.get("groupKey") or ""),
    ))
    for g in sorted_groups:
        lat = g.get("latency") or {}
        gm = g.get("goldMetrics") or {}
        b_entry = _lookup_b_group(str(g.get("groupKey")), g)
        g_label = g.get("groupKey") if not g.get("anonymous") else (g.get("blindGroup") or g.get("groupKey"))
        if g.get("arm") in ARM_ORDER and g.get("blindGroup"):
            g_label = f"{g['arm']}（{g['blindGroup']}）"

        hit5_label = gm.get("hitAt5Label")
        if hit5_label == NA_NO_RETRIEVAL:
            hit5_s = NA_NO_RETRIEVAL
        elif gm.get("hitAt5") is None:
            hit5_s = LOCKED if gm.get("goldStatus") == LOCKED else NOT_MEASURED
        else:
            hit5_s = _fmt_pct(gm["hitAt5"], gm.get("hitAt5Numerator"), gm.get("hitAt5Denominator"))

        if hit5_label == NA_NO_RETRIEVAL:
            hit20_s = NA_NO_RETRIEVAL
        elif gm.get("hitAt20") is None:
            hit20_s = LOCKED if gm.get("goldStatus") == LOCKED else NOT_MEASURED
        else:
            hit20_s = _fmt_pct(gm["hitAt20"], gm.get("hitAt20Numerator"), gm.get("hitAt20Denominator"))

        cite_prec = gm.get("citationSourcePrecision")
        cite_s = LOCKED if gm.get("goldStatus") == LOCKED else (
            _fmt_pct(cite_prec) if cite_prec is not None else NOT_MEASURED
        )
        cr_s = NOT_MEASURED
        if b_entry.get("correctRate") is not None:
            cr_s = (
                f"{_fmt_pct(b_entry['correctRate'], b_entry.get('correctCount'), b_entry.get('decidedCount'))}"
                f" CI {_fmt_ci(b_entry.get('correctWilson95'))}"
            )

        fr = lat.get("failureRate")
        fr_s = f"{fr * 100:.2f}%" if isinstance(fr, (int, float)) else NOT_MEASURED
        lines.append(
            f"| {_cell(g_label)} | {g.get('runCount', 0)} | "
            f"{g.get('succeededCount', 0)}/{g.get('failedCount', 0)}/{g.get('cancelledCount', 0)} | "
            f"{_fmt_ms(lat.get('p50Ms'), lat.get('p50IsInfinite', False))} | "
            f"**{_fmt_ms(lat.get('p95Ms'), lat.get('p95IsInfinite', False))}** | "
            f"{lat.get('failureCount', 0)} / {fr_s} | {_cell(hit5_s)} | {_cell(hit20_s)} | "
            f"{_cell(cite_s)} | {_cell(cr_s)} |"
        )

    lines.append("")
    lines.append(
        "**口径说明**："
    )
    lines.append(
        "- **P95 主口径**：失败/取消/无有效耗时一律记 `+∞` 且绝不剔除，升序取第 `ceil(0.95×N)` 个（"
        "与基线 PT02“100 个升序取第 95 个”一致）。当失败比例使第 95 个落入失败区间时 P95 为 `+∞`（JSON 中为 "
        "`p95Ms: null, p95IsInfinite: true`），例如 N=100 时 5 次失败 P95 有限、6 次失败 P95=`+∞`。"
    )
    lines.append(
        "- **Hit@5 / Hit@20**：分母为金标中可答且有证据组的题目数（失败/超时保留原题分母计 0）；"
        "Hit@5 看送入模型的 ≤5 条证据是否至少命中一组必要证据组；Hit@20 看候选前 20 名次"
        "（B=单路全文 `single_fulltext`、C=单路向量 `single_vector`、D～F=RRF 融合 `fusion_rrf`；匿名未解封组不揭示归属）。"
    )
    lines.append(
        "- `*` **金标引用源精度**仅为自动代理指标（引用中属于金标来源块/文档的比例），"
        "**不能替代基线要求的“逐句×逐来源人工全量核验引用准确率”**（人工核验见第 4 节）。"
    )
    lines.append(
        "- **A 组**：仅 DeepSeek 直接生成、不提供检索资料（离线专用），检索类指标一律 `N/A（无检索基线）`。"
    )

    # 成功样本参考值
    lines.append("")
    lines.append("### 2.1 仅成功样本延迟参考（非主口径，仅供排障参考）")
    lines.append("")
    lines.append("| 组别 | 成功有效样本数 | successOnly P50 (ms) | successOnly P95 (ms) | 首句延迟 P95 主口径（若采集） |")
    lines.append("|---|---:|---:|---:|---|")
    for g in sorted_groups:
        lat = g.get("latency") or {}
        fl = g.get("firstSentenceLatency") or {}
        g_label = g.get("groupKey") if not g.get("anonymous") else (g.get("blindGroup") or g.get("groupKey"))
        lines.append(
            f"| {_cell(g_label)} | {lat.get('successSampleCount', 0)} | "
            f"{_fmt_ms(lat.get('successOnlyP50Ms'))} | {_fmt_ms(lat.get('successOnlyP95Ms'))} | "
            f"{_fmt_ms(fl.get('p95Ms'), fl.get('p95IsInfinite', False))} |"
        )

    # 基线目标对照（F 主口径）
    lines.append("")
    lines.append("### 2.2 基线验收目标对照（目标为规范阈值，非实测值）")
    lines.append("")
    lines.append("| 指标 | 基线目标（F 80 题盲测主口径） | 本次实测状态 |")
    lines.append("|---|---|---|")
    target_status = {
        "hitAt5": _group_measured_status(summary, "hitAt5", key_a="hitAt5"),
        "hitAt20": _group_measured_status(summary, "hitAt20", key_a="hitAt20"),
        "correctRate": (
            "已提供人工盲评正确率（是否全量及达标须人工核对签署）" if blind_summary and blind_summary.get("groups")
            else NOT_MEASURED
        ),
        "wrongRefusalRate": (
            "已提供部分误拒率（按已裁定子集，非 68 题固定分母时不作正式达标判定）" if blind_summary and any(
                g.get("wrongRefusalRateOnDecided") is not None for g in (blind_summary.get("groups") or {}).values()
            ) else NOT_MEASURED
        ),
        "noAnswerRefusalRate": (
            "已提供部分拒答率（按已裁定子集）" if blind_summary and any(
                g.get("noAnswerRefusalRateOnDecided") is not None for g in (blind_summary.get("groups") or {}).values()
            ) else NOT_MEASURED
        ),
        "manualCitationAccuracy": (
            "已提供人工引用对标注汇总（零引用不可判通过）" if blind_summary and (
                (blind_summary.get("manualCitationPairs") or {}).get("manualCitationAccuracy") is not None
            ) else NOT_MEASURED
        ),
        "firstSentenceP95": (
            "已采集离线跑批 firstSentenceMs（注意非基线 PT01 在线 5 会话×20 首响口径，见第 5 节）"
            if any(
                (g.get("firstSentenceLatency") or {}).get("successSampleCount", 0) > 0
                for g in sorted_groups
            ) else NOT_MEASURED
        ),
    }
    labels_t = {
        "hitAt5": "Hit@5", "hitAt20": "Hit@20（诊断）", "correctRate": "有答案正确率",
        "wrongRefusalRate": "错拒率", "noAnswerRefusalRate": "无答案拒答率",
        "manualCitationAccuracy": "引用准确率（人工全量核验）", "firstSentenceP95": "首响 P95（PT01/PT02）",
    }
    for key in BASELINE_TARGETS:
        lines.append(f"| {_cell(labels_t[key])} | {_cell(BASELINE_TARGETS[key])} | {_cell(target_status[key])} |")

    # 3. 失败与降级明细计数
    lines.append("")
    lines.append("## 3. 失败与降级明细计数")
    lines.append("")
    lines.append("| 组别 | 错误码分布（errorCode: 次数） | 语料漂移次数 | 重排不可用失败 | 句级校验拦截句数合计 | 阶段 error 计数 |")
    lines.append("|---|---|---:|---:|---:|---|")
    for g in sorted_groups:
        deg = g.get("degradation") or {}
        ec = g.get("errorCodeCounts") or {}
        ec_s = ", ".join(f"{k}: {v}" for k, v in sorted(ec.items())) if ec else "0"
        g_label = g.get("groupKey") if not g.get("anonymous") else (g.get("blindGroup") or g.get("groupKey"))
        lines.append(
            f"| {_cell(g_label)} | {_cell(ec_s)} | {deg.get('corpusDriftedCount', 0)} | "
            f"{deg.get('rerankUnavailableFailureCount', 0)} | {deg.get('verifyBlockedSentenceTotal', 0)} | "
            f"{deg.get('stageErrorCount', 0)} |"
        )
    if include_item_details and summary.get("includeItemDetails"):
        lines.append("")
        lines.append("### 3.1 逐题状态明细（已显式开启 `--include-item-details`；不含正文/答案）")
        lines.append("")
        lines.append("| 组别 | 匿名 itemKey | 状态 | outcome | errorCode | 耗时(ms) |")
        lines.append("|---|---|---|---|---|---:|")
        for g in sorted_groups:
            for it in g.get("itemDetails") or []:
                lines.append(
                    f"| {_cell(g.get('groupKey'))} | {_cell(it.get('itemKey'))} | {_cell(it.get('status'))} | "
                    f"{_cell(it.get('outcome') or '—')} | {_cell(it.get('errorCode') or '—')} | "
                    f"{it.get('latencyMs') if it.get('latencyMs') is not None else NOT_MEASURED} |"
                )
    else:
        lines.append("")
        lines.append("逐题级明细默认不展开（仅上表聚合计数；需 `--include-item-details` 显式开启才列出匿名 itemKey 与 error_code）。")

    # 4. 人工盲评
    lines.append("")
    lines.append("## 4. 人工盲评完成度与未覆盖数（双人独立 + 第三人仲裁）")
    lines.append("")
    if blind_summary is None:
        lines.append(f"人工盲评：{NOT_MEASURED}。")
    else:
        k = blind_summary.get("agreement") or {}
        lines.append(f"- 有评分记录的卡片数：{blind_summary.get('totalCardsWithAnyRating')}")
        exp_c = blind_summary.get("expectedCards")
        lines.append(
            f"- 预期卡片数：{exp_c if exp_c is not None else NOT_MEASURED}；"
            f"完全未覆盖卡片数：{blind_summary.get('notCoveredCards') if blind_summary.get('notCoveredCards') is not None else NOT_MEASURED}"
        )
        lines.append(f"- 完成双人评分卡片数：{blind_summary.get('fullyDoubleRatedCards')}；已出最终结论卡片数：{blind_summary.get('decidedCards')}")
        lines.append(f"- **待补第二人评分 `pendingSecondRating`：{blind_summary.get('pendingSecondRatingCount', 0)}**")
        for it in blind_summary.get("pendingSecondRating") or []:
            lines.append(f"  - 匿名项 `{_cell(it.get('itemId'))}`（组号 `{_cell(it.get('blindGroup'))}`，已收 {it.get('receivedRatings')} 票）")
        lines.append(f"- **待第三人仲裁 `pendingArbitration`：{blind_summary.get('pendingArbitrationCount', 0)}**（匿名清单如下，不暴露组名）")
        for it in blind_summary.get("pendingArbitration") or []:
            lines.append(f"  - 匿名项 `{_cell(it.get('itemId'))}`（组号 `{_cell(it.get('blindGroup'))}`，分歧 verdict：`{_cell(', '.join(it.get('verdicts') or []))}`）")
        lines.append(
            f"- 双人原始一致率：{_fmt_pct(k.get('rawAgreementRate'))}；"
            f"**Cohen's κ**（四分类 `correct/partial/incorrect/ungrounded`，N={k.get('pairsCount', 0)}）："
            f"**{_fmt_ratio(k.get('kappa'), 4)}**"
        )
        if k.get("note"):
            lines.append(f"  - κ 说明：{_cell(k['note'])}")
        mcp = blind_summary.get("manualCitationPairs") or {}
        if mcp.get("manualCitationAccuracy") is not None:
            lines.append(
                f"- 人工引用对准确率（最终裁定来源行汇总，N={mcp.get('scoredCards')} 卡）："
                f"{_fmt_pct(mcp['manualCitationAccuracy'], mcp.get('citationPairsCorrect'), mcp.get('citationPairsTotal'))}"
            )
        else:
            lines.append(f"- 人工引用对准确率：{NOT_MEASURED}（零引用不可判通过）")
        if blind_summary.get("unblindWarning"):
            lines.append(f"- **警告：{_cell(blind_summary['unblindWarning'])}**")

        lines.append("")
        lines.append("| 组号（未解封为匿名 Group） | 已裁定卡片 | 正确 verdict=correct 占比 | Wilson 95% CI | verdict 分布 |")
        lines.append("|---|---:|---|---|---|")
        for gkey, gb in (blind_summary.get("groups") or {}).items():
            vd = ", ".join(f"{vk}:{vv}" for vk, vv in (gb.get("verdictDistribution") or {}).items())
            lines.append(
                f"| {_cell(gkey)} | {gb.get('decidedCount', 0)} | "
                f"{_cell(_fmt_pct(gb.get('correctRate'), gb.get('correctCount'), gb.get('decidedCount')))} | "
                f"{_cell(_fmt_ci(gb.get('correctWilson95')))} | {_cell(vd)} |"
            )
        pt = blind_summary.get("pairwiseTransitions") or {}
        if pt:
            lines.append("")
            lines.append("成对转化对比（仅解封且评分表带 `questionRef` 时按配对题统计，correct 为答对）：")
            lines.append("")
            lines.append("| 对比 | 配对题数 | 正确转非正确题数 | 非正确转正确题数 |")
            lines.append("|---|---:|---:|---:|")
            for label in ("D_vs_B", "D_vs_C", "E_vs_D", "F_vs_E"):
                row_t = pt.get(label)
                if row_t:
                    lines.append(
                        f"| {row_t['fromArm']}→{row_t['toArm']} | {row_t['pairedItems']} | "
                        f"{row_t['correctToIncorrect']} | {row_t['incorrectToCorrect']} |"
                    )

    # 5. 限制与外部阻塞
    lines.append("")
    lines.append("## 5. 限制与外部阻塞")
    lines.append("")
    blockers: list[str] = []
    if summary.get("goldStatus") == LOCKED:
        blockers.append("金标未提供或未解封（`locked`）：Hit@5/Hit@20/金标引用指标均未解锁计算。")
    if summary.get("partialSample"):
        blockers.append("`partialSample=true`：样本非全量，禁止宣称完成 480 次正式盲测或据此判定验收达标。")
    if summary.get("synthetic") or summary.get("syntheticMixed"):
        blockers.append("包含 SYNTHETIC 合成样例数据：只能证明统计/渲染工具链正确，严禁计入学校正式评测指标。")
    if blind_summary is None:
        blockers.append(f"人工双人盲评与仲裁：{NOT_MEASURED}，正确率/误拒率/拒答率/人工引用准确率无法正式验收。")
    elif blind_summary.get("pendingSecondRatingCount") or blind_summary.get("pendingArbitrationCount"):
        blockers.append(
            f"盲评未闭环：待补第二人评分 {blind_summary.get('pendingSecondRatingCount')} 项，"
            f"待仲裁 {blind_summary.get('pendingArbitrationCount')} 项；相关比例仅为已裁定子集口径。"
        )
    blockers.extend([
        "D-05 / R-01：正式指标要求真实 BGE-M3 嵌入、bge-reranker 与真实 DeepSeek API；若使用 `LocalHashEmbedding` 替身或 `UnavailableReranker` 失败，替身成绩不得宣称达标（本次实际嵌入模型以 `corpus.embeddingModelId` / `stageMetrics` 为准）。",
        "D-07 / D-18 / R-03：≥30 份核验公开语料与 120+80 题双人金标编目封存属外部前置；封存前王祎豪不得接触盲题题面、金标或逐题结果。",
        "基线 PT01/PT02 首响 P95（在线 5 独立会话 × 20 次、10 条预热、POST 前单调时钟至首个已校验正文整句 ≤8s）与离线跑批 `--concurrency` 吞吐负载测试口径不同，须另行执行专用首响测试才能判定 PT 指标。",
        "基线要求逐句×逐来源人工全量核验引用准确率并公布漏引/事实句数；自动 `citationSourcePrecision` 不替代该结论。",
        "共享检索受 `d.current_version` 当前发布指针约束（R-05）：若非隔离冻结库运行，`corpusDrifted` 计数须人工核查；检索已自然继承 `_BASE_FILTERS` 的 `doc_kind IN ('policy','guide','reference')` 过滤。",
    ])
    for b in blockers:
        lines.append(f"- {_cell(b)}")
    if notes and notes.strip():
        lines.append("")
        lines.append("### 补充备注（调用方提供）")
        lines.append("")
        lines.append(notes.strip())
    lines.append("")
    return "\n".join(lines)


def _group_measured_status(summary: Mapping[str, Any], label: str, key_a: str) -> str:
    groups = list((summary.get("groups") or {}).values())
    vals = []
    for g in groups:
        if g.get("arm") == "A" or (g.get("goldMetrics") or {}).get(f"{key_a}Label") == NA_NO_RETRIEVAL:
            continue
        v = (g.get("goldMetrics") or {}).get(key_a)
        if v is not None:
            vals.append(f"{g.get('groupKey')}={v * 100:.2f}%")
    if not vals:
        if summary.get("goldStatus") == LOCKED:
            return f"locked（金标未解锁；基线目标仅供参考）"
        return NOT_MEASURED
    return "实测：" + "；".join(vals) + "（是否达标须按整数/未舍入比例且非合成全量人工判定）"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_blind_group_map(
    arms: Sequence[str] = ARM_ORDER, *, seed: int | None = None
) -> dict[str, str]:
    """生成 blindGroup -> arm 的随机置换映射（key 为 Group-01..Group-0N）。"""
    import random

    codes = sorted(set(arms))
    if any(c not in ARM_ORDER for c in codes) or not codes:
        raise ValueError(f"非法臂集合：{codes}")
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    pool = list(codes)
    rng.shuffle(pool)
    return {f"{ANONYMOUS_GROUP_PREFIX}{i:02d}": arm for i, arm in enumerate(pool, 1)}


def load_unblind_map(path: Path | str | None) -> dict[str, str] | None:
    if path is None:
        return None
    with Path(path).open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, Mapping) and isinstance(data.get("blindGroupToArm"), Mapping):
        data = data["blindGroupToArm"]
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise BlindIsolationError("unblind-map 必须是 {blindGroup: arm} 的字符串字典")
    for k, v in data.items():
        if v not in ARM_ORDER:
            raise BlindIsolationError(f"unblind-map 值须为 A～F：{k} -> {v}")
    return dict(data)


def export_scorecards(
    runs: Sequence[Mapping[str, Any]], *, seed: int | None = None
) -> list[dict[str, Any]]:
    """把 runs 导出为打乱顺序的匿名评分卡行（含题面与模型答案，仅供授权评审人）。

    绝不输出 arm 真实组名或任何 gold 字段；同一 (runFingerprint, itemKey, 组) 取最后一条尝试记录。
    """
    import random

    dedup: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    keys_order: list[tuple[str, str, str]] = []
    for r in runs:
        if any(_norm_key(k).startswith("gold") for k in r):
            raise BlindIsolationError("runs 记录含 gold_* 字段，拒绝混入评分卡导出")
        k = _run_identity_key(r)
        if k not in dedup:
            keys_order.append(k)
        dedup[k] = r
    chosen = [dedup[k] for k in keys_order]
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    rng.shuffle(chosen)
    cards: list[dict[str, Any]] = []
    for idx, r in enumerate(chosen, 1):
        cs = r.get("citationsSnapshot") if isinstance(r.get("citationsSnapshot"), Mapping) else {}
        cits = r.get("citations") if isinstance(r.get("citations"), list) else cs.get("citations", [])
        c_summary = json.dumps(
            [
                {"rank": c.get("rank"), "chunkId": c.get("chunkId"), "documentId": c.get("documentId")}
                for c in (cits or []) if isinstance(c, Mapping)
            ],
            ensure_ascii=False,
        )
        bg = str(r.get("blindGroup") or f"ARM_{r.get('arm') or 'NA'}")
        cards.append({
            "itemId": f"SC-{idx:04d}",
            "blindGroup": bg,
            "questionRef": str(r.get("itemKey") or r.get("item_key") or ""),
            "question": str(r.get("question") or ""),
            "visibleAnswer": str(r.get("visibleAnswer") or ""),
            "outcome": str(r.get("outcome") or ""),
            "status": str(r.get("status") or ""),
            "errorCode": str(r.get("errorCode") or ""),
            "latencyMs": r.get("latencyMs"),
            "citationsJson": c_summary,
        })
    return cards


def write_scorecards_csv(cards: Sequence[Mapping[str, Any]], path: Path | str) -> None:
    fields = [
        "itemId", "blindGroup", "questionRef", "question", "visibleAnswer",
        "outcome", "status", "errorCode", "latencyMs", "citationsJson",
    ]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for c in cards:
            w.writerow({k: c.get(k) for k in fields})


def _write_json_out(data: Mapping[str, Any], out_path: str | None) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="g5a_eval_core.py",
        description="G5-A 离线 A～F 指标、盲测技术锁、盲评统计与报告（纯标准库）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("arms", help="输出基线 §5.8 A～F 机器可读臂配置 JSON")
    pa.set_defaults(handler=_cmd_arms)

    ps = sub.add_parser("summarize", help="汇总 runs JSONL（P50/P95 含+∞、Hit@K、引用、token/费用）")
    ps.add_argument("--runs", required=True, help="runs JSONL 路径")
    ps.add_argument("--with-gold", action="store_true", help="显式开启金标指标（须同时提供 --gold）")
    ps.add_argument("--gold", help="金标 JSONL/JSON（仅 --with-gold 且非 --blind-sealed 时读取）")
    ps.add_argument("--blind-sealed", action="store_true", help="盲测封存模式：拒绝任何 gold_* 字段与金标入参")
    ps.add_argument("--summary-only", action="store_true", help="仅输出聚合指标（不含逐题正文/引用/明细）")
    ps.add_argument("--include-item-details", action="store_true", help="非盲且非 summary-only 时输出匿名 itemKey 状态明细")
    ps.add_argument("--unblind-map", help="匿名组号 -> A～F 映射 JSON（须配合 --allow-unblind）")
    ps.add_argument("--allow-unblind", action="store_true", help="显式允许揭示组名")
    ps.add_argument("--latency-field", default="latencyMs", help="延迟字段名（默认 latencyMs，可选 firstSentenceMs）")
    ps.add_argument("--partial-sample", action="store_true", help="显式标记 partialSample=true")
    ps.add_argument("--out", help="汇总 JSON 写出路径")
    ps.set_defaults(handler=_cmd_summarize)

    pb = sub.add_parser("blind-review", help="双人盲评 + 仲裁 + Cohen's κ + Wilson CI 汇总")
    pb.add_argument("--ratings", required=True, help="评分 CSV 或 JSONL 路径")
    pb.add_argument("--unblind-map", help="匿名组号 -> A～F 映射 JSON（须配合 --allow-unblind）")
    pb.add_argument("--allow-unblind", action="store_true", help="显式允许揭示组名")
    pb.add_argument("--arbitrator-ids", default="", help="仲裁人 reviewerId 列表（逗号分隔）")
    pb.add_argument("--expected-cards", type=int, default=None, help="预期盲评卡片总数（用于未覆盖计数）")
    pb.add_argument("--out", help="盲评汇总 JSON 写出路径")
    pb.set_defaults(handler=_cmd_blind_review)

    pc = sub.add_parser(
        "export-scorecards",
        help="由 runs JSONL 导出打乱顺序的匿名评分卡 CSV（仅供授权评审人，禁发调参人）",
    )
    pc.add_argument("--runs", required=True)
    pc.add_argument("--out", required=True, help="评分卡 CSV 输出路径")
    pc.add_argument("--seed", type=int, default=None, help="打乱种子（复现用；不传则系统随机）")
    pc.set_defaults(handler=_cmd_export_scorecards)

    pr = sub.add_parser("report", help="由汇总 JSON 生成 Markdown 报告片段")
    pr.add_argument("--summary", required=True, help="summarize 输出的 JSON")
    pr.add_argument("--blind-summary", help="blind-review 输出的 JSON（可选）")
    pr.add_argument("--freeze", help="冻结/运行环境清单 JSON（可选）")
    pr.add_argument("--notes", help="备注文本或备注文本文件路径（可选）")
    pr.add_argument("--include-item-details", action="store_true", help="渲染 summary 中已有的 itemDetails")
    pr.add_argument("--out", required=True, help="Markdown 输出路径")
    pr.set_defaults(handler=_cmd_report)
    return p


def _cmd_arms(_args: argparse.Namespace) -> int:
    _write_json_out({"arms": ARM_CONFIGS, "baselineTargets": BASELINE_TARGETS}, None)
    return 0


def _cmd_summarize(args: argparse.Namespace) -> int:
    if args.blind_sealed and (args.with_gold or args.gold):
        raise BlindIsolationError("--blind-sealed 模式禁止同时指定 --with-gold 或 --gold（防止调参人偷看金标）")
    if args.with_gold and not args.gold:
        raise ValueError("--with-gold 必须同时提供 --gold 文件路径")
    runs = load_jsonl(args.runs)
    unblind_map = load_unblind_map(args.unblind_map)
    gold_by_key = None
    if args.with_gold and not args.blind_sealed:
        gold_by_key = load_gold_file(args.gold)
    summary = summarize_runs(
        runs,
        gold_by_key=gold_by_key,
        with_gold=bool(args.with_gold and not args.blind_sealed),
        blind_sealed=bool(args.blind_sealed),
        summary_only=bool(args.summary_only),
        include_item_details=bool(args.include_item_details),
        unblind_map=unblind_map,
        allow_unblind=bool(args.allow_unblind),
        latency_field=args.latency_field,
        partial_sample=True if args.partial_sample else None,
    )
    _write_json_out(summary, args.out)
    return 0


def _cmd_blind_review(args: argparse.Namespace) -> int:
    rows = load_ratings_file(args.ratings)
    unblind_map = load_unblind_map(args.unblind_map)
    arb_ids = [s.strip() for s in (args.arbitrator_ids or "").split(",") if s.strip()]
    summary = summarize_blind_reviews(
        rows,
        unblind_map=unblind_map,
        allow_unblind=bool(args.allow_unblind),
        arbitrator_ids=arb_ids,
        expected_cards=args.expected_cards,
    )
    _write_json_out(summary, args.out)
    return 0


def _cmd_export_scorecards(args: argparse.Namespace) -> int:
    runs = load_jsonl(args.runs)
    cards = export_scorecards(runs, seed=args.seed)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    write_scorecards_csv(cards, args.out)
    sys.stdout.write(f"[g5a] 已导出 {len(cards)} 张匿名评分卡到 {args.out}\n")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    with Path(args.summary).open("r", encoding="utf-8-sig") as f:
        summary = json.load(f)
    blind_summary = None
    if args.blind_summary:
        with Path(args.blind_summary).open("r", encoding="utf-8-sig") as f:
            blind_summary = json.load(f)
    freeze_manifest = None
    if args.freeze:
        with Path(args.freeze).open("r", encoding="utf-8-sig") as f:
            freeze_manifest = json.load(f)
    notes = args.notes
    if notes and "\n" not in notes and len(notes) < 240:
        try:
            p_note = Path(notes)
            if p_note.is_file():
                notes = p_note.read_text(encoding="utf-8")
        except OSError:
            pass
    md = build_markdown_report(
        summary,
        blind_summary=blind_summary,
        freeze_manifest=freeze_manifest,
        notes=notes,
        include_item_details=bool(args.include_item_details),
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8", newline="\n")
    sys.stdout.write(f"[g5a] 报告已写出：{out_path}\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.handler(args))
    except (BlindIsolationError, ValueError) as exc:
        sys.stderr.write(f"[g5a] 拒绝执行：{exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
