#!/usr/bin/env python3
"""切片丁离线 shadow 回放脚本（纯离线、支持 --dry-run、路线 B 仅作脚本内对照基线）。

严禁用于 G5-A 80 封存盲题、金标或封存 runs 答案回放。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

try:
    from campusqa_shared.rag.shadow_nli import ShadowNliClient
except ImportError:
    shared_src = Path(__file__).resolve().parents[1] / "Backend" / "shared" / "src"
    sys.path.insert(0, str(shared_src))
    from campusqa_shared.rag.shadow_nli import ShadowNliClient

PREMISE_MODES = ("full_chunk", "sentence")
_SENT_SPLIT_RE = re.compile(r"(?<=[。；！？\n])")
_DIGIT_RE = re.compile(r"\d")
_CJK_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,8}")
_EXEMPT_RE = re.compile(r"无需|无须|不必|不用")
_ANTONYM_PAIRS = (
    ("线上", "线下"),
    ("网上", "窗口"),
    ("开放", "闭馆"),
    ("开放", "关闭"),
    ("现场", "线上"),
)


def wilson_95_interval(k: int, n: int, z: float = 1.959963984540054) -> dict[str, float | None]:
    if n <= 0:
        return {"low": None, "high": None}
    phat = k / n
    denom = 1.0 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    margin = (z * math.sqrt((phat * (1 - phat) + z * z / (4 * n)) / n)) / denom
    return {"low": max(0.0, center - margin), "high": min(1.0, center + margin)}


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(text or "") if s and s.strip()]


def premise_pairs_for_mode(premises: list[str], mode: str) -> list[tuple[int, str]]:
    if mode not in PREMISE_MODES:
        raise ValueError(f"非法 premise_mode：{mode}，须为 {PREMISE_MODES}")
    out: list[tuple[int, str]] = []
    for idx, prem in enumerate(premises):
        text = str(prem or "").strip()
        if not text:
            continue
        if mode == "full_chunk":
            out.append((idx, text))
        else:
            for sent in split_sentences(text):
                out.append((idx, sent))
    return out


def route_b_baseline(claim: str, premises: list[str]) -> dict[str, Any]:
    """离线受控槽位符号基线（保守避让数字域与切片甲义务词，仅作对照不进 shared 包）。"""

    joined = " ".join(premises)
    if _DIGIT_RE.search(claim) or _DIGIT_RE.search(joined):
        return {"label": "skipped", "wouldBlock": False, "skipReason": "skip_numeric_dir"}
    if _EXEMPT_RE.search(claim):
        return {"label": "skipped", "wouldBlock": False, "skipReason": "skip_slice_a_deontic"}
    terms = {t for t in _CJK_TERM_RE.findall(joined) if t in claim}
    for a, b in _ANTONYM_PAIRS:
        for pos_word, neg_word in ((a, b), (b, a)):
            if pos_word in joined and neg_word in claim and terms:
                return {"label": "contradiction", "wouldBlock": True, "skipReason": None}
    return {"label": "neutral", "wouldBlock": False, "skipReason": None}


def _confusion_summary(tp: int, fp: int, fn: int, tn: int) -> dict[str, Any]:
    n_fp_denom = fp + tn
    n_recall_denom = tp + fn
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "incrementalRecall": (tp / n_recall_denom) if n_recall_denom else None,
        "falsePositiveCount": fp,
        "normalControlCount": n_fp_denom,
        "falsePositiveRate": (fp / n_fp_denom) if n_fp_denom else None,
        "falsePositiveWilson95": wilson_95_interval(fp, n_fp_denom),
    }


async def replay_cases(
    cases: list[dict[str, Any]],
    *,
    client: ShadowNliClient | None = None,
    premise_mode: str = "full_chunk",
    dry_run: bool = False,
) -> dict[str, Any]:
    if premise_mode not in PREMISE_MODES:
        raise ValueError(f"非法 premise_mode：{premise_mode}")

    upstream_blocked = 0
    upstream_ok_count = 0
    nli_skipped_count = 0
    skipped_by_reason: Counter[str] = Counter()
    tp = fp = fn = tn = 0
    rb_tp = rb_fp = rb_fn = rb_tn = 0
    rb_skips: Counter[str] = Counter()

    for case in cases:
        claim = str(case.get("claim") or case.get("hypothesis") or "")
        premises = [str(p or "") for p in (case.get("premises") or [])]
        upstream_ok = bool(case.get("upstreamOk", True)) and str(
            case.get("upstreamReason", "ok")
        ) == "ok"
        if not upstream_ok:
            upstream_blocked += 1
            continue

        upstream_ok_count += 1
        is_contra = str(case.get("groundTruth") or "") == "contradiction"

        rb = route_b_baseline(claim, premises)
        if rb["skipReason"]:
            rb_skips[str(rb["skipReason"])] += 1
        if rb["wouldBlock"] and is_contra:
            rb_tp += 1
        elif rb["wouldBlock"]:
            rb_fp += 1
        elif is_contra:
            rb_fn += 1
        else:
            rb_tn += 1

        would_block = False
        if dry_run or client is None:
            nli_skipped_count += 1
        else:
            sub_pairs = premise_pairs_for_mode(premises, premise_mode)
            if not sub_pairs:
                would_block = False
            else:
                res = await client.evaluate_claim(claim, [p for _, p in sub_pairs])
                if getattr(res, "skipped", None) or not getattr(res, "ok", False):
                    nli_skipped_count += 1
                    skipped_by_reason[str(getattr(res, "skipped", None) or "http_error")] += 1
                    would_block = False
                else:
                    would_block = bool(res.wouldBlock)

        if would_block and is_contra:
            tp += 1
        elif would_block and not is_contra:
            fp += 1
        elif not would_block and is_contra:
            fn += 1
        else:
            tn += 1

    nli_metrics = _confusion_summary(tp, fp, fn, tn)
    rb_metrics = _confusion_summary(rb_tp, rb_fp, rb_fn, rb_tn)
    return {
        "premiseMode": premise_mode,
        "dryRun": bool(dry_run or client is None),
        "caseCount": len(cases),
        "upstreamOkCount": upstream_ok_count,
        "upstreamBlockedCount": upstream_blocked,
        "nliEvaluatedCount": upstream_ok_count - nli_skipped_count,
        "nliSkippedCount": nli_skipped_count,
        "nliSkipped": bool(dry_run or client is None or nli_skipped_count > 0),
        "skippedByReason": dict(skipped_by_reason),
        "incrementalRecall": nli_metrics["incrementalRecall"],
        "falsePositiveRate": nli_metrics["falsePositiveRate"],
        "falsePositiveWilson95": nli_metrics["falsePositiveWilson95"],
        "confusion": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
        },
        "routeB": {**rb_metrics, "skippedByReason": dict(rb_skips)},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NLI shadow 离线回放（严禁用 G5-A 盲题）")
    parser.add_argument("--input", required=True, help="非盲合成样本 JSONL 路径")
    parser.add_argument("--base-url", default="", help="已存在 NLI 服务地址（白名单校验）")
    parser.add_argument("--model-id", default="nli-model")
    parser.add_argument("--premise-mode", choices=list(PREMISE_MODES), default="full_chunk")
    parser.add_argument(
        "--dry-run", action="store_true", help="不调 NLI 服务只跑路线 B 对照并标 nliSkipped"
    )
    parser.add_argument("--out", default="", help="聚合 JSON 输出路径（可选）")
    args = parser.parse_args(argv)

    cases = [
        json.loads(line)
        for line in Path(args.input).read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    client: ShadowNliClient | None = None
    if args.base_url and not args.dry_run:
        client = ShadowNliClient(base_url=args.base_url, model_id=args.model_id)
    summary = asyncio.run(
        replay_cases(cases, client=client, premise_mode=args.premise_mode, dry_run=args.dry_run)
    )
    text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
