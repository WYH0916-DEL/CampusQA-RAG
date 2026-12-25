"""兼容层：唯一实现已下沉 campusqa_shared.rag.contracts（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.contracts import (
    CLARIFY_RULE_VERSION,
    PROMPT_VERSION,
    ConflictVerdict,
    EmbeddingPort,
    EvidenceCandidate,
    Outcome,
    PolicyJudgePort,
    PolicyVerdict,
    RagConfig,
    RagConfigSnapshot,
    RerankPort,
    SemanticFrame,
)

__all__ = [
    "RagConfig",
    "CLARIFY_RULE_VERSION",
    "PROMPT_VERSION",
    "Outcome",
    "SemanticFrame",
    "EvidenceCandidate",
    "RagConfigSnapshot",
    "EmbeddingPort",
    "RerankPort",
    "PolicyVerdict",
    "ConflictVerdict",
    "PolicyJudgePort",
]
