"""政策范围前置分流与适用性判定基础端口实现。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from campusqa_shared.rag.contracts import (
    ConflictVerdict,
    EvidenceCandidate,
    PolicyJudgePort,
    PolicyVerdict,
    SemanticFrame,
)
from campusqa_shared.rag.facts import clauses, limits, permissions

# 涉及个人学业数据/代办请求：知识库无个人数据接口，按 unsupported 受控回复（TC22）。
_UNSUPPORTED_PATTERNS = (
    re.compile(r"我的(个人)?(绩点|成绩|排名|课表|学分|档案)"),
    re.compile(r"帮我(代办|报名|抢课|请假|缴费)"),
    re.compile(r"查(一下)?我的"),
)


def _campus_key(value: Any) -> str:
    # 数据库规范校区值可能不带“校区”后缀（如“松山湖”），检索/判定按去后缀等价比较。
    return str(value).strip().removesuffix("校区")


def classify_scope_question(question: str) -> str | None:
    """返回非 None 表示政策前置短路结论（当前仅 unsupported）。"""

    # 询问查询入口、核算方式与申请流程只需公开规则。逐句处理，避免混合请求漏判。
    for clause in re.split(r"[，,。！？!?；;\n]|(?:并且|顺便|以及|然后)", question):
        if not any(p.search(clause) for p in _UNSUPPORTED_PATTERNS):
            continue
        if re.fullmatch(
            r"(?:请问)?(?:我的(?:个人)?(?:绩点|成绩|排名|课表|学分|档案)"
            r"(?:是)?(?:怎么|如何|在哪(?:里|儿)?|在哪里可以)(?:查(?:询|看)?|算|计算|核算|认定|复核|申请复核)"
            r"|(?:我)?(?:怎么|如何|在哪(?:里|儿)?)(?:可以|能)?查(?:询|看)?我的(?:绩点|成绩|排名|课表|学分|档案)"
            r"|我的(?:绩点|成绩|学分)(?:计算方式|计算方法|认定规则|查询入口)(?:是什么)?)"
            r"[的呢啊呀]*", clause.strip()
        ):
            continue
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
        if (
            frame.campus and campuses
            and _campus_key(frame.campus) not in {_campus_key(value) for value in campuses}
        ):
            return PolicyVerdict(False, "campus_mismatch")
        valid_from = meta.get("valid_from")
        valid_to = meta.get("valid_to")
        if valid_from is not None and on_date < valid_from:
            return PolicyVerdict(False, "before_valid_from")
        if valid_to is not None and on_date > valid_to:
            return PolicyVerdict(False, "after_valid_to")
        return PolicyVerdict(True)


def assess_conflicts(candidates: Sequence[EvidenceCandidate]) -> ConflictVerdict:
    """仅对已通过适用性过滤的同范围、同事项条款给出可引用的冲突对。"""
    seen: dict[tuple, tuple[bool | Decimal, int, str]] = {}
    for index, candidate in enumerate(candidates, 1):
        scope = (
            candidate.topic_id,
            frozenset(candidate.audiences),
            frozenset(candidate.grades),
            frozenset(candidate.campuses),
        )
        for clause in clauses(candidate.content):
            for kind, facts in (
                ("permission", permissions(clause)),
                ("limit", limits(clause)),
            ):
                for key, value in facts:
                    previous, rank, text = seen.setdefault(
                        (scope, kind, key), (value, index, clause)
                    )
                    if previous != value:
                        return ConflictVerdict(
                            True, kind, ((rank, text), (index, clause))
                        )
    return ConflictVerdict(False)
