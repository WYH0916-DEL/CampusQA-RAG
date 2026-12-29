"""Issue #112 A 切片：数值主张对象—值—单位槽位绑定回归。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from campusqa_shared.rag.verify import ClaimBinder, GroundingVerifier


def _evidence(content: str, index: int = 1) -> Any:
    return SimpleNamespace(
        content=content,
        chunk_id=index,
        document_id=10 + index,
        version_no=1,
        doc_title=f"政策{index}",
        section_title=None,
        page_no=1,
        page_end=1,
    )


def _verify(sentence: str, *sources: str):
    return GroundingVerifier().verify_unit(
        sentence, [_evidence(source, i + 1) for i, source in enumerate(sources)]
    )


@pytest.mark.parametrize(
    ("claim", "source", "reason"),
    [
        (
            "办理周期 5 天，最多借 5 本。[1]",
            "办理周期 5 天，最多借 10 本。",
            "unsupported_number",
        ),
        (
            "修业年限为 6 年，最长学习年限为 4 年。[1]",
            "修业年限为 4 年，最长学习年限为 6 年。",
            "unsupported_number",
        ),
        ("最多可借 5 本。[1]", "本科生最多可借 10 本。", "unsupported_number"),
        ("办理周期为 5 个月。[1]", "办理周期为 5 天。", "unsupported_number"),
        ("最多可借 10 本。[1]", "办理周期 5 天，最多借 5 本。", "unsupported_number"),
    ],
)
def test_claim_binding_rejects_swapped_objects_values_or_units(
    claim: str, source: str, reason: str
) -> None:
    result = _verify(claim, source)
    assert result.ok is False
    assert result.reason == reason


@pytest.mark.parametrize(
    ("claim", "source"),
    [
        ("办理周期 5 天，最多借 10 本。[1]", "办理周期 5 天，最多借 10 本。"),
        ("办理周期为 5 天，最多借 10 本。[1]", "办理周期 5 天，最多借 10 本。"),
        ("该事项办理周期为 5 天，最多借 10 本。[1]", "办理周期 5 天，最多借 10 本。"),
        ("修业年限为 4 年，最长学习年限为 6 年。[1]", "修业年限为 4 年，最长学习年限为 6 年。"),
        ("绩点不低于 3.0 可申请。[1]", "学业奖学金申请绩点不低于 3.0。"),
        ("允许校外人员借书。[1]", "允许校外人员借书。"),
    ],
)
def test_claim_binding_accepts_aligned_facts_and_non_numeric_sentences(
    claim: str, source: str
) -> None:
    result = _verify(claim, source)
    assert result.ok is True and result.reason == "ok"


def test_claim_binding_can_bind_across_multiple_cited_chunks() -> None:
    result = _verify("办理周期 5 天，最多借 10 本。[1][2]", "办理周期 5 天。", "最多借 10 本。")
    assert result.ok is True and result.reason == "ok"


def test_claim_binding_does_not_use_uncited_chunk_for_value() -> None:
    result = _verify(
        "办理周期 5 天，最多借 5 本。[1]", "办理周期 5 天。", "最多借 5 本。"
    )
    assert result.ok is False and result.reason == "unsupported_number"


def test_claim_binder_excludes_dates_doc_numbers_years_and_ordinals() -> None:
    binder = ClaimBinder()
    assert binder.extract("文号 莞工〔2023〕57 号，截止 2026-12-31，2026 年度，第3轮。") == []
    atoms = binder.extract("办理周期为 5 天。")
    assert len(atoms) == 1
    atom = atoms[0]
    assert (atom.subject, atom.value, atom.unit) == ("办理周期", 5.0, "天")


def test_claim_binder_skips_number_without_clear_business_unit() -> None:
    # 无数值主张/未带业务单位时交回既有核验器，不因无法抽取而误拒正常句子。
    assert _verify("绩点不低于 3.0 可申请。[1]", "学业奖学金申请绩点不低于 3.0。").ok is True
    result = _verify("每年 2027 年可以申请。[1]", "每年 2026 年可以申请。")
    assert result.reason == "unsupported_number"


def test_claim_binding_does_not_weaken_existing_direction_check() -> None:
    result = _verify("绩点不高于 3.0 可申请。[1]", "学业奖学金申请绩点不低于 3.0。")
    assert result.ok is False and result.reason == "direction_mismatch"


def test_claim_binding_covers_prefix_gpa_units_and_blocks_cross_award_swap() -> None:
    binder = ClaimBinder()
    atoms = binder.extract("蓝桥奖绩点需达到4.0")
    assert [(a.subject, a.value, a.unit) for a in atoms] == [("蓝桥奖", 4.0, "绩点")]
    result = _verify(
        "蓝桥奖绩点需达到4.0[1][2]",
        "蓝桥奖要求绩点达到3.5。",
        "国家励志奖学金要求绩点达到4.0。",
    )
    assert result.ok is False and result.reason == "unsupported_number"

    average_atoms = binder.extract("蓝桥奖平均学分绩点要求4.0")
    assert [(a.subject, a.value, a.unit) for a in average_atoms] == [
        ("蓝桥奖", 4.0, "绩点")
    ]
    assert _verify(
        "蓝桥奖平均学分绩点要求4.0[1][2]",
        "蓝桥奖要求平均学分绩点达到3.5。",
        "国家励志奖学金要求平均学分绩点达到4.0。",
    ).ok is False
    assert _verify(
        "蓝桥奖平均学分绩点要求3.5[1]",
        "蓝桥奖要求平均学分绩点达到3.5。",
    ).ok is True


def test_claim_binding_normalizes_subject_modifiers_without_false_reject() -> None:
    result = _verify("每学期最多修读25学分。[1]", "学生每学期修读学分上限为25学分。")
    assert result.ok is True and result.reason == "ok"


def test_claim_binding_rejects_generic_subject_suffix_collision() -> None:
    source = "总学分要求为160学分。公共选修课学分要求为8学分。"
    assert ClaimBinder().bind("学分要求为160学分", source) == "unsupported_number"
    result = _verify("学分要求为160学分。[1]", source)
    assert result.ok is False and result.reason == "unsupported_number"
    # 完全相同的泛化表述（证据本身也是同一泛词句）允许；只禁止靠后缀绑定到更具体事项。
    assert _verify("学分要求为160学分。[1]", "学分要求为160学分。").ok is True


def test_claim_binding_units_workday_and_date_duration_are_distinct() -> None:
    binder = ClaimBinder()
    workday_atoms = binder.extract("办理周期为5个工作日")
    assert [(a.subject, a.value, a.unit) for a in workday_atoms] == [
        ("办理周期", 5.0, "工作日")
    ]
    assert _verify("办理周期为5个工作日。[1]", "办理周期为5个工作日。").ok is True
    # 工作日与自然日/天不擅自等同，避免把工作日承诺误判为自然日承诺。
    assert _verify("办理周期为5个工作日。[1]", "办理周期为5天。").ok is False
    # 日期/年度不是数量主张，不应被抽成 9 月或 1 天。
    assert binder.extract("报到日期为9月1日，2026 年度安排。") == []
    assert binder.extract("报到期限最长1日。")[0].unit == "日"
    assert _verify("报到期限最长1日。[1]", "报到期限最长1天。").ok is False


def test_claim_binding_accepts_ordinal_prefixed_and_application_subject() -> None:
    # 对应 test_pg09：多轮带“第N轮”序号的主体与证据“蓝桥奖申请绩点”应视为同一对象。
    assert _verify("第1轮蓝桥奖绩点不低于 3.0。[1]", "蓝桥奖申请绩点不低于 3.0。").ok is True
    assert _verify("第7轮蓝桥奖绩点不低于 3.0。[1]", "蓝桥奖申请绩点不低于 3.0。").ok is True


def test_claim_binding_strips_parenthetical_qualifiers_in_subject() -> None:
    assert _verify("本科生（含专升本）最多借5本。[1]", "本科生最多借5本。").ok is True
    assert _verify("本科生最多借5本。[1]", "本科生（含专升本）最多借5本。").ok is True


def test_claim_binding_recognizes_age_unit_not_week() -> None:
    atoms = ClaimBinder().extract("年龄须满18周岁")
    assert [(a.value, a.unit) for a in atoms] == [(18.0, "岁")]
    assert _verify("年龄须满18周岁。[1]", "年龄须满18岁。").ok is True


def test_claim_binding_rejects_composite_generic_amount_suffix_collision() -> None:
    source = "蓝桥奖奖学金金额为2000元，国家励志奖学金金额为5000元。"
    assert ClaimBinder().bind("奖学金金额为5000元", source) == "unsupported_number"
    result = _verify("奖学金金额为5000元。[1]", source)
    assert result.ok is False and result.reason == "unsupported_number"
    assert _verify("蓝桥奖奖学金金额为2000元。[1]", source).ok is True
    assert _verify("奖学金金额为5000元。[1]", "奖学金金额为5000元。").ok is True


# 人工构造开发样本、非盲测金标（仅用于 A 切片误拒率基线，不得当作封存盲题结果）。
DEV_ALIGNED_SAMPLE_PAIRS: list[tuple[str, str]] = [
    ("办理周期 5 天。[1]", "办理周期为 5 天。"),
    ("办理周期为 5 天。[1]", "办理周期 5 天。"),
    ("该事项办理周期为 5 天。[1]", "办理周期为 5 天。"),
    ("办理周期为 5 个工作日。[1]", "办理周期为 5 个工作日。"),
    ("最多借 10 本。[1]", "每人最多借 10 本。"),
    ("本科生最多可借 5 本。[1]", "本科生最多可借 5 本。"),
    ("研究生最多借 10 本。[1]", "研究生最多借 10 本。"),
    ("每学期最多修读 25 学分。[1]", "学生每学期修读学分上限为 25 学分。"),
    ("每学期最多修读 25 学分。[1]", "每学期修读学分上限为 25 学分。"),
    ("住宿费为 1200 元。[1]", "住宿费标准为 1200 元。"),
    ("学费为 5000 元。[1]", "学费标准为 5000 元。"),
    ("报到期限最长 1 天。[1]", "报到期限最长 1 天。"),
    ("报到期限最长 1 日。[1]", "报到期限最长 1 日。"),
    ("年龄须满 18 周岁。[1]", "年龄须满 18 岁。"),
    ("本科生（含专升本）最多借 5 本。[1]", "本科生最多借 5 本。"),
    ("本科生最多借 5 本。[1]", "本科生（含专升本）最多借 5 本。"),
    ("蓝桥奖绩点需达到 3.5[1]", "蓝桥奖要求绩点达到 3.5。"),
    ("蓝桥奖平均学分绩点要求 3.5[1]", "蓝桥奖要求平均学分绩点达到 3.5。"),
    ("第1轮蓝桥奖绩点不低于 3.0。[1]", "蓝桥奖申请绩点不低于 3.0。"),
    ("第7轮蓝桥奖绩点不低于 3.0。[1]", "蓝桥奖申请绩点不低于 3.0。"),
    ("修业年限为 4 年，最长学习年限为 6 年。[1]", "修业年限为 4 年，最长学习年限为 6 年。"),
    ("办理周期 5 天，最多借 10 本。[1]", "办理周期 5 天，最多借 10 本。"),
    ("学分要求为 160 学分。[1]", "学分要求为 160 学分。"),
    ("奖学金金额为 5000 元。[1]", "奖学金金额为 5000 元。"),
    ("蓝桥奖奖学金金额为 2000 元。[1]", "蓝桥奖奖学金金额为 2000 元。"),
    ("国家励志奖学金要求绩点达到 4.0[1]", "国家励志奖学金要求绩点达到 4.0。"),
    ("学生每学期修读 25 学分。[1]", "学生每学期修读 25 学分。"),
    ("每学期修读 25 学分。[1]", "学生每学期修读 25 学分。"),
    ("办理周期为 5 个月。[1]", "办理周期为 5 个月。"),
    ("借阅期限最长 30 天。[1]", "借阅期限最长 30 天。"),
    ("学生申请办理周期为 5 天。[1]", "办理周期为 5 天。"),
    ("本科生申请办理周期为 5 天。[1]", "办理周期为 5 天。"),
    ("该学生每学期最多修读 25 学分。[1]", "学生每学期修读学分上限为 25 学分。"),
    ("每学期最多修读 25 学分。[1]", "该学生每学期修读学分上限为 25 学分。"),
    ("办理周期 5 天，最多借 10 本。[1]", "借阅规则规定：办理周期 5 天，最多借 10 本。"),
    ("本科生最多可借 5 本。[1]", "本科生（含专升本）最多可借 5 本。"),
    ("年龄须满 18 岁。[1]", "年龄须满 18 周岁。"),
    ("蓝桥奖绩点需达到 3.5[1]", "蓝桥奖要求绩点达到 3.5。"),
    ("蓝桥奖平均学分绩点要求 3.5[1]", "蓝桥奖平均学分绩点要求 3.5。"),
    ("国家励志奖学金要求绩点达到 4.0[1]", "国家励志奖学金要求绩点达到 4.0。"),
    ("奖学金金额为 5000 元。[1]", "奖学金金额为 5000 元。"),
    ("蓝桥奖奖学金金额为 2000 元。[1]", "蓝桥奖奖学金金额为 2000 元。"),
    ("每学期修读 25 学分。[1]", "学生每学期修读 25 学分。"),
    ("研究生最多可借 10 本。[1]", "研究生最多可借 10 本。"),
]


def test_dev_sample_aligned_pairs_false_reject_baseline() -> None:
    # 明确口径：人工构造开发集、非盲测金标；只用于 ClaimBinder 正样本误拒基线。
    rejected = [
        (claim, source)
        for claim, source in DEV_ALIGNED_SAMPLE_PAIRS
        if not _verify(claim, source).ok
    ]
    assert rejected == [], (
        f"false rejects={len(rejected)}/{len(DEV_ALIGNED_SAMPLE_PAIRS)}: {rejected}"
    )


def test_permission_parenthetical_restrictions_are_not_stripped() -> None:
    # 仅说明/包含型括号可剥离；限制/排除型括号必须保留并 fail-closed。
    restricted = _verify("学生（仅限贫困生）可以申领补贴。[1]", "学生可以申领补贴。")
    assert restricted.ok is False and restricted.reason == "permission_mismatch"
    excluded = _verify("学生（不含专升本）可以借书。[1]", "学生可以借书。")
    assert excluded.ok is False and excluded.reason == "permission_mismatch"
    inclusive = _verify("本科生（含专升本）可以借书。[1]", "本科生可以借书。")
    assert inclusive.ok is True
    restricted_number = _verify(
        "本科生（仅限专升本）最多可借 10 本。[1]", "本科生最多可借 10 本。"
    )
    assert restricted_number.ok is False
