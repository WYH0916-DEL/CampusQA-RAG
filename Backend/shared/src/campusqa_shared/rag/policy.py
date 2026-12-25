"""政策范围前置分流与适用性判定基础端口实现。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from campusqa_shared.rag.contracts import (
    ConflictVerdict,
    PolicyJudgePort,
    PolicyVerdict,
    SemanticFrame,
)

# 涉及个人学业数据/代办请求：知识库无个人数据接口，按 unsupported 受控回复（TC22）。
_UNSUPPORTED_PATTERNS = (
    re.compile(r"我的(个人)?(绩点|成绩|排名|课表|学分|档案)"),
    re.compile(r"帮我(代办|报名|抢课|请假|缴费)"),
    re.compile(r"查(一下)?我的"),
)


def classify_scope_question(question: str) -> str | None:
    """返回非 None 表示政策前置短路结论（当前仅 unsupported）。"""

    if any(p.search(question) for p in _UNSUPPORTED_PATTERNS):
        return "unsupported"
    return None


class BasicPolicyJudge(PolicyJudgePort):
    """基础适用性复核：已知条件与候选元数据的硬一致性二次检查。"""

    def check_policy_conditions(
        self,
        *,
        meta: Mapping[str, Any],
        frame: SemanticFrame,
        on_date: date,
    ) -> PolicyVerdict:
        audiences = meta.get("audiences") or ()
        if frame.audience and audiences and frame.audience not in audiences:
            return PolicyVerdict(False, "audience_mismatch")
        grades = meta.get("grades") or ()
        if frame.grade is not None and grades and frame.grade not in grades:
            return PolicyVerdict(False, "grade_mismatch")
        campuses = meta.get("campuses") or ()
        if frame.campus and campuses and frame.campus not in campuses:
            return PolicyVerdict(False, "campus_mismatch")
        valid_from = meta.get("valid_from")
        valid_to = meta.get("valid_to")
        if valid_from is not None and on_date < valid_from:
            return PolicyVerdict(False, "before_valid_from")
        if valid_to is not None and on_date > valid_to:
            return PolicyVerdict(False, "after_valid_to")
        return PolicyVerdict(True)


def assess_conflicts(candidates: list[Any]) -> ConflictVerdict:
    """基础冲突检测占位边界：可核实数值互斥由后续治理规则包细化，不凭相似度猜冲突。"""

    _ = candidates
    return ConflictVerdict(False)
