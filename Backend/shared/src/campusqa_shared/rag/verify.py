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
    r"不低于|不少于|不高于|不超过|大于等于|小于等于|至少|最少|最多|至多|≥|≤|以上|以下|高于|低于"
)
_GE_WORDS = frozenset({"不低于", "不少于", "大于等于", "≥", "以上", "至少", "最少"})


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


_CLAIM_UNIT_RE = re.compile(
    r"\s*(个工作日|工作日|万元|个月|小时|分钟|学时|学分|绩点|元|天|日|月|年|本|册|人|名|个|项|门|次|周岁|岁|周|%|％)"
)
_CLAIM_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]")
_UNIT_CANONICAL = {
    "个工作日": "工作日",
    "个月": "月",
    "册": "本",
    "％": "%",
    "名": "人",
    "周岁": "岁",
}
_DATE_RE = re.compile(
    r"(?:\d{4}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*[日号])?"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{1,2}\s*月)"
)
_PRE_GPA_RE = re.compile(
    r"((?:平均学分)?绩点)\s*"
    r"(?:不低于|不高于|不少于|不超过|需达到|应达到|要求|达到|需|须|应|为|是|≥|≤|:|：)?\s*$"
)
_QUESTION_PREFIX_RE = re.compile(r"^(?:请问|问|该|此|这|那)+")
_UNIVERSAL_QUANTIFIER_RE = re.compile(r"^(?:每位|每人|每个|所有|全体)")
_EXPLANATORY_PAREN_RE = re.compile(r"[（(]\s*(?:含|包括|即)[^（）()]*[）)]")
_SUBJECT_MODIFIER_RE = re.compile(
    r"最多|最少|至少|至多|上限|下限|要求|标准|需达到|达到|需|须|应|申请"
)
_TRAILING_FUNCTION_RE = re.compile(r"(?:达到|达|有|需|须|应|要|为|是)$")
_SUBJECT_GENERIC = frozenset(
    {"学分", "学分要求", "金额", "费用", "期限", "要求", "标准", "上限", "下限", "时间", "数量", "总学分", "成绩", "绩点"}
)
_GENERIC_SUFFIXES = ("金额", "费用", "期限", "要求", "标准", "上限", "下限", "数量", "时间")
_SUBJECT_STRIPPABLE_UNITS = (
    "万元", "个月", "小时", "分钟", "学时", "学分", "绩点", "元", "天", "日", "月", "年",
    "本", "册", "人", "名", "个", "项", "门", "次", "周",
)


def _strip_explanatory_parenthetical(text: str) -> str:
    while _EXPLANATORY_PAREN_RE.search(text):
        text = _EXPLANATORY_PAREN_RE.sub("", text)
    return text


def _canonical_unit(unit: str) -> str:
    return _UNIT_CANONICAL.get(unit, unit)


def _claim_subject(prefix: str) -> str:
    """规范化数值前的宾语/动作片段；去掉方向词、疑问前缀与末尾系动词。"""

    text = _strip_explanatory_parenthetical(prefix)
    text = _ORDINAL_PREFIX_RE.sub("", text)
    text = _DIRECTION_RE.sub("", text)
    text = _SUBJECT_MODIFIER_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    text = text.rstrip("为是")
    text = _QUESTION_PREFIX_RE.sub("", text)
    text = _UNIVERSAL_QUANTIFIER_RE.sub("", text)
    # “申请条件为绩点”取最后一个“为/是”后的中心语；“修业年限为”先 rstrip 已保留“修业年限”。
    for separator in ("为", "是"):
        if separator in text:
            tail = text.rsplit(separator, 1)[1]
            if tail:
                text = tail
    text = _TRAILING_FUNCTION_RE.sub("", text)
    return text.strip("：:，,的")


def _subject_variants(subject: str) -> set[str]:
    variants = {subject}
    for unit in _SUBJECT_STRIPPABLE_UNITS:
        if subject.endswith(unit) and len(subject) - len(unit) >= 2:
            variants.add(subject[: -len(unit)])
    return variants


def _is_generic_subject(subject: str) -> bool:
    return (
        not subject
        or subject in _SUBJECT_GENERIC
        or subject.endswith(_GENERIC_SUFFIXES)
    )


def _subjects_match(claim_subject: str, evidence_subject: str) -> bool:
    claim = re.sub(r"[：:，,（）()\s]", "", claim_subject)
    evidence = re.sub(r"[：:，,（）()\s]", "", evidence_subject)
    if not claim or not evidence:
        return False
    if claim == evidence:
        return True
    # 允许更长的限定主语/中心语或末尾单位出现在证据中；泛词/泛中心语只能精确匹配。
    for left in _subject_variants(claim):
        for right in _subject_variants(evidence):
            if left == right:
                return True
            if _is_generic_subject(left) or _is_generic_subject(right):
                continue
            if len(left) >= 2 and right.endswith(left):
                return True
            if len(right) >= 2 and left.endswith(right):
                return True
    return False


class ClaimBinder:
    """纯函数主张—证据槽位绑定：按对象、值、单位三元组对齐，不跨事项借用数字。"""

    def extract(self, text: str) -> list[ClaimAtom]:
        atoms: list[ClaimAtom] = []
        for raw_clause in _CLAIM_CLAUSE_SPLIT_RE.split(text):
            # 掩蔽日期/年度等时间点（保持原字符下标），避免把 9 月 1 日拆成数量+单位。
            clause = _DATE_RE.sub(lambda match: " " * len(match.group(0)), raw_clause)
            for match in _NUMBER_RE.finditer(clause):
                raw_number = match.group(0)
                unit_match = _CLAIM_UNIT_RE.match(clause, match.end())
                value = float(raw_number)
                subject = ""
                unit = ""
                if unit_match is not None:
                    candidate_unit = _canonical_unit(unit_match.group(1))
                    if not (
                        candidate_unit == "年"
                        and len(raw_number) == 4
                        and 1900 <= value <= 2100
                    ):
                        subject = _claim_subject(clause[: match.start()])
                        if subject:
                            unit = candidate_unit
                if not unit:
                    # 细粒度绩点常写作“绩点达到 4.0/绩点要求4.0”，单位在数字前。
                    prefix = clause[: match.start()]
                    pre_gpa = _PRE_GPA_RE.search(prefix)
                    if pre_gpa is not None:
                        subject = _claim_subject(prefix[: pre_gpa.start()])
                        if subject:
                            unit = "绩点"
                if not subject or not unit:
                    continue
                atoms.append(ClaimAtom(subject=subject, value=value, unit=unit))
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


_CLAUSE_PUNC_RE = re.compile(r"[，,。；;！!？?\n]")


def _extract_number_pairs(text: str) -> dict[float, set[str]]:
    """每个数字只绑定窗口内最近且不跨小句标点的单一方向词（同距优先左侧前置词）。

    避免“每人至少借 5 本，最多借 10 本”的 ±8 窗口把 5 同时标成 {ge, le}。
    返回类型保持 dict[float, set[str]]，与 verify_unit 比较循环不变兼容。
    """
    pairs: dict[float, set[str]] = {}
    for m in _NUMBER_RE.finditer(text):
        val = float(m.group(0))
        lo, hi = max(0, m.start() - 8), min(len(text), m.end() + 8)
        best_key: tuple[int, int] | None = None
        best_dir = ""
        for dm in _DIRECTION_RE.finditer(text, lo, hi):
            ds, de = dm.start(), dm.end()
            if de <= m.start():
                key, a, b = (m.start() - de, 0), de, m.start()
            elif ds >= m.end():
                key, a, b = (ds - m.end(), 1), m.end(), ds
            else:
                continue
            if best_key is not None and key > best_key:
                continue
            if _CLAUSE_PUNC_RE.search(text, a, b) is not None:
                continue
            if best_key is None or key < best_key:
                best_key = key
                best_dir = "ge" if dm.group(0) in _GE_WORDS else "le"
        if best_dir:
            pairs.setdefault(val, set()).add(best_dir)
    return pairs


# #139 切片甲：义务/豁免极性与时间先后方向独立通道（不改动 facts.py 的 _MODAL/permissions）
_TIME_BEFORE = r"不得晚于|不得迟于|不晚于|不迟于|之前|以前|早于"
_TIME_AFTER = r"不得早于|不早于|之后|以后|晚于"
_TIME_CUE_RE = re.compile(rf"(?P<before>{_TIME_BEFORE})|(?P<after>{_TIME_AFTER})")
# 命名 _TIME_DATE_RE 以区分 ClaimBinder 抽取日期用的 _DATE_RE（不动 ClaimBinder 的 _DATE_RE）。
_TIME_DATE_RE = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{4}\s*年\s*\d{1,2}\s*月")
_SUBCLAUSE_RE = re.compile(r"[，,。；;！!？?\n]+")
_MODAL_STRIP_RE = re.compile(r"不得晚于|不得早于|不晚于|不早于|早于|晚于|应当|必须|须在|需|须|应|在|于")
_WS_RE = re.compile(r"\s+")


def _time_key(sub: str, m: re.Match[str]) -> tuple[str, str]:
    dates = list(_TIME_DATE_RE.finditer(sub))
    if dates:
        nd = min(
            dates,
            key=lambda dm: abs(dm.end() - m.start()) if dm.end() <= m.start() else abs(dm.start() - m.end()),
        )
        dk = _WS_RE.sub("", nd.group(0)).replace("号", "日")
        tag = _MODAL_STRIP_RE.sub("", sub[:nd.start()]).strip(" \t的了，,：:")
        return dk, tag
    tag = _WS_RE.sub("", sub[:m.start()] + sub[m.end():]).strip("的了在须应")
    return "", tag


def _time_direction_conflict(claim: str, evidence: str) -> bool:
    if _TIME_CUE_RE.search(claim) is None or _TIME_CUE_RE.search(evidence) is None:
        return False
    exact_map: dict[tuple[str, str], set[str]] = {}
    date_dirs: dict[str, set[str]] = {}
    for sub in _SUBCLAUSE_RE.split(evidence):
        if not sub or _TIME_CUE_RE.search(sub) is None:
            continue
        for m in _TIME_CUE_RE.finditer(sub):
            d = m.lastgroup
            assert d is not None
            k = _time_key(sub, m)
            exact_map.setdefault(k, set()).add(d)
            if k[0]:
                date_dirs.setdefault(k[0], set()).add(d)
    for sub in _SUBCLAUSE_RE.split(claim):
        if not sub or _TIME_CUE_RE.search(sub) is None:
            continue
        for m in _TIME_CUE_RE.finditer(sub):
            cd = m.lastgroup
            assert cd is not None
            k = _time_key(sub, m)
            dirs = exact_map.get(k)
            if dirs is None and k[0] and len(date_dirs.get(k[0], set())) == 1:
                dirs = date_dirs[k[0]]
            if dirs and cd not in dirs:
                return True
    return False


_EXEMPT_RE = re.compile(r"无需|无须|不必|不用|免于")
# 豁免词掩蔽后再匹配义务词；“应”带动词前瞻防应届/适应/反应/对应/供应误触发，“须”排除须知。
_OBL_RE = re.compile(
    r"必须|应当|须(?!知)|应(?=提交|递交|缴纳|交付|在|于|按|先|向|具备|符合|持有|出示|经|完成|参加|遵守)"
)
_PSEUDO_PREFIX_RE = re.compile(r"并非|是否")
_SEG_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]+|但是|但")


def _extract_deontic_frames(text: str) -> dict[str, str]:
    """提取 {去 cue 动作框架: 极性 obligation/exemption/ambiguous}。

    先掩蔽豁免词区间防“无须”里的“须”被判义务；段内豁免与义务混有、或同一框架多极性标 ambiguous 跳过。
    """
    out: dict[str, str] = {}
    for seg in _SEG_SPLIT_RE.split(text):
        if not seg:
            continue
        if _EXEMPT_RE.search(seg) is None and _OBL_RE.search(seg) is None:
            continue
        chars = list(seg)
        for m in _EXEMPT_RE.finditer(seg):
            for k in range(m.start(), m.end()):
                chars[k] = " "
        masked = "".join(chars)
        ex_spans = [
            (m.start(), m.end())
            for m in _EXEMPT_RE.finditer(seg)
            if _PSEUDO_PREFIX_RE.search(seg, max(0, m.start() - 2), m.start()) is None
        ]
        ob_spans = [
            (m.start(), m.end())
            for m in _OBL_RE.finditer(masked)
            if _PSEUDO_PREFIX_RE.search(seg, max(0, m.start() - 2), m.start()) is None
        ]
        if bool(ex_spans) == bool(ob_spans):
            continue
        pol = "exemption" if ex_spans else "obligation"
        for s, e in (ex_spans or ob_spans):
            for k in range(s, e):
                chars[k] = " "
        frame = _WS_RE.sub("", "".join(chars)).strip("的了在")
        if frame:
            if frame in out and out[frame] != pol:
                out[frame] = "ambiguous"
            else:
                out[frame] = pol
    return out


def _deontic_polarity_conflict(claim: str, evidence: str) -> bool:
    if _EXEMPT_RE.search(claim) is None and _OBL_RE.search(claim) is None:
        return False
    if _EXEMPT_RE.search(evidence) is None and _OBL_RE.search(evidence) is None:
        return False
    c_segs = _extract_deontic_frames(claim)
    if not c_segs:
        return False
    e_segs = _extract_deontic_frames(evidence)
    if not e_segs:
        return False
    for cf, cpol in c_segs.items():
        if cpol == "ambiguous":
            continue
        aligned = {
            epol
            for ef, epol in e_segs.items()
            if epol != "ambiguous"
            and (cf == ef or (len(cf) >= 4 and cf in ef) or (len(ef) >= 4 and ef in cf))
        }
        if aligned and cpol not in aligned:
            return True
    return False


def _check_policy_text(claim: str, sources: Sequence[str]) -> str | None:
    """按同一主体与动作比较许可方向，禁止借用其他条款的肯定或否定词。"""
    cited_rules: dict[str, set[bool]] = {}
    for source in sources:
        for key, allowed in permissions(source):
            cited_rules.setdefault(_strip_explanatory_parenthetical(key), set()).add(allowed)

    for clause in clauses(claim):
        rules = [
            (_strip_explanatory_parenthetical(key), allowed)
            for key, allowed in permissions(clause)
        ]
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
            if False in cited_rules.get(_strip_explanatory_parenthetical(clause), set()):
                return "permission_mismatch"
            # 无数值、无许可词时，至少应有一处可定位的词汇交集。
            terms = set(tokenize_lexical(clause))
            if terms and not any(
                terms.intersection(tokenize_lexical(s)) for s in sources
            ):
                return "unsupported_text"
    # #139 切片甲新增纯核验通道：仅在上游旧规则全部放行后介入，不扩大对外 reason 枚举。
    policy_evidence = "。".join(sources)
    if _deontic_polarity_conflict(claim, policy_evidence):
        return "permission_mismatch"
    if _time_direction_conflict(claim, policy_evidence):
        return "direction_mismatch"
    return None


# #139 切片乙私有常量与纯函数：只核对显式资格限制短语（严禁把普通“面向/含”当指控）。
_Q_CLAIM_CUE_RE = re.compile(r"(?:仅限于|仅限|限于|须为)")
_Q_CUT_RE = re.compile(
    r"申请|办理|提交|递交|报名|报考|借阅|参加|领取|享受|认定|使用|报销|缴纳|评选|发放|开放|适用|借|还"
    r"|每次|每人|每月|每年|每班|最多|最少|至少|至多|不超过|不低于"
)
_Q_STOP_CHARS = "，,。；;！!？?：:\n（）()"
# 证据支持向 cue 略宽（多收 仅面向/面向/发放给），仅用于支持、绝不用于指控，单调降低误伤。
_Q_EV_CUE_RE = re.compile(r"(?:仅限于|仅限|限于|须为|仅面向|面向|发放给)")
_SUBSEG_RE = re.compile(r"[，,]+")


def _clean_for_q(text: str) -> str:
    """仅剥不含限制 cue 的纯说明括号；混合走私括号保留原文，避免（含…仅限…）逃逸。"""
    return _WS_RE.sub(
        "",
        _EXPLANATORY_PAREN_RE.sub(
            lambda m: m.group(0) if _Q_CLAIM_CUE_RE.search(m.group(0)) else "",
            text,
        ),
    )


def _core_from_body(body: str) -> str:
    cut = len(body)
    for ch in _Q_STOP_CHARS:
        pos = body.find(ch)
        if pos != -1 and pos < cut:
            cut = pos
    body = body[:cut]
    m = _Q_CUT_RE.search(body)
    if m is not None and m.start() >= 2:
        body = body[: m.start()]
    return body.strip(" \t的、：:")


def _extract_q_cores(text: str, *, evidence_side: bool) -> set[str]:
    clean = _clean_for_q(text)
    cue = _Q_EV_CUE_RE if evidence_side else _Q_CLAIM_CUE_RE
    cores: set[str] = set()
    for m in cue.finditer(clean):
        core = _core_from_body(clean[m.end() : m.end() + 30])
        if len(core) >= 2:
            cores.add(core)
    return cores


def _biz_numbers(text: str) -> set[float]:
    clean = _clean_for_q(text)
    return {float(x) for x in _NUMBER_RE.findall(_DATE_RE.sub(" ", clean))}


def _qualifier_restriction_conflict(claim_without_labels: str, cited_texts: list[str]) -> bool:
    """限制核心与绑定数值须在同一条被引 chunk 内共现（Snorkel 弃权纪律：无 cue/无数值即放行）。"""
    if not _Q_CLAIM_CUE_RE.search(claim_without_labels) or not _NUMBER_RE.search(claim_without_labels):
        return False
    ev_prepared = []
    for raw in cited_texts:
        ev_cores = _extract_q_cores(raw, evidence_side=True)
        if ev_cores:
            ev_prepared.append((ev_cores, _biz_numbers(raw)))

    for cl in clauses(claim_without_labels):
        if not _NUMBER_RE.search(cl) or _Q_CLAIM_CUE_RE.search(cl) is None:
            continue
        cl_nums = _biz_numbers(cl)
        for seg in _SUBSEG_RE.split(cl):
            if not seg or _Q_CLAIM_CUE_RE.search(seg) is None:
                continue
            c_cores = _extract_q_cores(seg, evidence_side=False)
            if not c_cores:
                continue
            bind_nums = _biz_numbers(seg) or cl_nums
            if not bind_nums:
                continue
            for cc in c_cores:
                if not any(cc in ev_cores and bind_nums <= ev_nums for ev_cores, ev_nums in ev_prepared):
                    return True
    return False


_C_ABS_RE = re.compile(r"一律|所有|任何|均|全部")
_C_EXC_RE = re.compile(
    r"(?<!不)(?:但是|但)(?:(?P<excl>[^但，,。；;！!？?（）()]{1,40}?)除外"
    r"|(?P<prov>(?:必须|须|应当|应|需)[^但，,。；;！!？?]{1,40}))"
    r"|(?<=，)(?P<bare>[^但，,。；;！!？?（）()]{2,25}?)除外"
)
_C_PROV_PREFIX_RE = re.compile(r"^(?:必须|须|应当|应|需)+")
_C_CLAIM_PRESERVE_RE = re.compile(r"除外|例外|除[^，,。]{1,20}外|(?:但是|但)")
_C_SENT_SPLIT_RE = re.compile(r"[。；;！!？?\n]+")
_C_CL_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]+")


def _clean_exc_core(raw: str) -> str:
    s = _WS_RE.sub("", raw)
    s = _C_PROV_PREFIX_RE.sub("", s)
    if s.endswith(("者", "的")):
        s = s[:-1]
    return s.strip("的了，,：:")


def _extract_trailing_exceptions(sentence: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in _C_EXC_RE.finditer(sentence):
        raw_body = m.group("excl") or m.group("prov") or m.group("bare")
        core = _clean_exc_core(raw_body)
        main_part = _WS_RE.sub("", sentence[: m.start()]).rstrip("，,")
        if len(core) >= 2 and len(main_part) >= 4:
            out.append((main_part, core))
    return out


def _c_bigrams(text: str) -> set[str]:
    return set(tokenize_lexical(_WS_RE.sub("", text)))


def _c_lcp_len(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _c_lcs_substr_len(a: str, b: str) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ca = a[i - 1]
        for j in range(1, len(b) + 1):
            if ca == b[j - 1]:
                v = prev[j - 1] + 1
                cur[j] = v
                best = max(best, v)
        prev = cur
    return best


def _rule_link_match(main_part: str, cl: str) -> bool:
    m = _WS_RE.sub("", main_part)
    c = _WS_RE.sub("", cl)
    k = _c_lcp_len(m, c)
    mr, cr = m[k:], c[k:]
    if _c_lcs_substr_len(mr, cr) >= 3:
        return True
    return k >= 4 and _c_lcs_substr_len(mr, cr) >= 2


def _exception_proviso_conflict(claim_without_labels: str, cited_texts: list[str]) -> bool:
    if _C_ABS_RE.search(claim_without_labels) is None:
        return False
    abs_clauses = [c for c in _C_CL_SPLIT_RE.split(claim_without_labels) if _C_ABS_RE.search(c)]
    if not abs_clauses:
        return False
    preserve_checked = False
    claim_preserve_all = False
    claim_bg_all: set[str] = set()

    for raw_chunk in cited_texts:
        if "除外" not in raw_chunk and "但" not in raw_chunk:
            continue
        for sent in _C_SENT_SPLIT_RE.split(raw_chunk):
            if not sent:
                continue
            for main_part, exc_core in _extract_trailing_exceptions(sent):
                for cl in abs_clauses:
                    if not _rule_link_match(main_part, cl):
                        continue
                    if not preserve_checked:
                        claim_preserve_all = bool(_C_CLAIM_PRESERVE_RE.search(claim_without_labels))
                        claim_bg_all = _c_bigrams(claim_without_labels)
                        preserve_checked = True
                    if claim_preserve_all:
                        continue
                    exc_bg = _c_bigrams(exc_core)
                    if exc_bg and len(exc_bg & claim_bg_all) >= max(2, int(len(exc_bg) * 0.4)):
                        continue
                    return True
    return False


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

        # Markdown 加粗标记 ** 仅作展示排版，不属于政策语义；剥离后再做数值/主语/方向匹配，
        # 避免小标题或关键数字加粗污染 ClaimBinder 主语导致误杀，数字与阈值判定本身不变。
        match_sentence = sentence.replace("**", "")
        without_labels = _ORDINAL_PREFIX_RE.sub("", _LABEL_RE.sub("", match_sentence))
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
        # #139 切片乙：在原 _check_policy_text 之后、返回 ok 之前挂载，不覆盖既有归因。
        if _qualifier_restriction_conflict(without_labels, [c.content for c in cited]):
            return UnitVerification(False, "unsupported_text")
        # #139 切片丙：切片乙之后、返回 ok 之前挂载，上游非 ok 已返回，不覆盖既有归因。
        if _exception_proviso_conflict(without_labels, [c.content for c in cited]):
            return UnitVerification(False, "unsupported_text")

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
