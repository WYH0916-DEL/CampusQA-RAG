"""Issue #218 回归测试：SentenceBuffer 跨空格/换行保留 [n] 标签与标签守恒。"""

from __future__ import annotations

import re

import pytest
from campusqa_shared.rag.sentence import SentenceBuffer


def test_sentence_buffer_keeps_label_after_space_punctuation() -> None:
    buf = SentenceBuffer()
    out = buf.feed("松山湖图书馆开放时间为8:30到22:30。 [1]\n") + buf.flush()
    assert out and all("[1]" in u for u in out)
    assert re.findall(r"\[\d+\]", "".join(out)) == ["[1]"]
    buf2 = SentenceBuffer()
    out2 = buf2.feed("松山湖图书馆开放时间为8:30到22:30。 [2]") + buf2.flush()
    assert len(out2) == 1 and "[2]" in out2[0]
    assert re.findall(r"\[\d+\]", "".join(out2)) == ["[2]"]


def test_sentence_buffer_reattaches_newline_separated_label_to_previous_sentence() -> None:
    buf = SentenceBuffer()
    out = buf.feed("松山湖图书馆开放时间为8:30到22:30。\n[1]\n") + buf.flush()
    assert len(out) == 1 and "[1]" in out[0]
    assert re.findall(r"\[\d+\]", "".join(out)) == ["[1]"]
    buf2 = SentenceBuffer()
    out2 = buf2.feed("开放时间到22:30。[1]\n[2]\n第二句正文。[3]\n") + buf2.flush()
    assert all(re.sub(r"\[\d+\]", "", u).strip() for u in out2)
    assert re.findall(r"\[\d+\]", "".join(out2)) == ["[1]", "[2]", "[3]"]


def test_sentence_buffer_keeps_existing_label_formats_and_line_breaks() -> None:
    buf = SentenceBuffer()
    out = buf.feed("松山湖图书馆开放时间为8:30到22:30 [1]\n") + buf.flush()
    assert out == ["松山湖图书馆开放时间为8:30到22:30 [1]"]
    buf2 = SentenceBuffer()
    out2 = buf2.feed("松山湖图书馆开放时间为8:30到22:30。[1][2]\n") + buf2.flush()
    assert out2 == ["松山湖图书馆开放时间为8:30到22:30。[1][2]"]
    buf3 = SentenceBuffer()
    out3 = buf3.feed("第一句。[1]\n第二句。[2]") + buf3.flush()
    assert out3 == ["第一句。[1]", "\n第二句。[2]"]


@pytest.mark.parametrize(
    "text",
    [
        "松山湖图书馆开放时间为8:30到22:30。 [1]\n",
        "松山湖图书馆开放时间为8:30到22:30。\n[1]\n第二句紧跟着[2]。",
        "松山湖图书馆开放时间为8:30到22:30\n[1]\n",
        "借阅期限为30天。[1]\n续借请提前办理。[2]\n",
    ],
)
def test_sentence_buffer_label_conservation_across_chunk_splits(text: str) -> None:
    expected_labels = re.findall(r"\[\d+\]", text)
    for cut in range(len(text) + 1):
        buf = SentenceBuffer()
        out = buf.feed(text[:cut]) + buf.feed(text[cut:]) + buf.flush()
        assert all(re.sub(r"\[\d+\]", "", u).strip() for u in out)
        assert re.findall(r"\[\d+\]", "".join(out)) == expected_labels
    buf = SentenceBuffer()
    out = []
    for ch in text:
        out.extend(buf.feed(ch))
    out.extend(buf.flush())
    assert all(re.sub(r"\[\d+\]", "", u).strip() for u in out)
    assert re.findall(r"\[\d+\]", "".join(out)) == expected_labels
