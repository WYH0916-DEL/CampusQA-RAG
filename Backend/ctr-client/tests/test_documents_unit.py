"""G2-C 解析/分块/向量逻辑与输入校验纯单测。"""

from __future__ import annotations

import io
import zipfile

import pytest

from app.modules.documents.parsing import (
    CHUNK_TARGET,
    EMBEDDING_DIMENSION,
    DocumentParseError,
    chunk_document,
    embed_text,
    parse_document,
    vector_literal,
)
from app.modules.documents.schemas import DocumentPatch, Policy


def _docx(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
            ),
        )
    return buffer.getvalue()


def _pptx(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "ppt/slides/slide1.xml",
            (
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<a:t>{text}</a:t></p:sld>"
            ),
        )
    return buffer.getvalue()


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets[1:]:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(output)


@pytest.mark.parametrize(
    ("file_type", "payload"),
    [
        ("pdf", _pdf("Campus scholarship policy for undergraduate students.")),
        ("docx", _docx("第一条 校园政策说明")),
        ("pptx", _pptx("第一章 图书馆借阅规则")),
    ],
)
def test_parse_and_chunk_three_formats(file_type: str, payload: bytes) -> None:
    parsed = parse_document(file_type, payload)
    chunks = chunk_document(parsed)
    assert parsed.text
    assert chunks and chunks[0].chunk_index == 1
    assert all(item.content.strip() for item in chunks)
    assert all(parsed.text[item.char_start : item.char_end] == item.content for item in chunks)
    if file_type == "pdf":
        assert chunks[0].page_start == 1 and chunks[0].page_end == 1
    if file_type == "pptx":
        assert chunks[0].page_start == 1


def test_docx_table_rows_are_reflowed_instead_of_cell_per_line() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>附件2 考试科目</w:t></w:r></w:p>"
                "<w:tbl><w:tr>"
                "<w:tc><w:p><w:r><w:t>会计学</w:t></w:r></w:p></w:tc>"
                "<w:tc><w:p><w:r><w:t>财务管理</w:t></w:r></w:p></w:tc>"
                "<w:tc><w:p><w:r><w:t>ISBN978-7-300-29391-2</w:t></w:r></w:p></w:tc>"
                "</w:tr></w:tbl></w:body></w:document>"
            ),
        )
    parsed = parse_document("docx", buffer.getvalue())
    assert "会计学 | 财务管理 | ISBN978-7-300-29391-2" in parsed.text
    assert "会计学\n财务管理" not in parsed.text


def test_docx_table_preserves_empty_cells_repeats_header_and_packs_rows() -> None:
    buffer = io.BytesIO()
    rows = [
        ("项目", "是否允许", "金额"),
        ("", "否", "3000元"),
        *[
            (f"第{index}项学生资助资格说明需要完整保留条件与例外文字", "是", "5000元")
            for index in range(1, 17)
        ],
    ]
    table_xml = "<w:tbl>" + "".join(
        "<w:tr>"
        + "".join(
            f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>"
            for cell in row
        )
        + "</w:tr>"
        for row in rows
    ) + "</w:tbl>"
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>奖助资格表</w:t></w:r></w:p>{table_xml}</w:body>"
                "</w:document>"
            ),
        )
    parsed = parse_document("docx", buffer.getvalue())
    assert " | 否 | 3000元" in parsed.text
    chunks = [
        item
        for item in chunk_document(parsed)
        if "项目 | 是否允许 | 金额" in item.content
    ]
    assert len(chunks) >= 2
    for chunk in chunks:
        assert parsed.text[chunk.char_start : chunk.char_end] == chunk.content
        assert "项目 | 是否允许 | 金额" in chunk.content
        assert any(" | " in line for line in chunk.content.splitlines())
    assert any(" | 否 | 3000元" in chunk.content for chunk in chunks)


def test_docx_multi_tables_keep_captions_and_notes_with_table_rows() -> None:
    buffer = io.BytesIO()
    body_parts: list[str] = []
    for index in range(1, 6):
        body_parts.append(
            f"<w:p><w:r><w:t>表{index} 奖助等级标准</w:t></w:r></w:p>"
            "<w:tbl><w:tr>"
            "<w:tc><w:p><w:r><w:t>等级</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>金额</w:t></w:r></w:p></w:tc>"
            "</w:tr><w:tr>"
            f"<w:tc><w:p><w:r><w:t>A{index}</w:t></w:r></w:p></w:tc>"
            f"<w:tc><w:p><w:r><w:t>{index}000元</w:t></w:r></w:p></w:tc>"
            "</w:tr></w:tbl>"
            f"<w:p><w:r><w:t>注{index}：以上不含专项。</w:t></w:r></w:p>"
        )
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body>{''.join(body_parts)}</w:body></w:document>"
            ),
        )
    parsed = parse_document("docx", buffer.getvalue())
    chunks = chunk_document(parsed)
    assert len(chunks) == 5
    for index, chunk in enumerate(chunks, start=1):
        assert f"表{index} 奖助等级标准" in chunk.content
        assert f"注{index}：以上不含专项。" in chunk.content
        assert f"A{index} | {index}000元" in chunk.content
        assert "等级 | 金额" in chunk.content
        assert parsed.text[chunk.char_start : chunk.char_end] == chunk.content
    assert [
        chunk.chunk_index for chunk in chunks
    ] == list(range(1, 6))


def test_long_document_chunks_are_bounded_with_overlap() -> None:
    text = "。".join(f"第{index}条 校园服务说明" for index in range(120))
    parsed = parse_document("docx", _docx(text))
    chunks = chunk_document(parsed)
    assert len(chunks) >= 2
    assert all(len(item.content) <= CHUNK_TARGET for item in chunks)
    for left, right in zip(chunks, chunks[1:], strict=False):
        assert left.char_end - right.char_start <= 80
        assert right.chunk_index == left.chunk_index + 1


def test_embedding_is_deterministic_normalized_and_1024_dimension() -> None:
    first = embed_text("校园政策与奖学金")
    second = embed_text("校园政策与奖学金")
    assert first == second and len(first) == EMBEDDING_DIMENSION
    assert abs(sum(value * value for value in first) - 1.0) < 1e-9
    assert vector_literal(first).startswith("[") and "::" not in vector_literal(first)


@pytest.mark.parametrize(
    ("file_type", "payload", "code"),
    [
        ("pdf", b"not a pdf", "OCR_REQUIRED"),
        ("docx", b"PKnotzip", "UNSUPPORTED_TYPE"),
        ("pptx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 8, "ENCRYPTED_FILE"),
    ],
)
def test_invalid_or_encrypted_document_rejected(file_type: str, payload: bytes, code: str) -> None:
    with pytest.raises(DocumentParseError) as error:
        parse_document(file_type, payload)
    assert error.value.code == code


def test_policy_metadata_rejects_reversed_dates_and_blank_campus() -> None:
    with pytest.raises(ValueError):
        Policy(validFrom="2026-12-01", validTo="2026-01-01")
    with pytest.raises(ValueError):
        Policy(campuses=[" "])
    with pytest.raises(ValueError):
        DocumentPatch()
