"""句级证据校验（标签、数值、比较方向）与 outcome 收敛。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from campusqa_shared.rag.contracts import EvidenceCandidate, Outcome

_LABEL_RE = re.compile(r"\[(\d+)\]")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# 排除“第3轮/第2条”等序数指代词与句首列表序号，不把序号数字误判为政策事实数值。
_ORDINAL_PREFIX_RE = re.compile(r"第\s*\d+\s*[轮条项次点]")
_DIRECTION_RE = re.compile(r"不低于|不少于|不高于|不超过|大于等于|小于等于|≥|≤|以上|以下|高于|低于")
_GE_WORDS = frozenset({"不低于", "不少于", "大于等于", "≥", "以上"})


@dataclass(frozen=True, slots=True)
class UnitVerification:
    ok: bool
    reason: str
    evidence_indices: tuple[int, ...] = ()


def _extract_number_pairs(text: str) -> dict[float, set[str]]:
    pairs: dict[float, set[str]] = {}
    for m in _NUMBER_RE.finditer(text):
        val = float(m.group(0))
        window = text[max(0, m.start() - 8) : min(len(text), m.end() + 8)]
        dirs = pairs.setdefault(val, set())
        for dm in _DIRECTION_RE.finditer(window):
            dirs.add("ge" if dm.group(0) in _GE_WORDS else "le")
    return pairs


class GroundingVerifier:
    """确定性句级校验器：只放行带合法证据标签且数值与方向不冲突的句子。"""

    def verify_unit(
        self,
        sentence: str,
        evidence: Sequence[EvidenceCandidate],
    ) -> UnitVerification:
        raw_labels = [int(x) for x in _LABEL_RE.findall(sentence)]
        if not raw_labels:
            return UnitVerification(False, "missing_label")
        if any(idx < 1 or idx > len(evidence) for idx in raw_labels):
            return UnitVerification(False, "label_out_of_range")

        unique_indices = tuple(sorted(set(raw_labels)))
        cited = [evidence[idx - 1] for idx in unique_indices]
        evidence_text = " ".join(c.content for c in cited)

        without_labels = _ORDINAL_PREFIX_RE.sub("", _LABEL_RE.sub("", sentence))
        sent_numbers = {float(x) for x in _NUMBER_RE.findall(without_labels)}
        ev_pairs = _extract_number_pairs(evidence_text)
        ev_number_values = {float(x) for x in _NUMBER_RE.findall(evidence_text)}

        for num in sent_numbers:
            if not any(abs(num - ev_num) < 1e-6 for ev_num in ev_number_values):
                return UnitVerification(False, "unsupported_number")

        sent_pairs = _extract_number_pairs(without_labels)
        for val, s_dirs in sent_pairs.items():
            for ev_val, e_dirs in ev_pairs.items():
                if abs(val - ev_val) >= 1e-6:
                    continue
                for sd in s_dirs:
                    for ed in e_dirs:
                        if sd != ed:
                            return UnitVerification(False, "direction_mismatch")

        return UnitVerification(True, "ok", unique_indices)


def decide_final_outcome(
    *,
    emitted_sentence_count: int,
    used_citation_count: int,
    blocked_sentence_count: int,
) -> Outcome:
    """收敛最终成功 outcome；若引用数不足绝不允许标 answered/partial。"""

    if emitted_sentence_count > 0 and used_citation_count > 0:
        return Outcome.PARTIAL if blocked_sentence_count > 0 else Outcome.ANSWERED
    return Outcome.REFUSED
