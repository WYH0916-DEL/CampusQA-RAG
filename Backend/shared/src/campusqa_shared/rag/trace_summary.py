"""用户端检索候选 trace 快照纯函数：双路名次、RRF 并集排名与淘汰环节留痕。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.retrieve import RRF_K

_MAX_CANDIDATES = 100
_ALLOWED_OVERRIDES = frozenset({"clarify_short_circuit", "no_fused_candidates"})


def _finite_score(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def snapshot_route_hits(
    vector_hits: Sequence[EvidenceCandidate],
    fulltext_hits: Sequence[EvidenceCandidate],
) -> dict[int, dict[str, Any]]:
    """在 rrf_fuse 原地合并对象前快照各路名次与原始分（键 chunk_id 为内部 int）。"""

    snapshot: dict[int, dict[str, Any]] = {}
    for rank, item in enumerate(vector_hits, start=1):
        cid = int(item.chunk_id)
        entry = snapshot.get(cid)
        if entry is None:
            entry = {
                "chunkId": str(cid),
                "documentId": str(item.document_id),
                "docTitle": str(item.doc_title)[:200],
                "vecRank": rank,
                "vecScore": _finite_score(item.vector_score),
                "textRank": None,
                "textScore": None,
            }
            snapshot[cid] = entry
        elif entry["vecRank"] is None:
            entry["vecRank"] = rank
            entry["vecScore"] = _finite_score(item.vector_score)

    for rank, item in enumerate(fulltext_hits, start=1):
        cid = int(item.chunk_id)
        entry = snapshot.get(cid)
        if entry is None:
            entry = {
                "chunkId": str(cid),
                "documentId": str(item.document_id),
                "docTitle": str(item.doc_title)[:200],
                "vecRank": None,
                "vecScore": None,
                "textRank": rank,
                "textScore": _finite_score(item.fulltext_score),
            }
            snapshot[cid] = entry
        elif entry["textRank"] is None:
            entry["textRank"] = rank
            entry["textScore"] = _finite_score(item.fulltext_score)

    return snapshot


def compute_rrf_order(
    route_snapshot: Mapping[int, Mapping[str, Any]], *, k: int = RRF_K
) -> list[tuple[int, float, int]]:
    """对去重并集计算与 rrf_fuse 同式的 RRF 分及并集名次，返回 (cid, score, rrfRank)。"""

    scored: list[tuple[int, float]] = []
    for cid, entry in route_snapshot.items():
        vec_rank = entry.get("vecRank")
        text_rank = entry.get("textRank")
        score = 0.0
        if isinstance(vec_rank, int) and vec_rank > 0:
            score += 1.0 / (k + vec_rank)
        if isinstance(text_rank, int) and text_rank > 0:
            score += 1.0 / (k + text_rank)
        scored.append((int(cid), score))
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return [(cid, score, rank) for rank, (cid, score) in enumerate(scored, start=1)]


def build_candidate_snapshots(
    route_snapshot: Mapping[int, Mapping[str, Any]],
    *,
    fused_raw: Sequence[EvidenceCandidate],
    policy_kept_ids: set[int],
    selected: Sequence[EvidenceCandidate],
    rerank_skipped_by_config: bool,
    drop_override: str | None = None,
    rerank_logits: Mapping[int, float] | None = None,
    rerank_scores_all: Mapping[int, float] | None = None,
    rerank_threshold: float | None = None,
) -> list[dict[str, Any]]:
    """生成写入 chat_messages.trace["candidates"] 的有界候选事实快照。"""

    override = drop_override if drop_override in _ALLOWED_OVERRIDES else None
    fused_ids = {int(c.chunk_id) for c in fused_raw}
    selected_map = {int(c.chunk_id): c for c in selected}
    rerank_ranks = {cid: index for index, cid in enumerate(selected_map, start=1)}
    results: list[dict[str, Any]] = []

    for cid, rrf_score, rrf_rank in compute_rrf_order(route_snapshot):
        base = route_snapshot[cid]
        kept = cid in selected_map
        fusion_kept = cid in fused_ids
        policy_excluded = fusion_kept and cid not in policy_kept_ids

        drop_reason: str | None
        if kept:
            drop_reason = None
        elif not fusion_kept:
            drop_reason = "fusion_top20_cutoff"
        elif policy_excluded:
            drop_reason = "policy_filter"
        elif override is not None:
            drop_reason = override
        elif rerank_skipped_by_config:
            drop_reason = "rerank_disabled_topk_cutoff"
        else:
            drop_reason = "rerank_threshold_or_topk_cutoff"

        selected_item = selected_map.get(cid)
        rerank_score = (
            None
            if rerank_skipped_by_config or selected_item is None
            else _finite_score(selected_item.rerank_score)
        )
        results.append(
            {
                "chunkId": str(cid),
                "documentId": str(base["documentId"]),
                "docTitle": base["docTitle"],
                "vecRank": base["vecRank"],
                "vecScore": base["vecScore"],
                "textRank": base["textRank"],
                "textScore": base["textScore"],
                "rrfScore": rrf_score,
                "rrfRank": rrf_rank,
                "rerankScore": rerank_score,
                "rerankRank": rerank_ranks.get(cid),
                "rerankLogit": (
                    _finite_score(rerank_logits.get(cid))
                    if rerank_logits is not None and cid in rerank_logits
                    else None
                ),
                "rerankPassed": (
                    _finite_score(rerank_scores_all.get(cid)) is not None
                    and rerank_scores_all[cid] >= rerank_threshold
                    if rerank_scores_all is not None
                    and cid in rerank_scores_all
                    and rerank_threshold is not None
                    else None
                ),
                "kept": kept,
                "fusionKept": fusion_kept,
                "policyExcluded": policy_excluded,
                "dropReason": drop_reason,
            }
        )
        if len(results) >= _MAX_CANDIDATES:
            break

    return results
