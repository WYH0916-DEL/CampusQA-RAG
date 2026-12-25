"""兼容层：唯一实现已下沉 campusqa_shared.rag.rerank（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.rerank import (
    EvidenceCandidate,
    RagConfig,
    RerankDegradedFailure,
    RerankPort,
    RerankResult,
    RerankUnavailableError,
    UnavailableReranker,
    apply_experiment_rerank,
    apply_rerank,
    has_independent_corroboration,
)

__all__ = [
    "EvidenceCandidate",
    "RerankPort",
    "RagConfig",
    "RerankUnavailableError",
    "RerankDegradedFailure",
    "UnavailableReranker",
    "RerankResult",
    "has_independent_corroboration",
    "apply_rerank",
    "apply_experiment_rerank",
]
