"""兼容层：唯一实现已下沉 campusqa_shared.rag.frame（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.frame import (
    AUDIENCE_LABELS,
    AUDIENCE_ORDER,
    CLARIFY_RULE_VERSION,
    DEFAULT_TOPIC_NAME,
    TOPIC_KEYWORDS,
    EvidenceCandidate,
    FrameResolver,
    SemanticFrame,
    classify_topic_name,
    decide_clarification,
    extract_slots,
    parse_raw_frame,
)

__all__ = [
    "CLARIFY_RULE_VERSION",
    "EvidenceCandidate",
    "SemanticFrame",
    "AUDIENCE_ORDER",
    "AUDIENCE_LABELS",
    "TOPIC_KEYWORDS",
    "DEFAULT_TOPIC_NAME",
    "classify_topic_name",
    "extract_slots",
    "parse_raw_frame",
    "FrameResolver",
    "decide_clarification",
]
