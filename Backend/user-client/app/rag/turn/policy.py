"""兼容层：唯一实现已下沉 campusqa_shared.rag.policy（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.policy import (
    BasicPolicyJudge,
    ConflictVerdict,
    PolicyJudgePort,
    PolicyVerdict,
    SemanticFrame,
    assess_conflicts,
    classify_scope_question,
)

__all__ = [
    "ConflictVerdict",
    "PolicyJudgePort",
    "PolicyVerdict",
    "SemanticFrame",
    "classify_scope_question",
    "BasicPolicyJudge",
    "assess_conflicts",
]
