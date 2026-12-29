"""#138 检索切片第一步（零迁移）：相邻词元短语绑定 + 每文档溢出友好排序契约。"""

from __future__ import annotations

from datetime import date

from campusqa_shared.rag import retrieve as shared_retrieve
from campusqa_shared.rag.embeddings import build_phrase_tsquery

TODAY = date(2026, 12, 29)


def test_phrase_tsquery_two_bigrams_bind_adjacent_positions() -> None:
    assert build_phrase_tsquery(["转专", "专业"]) == "('转专' <-> '专业')"


def test_phrase_tsquery_long_query_keeps_or_recall() -> None:
    # 多词中文串滑动二元组含跨词拼接词元；长查询保留 OR 召回底数，
    # 由 ts_rank_cd 与每文档窗口排序治理噪音
    tsq = build_phrase_tsquery(["奖学", "学金", "金的", "的申", "申请", "请条", "条件"])
    assert "<->" not in tsq
    assert tsq == "'奖学' | '学金' | '金的' | '的申' | '申请' | '请条' | '条件'"


def test_phrase_tsquery_single_token_and_safety_filter() -> None:
    assert build_phrase_tsquery(["GPA"]) == "'GPA'"
    assert build_phrase_tsquery(["缓考' OR 1=1", "材料"]) == "'材料'"
    assert build_phrase_tsquery([]) == ""
    assert build_phrase_tsquery(["缓考' OR 1=1"]) == ""


def test_fulltext_query_uses_pair_tsquery_and_document_window_rank() -> None:
    built = shared_retrieve._build_fulltext_query(
        query_text="转专业",
        effective_date=TODAY,
        explicit_topic_id=9,
        limit=20,
    )
    assert built is not None
    sql, params = built
    tsq_param = next(v for v in params.values() if isinstance(v, str) and "<->" in v)
    assert tsq_param == "('转专' <-> '专业')"
    assert "ROW_NUMBER() OVER" in sql and "PARTITION BY document_id" in sql
    assert "CASE WHEN doc_rn <= 3 THEN 0 ELSE 1 END" in sql
