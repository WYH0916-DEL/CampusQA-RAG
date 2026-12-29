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
            "semantic_binding_failed",
        ),
        (
            "修业年限为 6 年，最长学习年限为 4 年。[1]",
            "修业年限为 4 年，最长学习年限为 6 年。",
            "semantic_binding_failed",
        ),
        ("最多可借 5 本。[1]", "本科生最多可借 10 本。", "unsupported_number"),
        ("办理周期为 5 个月。[1]", "办理周期为 5 天。", "semantic_binding_failed"),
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
    assert result.ok is False and result.reason == "semantic_binding_failed"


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
