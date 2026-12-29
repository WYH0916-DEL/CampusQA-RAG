"""#138 Top 1 正文句边界切分（D-13）契约测试：禁止句中硬切、重叠仅完整相邻句 ≤80。"""

from __future__ import annotations

from app.modules.documents.parsing import (
    CHUNK_OVERLAP,
    CHUNK_TARGET,
    ParsedBlock,
    ParsedDocument,
    chunk_document,
)

_TERMINATORS = ("。", "；", "！", "？", "\n")


def _assert_sentence_boundaries(parsed: ParsedDocument, chunks) -> None:
    assert chunks
    for c in chunks:
        assert parsed.text[c.char_start : c.char_end] == c.content
        assert c.content.strip() == c.content
        assert c.content.endswith(("。", "；", "！", "？"))
    for left, right in zip(chunks, chunks[1:], strict=False):
        assert right.chunk_index == left.chunk_index + 1
        assert right.char_end > left.char_end
        assert right.char_start > left.char_start
        overlap = max(0, left.char_end - right.char_start)
        assert 0 <= overlap <= CHUNK_OVERLAP
        if overlap > 0:
            overlap_text = parsed.text[right.char_start : left.char_end]
            assert overlap_text.endswith(("。", "；", "！"))


def test_561_long_paragraph_cuts_only_at_sentence_boundaries() -> None:
    text = "".join(
        f"第{idx}条规定学生申请专项资助须提交证明，"
        f"办理周期为 5 个工作日，金额上限为 {idx * 100} 元。"
        for idx in range(1, 15)
    )
    parsed = ParsedDocument(text=text, blocks=(ParsedBlock(page_no=1, text=text),))
    chunks = chunk_document(parsed)
    assert len(chunks) >= 2
    _assert_sentence_boundaries(parsed, chunks)
    assert all(len(c.content) <= CHUNK_TARGET for c in chunks)
    again = chunk_document(parsed)
    assert [(c.chunk_index, c.char_start, c.char_end, c.content) for c in chunks] == [
        (c.chunk_index, c.char_start, c.char_end, c.content) for c in again
    ]


def test_overlap_never_cuts_tail_sentence_when_exceeds_80_chars() -> None:
    # s1(401) + s2(96) = 497 ≤ 500 同块；尾句 s2 长 96 > 80 不可整句重叠，
    # 下块必须 0 重叠从 s3 句首开始。
    s1 = "甲" * 400 + "。"
    s2 = "乙" * 95 + "。"
    s3 = "丙" * 120 + "。"
    text = s1 + s2 + s3
    parsed = ParsedDocument(text=text, blocks=(ParsedBlock(page_no=None, text=text),))
    chunks = chunk_document(parsed)
    _assert_sentence_boundaries(parsed, chunks)
    assert chunks[0].content == s1 + s2
    assert chunks[1].char_start >= chunks[0].char_end - CHUNK_OVERLAP
    overlap = max(0, chunks[0].char_end - chunks[1].char_start)
    assert overlap == 0
    assert chunks[1].content == s3


def test_unsplittable_overlong_single_sentence_kept_complete() -> None:
    sentence = "超长不可拆单句" + ("条款条件" * 130) + "。"
    assert len(sentence) > CHUNK_TARGET
    parsed = ParsedDocument(text=sentence, blocks=(ParsedBlock(page_no=2, text=sentence),))
    chunks = chunk_document(parsed)
    assert len(chunks) == 1
    assert chunks[0].content == sentence
    assert chunks[0].char_start == 0 and chunks[0].char_end == len(sentence)
    assert chunks[0].page_start == 2


def test_multi_block_and_row_group_no_cross_block_bleed() -> None:
    b1 = "第一段条款内容说明必须完整保留。"
    b2 = "项目 | 金额\n第一行 | 100元"
    b3 = "第三段独立条款不得与上一块混拼。"
    parsed = ParsedDocument(
        text=f"{b1}\n\n{b2}\n\n{b3}",
        blocks=(
            ParsedBlock(page_no=1, text=b1),
            ParsedBlock(page_no=None, text=b2, row_group=True),
            ParsedBlock(page_no=3, text=b3),
        ),
    )
    chunks = chunk_document(parsed)
    assert [c.content for c in chunks] == [b1, b2, b3]
    assert [c.page_start for c in chunks] == [1, None, 3]
    _assert_sentence_boundaries_all(parsed, chunks)


def _assert_sentence_boundaries_all(parsed: ParsedDocument, chunks) -> None:
    assert all(parsed.text[c.char_start : c.char_end] == c.content for c in chunks)
