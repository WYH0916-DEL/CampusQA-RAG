"""第七册 TC09～13 的合成夹具及政策规则边界。"""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from unittest import TestCase

from campusqa_platform.policy import (
    ConfirmedFact,
    Consultation,
    Exclusion,
    PolicyEvaluation,
    PolicyRevision,
    PolicyScope,
    Supersession,
    evaluate_policies,
    extract_decisive_conditions,
)

T = date(2026, 12, 21)
DAY = timedelta(days=1)
BLUE_GPA = "蓝桥奖.最低绩点"
GREEN_SUBMISSION = "绿桥奖.提交方式"
UNDERGRAD = Consultation(audience="undergraduate")
AUDIENCES = ("undergraduate", "graduate", "staff")
UNRESTRICTED = PolicyScope()


def _fact(value: str, locator: str, key: str = BLUE_GPA) -> ConfirmedFact:
    return ConfirmedFact(key=key, value=value, locator=locator)


def _revision(
    document_id: str, scope: PolicyScope = UNRESTRICTED, fact: ConfirmedFact | None = None
) -> PolicyRevision:
    return PolicyRevision(
        document_id=document_id,
        version_no=1,
        current_version=1,
        publish_status="published",
        version_status="ready",
        scope=scope,
        fact=fact,
    )


A = _revision(
    "测试甲规",
    PolicyScope(valid_from=T, valid_to=T + DAY, audiences=frozenset({"undergraduate"})),
    _fact("3.0", "第 2 页第 3 条"),
)
B = _revision(
    "测试乙规",
    PolicyScope(valid_to=T - DAY, audiences=frozenset({"undergraduate"})),
    _fact("2.8", "第 1 页第 3 条"),
)
C = _revision(
    "测试丙规", PolicyScope(audiences=frozenset({"graduate"})), _fact("3.5", "第 1 页第 2 条")
)
D = _revision(
    "测试丁规",
    PolicyScope(valid_from=T + DAY, audiences=frozenset({"undergraduate"})),
    _fact("线上提交", "第 1 页第 4 条", GREEN_SUBMISSION),
)
E = replace(
    A,
    document_id="测试戊规",
    publish_status="disabled",
    fact=_fact("3.2", "第 3 页第 3 条"),
)


def _evaluate(
    *revisions: PolicyRevision, consultation: Consultation = UNDERGRAD, business_day: date = T
) -> PolicyEvaluation:
    now = datetime.combine(business_day, time(), UTC)
    return evaluate_policies(revisions, consultation, now=now)


def _applicable(result: PolicyEvaluation) -> tuple[PolicyRevision, ...]:
    return tuple(item.revision for item in result.assessments if item.applicable)


class TestPolicyAcceptance(TestCase):
    def test_tc09_effective_window_includes_both_ends(self) -> None:
        for day, reason in (
            (T - DAY, Exclusion.NOT_EFFECTIVE_YET),
            (T, None),
            (T + DAY, None),
            (T + DAY * 2, Exclusion.EXPIRED),
        ):
            with self.subTest(day=day):
                report = _evaluate(A, business_day=day)
                self.assertEqual(report.consultation_date, day)
                self.assertEqual(report.assessments[0].exclusion, reason)
                self.assertEqual(_applicable(report), (A,) if reason is None else ())

    def test_tc10_historical_date_still_requires_published_source(self) -> None:
        historical = replace(UNDERGRAD, as_of=T - DAY)
        report = _evaluate(A, B, consultation=historical)
        self.assertEqual((report.consultation_date, report.explicit_date), (T - DAY, True))
        self.assertEqual(_applicable(report), (B,))
        self.assertEqual(report.assessments[1].revision.fact, _fact("2.8", "第 1 页第 3 条"))

        report = _evaluate(A, replace(B, publish_status="disabled"), consultation=historical)
        self.assertEqual(_applicable(report), ())
        self.assertEqual(report.assessments[1].exclusion, Exclusion.NOT_PUBLISHED)

    def test_tc11_grad_evidence_staff_mismatch_and_unset_identity(self) -> None:
        report = _evaluate(A, C, consultation=Consultation(audience="graduate"))
        self.assertEqual(_applicable(report), (C,))
        self.assertEqual(report.assessments[1].revision.fact, _fact("3.5", "第 1 页第 2 条"))

        report = _evaluate(A, C, consultation=Consultation(audience="staff"))
        self.assertEqual(_applicable(report), ())
        self.assertEqual(
            [item.exclusion for item in report.assessments], [Exclusion.SCOPE_MISMATCH] * 2
        )
        self.assertEqual(extract_decisive_conditions(report), {})

        report = _evaluate(A, B, C, consultation=Consultation(audience="unset"))
        self.assertEqual(_applicable(report), ())
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(
            extract_decisive_conditions(report), {"audience": ("graduate", "undergraduate")}
        )
        self.assertEqual(report.conflicts, ())

    def test_tc12_future_submission_policy_becomes_available_on_start_date(self) -> None:
        self.assertEqual(_evaluate(D).assessments[0].exclusion, Exclusion.NOT_EFFECTIVE_YET)
        report = _evaluate(D, business_day=T + DAY)
        self.assertEqual(_applicable(report), (D,))
        self.assertEqual(
            report.assessments[0].revision.fact,
            _fact("线上提交", "第 1 页第 4 条", GREEN_SUBMISSION),
        )

    def test_tc13_same_scope_conflict_preserves_both_citations(self) -> None:
        report = _evaluate(A, E)
        self.assertEqual(_applicable(report), (A,))
        self.assertEqual(report.conflicts, ())

        enabled = replace(E, publish_status="published")
        for order in ((A, enabled), (enabled, A)):
            with self.subTest(first=order[0].document_id):
                report = _evaluate(*order)
                self.assertEqual(len(report.conflicts), 1)
                conflict = report.conflicts[0]
                self.assertEqual(conflict.fact_key, BLUE_GPA)
                self.assertCountEqual(conflict.sources, (A, enabled))
                self.assertCountEqual(
                    [item.fact for item in conflict.sources],
                    [_fact("3.0", "第 2 页第 3 条"), _fact("3.2", "第 3 页第 3 条")],
                )


class TestPolicyBoundaries(TestCase):
    def test_default_clock_crosses_at_beijing_midnight(self) -> None:
        midnight = datetime.combine(T - DAY, time(16), UTC)
        yesterday = evaluate_policies((A,), UNDERGRAD, now=midnight - timedelta(seconds=1))
        today = evaluate_policies((A,), UNDERGRAD, now=midnight)
        self.assertEqual(yesterday.consultation_date, T - DAY)
        self.assertEqual(_applicable(yesterday), ())
        self.assertEqual(today.consultation_date, T)
        self.assertFalse(today.explicit_date)
        self.assertEqual(_applicable(today), (A,))

    def test_explicit_as_of_cannot_be_later_than_beijing_today(self) -> None:
        local_midnight = datetime.combine(T - DAY, time(16), UTC)
        query = replace(UNDERGRAD, as_of=T)
        with self.assertRaisesRegex(ValueError, "不得晚于北京时间当天"):
            evaluate_policies((A,), query, now=local_midnight - timedelta(seconds=1))

        report = evaluate_policies((A,), query, now=local_midnight)
        self.assertTrue(report.explicit_date)
        self.assertEqual(_applicable(report), (A,))

    def test_current_revision_status_controls_readiness(self) -> None:
        current = replace(A, version_no=2, current_version=2)
        old = replace(A, current_version=2)
        failed_candidate = replace(current, version_no=3, version_status="failed")
        incomplete = replace(C, version_status="processing")
        draft = replace(D, publish_status="draft")
        deleted = replace(B, publish_status="deleted")
        report = _evaluate(current, old, failed_candidate, incomplete, draft, deleted)
        self.assertEqual(_applicable(report), (current,))
        self.assertEqual(
            [item.exclusion for item in report.assessments],
            [
                None,
                Exclusion.NOT_CURRENT,
                Exclusion.NOT_CURRENT,
                Exclusion.NOT_READY,
                Exclusion.NOT_PUBLISHED,
                Exclusion.NOT_PUBLISHED,
            ],
        )

    def test_grade_and_campus_as_independent_conditions(self) -> None:
        policy = replace(
            A,
            scope=replace(A.scope, grades=frozenset({2026, 2024}), campuses=frozenset({"甲校区"})),
        )
        report = _evaluate(policy)
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(
            extract_decisive_conditions(report), {"grade": (2024, 2026), "campus": ("甲校区",)}
        )
        self.assertEqual(_applicable(report), ())

        for query in (replace(UNDERGRAD, grade=2025), replace(UNDERGRAD, campus="乙校区")):
            with self.subTest(query=query):
                report = _evaluate(policy, consultation=query)
                self.assertEqual(report.assessments[0].exclusion, Exclusion.SCOPE_MISMATCH)
                self.assertEqual(extract_decisive_conditions(report), {})

        confirmed = replace(UNDERGRAD, grade=2026, campus="甲校区")
        self.assertEqual(_applicable(_evaluate(policy, consultation=confirmed)), (policy,))

    def test_unverified_dates_cannot_be_used_as_unlimited(self) -> None:
        unverified = replace(C, scope=replace(C.scope, dates_verified=False))
        report = _evaluate(unverified, consultation=Consultation())
        self.assertEqual(report.assessments[0].exclusion, Exclusion.UNVERIFIED_DATES)
        self.assertEqual(_applicable(report), ())
        self.assertEqual(extract_decisive_conditions(report), {})

    def test_only_changes_to_confirmed_conclusions_require_clarification(self) -> None:
        general = _revision("通用政策", fact=_fact("3.0", "第 1 条"))
        unrelated = replace(D, scope=replace(D.scope, valid_from=T))
        unresolved_text = _revision("待核验原文", PolicyScope(grades=frozenset({2026})))
        query = Consultation(fact_key=BLUE_GPA)
        report = _evaluate(A, general, unrelated, B, unresolved_text, consultation=query)
        self.assertEqual(_applicable(report), (general,))
        self.assertEqual(report.assessments[2].exclusion, Exclusion.FACT_MISMATCH)
        self.assertEqual(report.assessments[2].missing, {})
        self.assertEqual(report.assessments[4].missing, {"grade": frozenset({2026})})
        self.assertEqual(extract_decisive_conditions(report), {})

        report = _evaluate(A, C, consultation=query)
        self.assertEqual(
            extract_decisive_conditions(report), {"audience": ("graduate", "undergraduate")}
        )
        unresolved = frozenset({"audience"})
        self.assertEqual(extract_decisive_conditions(report, unresolved=unresolved), {})

    def test_same_fact_and_value_in_all_audiences_does_not_need_identity(self) -> None:
        revisions = tuple(
            _revision(
                f"测试政策-{audience}",
                PolicyScope(audiences=frozenset({audience})),
                _fact("3.0", "第 1 条"),
            )
            for audience in AUDIENCES
        )
        report = _evaluate(*revisions, consultation=Consultation())
        self.assertEqual(extract_decisive_conditions(report), {})
        self.assertEqual(_applicable(report), ())

        # 如果还有已定义的身份没有该结论的依据，身份仍会影响可答性。
        report = _evaluate(*revisions[:2], consultation=Consultation())
        self.assertEqual(
            extract_decisive_conditions(report), {"audience": ("graduate", "undergraduate")}
        )

        every_audience = replace(A, scope=replace(A.scope, audiences=frozenset(AUDIENCES)))
        report = _evaluate(every_audience, consultation=Consultation())
        self.assertEqual(_applicable(report), (every_audience,))

    def test_non_discriminating_scope_dimension_does_not_require_confirmation(self) -> None:
        general = _revision("通用政策", fact=_fact("3.0", "第 1 条"))
        campus = replace(
            A,
            scope=replace(A.scope, campuses=frozenset({"甲校区"})),
            fact=_fact("3.2", "第 2 条"),
        )
        report = _evaluate(general, campus, consultation=Consultation(audience="graduate"))
        self.assertEqual(extract_decisive_conditions(report), {})
        self.assertEqual(_applicable(report), (general,))

        report = _evaluate(general, campus, consultation=Consultation())
        self.assertEqual(
            extract_decisive_conditions(report),
            {"audience": ("undergraduate",), "campus": ("甲校区",)},
        )

    def test_replacement_requires_confirmed_object_and_effective_range(self) -> None:
        old = _revision("旧规", fact=_fact("3.0", "第 1 条"))
        scope = PolicyScope(
            valid_from=T + DAY,
            valid_to=T + DAY,
            audiences=frozenset({"undergraduate"}),
            grades=frozenset({2026}),
            campuses=frozenset({"甲校区"}),
        )
        link = Supersession(target_id=old.document_id, scope=scope, verified=True)
        new = replace(_revision("新规", fact=_fact("3.2", "第 2 条")), supersession=link)
        confirmed = Consultation(audience="undergraduate", grade=2026, campus="甲校区")

        for query, day in (
            (confirmed, T),
            (confirmed, T + DAY * 2),
            (replace(confirmed, audience="graduate"), T + DAY),
            (replace(confirmed, grade=2025), T + DAY),
            (replace(confirmed, campus="乙校区"), T + DAY),
        ):
            with self.subTest(query=query, day=day):
                report = _evaluate(old, new, consultation=query, business_day=day)
                self.assertEqual(_applicable(report), (old, new))

        report = _evaluate(old, new, consultation=confirmed, business_day=T + DAY)
        self.assertEqual(_applicable(report), (new,))
        self.assertEqual(report.assessments[0].exclusion, Exclusion.SUPERSEDED)
        self.assertEqual(report.assessments[0].replacement_sources, (new.document_id,))
        self.assertEqual(report.conflicts, ())

        unknown_campus = replace(confirmed, campus=None)
        report = _evaluate(old, new, consultation=unknown_campus, business_day=T + DAY)
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(extract_decisive_conditions(report), {"campus": ("甲校区",)})
        self.assertEqual(report.conflicts, ())

    def test_unverified_or_ineligible_source_cannot_supersede(self) -> None:
        link = Supersession(target_id=A.document_id, scope=PolicyScope())
        new = replace(E, publish_status="published", supersession=link)
        report = _evaluate(A, new)
        self.assertEqual(_applicable(report), (A, new))
        self.assertEqual(len(report.conflicts), 1)

        verified = replace(link, verified=True)
        for source in (
            replace(new, supersession=verified, publish_status="disabled"),
            replace(new, supersession=verified, version_status="failed"),
            replace(new, supersession=verified, scope=replace(new.scope, valid_from=T + DAY)),
            replace(new, supersession=verified, scope=replace(new.scope, dates_verified=False)),
        ):
            with self.subTest(source=source):
                self.assertEqual(_applicable(_evaluate(A, source)), (A,))

        unverified_scope = replace(verified, scope=PolicyScope(dates_verified=False))
        report = _evaluate(A, replace(new, supersession=unverified_scope))
        self.assertEqual(_applicable(report), (A, replace(new, supersession=unverified_scope)))
        self.assertEqual(len(report.conflicts), 1)

    def test_unknown_source_scope_defers_replacement_of_unrestricted_policy(self) -> None:
        old = _revision("旧规", fact=_fact("2.8", "第 1 条"))
        link = Supersession(target_id=old.document_id, scope=PolicyScope(), verified=True)
        source = replace(A, supersession=link)
        report = _evaluate(old, source, consultation=Consultation())
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(report.assessments[0].replacement_sources, (source.document_id,))
        self.assertEqual(extract_decisive_conditions(report), {"audience": ("undergraduate",)})
        self.assertEqual(_applicable(report), ())
        self.assertEqual(_applicable(_evaluate(old, source)), (source,))

    def test_disjoint_object_scopes_cannot_overlap_when_identity_is_unknown(self) -> None:
        link = Supersession(target_id=A.document_id, scope=PolicyScope(), verified=True)
        report = _evaluate(A, replace(C, supersession=link), consultation=Consultation())
        self.assertEqual(report.assessments[0].replacement_sources, ())
        self.assertEqual(report.conflicts, ())

    def test_clause_replacement_only_applies_to_the_confirmed_target_fact(self) -> None:
        link = Supersession(
            target_id=A.document_id, scope=PolicyScope(), verified=True, fact_key=BLUE_GPA
        )
        source = replace(E, publish_status="published", supersession=link)
        report = _evaluate(A, source)
        self.assertEqual(extract_decisive_conditions(report), {})
        self.assertEqual(report.assessments[0].exclusion, Exclusion.SUPERSEDED)
        self.assertEqual(report.conflicts, ())

        report = _evaluate(A, source, consultation=replace(UNDERGRAD, fact_key=BLUE_GPA))
        self.assertEqual(report.assessments[0].exclusion, Exclusion.SUPERSEDED)

        amount = replace(A, fact=_fact("800", "第 7 条", key="蓝桥奖.金额"))
        report = _evaluate(amount, source)
        self.assertEqual(_applicable(report), (amount, source))
        self.assertEqual(report.assessments[0].replacement_sources, ())

        report = _evaluate(amount, source, consultation=replace(UNDERGRAD, fact_key="蓝桥奖.金额"))
        self.assertEqual(_applicable(report), (amount,))
        self.assertEqual(report.conflicts, ())
        with self.assertRaisesRegex(ValueError, "必须指定事实键"):
            replace(link, fact_key=" ")

    def test_clause_replacement_without_confirmed_target_is_pending(self) -> None:
        link = Supersession(
            target_id=A.document_id, scope=PolicyScope(), verified=True, fact_key=BLUE_GPA
        )
        source = replace(E, publish_status="published", supersession=link)
        target = replace(A, fact=None)
        report = _evaluate(target, source)
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(report.assessments[0].missing, {"fact_key": frozenset({BLUE_GPA})})
        self.assertEqual(extract_decisive_conditions(report), {})

    def test_replacement_chain_requires_each_effective_link(self) -> None:
        old = _revision("旧规", fact=_fact("2.8", "第 1 条"))
        middle_link = Supersession(
            target_id=old.document_id,
            scope=PolicyScope(campuses=frozenset({"甲校区"})),
            verified=True,
        )
        middle = replace(A, supersession=middle_link)
        new_link = Supersession(
            target_id=middle.document_id, scope=PolicyScope(valid_from=T + DAY), verified=True
        )
        new = replace(E, publish_status="published", supersession=new_link)
        scoped = replace(UNDERGRAD, campus="甲校区")

        before = _evaluate(old, middle, new, consultation=scoped)
        self.assertEqual(_applicable(before), (middle, new))
        self.assertEqual(len(before.conflicts), 1)
        self.assertCountEqual(before.conflicts[0].sources, (middle, new))

        report = _evaluate(new, old, middle, consultation=scoped, business_day=T + DAY)
        self.assertEqual(_applicable(report), (new,))
        self.assertEqual(report.conflicts, ())
        self.assertEqual(report.assessments[1].replacement_sources, (middle.document_id,))
        self.assertEqual(report.assessments[2].replacement_sources, (new.document_id,))

        elsewhere = replace(scoped, campus="乙校区")
        report = _evaluate(old, middle, new, consultation=elsewhere, business_day=T + DAY)
        self.assertEqual(_applicable(report), (old, new))
        self.assertCountEqual(report.conflicts[0].sources, (old, new))

        unknown = replace(scoped, campus=None)
        report = _evaluate(old, middle, new, consultation=unknown, business_day=T + DAY)
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(extract_decisive_conditions(report), {"campus": ("甲校区",)})

        disabled = replace(middle, publish_status="disabled")
        report = _evaluate(old, disabled, new, consultation=scoped, business_day=T + DAY)
        self.assertEqual(_applicable(report), (old, new))
        self.assertEqual(report.assessments[0].replacement_sources, ())

    def test_same_replacement_conclusion_does_not_require_identity(self) -> None:
        old = _revision("旧规", fact=_fact("3.0", "第 1 条"))
        link = Supersession(target_id=old.document_id, scope=PolicyScope(), verified=True)
        new = replace(A, supersession=link)
        report = _evaluate(old, new, consultation=Consultation())
        self.assertIsNone(report.assessments[0].exclusion)
        self.assertEqual(report.assessments[0].missing, {"audience": frozenset({"undergraduate"})})
        self.assertEqual(extract_decisive_conditions(report), {})

    def test_conflict_requires_confirmed_exclusive_values_for_same_fact(self) -> None:
        same = _revision("相同结论", fact=_fact("3.0", "第 5 条"))
        other = _revision("其他条件", fact=_fact("3.2", "第 6 条", "蓝桥奖.课程平均绩点"))
        unstructured = _revision("待核验依据")
        report = _evaluate(A, same, other, unstructured)
        self.assertEqual(report.conflicts, ())
        self.assertEqual(_applicable(report), (A, same, other, unstructured))
        with self.assertRaisesRegex(ValueError, "原文位置"):
            _fact("3.2", " ")

    def test_self_and_cyclic_replacements_are_rejected(self) -> None:
        def link_to(revision: PolicyRevision) -> Supersession:
            return Supersession(target_id=revision.document_id, scope=PolicyScope(), verified=True)

        with self.assertRaisesRegex(ValueError, "禁止自指"):
            replace(A, supersession=link_to(A))

        enabled = replace(E, publish_status="published")
        with self.assertRaisesRegex(ValueError, "存在环"):
            _evaluate(
                replace(A, supersession=link_to(enabled)), replace(enabled, supersession=link_to(A))
            )

        obsolete = replace(enabled, current_version=2, supersession=link_to(A))
        report = _evaluate(replace(A, supersession=link_to(enabled)), obsolete)
        self.assertEqual(report.assessments[1].exclusion, Exclusion.NOT_CURRENT)

    def test_inverted_range_and_naive_clock_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "生效日期晚于失效日期"):
            PolicyScope(valid_from=T + DAY, valid_to=T)
        with self.assertRaisesRegex(ValueError, "业务时钟必须包含时区"):
            evaluate_policies((A,), UNDERGRAD, now=datetime.combine(T, time()))

    def test_scope_metadata_requires_normalized_conditions(self) -> None:
        with self.assertRaisesRegex(ValueError, "身份代码无效"):
            PolicyScope(audiences=frozenset({"unset"}))
        with self.assertRaisesRegex(ValueError, "四位入学年份"):
            PolicyScope(grades=frozenset({26}))
        with self.assertRaisesRegex(ValueError, "校区必须填写规范名称"):
            PolicyScope(campuses=frozenset({" "}))
