"""标准问文本规范化纯单测（不依赖数据库）。"""

from __future__ import annotations

import pytest

from campusqa_platform.questions import normalize_question_key


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (" 如何办理缓考？ ", "如何办理缓考"),
        ("如何办理缓考", "如何办理缓考"),
        ("如何  办理，缓考！", "如何 办理 缓考"),
        ("ＡＢＣ　１２３", "abc 123"),
        ("2026年9月1日", "2026年9月1日"),
        ("2026-09-01", "2026-09-01"),
        ("成绩>=60 且 <=100", "成绩>=60 且 <=100"),
        ("不得申请缓考", "不得申请缓考"),
    ],
)
def test_normalize_question_key(question: str, expected: str) -> None:
    assert normalize_question_key(question) == expected


def test_normalize_question_key_keeps_negation_distinct_from_positive() -> None:
    assert normalize_question_key("不得申请缓考") != normalize_question_key("可以申请缓考")
    assert normalize_question_key("不含夜班") != normalize_question_key("含夜班")


@pytest.mark.parametrize("question", ["", "  ", "，。！？——……"])
def test_normalize_question_key_rejects_empty_after_normalization(question: str) -> None:
    with pytest.raises(ValueError):
        normalize_question_key(question)


def test_normalize_question_key_requires_string() -> None:
    with pytest.raises(TypeError):
        normalize_question_key(None)  # type: ignore[arg-type]
