"""G2-C 文本提取、分块与确定性向量生成（离线、可复现，不依赖外部模型服务）。"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import logging
import math
import re
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

import httpx
from campusqa_shared.rag.embeddings import (
    BgeM3Embedding,
    EmbeddingUnavailableError,
    plan_embedding_batches,
)

EMBEDDING_DIMENSION = 1024
EMBEDDING_MODEL = "local-hash-v1"
CHUNK_TARGET = 500
CHUNK_OVERLAP = 80
PDF_LAYOUT_VERSION = "pymupdf-xycut-v1"
WIDE_BLOCK_RATIO = 0.48
COLUMN_MIN_GAP_PT = 12.0
COLUMN_MIN_GAP_RATIO = 0.03
ROW_BAND_PT = 2
HORIZONTAL_GAP_PT = 4.0

HEADER_BAND_RATIO = 0.08
FOOTER_BAND_RATIO = 0.92

logger = logging.getLogger(__name__)


class DocumentParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ParsedBlock:
    page_no: int | None
    text: str
    row_group: bool = False
    block_index: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    # 明确分栏时左 0、右 1；通栏 wide 块、未分栏/单栏块与回滚引擎均为 None。
    column: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    text: str
    blocks: tuple[ParsedBlock, ...]
    page_report: dict | None = None


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    chunk_index: int
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    content: str
    block_index: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    column: int | None = None


def _normalize_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _parse_pdf_pypdf(data: bytes) -> ParsedDocument:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖已锁定
        raise DocumentParseError("UNSUPPORTED_TYPE", "缺少 PDF 解析依赖") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentParseError("ENCRYPTED_FILE", "PDF 已加密，禁止入库")
        blocks: list[ParsedBlock] = []
        for index, page in enumerate(reader.pages, start=1):
            text = _normalize_text(page.extract_text() or "")
            if text:
                blocks.append(ParsedBlock(page_no=index, text=text))
        if not blocks:
            raise DocumentParseError("OCR_REQUIRED", "PDF 未提取到文本，扫描件需 OCR 或人工处理")
        return ParsedDocument(
            text="\n\n".join(b.text for b in blocks),
            blocks=tuple(blocks),
            page_report=None,
        )
    except DocumentParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方解析错误统一脱敏
        raise DocumentParseError("OCR_REQUIRED", "PDF 无法解析文本或文件损坏") from exc


@dataclass(frozen=True, slots=True)
class _PdfItem:
    text: str
    bbox: tuple[float, float, float, float] | None


def _valid_pdf_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value):
        return None
    nums = tuple(float(v) for v in value)
    if not all(math.isfinite(v) for v in nums) or nums[2] < nums[0] or nums[3] < nums[1]:
        return None
    return nums  # type: ignore[return-value]


def _is_page_number(text: str) -> bool:
    return re.fullmatch(r"(?:\d+|—\s*\d+\s*—)", text.strip()) is not None


def _in_furniture_band(bbox: tuple[float, float, float, float] | None, height: float) -> bool:
    if bbox is None or height <= 0:
        return False
    return bbox[3] <= HEADER_BAND_RATIO * height or bbox[1] >= FOOTER_BAND_RATIO * height


def _center_y(bbox: tuple[float, float, float, float]) -> float:
    return (bbox[1] + bbox[3]) / 2.0


def _xycut(
    items: list[_PdfItem],
    width: float,
    column: int | None = None,
) -> list[tuple[_PdfItem, int | None]]:
    if not items:
        return []
    if len(items) == 1:
        return [(items[0], column)]

    def bb(it: _PdfItem) -> tuple[float, float, float, float]:
        assert it.bbox is not None
        return it.bbox

    by_y = sorted(items, key=lambda it: (bb(it)[1], bb(it)[3], bb(it)[0]))
    prefix_max_y1: list[float] = []
    running_y1 = float("-inf")
    for it in by_y:
        running_y1 = max(running_y1, bb(it)[3])
        prefix_max_y1.append(running_y1)
    suffix_min_y0: list[float] = []
    running_y0 = float("inf")
    for it in reversed(by_y):
        running_y0 = min(running_y0, bb(it)[1])
        suffix_min_y0.append(running_y0)
    suffix_min_y0.reverse()

    for i in range(1, len(by_y)):
        if (
            prefix_max_y1[i - 1] <= suffix_min_y0[i]
            and suffix_min_y0[i] - prefix_max_y1[i - 1] >= HORIZONTAL_GAP_PT
        ):
            return _xycut(by_y[:i], width, column) + _xycut(by_y[i:], width, column)

    wide = [it for it in items if bb(it)[2] - bb(it)[0] > WIDE_BLOCK_RATIO * width]
    narrow = [it for it in items if bb(it)[2] - bb(it)[0] <= WIDE_BLOCK_RATIO * width]
    if wide:
        anchor = min(wide, key=lambda it: (bb(it)[1], bb(it)[0]))
        anchor_cy = _center_y(bb(anchor))
        upper: list[_PdfItem] = []
        lower: list[_PdfItem] = []
        for it in narrow:
            if _center_y(bb(it)) < anchor_cy:
                upper.append(it)
            else:
                lower.append(it)
        other_wides = [it for it in wide if it is not anchor]
        other_upper = [it for it in other_wides if _center_y(bb(it)) < anchor_cy]
        other_lower = [it for it in other_wides if _center_y(bb(it)) >= anchor_cy]
        return (
            _xycut(upper + other_upper, width, column)
            + [(anchor, None)]
            + _xycut(lower + other_lower, width, column)
        )

    intervals = sorted((bb(it)[0], bb(it)[2]) for it in narrow)
    best_gap: tuple[float, float] | None = None
    best_width = 0.0
    if intervals:
        end = intervals[0][1]
        for x0, x1 in intervals[1:]:
            if x0 > end and x0 - end > best_width:
                best_gap = (end, x0)
                best_width = x0 - end
            end = max(end, x1)

    min_gap = max(COLUMN_MIN_GAP_PT, COLUMN_MIN_GAP_RATIO * width)
    if best_gap is not None and best_width >= min_gap and best_gap[0] < 0.5 * width < best_gap[1]:
        left = [it for it in narrow if (bb(it)[0] + bb(it)[2]) / 2.0 < 0.5 * width]
        right = [it for it in narrow if (bb(it)[0] + bb(it)[2]) / 2.0 >= 0.5 * width]
        if left and right:
            return _xycut(left, width, 0) + _xycut(right, width, 1)

    leaves = sorted(narrow, key=lambda it: (round(bb(it)[1] / ROW_BAND_PT), bb(it)[0]))
    return [(it, column) for it in leaves]


def _order_pdf_page(
    items: list[_PdfItem], width: float
) -> list[tuple[_PdfItem, int | None]]:
    return _xycut(items, width)


def _extract_pdf_page_items(page: Any) -> tuple[list[_PdfItem], bool]:
    raw_blocks = page.get_text("dict").get("blocks", [])
    items: list[_PdfItem] = []
    fallback = False
    for raw in raw_blocks:
        if raw.get("type") != 0:
            continue
        text = _normalize_text(
            "\n".join(
                "".join(span.get("text", "") for span in line.get("spans", []))
                for line in raw.get("lines", [])
            )
        )
        if not text:
            continue
        bbox = _valid_pdf_bbox(raw.get("bbox"))
        if bbox is None:
            fallback = True
        items.append(_PdfItem(text=text, bbox=bbox))
    return items, fallback


def _parse_pdf_pymupdf(data: bytes) -> ParsedDocument:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 依赖已锁定
        raise DocumentParseError("UNSUPPORTED_TYPE", "缺少 PDF 解析依赖") from exc
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or (doc.is_encrypted and not doc.authenticate("")):
                raise DocumentParseError("ENCRYPTED_FILE", "PDF 已加密，禁止入库")
            page_count = len(doc)
            raw_pages: list[tuple[int, float, float, list[_PdfItem], bool]] = []
            band_hits: dict[str, set[int]] = {}
            for page_no, page in enumerate(doc, start=1):
                height = float(page.rect.height)
                width = float(page.rect.width)
                items, fallback = _extract_pdf_page_items(page)
                raw_pages.append((page_no, width, height, items, fallback))
                for it in items:
                    if _in_furniture_band(it.bbox, height):
                        band_hits.setdefault(it.text, set()).add(page_no)

        min_repeat_hits = max(2, math.ceil(0.5 * page_count))
        blocks: list[ParsedBlock] = []
        furniture_items: list[dict[str, Any]] = []
        furniture_char_count = 0
        pages_stat: list[dict[str, int]] = []
        no_text_pages: list[int] = []
        layout_fallback_pages: list[int] = []

        for page_no, width, height, items, page_fallback in raw_pages:
            body: list[_PdfItem] = []
            for it in items:
                reason: str | None = None
                if _in_furniture_band(it.bbox, height):
                    hits = len(band_hits.get(it.text, ()))
                    if _is_page_number(it.text):
                        reason = "page_number"
                    elif (
                        hits >= min_repeat_hits
                        and page_count > 0
                        and hits / page_count >= 0.5
                    ):
                        reason = "repeated_header_footer"
                if reason is not None:
                    assert it.bbox is not None
                    furniture_items.append(
                        {
                            "pageNo": page_no,
                            "bbox": [round(v, 1) for v in it.bbox],
                            "text": it.text,
                            "reason": reason,
                        }
                    )
                    furniture_char_count += len(it.text)
                else:
                    body.append(it)

            if page_fallback:
                ordered: list[tuple[_PdfItem, int | None]] | None = None
            else:
                try:
                    ordered = _order_pdf_page(body, width)
                except Exception:  # noqa: BLE001 - 版式异常退化 (y,x)，不阻断正文抽取
                    ordered = None
            if ordered is None:
                page_fallback = True
                ordered = [
                    (it, None)
                    for it in sorted(
                        body,
                        key=lambda item: (
                            item.bbox[1] if item.bbox is not None else 0.0,
                            item.bbox[0] if item.bbox is not None else 0.0,
                        ),
                    )
                ]
            if page_fallback:
                layout_fallback_pages.append(page_no)

            page_block_start = len(blocks)
            for it, column in ordered:
                blocks.append(
                    ParsedBlock(
                        page_no=page_no,
                        text=it.text,
                        block_index=len(blocks),
                        bbox=it.bbox,
                        column=column,
                    )
                )
            page_blocks = blocks[page_block_start:]
            page_char_count = sum(len(b.text) for b in page_blocks)
            pages_stat.append(
                {
                    "pageNo": page_no,
                    "charCount": page_char_count,
                    "blockCount": len(page_blocks),
                }
            )
            if page_char_count == 0:
                no_text_pages.append(page_no)

        if not blocks:
            raise DocumentParseError("OCR_REQUIRED", "PDF 未提取到文本，扫描件需 OCR 或人工处理")

        page_report = {
            "layoutVersion": PDF_LAYOUT_VERSION,
            "parserEngine": "pymupdf",
            "pageCount": page_count,
            "charCount": sum(item["charCount"] for item in pages_stat),
            "noTextPages": no_text_pages,
            "pages": pages_stat,
            "furnitureCount": len(furniture_items),
            "furnitureCharCount": furniture_char_count,
            "furnitureItems": furniture_items,
            "layoutFallback": bool(layout_fallback_pages),
            "layoutFallbackPages": layout_fallback_pages,
        }
        return ParsedDocument(
            text="\n\n".join(b.text for b in blocks),
            blocks=tuple(blocks),
            page_report=page_report,
        )
    except DocumentParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方解析错误统一脱敏
        raise DocumentParseError("OCR_REQUIRED", "PDF 无法解析文本或文件损坏") from exc


def _parse_pdf(data: bytes, engine: str = "pymupdf") -> ParsedDocument:
    if engine == "pypdf":
        return _parse_pdf_pypdf(data)
    if engine == "pymupdf":
        return _parse_pdf_pymupdf(data)
    raise ValueError(f"不支持的 PDF 解析引擎: {engine}")


def _xml_text(xml_bytes: bytes, paragraphs: str) -> list[str]:
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise DocumentParseError("UNSUPPORTED_TYPE", "文档 XML 结构损坏") from exc
    result: list[str] = []
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    for paragraph in root.findall(paragraphs, {"w": namespace}):
        parts: list[str] = []
        for node in paragraph.iter():
            if node.tag == f"{{{namespace}}}tab":
                parts.append("\t")
                continue
            if node.tag != f"{{{namespace}}}t":
                continue
            if node.text:
                parts.append(node.text)
        value = _normalize_text("".join(parts))
        if value:
            result.append(value)
    return result


def _docx_text(element: ElementTree.Element, namespace: str) -> str:
    """提取段落/单元格内文字，保留 Word 制表符为空格。"""
    parts: list[str] = []
    for node in element.iter():
        if node.tag == f"{{{namespace}}}tab":
            parts.append(" ")
        elif node.tag == f"{{{namespace}}}t" and node.text:
            parts.append(node.text)
    return _normalize_text("".join(parts))


def _docx_table_rows(table: ElementTree.Element, namespace: str, ns: dict[str, str]) -> list[str]:
    rows: list[str] = []
    for row in table.findall("w:tr", ns):
        cells: list[str] = []
        for cell in row.findall("w:tc", ns):
            cell_text = " ".join(
                text
                for paragraph in cell.findall(".//w:p", ns)
                if (text := _docx_text(paragraph, namespace))
            )
            cells.append(cell_text)
        if any(cells):
            rows.append(" | ".join(cells))
    return rows


def _docx_table_blocks(
    table: ElementTree.Element, namespace: str, ns: dict[str, str]
) -> list[ParsedBlock]:
    rows = _docx_table_rows(table, namespace, ns)
    if not rows:
        return []
    header = rows[0]
    data_rows = rows[1:]
    if not data_rows:
        return [ParsedBlock(page_no=None, text=header, row_group=True)]
    blocks: list[ParsedBlock] = []
    current = [header]
    current_length = len(header)
    for row in data_rows:
        added = len(row) + 1
        if len(current) > 1 and current_length + added > CHUNK_TARGET:
            blocks.append(ParsedBlock(page_no=None, text="\n".join(current), row_group=True))
            current = [header, row]
            current_length = len(header) + added
        else:
            current.append(row)
            current_length += added
    blocks.append(ParsedBlock(page_no=None, text="\n".join(current), row_group=True))
    return blocks


def _docx_blocks(root: ElementTree.Element) -> list[ParsedBlock]:
    """按文档顺序提取段落与表格；表格保留空单元格、重复表头并按整行分组。"""
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    ns = {"w": namespace}
    body = root.find("w:body", ns)
    if body is None:
        return []
    blocks: list[ParsedBlock] = []
    paragraph_lines: list[str] = []
    last_table_index: int | None = None

    def append_to_previous_table(lines: list[str]) -> None:
        if last_table_index is None or not lines:
            return
        previous = blocks[last_table_index]
        blocks[last_table_index] = ParsedBlock(
            page_no=previous.page_no,
            text=f"{previous.text}\n" + "\n".join(lines),
            row_group=True,
        )

    def flush_before_table() -> list[str]:
        if not paragraph_lines:
            return []
        text = "\n".join(paragraph_lines).strip()
        if len(text) < 30:
            if last_table_index is not None:
                note_lines: list[str] = []
                while paragraph_lines and paragraph_lines[0].lstrip().startswith(
                    ("注", "备注", "说明")
                ):
                    note_lines.append(paragraph_lines.pop(0))
                if note_lines:
                    append_to_previous_table(note_lines)
            return [line for line in paragraph_lines if line]
        blocks.append(ParsedBlock(page_no=None, text="\n".join(paragraph_lines)))
        paragraph_lines.clear()
        return []

    def flush_tail() -> None:
        if not paragraph_lines:
            return
        text = "\n".join(paragraph_lines).strip()
        if last_table_index is not None and len(text) < 30:
            append_to_previous_table(list(paragraph_lines))
        else:
            blocks.append(ParsedBlock(page_no=None, text="\n".join(paragraph_lines)))
        paragraph_lines.clear()

    def visit(container: ElementTree.Element) -> None:
        nonlocal last_table_index
        for child in container:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                value = _docx_text(child, namespace)
                if value:
                    paragraph_lines.append(value)
            elif tag == "tbl":
                table_prefix = flush_before_table()
                paragraph_lines.clear()
                table_blocks = _docx_table_blocks(child, namespace, ns)
                if table_blocks and table_prefix:
                    first = table_blocks[0]
                    table_blocks[0] = ParsedBlock(
                        page_no=first.page_no,
                        text="\n".join(table_prefix) + "\n" + first.text,
                        row_group=True,
                    )
                if table_blocks:
                    blocks.extend(table_blocks)
                    last_table_index = len(blocks) - 1
            elif tag in {"sdt", "sdtContent", "customXml", "ins", "smartTag"}:
                visit(child)

    visit(body)
    flush_tail()
    return blocks


def _parse_docx(data: bytes) -> list[ParsedBlock]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml_data = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise DocumentParseError("UNSUPPORTED_TYPE", "DOCX 结构无效或已加密") from exc
    try:
        root = ElementTree.fromstring(xml_data)
    except ElementTree.ParseError as exc:
        raise DocumentParseError("UNSUPPORTED_TYPE", "文档 XML 结构损坏") from exc
    blocks = _docx_blocks(root)
    if not blocks:
        raise DocumentParseError("NO_TEXT", "DOCX 未提取到有效文本")
    return blocks


def _parse_pptx(data: bytes) -> list[ParsedBlock]:
    namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = sorted(
                (
                    (int(match.group(1)), name)
                    for name in archive.namelist()
                    if (match := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name))
                ),
                key=lambda item: item[0],
            )
            blocks: list[ParsedBlock] = []
            for slide_no, name in names:
                try:
                    root = ElementTree.fromstring(archive.read(name))
                except ElementTree.ParseError as exc:
                    raise DocumentParseError("UNSUPPORTED_TYPE", "PPTX 页面 XML 损坏") from exc
                parts: list[str] = []
                paragraphs = list(root.iter(f"{namespace}p"))
                if paragraphs:
                    for paragraph in paragraphs:
                        value = _normalize_text(
                            "".join(node.text or "" for node in paragraph.iter(f"{namespace}t"))
                        )
                        if value:
                            parts.append(value)
                else:
                    parts = [
                        value
                        for node in root.iter(f"{namespace}t")
                        if (value := _normalize_text(node.text or ""))
                    ]
                if parts:
                    blocks.append(ParsedBlock(page_no=slide_no, text="\n".join(parts)))
    except zipfile.BadZipFile as exc:
        raise DocumentParseError("UNSUPPORTED_TYPE", "PPTX 结构无效或已加密") from exc
    if not blocks:
        raise DocumentParseError("NO_TEXT", "PPTX 未提取到有效文本")
    return blocks


def parse_document(
    file_type: str, data: bytes, *, pdf_engine: str | None = None
) -> ParsedDocument:
    if not data:
        raise DocumentParseError("NO_TEXT", "空文件无法解析")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise DocumentParseError("ENCRYPTED_FILE", "Office 文件已加密或不支持旧格式")
    if file_type == "pdf":
        if pdf_engine is None:
            from app.core.config import get_settings

            pdf_engine = get_settings().pdf_parser_engine
        return _parse_pdf(data, engine=pdf_engine)
    elif file_type == "docx":
        blocks = _parse_docx(data)
    elif file_type == "pptx":
        blocks = _parse_pptx(data)
    else:
        raise DocumentParseError("UNSUPPORTED_TYPE", "仅支持文本 PDF、DOCX 与 PPTX")
    pieces: list[str] = []
    offset = 0
    for block in blocks:
        if pieces:
            pieces.append("\n\n")
            offset += 2
        pieces.append(block.text)
        offset += len(block.text)
    return ParsedDocument(text="".join(pieces), blocks=tuple(blocks))


def _content_offsets(raw: str, base: int) -> tuple[int, int, str]:
    stripped = raw.strip()
    if not stripped:
        return base, base, ""
    leading = len(raw) - len(raw.lstrip())
    return base + leading, base + leading + len(stripped), stripped


_SENTENCE_SPAN_RE = re.compile(r"[^。；！？\n]+[。；！？]*|\n+")


def _sentence_spans(text: str, global_offset: int) -> list[tuple[int, int]]:
    """按句末标点/换行切出非空句子的块内码点区间（去掉首尾空白，保留句末标点）。"""

    spans: list[tuple[int, int]] = []
    for m in _SENTENCE_SPAN_RE.finditer(text):
        start_abs, end_abs, content = _content_offsets(
            text[m.start() : m.end()], global_offset + m.start()
        )
        if content:
            spans.append((start_abs - global_offset, end_abs - global_offset))
    return spans


def _chunk_sentence_block(
    text: str, global_offset: int, block: ParsedBlock
) -> list[ChunkDraft]:
    """整句打包到约 CHUNK_TARGET 软目标，重叠仅取尾部完整相邻句且总长不超过 CHUNK_OVERLAP。"""

    spans = _sentence_spans(text, global_offset)
    out: list[ChunkDraft] = []
    n = len(spans)
    i = 0
    while i < n:
        j = i + 1
        while j < n and spans[j][1] - spans[i][0] <= CHUNK_TARGET:
            j += 1
        start_abs, end_abs, content = _content_offsets(
            text[spans[i][0] : spans[j - 1][1]], global_offset + spans[i][0]
        )
        if content:
            out.append(
                ChunkDraft(
                    chunk_index=len(out) + 1,
                    page_start=block.page_no,
                    page_end=block.page_no,
                    char_start=start_abs,
                    char_end=end_abs,
                    content=content,
                    block_index=block.block_index,
                    bbox=block.bbox,
                    column=block.column,
                )
            )
        if j >= n:
            break
        k = j
        while k - 1 > i and spans[j - 1][1] - spans[k - 1][0] <= CHUNK_OVERLAP:
            k -= 1
        # k 恒满足 i+1 <= k <= j，保证下一块起点严格右移且不产生空块。
        i = k
    return out


def chunk_document(parsed: ParsedDocument) -> list[ChunkDraft]:
    """按句边界切分约 500 字符软目标块，重叠仅完整相邻句且不超过 80 字（D-13）。"""

    drafts: list[ChunkDraft] = []
    global_offset = 0
    for block_index, block in enumerate(parsed.blocks):
        if block_index:
            global_offset += 2
        length = len(block.text)
        if block.row_group:
            start_abs, end_abs, content = _content_offsets(block.text, global_offset)
            if content:
                drafts.append(
                    ChunkDraft(
                        chunk_index=len(drafts) + 1,
                        page_start=block.page_no,
                        page_end=block.page_no,
                        char_start=start_abs,
                        char_end=end_abs,
                        content=content,
                        block_index=block.block_index,
                        bbox=block.bbox,
                        column=block.column,
                    )
                )
            global_offset += length
            continue
        for draft in _chunk_sentence_block(block.text, global_offset, block):
            drafts.append(
                dataclasses.replace(draft, chunk_index=len(drafts) + 1)
            )
        global_offset += length
    return drafts


def embed_text(text: str) -> list[float]:
    """确定性哈希向量（1024 维、L2 归一化），用于隔离测试与无模型环境回归。"""

    vector = [0.0] * EMBEDDING_DIMENSION
    features = search_tokens(text) or [text.lower()]
    for feature in features:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSION
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + (digest[5] / 255.0))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]


def embedding_model_name(settings: Any, model_id: str | None = None) -> str:
    """配置了远程嵌入地址时返回真实模型标识，否则返回本地哈希替身标识。"""

    if model_id is not None:
        return str(model_id)
    base_url = str(getattr(settings, "embedding_base_url", "") or "").strip()
    return str(settings.embedding_model) if base_url else EMBEDDING_MODEL


def _embedding_failure_safe_message(kind: str, http_status: int | None) -> str:
    if kind == "timeout":
        return "嵌入推理服务调用超时（请检查推理服务负载后重试）"
    if kind == "http_status":
        if http_status is not None:
            return f"嵌入推理服务返回错误状态（HTTP {int(http_status)}）"
        return "嵌入推理服务返回错误状态"
    if kind == "connect_error":
        return "嵌入推理服务连接失败"
    return "嵌入推理服务响应数据异常"


async def embed_texts_async(
    texts: list[str],
    settings: Any,
    *,
    client: httpx.AsyncClient | None = None,
    model_id: str | None = None,
    on_batch_done: Callable[[int], Awaitable[None]] | None = None,
) -> list[list[float]]:
    """按入库批次预算与独立墙钟超时生成知识块向量；可选每批完成后回调累计条数。"""

    if not texts:
        return []
    base_url = str(getattr(settings, "embedding_base_url", "") or "").strip().rstrip("/")
    if model_id is not None and model_id == EMBEDDING_MODEL:
        return [embed_text(t) for t in texts]
    if not base_url and model_id is None:
        return [embed_text(t) for t in texts]
    target_model = str(settings.embedding_model)
    if model_id is not None and model_id != target_model:
        raise DocumentParseError(
            "EMBEDDING_FAILED", "嵌入推理模型与目标向量空间不一致，未产生可用向量"
        )
    if not base_url:
        raise DocumentParseError(
            "EMBEDDING_FAILED", "目标向量空间需要远程嵌入服务，但未配置嵌入服务地址"
        )
    ingest_timeout = float(getattr(settings, "embedding_ingest_timeout_seconds", 75.0))
    ingest_max_items = int(getattr(settings, "embedding_ingest_batch_max_items", 8))
    ingest_max_chars = int(getattr(settings, "embedding_ingest_batch_max_chars", 1500))
    batches = plan_embedding_batches(
        texts, max_items=ingest_max_items, max_chars=ingest_max_chars
    )
    embedder = BgeM3Embedding(
        model_id=target_model,
        base_url=base_url,
        api_key=settings.model_service_api_key.get_secret_value(),
        timeout_seconds=ingest_timeout,
        client=client,
    )
    vectors_out: list[list[float]] = []
    completed = 0
    try:
        for batch in batches:
            batch_vectors = await embedder.embed_texts(
                batch, timeout_seconds=ingest_timeout
            )
            if len(batch_vectors) != len(batch):
                raise EmbeddingUnavailableError(
                    "BGE-M3 推理返回向量数量与请求不一致", reason_kind="bad_payload"
                )
            vectors_out.extend(batch_vectors)
            completed += len(batch)
            if on_batch_done is not None:
                await on_batch_done(completed)
    except EmbeddingUnavailableError as exc:
        kind = exc.reason_kind if exc.reason_kind in {
            "timeout",
            "http_status",
            "connect_error",
            "bad_payload",
        } else "bad_payload"
        safe_message = _embedding_failure_safe_message(kind, exc.http_status)
        logger.warning(
            "embed_texts failed kind=%s model=%s texts=%d", kind, target_model, len(texts)
        )
        raise DocumentParseError("EMBEDDING_FAILED", safe_message) from exc
    except (ValueError, TypeError, OverflowError):
        logger.warning(
            "embed_texts failed kind=bad_payload model=%s texts=%d",
            target_model,
            len(texts),
        )
        raise DocumentParseError(
            "EMBEDDING_FAILED", _embedding_failure_safe_message("bad_payload", None)
        ) from None
    return vectors_out


async def embed_text_async(text: str, settings: Any) -> list[float]:
    """单条知识块向量生成入口（语义同 `embed_texts_async`）。"""

    vectors = await embed_texts_async([text], settings)
    return vectors[0]


def search_tokens(text: str) -> list[str]:
    """应用侧中文二元切词 + ASCII 词元；结果写入 simple 全文检索列。"""

    features: list[str] = []
    for token in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", text.lower()):
        if ord(token[0]) < 128:
            features.append(token)
        elif len(token) == 1:
            features.append(token)
        else:
            features.extend(token[index : index + 2] for index in range(len(token) - 1))
    return features


def search_index_fields(text: str, *, context: str = "") -> tuple[str, int]:
    """返回写入 search_text 的空格分隔词元及正整数 token_count。"""

    tokens = search_tokens(f"{context} {text}".strip()) or [text.strip() or "blank"]
    return " ".join(tokens), max(1, len(tokens))


def vector_literal(vector: list[float]) -> str:
    if (
        len(vector) != EMBEDDING_DIMENSION
        or not all(math.isfinite(v) for v in vector)
        or sum(v * v for v in vector) <= 0
    ):
        raise ValueError("向量必须为 1024 维有限非零值")
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
