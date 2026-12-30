"""语义帧解析、继承、澄清判定与主题分类（纯本地确定性规则包）。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

from campusqa_shared.rag.contracts import (
    CLARIFY_RULE_VERSION,
    EvidenceCandidate,
    SemanticFrame,
)

AUDIENCE_ORDER: tuple[str, ...] = ("undergraduate", "graduate", "staff")
AUDIENCE_LABELS: dict[str, str] = {
    "undergraduate": "本科生",
    "graduate": "研究生",
    "staff": "教职工",
}

TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("学工", ("奖学金", "助学金", "助学", "贷款", "补助", "评奖", "蓝桥奖", "勤工", "处分")),
    (
        "教务",
        ("教务", "选课", "缓考", "考试", "成绩", "绩点", "学分", "学籍", "补考", "重修", "毕业"),
    ),
    ("后勤", ("宿舍", "食堂", "水电", "报修", "物业", "校园卡", "门禁", "后勤")),
    ("图书", ("图书", "借书", "还书", "续借", "馆藏", "阅览")),
    ("就业", ("就业", "招聘", "实习", "三方", "派遣", "简历", "毕业去向")),
)
DEFAULT_TOPIC_NAME = "其他"

_MATTER_RE = re.compile(
    r"([\u4e00-\u9fff]{2,8}奖学金|[\u4e00-\u9fff]{1,6}奖|缓考|借书|还书|选课|重修|补考|宿舍报修)"
)
_FOLLOWUP_LEAD_RE = re.compile(r"^(?:那|那么|这个|这种|这项|这|此|其|该|它|上述)")
_OMITTED_SUBJECT_QUESTION_RE = re.compile(
    r"^(?:什么时候|何时|怎么办|怎样|怎么|多少|几天|多久|在哪|哪里|哪儿)"
)
_COMPARISON_FOLLOWUP_RE = re.compile(r"(?:和|与|及).{1,12}(?:有什么区别|有何区别)")
_GRADE_RE = re.compile(r"(20\d{2})\s*(?:级|年入学)")
_CAMPUS_RE = re.compile(r"([\u4e00-\u9fff]+)校区")
_CAMPUS_PREFIX = re.compile(
    r"请问|想问|问一下|一下|我选|我们选|选择|选|现在|目前|我们|我|本科生|研究生|教职工|同学|所在|位于|搬到|转到|来自|住在|在|去|到|是|这边"
)
_CAMPUS_LIST = re.compile(
    r"[\u4e00-\u9fff]\s*[、/／]\s*[\u4e00-\u9fff]+校区|[东西南北]\s*[，,]\s*[东西南北]校区"
)
_PAIRED_DIRECTIONS = {"南北", "北南", "东西", "西东", "南东", "北东", "南西", "北西"}
_GENERIC_CAMPUS = {
    "哪个",
    "哪",
    "哪些",
    "什么",
    "不同",
    "各",
    "所有",
    "其他",
    "本次",
    "该",
    "这个",
    "那个",
}
_UNRESOLVED_RE = re.compile(r"不知道|不清楚|没法提供|无法提供|提供不了|不确定")
_CURRENT_DATE_CUE_RE = re.compile(r"现在|目前|当前")
_CAMPUS_COMPARE_RE = re.compile(
    r"(?:区别|对比|比较|差别|差异|分别|不同).{0,8}校区"
    r"|校区.{0,8}(?:区别|对比|比较|差别|差异|分别|不同)"
    r"|(?:东西|南北|南东|北东|南西|北西)校区"
)
_GRADE_COMPARE_RE = re.compile(
    r"(?:区别|对比|比较|差别|差异|分别|不同).{0,8}年级"
    r"|年级.{0,8}(?:区别|对比|比较|差别|差异|分别|不同)"
    r"|(?:20\d{2}|[0-9]{2})级.{0,6}(?:和|与|及|、|/|／|,|，).{0,6}(?:20\d{2}|[0-9]{2})级"
)
_CHOICE_PREFIXES = (
    "那就选",
    "就选",
    "我选择",
    "我们选",
    "我选",
    "选择",
    "确定",
    "请问",
    "麻烦",
    "那就",
    "这个",
    "那个",
    "我要",
    "我想",
    "查询",
    "我们",
    "选",
    "那",
    "就",
    "要",
    "是",
    "在",
    "去",
    "到",
    "用",
    "按",
    "报",
    "查",
    "的",
    "我",
    "嗯",
    "好",
)
_CHOICE_SUFFIXES = (
    "就可以了",
    "就可以",
    "就行了",
    "就行",
    "谢谢",
    "吧",
    "呢",
    "啊",
    "呀",
    "了",
    "的",
    "嘛",
    "哦",
    "哈",
)
_AUDIENCE_ALIASES: dict[str, tuple[str, ...]] = {
    "本科生": ("本科生", "本科"),
    "研究生": ("研究生", "硕士", "博士", "硕士生", "博士生"),
    "教职工": ("教职工", "教师", "老师"),
}

_KEY_ATTR_MAP = {
    "audience": "audience",
    "matter": "matter",
    "grade": "grade",
    "campus": "campus",
    "asOf": "as_of",
}


def classify_topic_name(text: str) -> str:
    """按关键词词典把问题归入六个预置主题名称，无命中归“其他”。"""

    for topic_name, keywords in TOPIC_KEYWORDS:
        if any(kw in text for kw in keywords):
            return topic_name
    return DEFAULT_TOPIC_NAME


def _compact_choice(text: str) -> str:
    return re.sub(r"[\s，。；;,.!?！？、（）()：:]+", "", text).lower()


def _strip_choice_affixes(text: str) -> str:
    stripped = text
    changed = True
    while changed and stripped:
        changed = False
        for prefix in _CHOICE_PREFIXES:
            if stripped.startswith(prefix):
                stripped = stripped[len(prefix) :]
                changed = True
                break
        for suffix in _CHOICE_SUFFIXES:
            if stripped.endswith(suffix):
                stripped = stripped[: -len(suffix)]
                changed = True
                break
    return stripped


def _choice_aliases(key: str, choice: str) -> set[str]:
    text = str(choice).strip()
    aliases = {text}
    if key == "campus":
        base = re.sub(r"校区$", "", text)
        if base:
            aliases.update({base, base + "校区"})
    elif key == "grade":
        year_match = re.search(r"20\d{2}", text)
        if year_match:
            year = int(year_match.group(0))
            short = str(year)[2:]
            aliases.update(
                {
                    str(year),
                    f"{year}级",
                    f"{year}年",
                    f"{year}年入学",
                    f"{short}级",
                }
            )
    elif key == "audience":
        for words in _AUDIENCE_ALIASES.values():
            if text in words:
                aliases.update(words)
                break
    return {alias.lower() for alias in aliases if alias}


def _match_pending_choice(
    base: SemanticFrame, key: str, content: str
) -> Any | None:
    choices = base.pending_choices.get(key)
    if key not in base.pending or key in base.unresolved or not choices:
        return None
    normalized = _strip_choice_affixes(_compact_choice(content))
    if not normalized:
        return None
    for choice in choices:
        if normalized not in _choice_aliases(key, choice):
            continue
        if key == "audience":
            for label, words in _AUDIENCE_ALIASES.items():
                if normalized in {word.lower() for word in words}:
                    return next(
                        (code for code, mapped in AUDIENCE_LABELS.items() if mapped == label),
                        None,
                    )
            return None
        if key == "grade":
            year_match = re.search(r"20\d{2}", str(choice))
            return int(year_match.group(0)) if year_match else None
        return str(choice)
    return None


def _extract_campus(text: str) -> str | None:
    # 单值检索条件不能代表多校区比较。只剥离名称前的口语引导词，保留多字校名。
    if text.count("校区") != 1 or _CAMPUS_LIST.search(text):
        return None
    match = _CAMPUS_RE.search(text)
    if not match:
        return None
    name = _CAMPUS_PREFIX.split(match.group(1))[-1]
    # 检索按校区短名精确匹配，去掉前置院校全称后再检查长度。
    name = re.sub(r"^.+?(?:大学|学院)(?=.)", "", name)
    if name in {"那东", "那南", "那西", "那北"}:
        name = name[1:]
    if (
        not name
        or len(name) > 6
        or name in _GENERIC_CAMPUS
        or name in _PAIRED_DIRECTIONS
        or re.search(r".[和与或及]|[两多]个$", name)
    ):
        return None
    return name + "校区"


def extract_slots(text: str) -> dict[str, Any]:
    """从自然语言中抽取可确认的条件槽位；未提及的槽位为 None。"""

    audience: str | None = None
    if re.search(r"本科生|本科", text):
        audience = "undergraduate"
    elif re.search(r"研究生|硕士|博士", text):
        audience = "graduate"
    elif re.search(r"教职工|教师|老师", text):
        audience = "staff"

    grade_match = _GRADE_RE.search(text)
    matter_match = _MATTER_RE.search(text)
    return {
        "audience": audience,
        "grade": int(grade_match.group(1)) if grade_match else None,
        "campus": _extract_campus(text),
        "matter": matter_match.group(1) if matter_match else None,
    }


def parse_raw_frame(
    *, content: str, topic_id: int | None, explicit_topic_id: int | None, as_of: date | None
) -> SemanticFrame:
    """构造用户行 frame 列保存的本轮原始解析帧。"""

    slots = extract_slots(content)
    return SemanticFrame(
        topic_id=topic_id,
        matter=slots["matter"],
        audience=slots["audience"],
        grade=slots["grade"],
        campus=slots["campus"],
        as_of=as_of.isoformat() if as_of else None,
        confirmed={k: str(v) for k, v in slots.items() if v is not None},
        topic_explicit=explicit_topic_id is not None,
    )


class FrameResolver:
    """按版本化规则包合并基准帧与本轮条件。"""

    version = CLARIFY_RULE_VERSION

    def resolve_turn(
        self,
        *,
        content: str,
        explicit_topic_id: int | None,
        effective_topic_id: int | None,
        explicit_as_of: date | None,
        user_identity: str | None,
        base_frame: SemanticFrame | None,
    ) -> tuple[SemanticFrame, str]:
        auth_identity = user_identity if user_identity in AUDIENCE_LABELS else None
        base = (
            SemanticFrame.from_dict(base_frame.to_dict())
            if base_frame is not None
            else SemanticFrame()
        )
        slots = extract_slots(content)
        if not _UNRESOLVED_RE.search(content):
            # 澄清选项可能是数据库原始规范值（如“松山湖”不以“校区”结尾）；
            # 优先按上一轮候选 choices 的规范值/等价口语形式确定性回填，而不是只靠正则。
            for pending_key in ("audience", "grade", "campus"):
                matched = _match_pending_choice(base, pending_key, content)
                if matched is not None:
                    slots[pending_key] = matched
        new_matter = slots["matter"]

        # 即使新问题没有可提取的事项名，明确换主题也要重置旧条件。
        topic_id = explicit_topic_id if explicit_topic_id is not None else effective_topic_id
        topic_changed = (
            topic_id is not None and base.topic_id is not None and topic_id != base.topic_id
        )
        if topic_changed or (new_matter and base.matter and new_matter != base.matter):
            base = SemanticFrame(audience=auth_identity)

        if "校区" in content and slots["campus"] is None:
            base.campus = None
            base.confirmed.pop("campus", None)

        for key in ("audience", "grade", "campus", "matter"):
            if slots[key] is not None:
                setattr(base, key, slots[key])
                base.confirmed[key] = str(slots[key])

        if base.audience is None and auth_identity is not None:
            base.audience = auth_identity
        if explicit_as_of is not None:
            base.as_of = explicit_as_of.isoformat()
            base.confirmed["asOf"] = base.as_of
        elif _CURRENT_DATE_CUE_RE.search(content) and base.as_of is not None:
            # 当前性问句（现在/目前/当前）且本轮未显式传 asOf 时，不沿用历史继承的旧生效日期。
            base.as_of = None
            base.confirmed.pop("asOf", None)

        if topic_id is not None:
            base.topic_id = topic_id
        if explicit_topic_id is not None:
            base.topic_explicit = True

        # 用户明确表示无法提供的条件进入 unresolved，本轮及后续不再重复追问。
        if _UNRESOLVED_RE.search(content) and base.pending:
            for key in base.pending:
                if key not in base.unresolved:
                    base.unresolved.append(key)
            base.pending = []
        else:
            still_pending: list[str] = []
            for key in base.pending:
                attr = _KEY_ATTR_MAP.get(key)
                confirmed_val = getattr(base, attr) if attr else None
                if confirmed_val is None and key not in base.unresolved:
                    still_pending.append(key)
            base.pending = still_pending
        base.pending_choices = {
            key: list(choices)
            for key, choices in base.pending_choices.items()
            if key in base.pending and key not in base.unresolved
        }

        normalized = " ".join(content.split()).strip()
        prepend_matter = bool(
            base.matter
            and slots["matter"] is None
            and len(normalized) <= 30
            and (
                base.pending
                or _FOLLOWUP_LEAD_RE.search(normalized)
                or _OMITTED_SUBJECT_QUESTION_RE.search(normalized)
                or _COMPARISON_FOLLOWUP_RE.search(normalized)
                or slots["campus"] is not None
                or slots["grade"] is not None
                or slots["audience"] is not None
            )
        )
        rewritten = f"{base.matter} {normalized}" if prepend_matter else normalized
        return base, rewritten or normalized


def decide_clarification(
    frame: SemanticFrame,
    candidates: Sequence[EvidenceCandidate],
    *,
    query: str = "",
) -> tuple[str, list[str], str] | None:
    """服务端判定是否需要先澄清：身份/校区/年级维度值域分歧且会改变规则结论。"""

    if not candidates:
        return None
    campus_compare = bool(query and _CAMPUS_COMPARE_RE.search(query))
    grade_compare = bool(query and _GRADE_COMPARE_RE.search(query))
    if frame.audience is None and "audience" not in frame.unresolved:
        present = {a for c in candidates for a in c.audiences if a in AUDIENCE_LABELS}
        ordered = [a for a in AUDIENCE_ORDER if a in present]
        if len(ordered) >= 2 and not _same_conclusion(candidates, "audience", ordered):
            choices = [AUDIENCE_LABELS[a] for a in ordered]
            text = (
                "该政策对不同适用对象的条件规定不同。请问您查询的是"
                + "、".join(choices)
                + "中的哪一类？"
            )
            return ("audience", choices, text)
    if frame.campus is None and "campus" not in frame.unresolved and not campus_compare:
        # 文档约定 choices 最多 6 项去重；按候选顺序截断。
        campus_values = _condition_values(candidates, "campus")[:6]
        if len(campus_values) >= 2 and not _same_conclusion(
            candidates, "campus", campus_values
        ):
            text = (
                "该政策对不同校区的规定不同。请问您查询的是"
                + "、".join(campus_values)
                + "中的哪个校区？"
            )
            return ("campus", campus_values, text)
    if frame.grade is None and "grade" not in frame.unresolved and not grade_compare:
        grade_values = sorted(_condition_values(candidates, "grade"))
        if len(grade_values) >= 2 and not _same_conclusion(
            candidates, "grade", [str(value) for value in grade_values]
        ):
            choices = [f"{value}级" for value in grade_values]
            text = (
                "该政策对不同入学年级的规定不同。请问您查询的是"
                + "、".join(choices)
                + "中的哪一级？"
            )
            return ("grade", choices, text)
    return None


def _condition_values(candidates: Sequence[EvidenceCandidate], key: str) -> list[Any]:
    values: list[Any] = []
    for candidate in candidates:
        raw_values = (
            candidate.audiences
            if key == "audience"
            else candidate.campuses
            if key == "campus"
            else candidate.grades
        )
        for value in raw_values:
            if value is not None and value != "" and value not in values:
                values.append(value)
    return values


def _same_conclusion(
    candidates: Sequence[EvidenceCandidate], key: str, values: Sequence[Any]
) -> bool:
    """候选只在条件标签上不同、去掉标签后正文一致时，不制造多余澄清。"""

    normalized: list[str] = []
    for candidate in candidates:
        raw_values = (
            candidate.audiences
            if key == "audience"
            else candidate.campuses
            if key == "campus"
            else candidate.grades
        )
        if not raw_values:
            return False
        text = candidate.content
        if key == "audience":
            for label in ("本科生", "本科", "研究生", "硕士", "博士", "教职工", "教师", "老师"):
                text = text.replace(label, "")
        elif key == "campus":
            for value in values:
                text = text.replace(str(value), "")
            text = text.replace("校区", "")
        else:
            for value in values:
                text = text.replace(f"{value}级", "")
                text = text.replace(f"{value}年入学", "")
            text = text.replace("年级", "")
        normalized.append(re.sub(r"[\s，。；;,.!?！？、（）()：:]+", "", text))
    return len(set(normalized)) == 1
