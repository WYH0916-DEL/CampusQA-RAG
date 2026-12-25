"""兼容层：唯一实现已下沉 campusqa_shared.rag.trace_summary（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.trace_summary import (
    RRF_K,
    EvidenceCandidate,
    build_candidate_snapshots,
    compute_rrf_order,
    snapshot_route_hits,
)

__all__ = [
    "EvidenceCandidate",
    "RRF_K",
    "snapshot_route_hits",
    "compute_rrf_order",
    "build_candidate_snapshots",
]
