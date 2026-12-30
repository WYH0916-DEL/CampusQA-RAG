"""PDF PyMuPDF 引擎、XY-cut 阅读顺序、furniture 与 pageReport 契约测试（PR-A）。"""

from __future__ import annotations

import io
from collections import Counter
from datetime import UTC, datetime

import pymupdf
import pytest
from pypdf import PdfReader

from app.core.config import Settings, get_settings
from app.modules.documents import parsing, schemas, service
from app.modules.documents.parsing import DocumentParseError, chunk_document, parse_document

_W = 595.0
_H = 842.0


def _pdf(pages: list[list[tuple[float, float, str]]], *, w: float = _W, h: float = _H) -> bytes:
    doc = pymupdf.open()
    try:
        for entries in pages:
            page = doc.new_page(width=w, height=h)
            for x, y, text in entries:
                page.insert_text((x, y), text, fontsize=10)
        return doc.tobytes()
    finally:
        doc.close()


def _texts(blocks) -> list[str]:
    return [b.text for b in blocks]


def test_v1_two_column_order_and_old_engines_interleave() -> None:
    # 内容流顺序故意为 L1, R1, L2, R2，使 pypdf 与朴素 (y,x) 均交错。
    data = _pdf(
        [
            [
                (40, 35, "PolicyTitle"),
                (40, 100, "FirstA"),
                (320, 108, "FirstB"),
                (40, 124, "SecondA"),
                (320, 132, "SecondB"),
            ]
        ]
    )
    old_text = PdfReader(io.BytesIO(data)).pages[0].extract_text()
    assert old_text.index("FirstB") < old_text.index("SecondA")

    import pymupdf as fitz

    with fitz.open(stream=data, filetype="pdf") as doc:
        raw = [
            b
            for b in doc[0].get_text("dict")["blocks"]
            if b["type"] == 0
            and "".join(
                s["text"] for line in b["lines"] for s in line["spans"]
            ).strip()
        ]
        naive = sorted(raw, key=lambda b: (b["bbox"][1], b["bbox"][0]))
        naive_texts = [
            "".join(s["text"] for line in b["lines"] for s in line["spans"]) for b in naive
        ]
    assert naive_texts.index("FirstB") < naive_texts.index("SecondA")

    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert _texts(parsed.blocks) == [
        "PolicyTitle",
        "FirstA",
        "SecondA",
        "FirstB",
        "SecondB",
    ]
    assert [b.block_index for b in parsed.blocks] == [0, 1, 2, 3, 4]
    assert [b.column for b in parsed.blocks] == [None, 0, 0, 1, 1]


def test_v1b_wide_block_overlap_and_exhaustive_recursive_termination() -> None:
    wide_text = "WideNoteAcrossColumns" + "X" * 40
    data = _pdf(
        [
            [
                (40, 154, wide_text),
                (320, 163, "RightTwo"),
                (40, 123, "LeftOne"),
                (40, 159, "LeftTwo"),
                (320, 129, "RightOne"),
            ]
        ]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert Counter(b.text for b in parsed.blocks) == Counter(
        ["LeftOne", "RightOne", "LeftTwo", "RightTwo", wide_text]
    )
    assert _texts(parsed.blocks) == ["LeftOne", "RightOne", wide_text, "LeftTwo", "RightTwo"]
    assert [b.column for b in parsed.blocks] == [0, 1, None, 0, 1]
    by_text = {b.text: b for b in parsed.blocks}
    assert by_text[wide_text].column is None
    assert by_text[wide_text].bbox[2] - by_text[wide_text].bbox[0] > 0.48 * _W
    wide_y0, wide_y1 = by_text[wide_text].bbox[1], by_text[wide_text].bbox[3]
    assert by_text["LeftTwo"].bbox[1] < wide_y1 and by_text["LeftTwo"].bbox[3] > wide_y0


def test_v2_wide_title_first() -> None:
    title = "Comprehensive University Scholarship Evaluation Policy Title 2026 Edition"
    data = _pdf(
        [
            [
                (40, 100, "LeftBody"),
                (320, 108, "RightBody"),
                (40, 60, title),
            ]
        ]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert parsed.blocks[0].text == title
    assert parsed.blocks[0].column is None
    assert _texts(parsed.blocks) == [title, "LeftBody", "RightBody"]


def test_v3_single_column_degrades_with_none_column() -> None:
    data = _pdf(
        [[(50, 120, "AlphaLine"), (52, 146, "BetaLine"), (48, 172, "GammaLine")]]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert _texts(parsed.blocks) == ["AlphaLine", "BetaLine", "GammaLine"]
    assert all(b.column is None for b in parsed.blocks)
    assert all(b.bbox is not None for b in parsed.blocks)


def test_v4_furniture_excluded_from_body_but_reported_and_no_text_pages() -> None:
    data = _pdf(
        [
            [(40, 25, "CampusPolicyHeader"), (40, 120, "FirstPageBodyClause"), (290, 815, "1")],
            [(40, 25, "CampusPolicyHeader"), (290, 815, "2")],
            [(40, 25, "CampusPolicyHeader"), (40, 120, "ThirdPageBodyClause"), (290, 815, "3")],
        ]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    report = parsed.page_report
    assert report is not None
    assert report["furnitureCount"] == 6
    expected_furniture_chars = 3 * len("CampusPolicyHeader") + len("1") + len("2") + len("3")
    assert report["furnitureCharCount"] == expected_furniture_chars
    assert len(report["furnitureItems"]) == 6
    assert all(
        set(item) == {"pageNo", "bbox", "text", "reason"}
        for item in report["furnitureItems"]
    )
    assert {item["pageNo"] for item in report["furnitureItems"]} == {1, 2, 3}
    assert "CampusPolicyHeader" not in parsed.text
    assert _texts(parsed.blocks) == ["FirstPageBodyClause", "ThirdPageBodyClause"]
    assert [b.block_index for b in parsed.blocks] == [0, 1]
    assert report["noTextPages"] == [2]
    assert report["pages"][1] == {"pageNo": 2, "charCount": 0, "blockCount": 0}
    assert report["charCount"] == report["pages"][0]["charCount"] + report["pages"][2]["charCount"]
    assert all("CampusPolicyHeader" not in c.content for c in chunk_document(parsed))


def test_v4_furniture_only_page_number_does_not_bypass_ocr_required() -> None:
    data = _pdf([[(290, 815, "1")]])
    with pytest.raises(DocumentParseError) as err:
        parse_document("pdf", data, pdf_engine="pymupdf")
    assert err.value.code == "OCR_REQUIRED"


def test_page_number_regex_supports_digits_and_em_dash() -> None:
    is_page_number = getattr(parsing, "_is_page_number", None)
    assert callable(is_page_number)
    assert is_page_number("12")
    assert is_page_number("— 1 —")
    assert is_page_number("— 23 —")
    assert not is_page_number("第 1 条")
    assert not is_page_number("PolicyTitle")


def test_b2_short_document_top_title_not_misjudged_as_repeated_furniture() -> None:
    data = _pdf(
        [
            [(40, 20, "SinglePageRedHeaderTitle"), (40, 120, "BodyClause")],
            [(40, 20, "SecondUniqueHeader"), (40, 120, "PageTwoBody")],
        ]
    )
    # 单页场景：页首标题即使落在页眉带也不因 1/1 重复被剔除。
    one_page = parse_document(
        "pdf",
        _pdf([[(40, 20, "SinglePageRedHeaderTitle"), (40, 120, "BodyClause")]]),
        pdf_engine="pymupdf",
    )
    assert _texts(one_page.blocks)[0] == "SinglePageRedHeaderTitle"
    assert one_page.page_report["furnitureCount"] == 0
    assert one_page.page_report["noTextPages"] == []

    two_pages = parse_document("pdf", data, pdf_engine="pymupdf")
    assert "SinglePageRedHeaderTitle" in _texts(two_pages.blocks)
    assert "SecondUniqueHeader" in _texts(two_pages.blocks)
    assert two_pages.page_report["furnitureCount"] == 0


def test_v5_v6_and_b1_chunk_fields_propagation_three_construction_sites() -> None:
    lines1 = "\n".join(f"Left clause sentence number {i} with extra detail" for i in range(28))
    lines2 = "\n".join(f"Right clause sentence number {i} with extra detail" for i in range(28))
    data = _pdf(
        [
            [(40, 120, lines1), (320, 125, lines2)],
            [(40, 120, "PageTwoBodySentence")],
        ]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert {b.page_no for b in parsed.blocks} == {1, 2}
    assert parsed.blocks[-1].page_no == 2

    chunks = chunk_document(parsed)
    assert len(chunks) > 3
    assert all(parsed.text[c.char_start : c.char_end] == c.content for c in chunks)
    assert all(c.bbox is not None and c.block_index is not None for c in chunks)
    for c in chunks:
        source = parsed.blocks[c.block_index]
        assert c.bbox == source.bbox
        assert c.column == source.column
        assert c.page_start == c.page_end == source.page_no
    page_two_chunks = [c for c in chunks if c.content == "PageTwoBodySentence"]
    assert len(page_two_chunks) == 1
    assert page_two_chunks[0].page_start == 2 and page_two_chunks[0].page_end == 2

    # 手动覆盖 row_group 与跨多句普通正文 3 处构造点透传。
    manual_blocks = tuple(
        b
        for b in parsed.blocks[:2]
    ) + (
        parsing.ParsedBlock(
            page_no=None,
            text="RowA | yes\nRowB | no",
            row_group=True,
            block_index=99,
            bbox=(1.0, 2.0, 3.0, 4.0),
            column=None,
        ),
    )
    manual = parsing.ParsedDocument(
        text="\n\n".join(b.text for b in manual_blocks), blocks=manual_blocks
    )
    manual_chunks = chunk_document(manual)
    assert all(c.bbox is not None and c.block_index is not None for c in manual_chunks)
    row_chunks = [c for c in manual_chunks if c.block_index == 99]
    assert len(row_chunks) == 1 and row_chunks[0].bbox == (1.0, 2.0, 3.0, 4.0)


def test_v7_page_report_exact_values_blank_and_pypdf_engine(monkeypatch) -> None:
    data = _pdf(
        [
            [(40, 120, "AlphaBody"), (40, 160, "BetaBody")],
            [(40, 120, "GammaBody")],
        ]
    )
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    report = parsed.page_report
    expected_char_count = sum(len(t) for t in ("AlphaBody", "BetaBody", "GammaBody"))
    assert set(report) == {
        "layoutVersion",
        "parserEngine",
        "pageCount",
        "charCount",
        "noTextPages",
        "pages",
        "furnitureCount",
        "furnitureCharCount",
        "furnitureItems",
        "layoutFallback",
        "layoutFallbackPages",
    }
    assert report["layoutVersion"] == "pymupdf-xycut-v1"
    assert parsing.PDF_LAYOUT_VERSION == "pymupdf-xycut-v1"
    assert report["parserEngine"] == "pymupdf"
    assert report["pageCount"] == 2
    assert report["charCount"] == expected_char_count
    assert report["noTextPages"] == []
    assert report["pages"] == [
        {"pageNo": 1, "charCount": len("AlphaBody") + len("BetaBody"), "blockCount": 2},
        {"pageNo": 2, "charCount": len("GammaBody"), "blockCount": 1},
    ]
    assert report["furnitureCount"] == 0
    assert report["furnitureCharCount"] == 0
    assert report["furnitureItems"] == []
    assert report["layoutFallback"] is False
    assert report["layoutFallbackPages"] == []

    with pymupdf.open() as blank_doc:
        blank_doc.new_page(width=_W, height=_H)
        blank_data = blank_doc.tobytes()
    with pytest.raises(DocumentParseError) as err:
        parse_document("pdf", blank_data, pdf_engine="pymupdf")
    assert err.value.code == "OCR_REQUIRED"

    rollback = parse_document("pdf", data, pdf_engine="pypdf")
    assert rollback.page_report is None
    assert all(b.bbox is None and b.block_index is None for b in rollback.blocks)

    monkeypatch.setenv("PDF_PARSER_ENGINE", "pypdf")
    get_settings.cache_clear()
    try:
        from_env = parse_document("pdf", data)
        assert from_env.page_report is None
        assert Settings().pdf_parser_engine == "pypdf"
    finally:
        get_settings.cache_clear()
    monkeypatch.delenv("PDF_PARSER_ENGINE", raising=False)
    assert Settings().pdf_parser_engine == "pymupdf"


def test_v11_encrypted_pdf_raises_encrypted_file_not_ocr_required() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=_W, height=_H)
        page.insert_text((40, 120), "SecretBody", fontsize=10)
        encrypted = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw="pw123",
            owner_pw="pw123",
        )
    for engine in ("pymupdf", None):
        with pytest.raises(DocumentParseError) as err:
            parse_document("pdf", encrypted, pdf_engine=engine)
        assert err.value.code == "ENCRYPTED_FILE"
        assert err.value.code != "OCR_REQUIRED"


def test_layout_fallback_orders_yx_and_records_pages(monkeypatch) -> None:
    data = _pdf([[(40, 120, "AlphaFirst"), (40, 180, "BetaSecond")]])

    def _broken_order(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(parsing, "_order_pdf_page", _broken_order, raising=False)
    parsed = parse_document("pdf", data, pdf_engine="pymupdf")
    assert _texts(parsed.blocks) == ["AlphaFirst", "BetaSecond"]
    assert parsed.page_report["layoutFallback"] is True
    assert parsed.page_report["layoutFallbackPages"] == [1]


def test_page_report_schema_alias_and_load_jsonb() -> None:
    raw = {
        "layoutVersion": "pymupdf-xycut-v1",
        "parserEngine": "pymupdf",
        "pageCount": 2,
        "charCount": 10,
        "noTextPages": [2],
        "pages": [
            {"pageNo": 1, "charCount": 10, "blockCount": 1},
            {"pageNo": 2, "charCount": 0, "blockCount": 0},
        ],
        "furnitureCount": 1,
        "furnitureCharCount": 2,
        "furnitureItems": [
            {
                "pageNo": 2,
                "bbox": [1.0, 2.0, 3.0, 4.0],
                "text": "1",
                "reason": "page_number",
            }
        ],
        "layoutFallback": False,
        "layoutFallbackPages": [],
    }
    assert service._load_jsonb("{\"a\": 1}") == {"a": 1}
    assert service._load_jsonb({"a": 1}) == {"a": 1}
    assert service._load_jsonb(None) is None

    report_out = schemas.PageReportOut.model_validate(raw)
    dumped_report = report_out.model_dump(by_alias=True)
    assert dumped_report == raw

    now = datetime.now(UTC)
    detail = schemas.DocumentDetail(
        id="1",
        title="t",
        deptId="2",
        topicId="3",
        status="ready",
        publishStatus="draft",
        versionNo=1,
        publishedVersionNo=None,
        revision=1,
        createdAt=now,
        updatedAt=now,
        uploadedBy="4",
        fileName="a.pdf",
        fileType="pdf",
        fileSize=100,
        progress=100,
        step="ready",
        policy={"validFrom": "2026-01-01", "validTo": None},
        chunkCount=1,
        pageReport=dumped_report,
    )
    payload = detail.model_dump(by_alias=True)
    assert payload["pageReport"]["noTextPages"] == [2]
    assert payload["pageReport"]["layoutVersion"] == "pymupdf-xycut-v1"
    assert "page_report" not in payload
    assert "pageGate" not in payload and "page_gate" not in schemas.DocumentDetail.model_fields
    assert "confirmNoTextPages" not in schemas.PublishRequest.model_fields
