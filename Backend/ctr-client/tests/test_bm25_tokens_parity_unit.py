"""#198 阶段 A：shared BM25 分词与生产 ctr parsing.search_tokens 的跨包等价性质测试（T-F01）。"""

from __future__ import annotations

import pytest
from campusqa_shared.rag.bm25 import search_tokens as shared_search_tokens

from app.modules.documents.parsing import search_tokens as ctr_search_tokens

SAMPLES = [
    "",
    "   ",
    "实验报告2024",
    "A08_USER 研究生体育",
    "年",
    "CET4 报名时间",
    "2026级 奖学金_申请",
    "第4周，2024-2025学年",
    "蓝桥奖申请条件为绩点不低于 3.0。[1]",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_shared_search_tokens_equal_ctr_production(text: str) -> None:
    assert shared_search_tokens(text) == ctr_search_tokens(text)
