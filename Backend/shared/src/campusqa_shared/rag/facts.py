"""按分句提取可直接比对的政策事实，保留主体、动作和限制条件。"""

from __future__ import annotations

import re
from collections.abc import Iterator
from decimal import Decimal

_CLAUSE = re.compile(r"[。；;！!？?\n]+")
_CONTRAST = re.compile(r"[，,]+|但是|但|而且|并且")
_NEGATIVE = r"不允许|不可以|不准|不得|不可|禁止|严禁|不予|不能|不许|不支持|不开放"
_MODAL = re.compile(rf"(?P<deny>{_NEGATIVE})|允许|可以|准许|可(?!能|见|行|靠|用性)")
_LIMIT_MARKER = re.compile(
    r"最多|最少|上限|下限|限借|不超过|不少于|不低于|不高于|≥|≤|限额|可借|限为"
)
_LIMIT = re.compile(
    r"(?<![\d.])(?P<number>\d+(?:\.\d+)?)(?P<unit>本|册|件|次|天|日|小时|学分|分|元|%|％)"
    r"|(?<=绩点)(?:不低于|不高于|不少于|不超过|为|≥|≤)(?P<gpa>\d+(?:\.\d+)?)"
)


def clauses(text: str) -> Iterator[str]:
    for part in _CLAUSE.split(text):
        if clause := re.sub(r"\s+", "", part):
            yield clause


def permissions(clause: str) -> Iterator[tuple[str, bool]]:
    """允许甲借书、甲可以借书归为同一事项，先匹配完整否定词。"""
    for part in _CONTRAST.split(clause):
        for match in _MODAL.finditer(part):
            action = part[match.end() :]
            if action or match["deny"]:
                yield part[: match.start()] + action, match["deny"] is None


def limits(clause: str) -> Iterator[tuple[str, Decimal]]:
    # 仅比对带明确限制的同一模板，每次只替换一个值，保留其余条件与单位。
    if not _LIMIT_MARKER.search(clause):
        return
    for match in _LIMIT.finditer(clause):
        group = "gpa" if match["gpa"] else "number"
        key = clause[: match.start(group)] + "#" + clause[match.end(group) :]
        yield key, Decimal(match[group])
