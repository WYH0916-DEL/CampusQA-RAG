"""FAQ 纯函数与 DTO 校验测试（无需数据库）。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.faqs import service
from app.modules.faqs.schemas import FaqCreate, FaqPatch, validate_citation_mapping


def _create_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "question": "学生社区入住需要什么材料？",
        "answer": "应提交入住申请表[1]。",
        "topicId": "11",
        "documentId": "5",
        "versionNo": 1,
        "chunkIds": ["101"],
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    ("answer", "chunks"),
    [
        ("依据[1]。", ["101"]),
        ("依据[1]和[2]。", ["101", "102"]),
        ("依据[1]再次[1]并补充[2]。", ["101", "102"]),
    ],
)
def test_citation_mapping_accepts_order_and_repeated_markers(
    answer: str, chunks: list[str]
) -> None:
    validate_citation_mapping(answer, chunks)


@pytest.mark.parametrize(
    ("answer", "chunks", "message"),
    [
        ("没有角标", ["101"], "至少包含"),
        ("依据[2]", ["101"], "一一对应"),
        ("依据[1]", ["101", "102"], "一一对应"),
        ("依据[1][3]", ["101", "102"], "一一对应"),
        ("依据[0]", ["101"], "一一对应"),
        ("依据[1]", [], "至少包含"),
        ("依据[1]", ["101", "101"], "重复"),
    ],
)
def test_citation_mapping_rejects_missing_extra_or_duplicate(
    answer: str, chunks: list[str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_citation_mapping(answer, chunks)


def test_faq_create_trims_text_and_rejects_invalid_fields() -> None:
    body = FaqCreate.model_validate(
        _create_payload(question="  学生社区入住需要什么材料？  ", answer="  应提交[1]。  ")
    )
    assert body.question == "学生社区入住需要什么材料？"
    assert body.answer == "应提交[1]。"
    for overrides in (
        {"question": "   "},
        {"question": "手机号 13800138000"},
        {"answer": "   "},
        {"answer": "答案含[NUL]\x00"},
        {"topicId": "01"},
        {"documentId": "abc"},
        {"versionNo": 0},
        {"chunkIds": []},
        {"chunkIds": ["101", "101"]},
        {"unknown": "x"},
    ):
        with pytest.raises(ValidationError):
            FaqCreate.model_validate(_create_payload(**overrides))


def test_faq_patch_requires_non_null_fields_and_complete_source_pair() -> None:
    assert FaqPatch.model_validate({"status": "disabled"}).status == "disabled"
    assert (
        FaqPatch.model_validate(
            {"answer": "更新[1]", "chunkIds": ["101"]}
        ).answer
        == "更新[1]"
    )
    for payload in (
        {},
        {"question": None},
        {"status": None},
        {"documentId": "5"},
        {"versionNo": 2},
        {"status": "unknown"},
        {"answer": "更新[2]", "chunkIds": ["101"]},
    ):
        with pytest.raises(ValidationError):
            FaqPatch.model_validate(payload)


def test_parse_faq_id_rejects_non_positive_or_overflow() -> None:
    assert service.parse_faq_id("1") == 1
    for raw in ("0", "01", "-1", "abc", "9223372036854775808", "١٢٣"):
        with pytest.raises(service.AppError) as exc:
            service.parse_faq_id(raw)
        assert exc.value.status_code == 422
