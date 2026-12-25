"""兼容层：唯一实现已下沉 campusqa_shared.rag.verify（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.verify import (
    EvidenceCandidate,
    GroundingVerifier,
    Outcome,
    UnitVerification,
    decide_final_outcome,
)

__all__ = [
    "EvidenceCandidate",
    "Outcome",
    "UnitVerification",
    "GroundingVerifier",
    "decide_final_outcome",
]
