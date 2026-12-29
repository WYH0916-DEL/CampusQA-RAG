"""句级证据校验（标签、数值、比较方向、许可与禁止）与 outcome 收敛。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from campusqa_shared.rag.contracts import EvidenceCandidate, Outcome
from campusqa_shared.rag.embeddings import tokenize_lexical
from campusqa_shared.rag.facts import clauses, permissions

_LABEL_RE = re.compile(r"\[(\d+)\]")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# 排除“第3轮/第2条”等序数指代词与句首列表序号，不把序号数字误判为政策事实数值。
_ORDINAL_PREFIX_RE = re.compile(r"第\s*\d+\s*[轮条项次点]")
_DIRECTION_RE = re.compile(
    r"不低于|不少于|不高于|不超过|大于等于|小于等于|≥|≤|以上|以下|高于|低于"
)
_GE_WORDS = frozenset({"不低于", "不少于", "大于等于", "≥", "以上"})


@dataclass(frozen=True, slots=True)
class UnitVerification:
    ok: bool
    reason: str
    evidence_indices: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ClaimAtom:
    """带明确业务单位/量纲的数值主张；条款序号/文号/年份不进入原子事实。"""

    subject: str
    value: float
    unit: str
    comparator: str = ""
    condition: str = ""
    scope: str = ""


_CLAIM_UNIT_RE = re.compile(
    r"\s*(万元|个月|小时|分钟|学时|学分|绩点|元|天|日|月|年|本|册|人|名|个|项|门|次|周|%|％)"
)
_CLAIM_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]")
_UNIT_CANONICAL = {"日": "天", "个月": "月", "册": "本", "％": "%", "名": "人"}
_QUESTION_PREFIX_RE = re.compile(r"^(?:请问|问|该|此|这|那)+")
_TRAILING_FUNCTION_RE = re.compile(r"(?:达到|达|有|需|须|应|要|为|是)$")


def _canonical_unit(unit: str) -> str:
    return _UNIT_CANONICAL.get(unit, unit)


def _claim_subject(prefix: str) -> str:
    """规范化数值前的宾语/动作片段；去掉方向词、疑问前缀与末尾系动词。"""

    text = _DIRECTION_RE.sub("", prefix)
    text = re.sub(r"\s+", "", text)
    text = text.rstrip("为是")
    text = _QUESTION_PREFIX_RE.sub("", text)
    # “申请条件为绩点”取最后一个“为/是”后的中心语；“修业年限为”先 rstrip 已保留“修业年限”。
    for separator in ("为", "是"):
        if separator in text:
            tail = text.rsplit(separator, 1)[1]
            if tail:
                text = tail
    text = _TRAILING_FUNCTION_RE.sub("", text)
    return text


def _subjects_match(claim_subject: str, evidence_subject: str) -> bool:
    if not claim_subject or not evidence_subject:
        return False
    if claim_subject == evidence_subject:
        return True
    # 允许引用原句带有更长的限定前缀/中心语（如“学业奖学金申请绩点”与“绩点”）。
    if len(claim_subject) >= 2 and evidence_subject.endswith(claim_subject):
        return True
    return len(evidence_subject) >= 2 and claim_subject.endswith(evidence_subject)


class ClaimBinder:
    """纯函数主张—证据槽位绑定：按对象、值、单位三元组对齐，不跨事项借用数字。"""

    def extract(self, text: str) -> list[ClaimAtom]:
        atoms: list[ClaimAtom] = []
        for clause in _CLAIM_CLAUSE_SPLIT_RE.split(text):
            for match in _NUMBER_RE.finditer(clause):
                raw_number = match.group(0)
                unit_match = _CLAIM_UNIT_RE.match(clause, match.end())
                if unit_match is None:
                    continue
                unit = _canonical_unit(unit_match.group(1))
                value = float(raw_number)
                # 四位年份/年度是时间点，不是可互换的业务数量主张。
                if unit == "年" and len(raw_number) == 4 and 1900 <= value <= 2100:
                    continue
                prefix = clause[: match.start()]
                subject = _claim_subject(prefix)
                if not subject:
                    continue
                comparator_match = list(_DIRECTION_RE.finditer(prefix[-12:]))
                comparator = ""
                if comparator_match:
                    word = comparator_match[-1].group(0)
                    comparator = "ge" if word in _GE_WORDS else "le"
                atoms.append(
                    ClaimAtom(
                        subject=subject,
                        value=value,
                        unit=unit,
                        comparator=comparator,
                        condition="",
                        scope="",
                    )
                )
        return atoms

    def bind(self, claim_text: str, evidence_text: str) -> str | None:
        claim_atoms = self.extract(claim_text)
        if not claim_atoms:
            return None
        evidence_atoms = self.extract(evidence_text)
        for atom in claim_atoms:
            matched = any(
                abs(atom.value - candidate.value) < 1e-6
                and atom.unit == candidate.unit
                and _subjects_match(atom.subject, candidate.subject)
                for candidate in evidence_atoms
            )
            if not matched:
                # 复用既有公开失败语义，避免在未同步契约的情况下新增 reason 枚举。
                return "unsupported_number"
        return None


def _extract_number_pairs(text: str) -> dict[float, set[str]]:
    pairs: dict[float, set[str]] = {}
    for m in _NUMBER_RE.finditer(text):
        val = float(m.group(0))
        window = text[max(0, m.start() - 8) : min(len(text), m.end() + 8)]
        dirs = pairs.setdefault(val, set())
        for dm in _DIRECTION_RE.finditer(window):
            dirs.add("ge" if dm.group(0) in _GE_WORDS else "le")
    return pairs


def _check_policy_text(claim: str, sources: Sequence[str]) -> str | None:
    """按同一主体与动作比较许可方向，禁止借用其他条款的肯定或否定词。"""
    cited_rules: dict[str, set[bool]] = {}
    for source in sources:
        for key, allowed in permissions(source):
            cited_rules.setdefault(key, set()).add(allowed)

    for clause in clauses(claim):
        rules = list(permissions(clause))
        for key, allowed in rules:
            polarities = cited_rules.get(key)
            if polarities == {allowed}:
                continue
            # 允许从“申请绩点不低于3.0”复述同一项申请条件。
            if allowed and clause.endswith("可申请") and not polarities:
                condition = clause.removesuffix("可申请")
                if (
                    _DIRECTION_RE.search(condition)
                    and _NUMBER_RE.search(condition)
                    and any(
                        condition in source
                        and "申请" in source
                        and not any(permissions(source))
                        for source in sources
                    )
                ):
                    continue
            return "permission_mismatch"
        if not rules and not _NUMBER_RE.search(clause):
            if False in cited_rules.get(clause, set()):
                return "permission_mismatch"
            # 无数值、无许可词时，至少应有一处可定位的词汇交集。
            terms = set(tokenize_lexical(clause))
            if terms and not any(
                terms.intersection(tokenize_lexical(s)) for s in sources
            ):
                return "unsupported_text"
    return None


class GroundingVerifier:
    """按标签限定证据来源，逐句复核数值、方向和政策表述。"""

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

        if reason := ClaimBinder().bind(without_labels, evidence_text):
            return UnitVerification(False, reason)

        sources = [source for chunk in cited for source in clauses(chunk.content)]
        if reason := _check_policy_text(without_labels, sources):
            return UnitVerification(False, reason)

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
