"""根据已审核的政策元数据判断候选依据的适用性。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from itertools import product
from typing import Literal

# 默认业务日按 UTC+8 取自然日，明确指定的日期直接使用。
_BEIJING = timezone(timedelta(hours=8))
_AUDIENCES = frozenset({"undergraduate", "graduate", "staff"})

type Slot = Literal["audience", "grade", "campus", "fact_key"]
type SlotValue = str | int
type Options = dict[Slot, frozenset[SlotValue]]
type Replacements = dict[str, list[tuple[str, Options]]]


@dataclass(frozen=True, slots=True, kw_only=True)
class PolicyScope:
    """录入审核结果。已核实的空端点表示不限，未核实填写 dates_verified=False。"""

    valid_from: date | None = None
    valid_to: date | None = None
    audiences: frozenset[str] = frozenset()
    grades: frozenset[int] = frozenset()
    campuses: frozenset[str] = frozenset()
    dates_verified: bool = True

    def __post_init__(self) -> None:
        for bound in (self.valid_from, self.valid_to):
            if bound is not None and type(bound) is not date:
                raise ValueError("政策有效期必须填写北京时间日期")
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("政策生效日期晚于失效日期")
        if not self.audiences <= _AUDIENCES:
            raise ValueError("政策适用身份代码无效")
        if any(type(year) is not int or not 1000 <= year <= 9999 for year in self.grades):
            raise ValueError("政策适用年级必须是四位入学年份")
        if any(not isinstance(name, str) or not name.strip() for name in self.campuses):
            raise ValueError("政策适用校区必须填写规范名称")


@dataclass(frozen=True, slots=True, kw_only=True)
class Consultation:
    """调用方已合并的咨询条件。fact_key 仅在咨询的事实已确认时填写。"""

    as_of: date | None = None
    audience: str | None = None
    grade: int | None = None
    campus: str | None = None
    fact_key: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Supersession:
    """有据可查的替代声明。fact_key 为 None 时覆盖声明范围内的全部条款。"""

    target_id: str
    scope: PolicyScope
    verified: bool = False
    fact_key: str | None = None

    def __post_init__(self) -> None:
        if self.fact_key is not None and not self.fact_key.strip():
            raise ValueError("条款级替代必须指定事实键")


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfirmedFact:
    """人工或上游已确认可比的单值事实，其候选范围为所在修订的范围。

    key 标识同一事项、条件和取值口径。value 是规范化后的互斥取值，
    locator 是可追溯到该修订原文的位置。自由文本留给后续证据核验。
    """

    key: str
    value: str
    locator: str

    def __post_init__(self) -> None:
        if not all(part.strip() for part in (self.key, self.value, self.locator)):
            raise ValueError("已确认事实必须包含键、规范化取值和原文位置")


@dataclass(frozen=True, slots=True, kw_only=True)
class PolicyRevision:
    """按文档当前版本指针和该修订本身的处理状态判断可见性。"""

    document_id: str
    version_no: int
    current_version: int | None
    publish_status: str
    version_status: str
    scope: PolicyScope
    supersession: Supersession | None = None
    fact: ConfirmedFact | None = None

    def __post_init__(self) -> None:
        if self.supersession and self.supersession.target_id == self.document_id:
            raise ValueError("政策替代关系禁止自指")


class Exclusion(StrEnum):
    NOT_PUBLISHED = "not_published"
    NOT_CURRENT = "not_current"
    NOT_READY = "not_ready"
    UNVERIFIED_DATES = "unverified_dates"
    NOT_EFFECTIVE_YET = "not_effective_yet"
    EXPIRED = "expired"
    SCOPE_MISMATCH = "scope_mismatch"
    FACT_MISMATCH = "fact_mismatch"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class PolicyAssessment:
    """确定排除时记录原因。仍有疑问时保留候选和待补字段。"""

    revision: PolicyRevision
    exclusion: Exclusion | None = None
    missing: Options = field(default_factory=dict)
    replacement_sources: tuple[str, ...] = ()

    @property
    def applicable(self) -> bool:
        return self.exclusion is None and not self.missing


@dataclass(frozen=True, slots=True)
class PolicyConflict:
    fact_key: str
    sources: tuple[PolicyRevision, ...]


@dataclass(frozen=True, slots=True)
class PolicyEvaluation:
    consultation_date: date
    explicit_date: bool
    assessments: tuple[PolicyAssessment, ...]
    conflicts: tuple[PolicyConflict, ...]
    decisive_conditions: Options = field(default_factory=dict)


def evaluate_policies(
    revisions: Iterable[PolicyRevision],
    consultation: Consultation,
    *,
    now: datetime | None = None,
) -> PolicyEvaluation:
    """判定同一咨询事项的候选。条款级替代作用于已确认的目标事实。

    调用方传入已明确的历史日期及与事项相关的候选。每份修订可附一个已经核验的
    单值事实，供冲突和决定性条件计算。自由文本的缺失条件仍记录在 assessments。
    """
    instant = datetime.now(_BEIJING) if now is None else now
    if instant.utcoffset() is None:
        raise ValueError("业务时钟必须包含时区")
    business_day = instant.astimezone(_BEIJING).date()
    explicit_day = consultation.as_of
    if explicit_day is not None:
        if type(explicit_day) is not date:
            raise ValueError("咨询日期必须是北京时间自然日")
        if explicit_day > business_day:
            raise ValueError("咨询日期不得晚于北京时间当天")
    day = business_day if explicit_day is None else explicit_day

    snapshot = tuple(revisions)
    _validate_supersessions(snapshot)
    assessments = tuple(_assess_revision(revision, consultation, day) for revision in snapshot)
    candidates = {item.revision.document_id: item for item in assessments if item.exclusion is None}
    replacements = _matching_supersessions(candidates, consultation, day)
    assessments = tuple(
        _apply_supersessions(
            item, consultation.fact_key, replacements.get(item.revision.document_id, [])
        )
        for item in assessments
    )
    possible_facts = (
        candidates[item.revision.document_id]
        for item in assessments
        if item.exclusion is None and item.revision.fact is not None
    )
    return PolicyEvaluation(
        day,
        explicit_day is not None,
        assessments,
        _find_conflicts(assessments),
        _decisive_conditions(possible_facts, replacements),
    )


def extract_decisive_conditions(
    evaluation: PolicyEvaluation, *, unresolved: frozenset[Slot] = frozenset()
) -> dict[Slot, tuple[SlotValue, ...]]:
    """列出会改变已核验结论或其依据覆盖的条件，以及元数据中的相应选项。"""
    return {
        slot: tuple(sorted(values))
        for slot, values in evaluation.decisive_conditions.items()
        if slot not in unresolved
    }


def _assess_revision(
    revision: PolicyRevision, consultation: Consultation, day: date
) -> PolicyAssessment:
    if revision.publish_status != "published":
        return PolicyAssessment(revision, Exclusion.NOT_PUBLISHED)
    if revision.version_no != revision.current_version:
        return PolicyAssessment(revision, Exclusion.NOT_CURRENT)
    if revision.version_status != "ready":
        return PolicyAssessment(revision, Exclusion.NOT_READY)
    exclusion, missing = _match_scope(revision.scope, consultation, day)
    return PolicyAssessment(revision, exclusion, missing)


def _match_scope(
    scope: PolicyScope, consultation: Consultation, day: date
) -> tuple[Exclusion | None, Options]:
    if scope.dates_verified is not True:
        return Exclusion.UNVERIFIED_DATES, {}
    if scope.valid_from is not None and day < scope.valid_from:
        return Exclusion.NOT_EFFECTIVE_YET, {}
    if scope.valid_to is not None and day > scope.valid_to:
        return Exclusion.EXPIRED, {}

    audience = None if consultation.audience == "unset" else consultation.audience
    checks: tuple[tuple[Slot, SlotValue | None, frozenset[SlotValue]], ...] = (
        ("audience", audience, scope.audiences),
        ("grade", consultation.grade, scope.grades),
        ("campus", consultation.campus, scope.campuses),
    )
    missing: Options = {}
    for slot, value, allowed in checks:
        if allowed and value is None:
            if slot != "audience" or allowed != _AUDIENCES:
                missing[slot] = allowed
        elif allowed and value not in allowed:
            return Exclusion.SCOPE_MISMATCH, {}
    return None, missing


def _validate_supersessions(revisions: tuple[PolicyRevision, ...]) -> None:
    # 图中的节点是逻辑文档，旧修订的声明不进入当前图。
    edges: dict[str, str | None] = {}
    for revision in revisions:
        if revision.version_no != revision.current_version:
            continue
        if revision.document_id in edges:
            raise ValueError(f"文档存在重复的当前修订：{revision.document_id}")
        link = revision.supersession
        edges[revision.document_id] = link.target_id if link else None

    checked: set[str] = set()
    for start in edges:
        path: set[str] = set()
        current: str | None = start
        while current is not None and current in edges and current not in checked:
            if current in path:
                raise ValueError(f"政策替代关系存在环：{current}")
            path.add(current)
            current = edges[current]
        checked.update(path)


def _matching_supersessions(
    candidates: dict[str, PolicyAssessment], consultation: Consultation, day: date
) -> Replacements:
    matches: Replacements = {}
    for source_id, source in candidates.items():
        link = source.revision.supersession
        if link is None or link.verified is not True or link.target_id not in candidates:
            continue
        target = candidates[link.target_id]
        fact = target.revision.fact
        target_key = consultation.fact_key
        if fact is not None:
            if target_key not in (None, fact.key):
                continue
            target_key = fact.key
        if link.fact_key is not None and target_key not in (None, link.fact_key):
            continue
        exclusion, missing = _match_scope(link.scope, consultation, day)
        if exclusion is not None:
            continue
        if link.fact_key is not None and target_key is None:
            missing["fact_key"] = frozenset({link.fact_key})
        # 来源、对象和声明范围必须能同时满足。交集为空时无需等待补充条件。
        combined = _intersect_options(source.missing, target.missing, missing)
        if combined is not None:
            matches.setdefault(link.target_id, []).append((source_id, combined))
    return matches


def _intersect_options(*requirements: Options) -> Options | None:
    combined: Options = {}
    for options in requirements:
        for slot, values in options.items():
            allowed = combined.get(slot, values) & values
            if not allowed:
                return None
            combined[slot] = allowed
    return combined


def _union_options(requirements: Iterable[Options]) -> Options:
    combined: Options = {}
    for options in requirements:
        for slot, values in options.items():
            combined[slot] = combined.get(slot, frozenset()) | values
    return combined


def _apply_supersessions(
    item: PolicyAssessment, fact_key: str | None, links: list[tuple[str, Options]]
) -> PolicyAssessment:
    if item.exclusion is not None:
        return item
    fact = item.revision.fact
    if fact is not None and fact_key not in (None, fact.key):
        return replace(item, exclusion=Exclusion.FACT_MISMATCH, missing={})
    if not links:
        return item
    confirmed = tuple(source_id for source_id, missing in links if not missing)
    if confirmed:
        return replace(item, exclusion=Exclusion.SUPERSEDED, replacement_sources=confirmed)
    options = _union_options([item.missing, *(missing for _, missing in links)])
    return replace(item, missing=options, replacement_sources=tuple(source for source, _ in links))


def _decisive_conditions(
    candidates: Iterable[PolicyAssessment], replacements: Replacements
) -> Options:
    facts = []
    requirements = []
    for item in candidates:
        fact = item.revision.fact
        if fact is None:
            continue
        effects = [scope for _, scope in replacements.get(item.revision.document_id, [])]
        facts.append((fact, item.missing, effects))
        requirements.extend([item.missing, *effects])

    options = _union_options(requirements)
    if not options:
        return {}
    slots = tuple(options)
    domains = [_representative_values(slot, options[slot], requirements) for slot in slots]
    observed = [{} for _ in slots]
    decisive: Options = {}

    for choices in product(*domains):
        filled = dict(zip(slots, choices, strict=True))
        conclusion = frozenset(
            (fact.key, fact.value)
            for fact, missing, effects in facts
            if _matches(missing, filled) and not any(_matches(scope, filled) for scope in effects)
        )
        # 每次只改变一个条件，依据编号变化本身不会改变同一事实的结论。
        for index, slot in enumerate(slots):
            if slot in decisive:
                continue
            others = choices[:index] + choices[index + 1 :]
            if observed[index].setdefault(others, conclusion) != conclusion:
                decisive[slot] = options[slot]
                observed[index].clear()
        if len(decisive) == len(slots):
            break
    return decisive


def _representative_values(
    slot: Slot, allowed: frozenset[SlotValue], requirements: list[Options]
) -> tuple[SlotValue | None, ...]:
    values: list[SlotValue | None] = sorted(allowed)
    if slot != "audience" or not _AUDIENCES <= allowed:
        values.append(None)
    # 对相同的范围匹配结果只计算一次。None 表示登记范围以外的取值。
    filters = [scope[slot] for scope in requirements if slot in scope]
    representatives = {}
    for value in values:
        representatives.setdefault(tuple(value in scope for scope in filters), value)
    return tuple(representatives.values())


def _matches(missing: Options, filled: dict[Slot, SlotValue | None]) -> bool:
    return all(filled.get(slot) in allowed for slot, allowed in missing.items())


def _find_conflicts(assessments: tuple[PolicyAssessment, ...]) -> tuple[PolicyConflict, ...]:
    by_fact: dict[str, list[PolicyRevision]] = {}
    for item in assessments:
        revision = item.revision
        fact = revision.fact
        if item.applicable and fact is not None:
            by_fact.setdefault(fact.key, []).append(revision)

    conflicts = []
    for key, sources in by_fact.items():
        values = {source.fact.value for source in sources if source.fact is not None}
        if len(values) > 1:
            conflicts.append(PolicyConflict(key, tuple(sources)))
    return tuple(conflicts)
