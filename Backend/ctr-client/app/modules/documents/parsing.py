"""G2-C 文本提取、分块与确定性向量生成（离线、可复现，不依赖外部模型服务）。"""

from __future__ import annotations

import hashlib
import io
import math
import re
import zipfile
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

import httpx
from campusqa_shared.rag.embeddings import (
    EMBEDDING_DIMENSION as SHARED_EMBEDDING_DIMENSION,
)

EMBEDDING_DIMENSION = 1024
EMBEDDING_MODEL = "local-hash-v1"
CHUNK_TARGET = 500
CHUNK_OVERLAP = 80


class DocumentParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ParsedBlock:
    page_no: int | None
    text: str


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    text: str
    blocks: tuple[ParsedBlock, ...]


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    chunk_index: int
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    content: str


def _normalize_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _parse_pdf(data: bytes) -> list[ParsedBlock]:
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
        return blocks
    except DocumentParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方解析错误统一脱敏
        raise DocumentParseError("OCR_REQUIRED", "PDF 无法解析文本或文件损坏") from exc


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


def _parse_docx(data: bytes) -> list[ParsedBlock]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml_data = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise DocumentParseError("UNSUPPORTED_TYPE", "DOCX 结构无效或已加密") from exc
    paragraphs = _xml_text(xml_data, ".//w:body//w:p")
    if not paragraphs:
        raise DocumentParseError("NO_TEXT", "DOCX 未提取到有效文本")
    return [ParsedBlock(page_no=None, text="\n".join(paragraphs))]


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


def parse_document(file_type: str, data: bytes) -> ParsedDocument:
    if not data:
        raise DocumentParseError("NO_TEXT", "空文件无法解析")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise DocumentParseError("ENCRYPTED_FILE", "Office 文件已加密或不支持旧格式")
    if file_type == "pdf":
        blocks = _parse_pdf(data)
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


def chunk_document(parsed: ParsedDocument) -> list[ChunkDraft]:
    """按约 500 字符切分，保留最多 80 字符重叠、全局码点坐标与页码。"""

    drafts: list[ChunkDraft] = []
    global_offset = 0
    for block_index, block in enumerate(parsed.blocks):
        if block_index:
            global_offset += 2
        length = len(block.text)
        cursor = 0
        while cursor < length:
            end = min(length, cursor + CHUNK_TARGET)
            if end < length:
                boundary = block.text.rfind("\n", cursor + CHUNK_TARGET // 2, end)
                if boundary > cursor:
                    end = boundary
            start_abs, end_abs, content = _content_offsets(
                block.text[cursor:end], global_offset + cursor
            )
            if content:
                drafts.append(
                    ChunkDraft(
                        chunk_index=len(drafts) + 1,
                        page_start=block.page_no,
                        page_end=block.page_no,
                        char_start=start_abs,
                        char_end=end_abs,
                        content=content,
                    )
                )
            if end >= length:
                break
            cursor = max(cursor + 1, end - CHUNK_OVERLAP)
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


def embedding_model_name(settings: Any) -> str:
    """配置了远程嵌入地址时返回真实模型标识，否则返回本地哈希替身标识。"""

    base_url = str(getattr(settings, "embedding_base_url", "") or "").strip()
    return str(settings.embedding_model) if base_url else EMBEDDING_MODEL


async def embed_texts_async(
    texts: list[str], settings: Any, *, client: httpx.AsyncClient | None = None
) -> list[list[float]]:
    """按配置批量生成知识块向量：配置远程 BGE-M3 时走 HTTP `/embed`，未配置时走确定性哈希。"""

    if not texts:
        return []
    base_url = str(getattr(settings, "embedding_base_url", "") or "").strip().rstrip("/")
    if not base_url:
        return [embed_text(t) for t in texts]
    api_key = settings.model_service_api_key.get_secret_value().strip()
    extra: dict[str, Any] = {}
    if api_key:
        extra["headers"] = {"Authorization": f"Bearer {api_key}"}
    timeout = float(getattr(settings, "model_service_timeout_seconds", 20.0))
    owns_client = client is None
    bound_client = client or httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    try:
        response = await bound_client.post(
            f"{base_url}/embed", json={"inputs": list(texts)}, **extra
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise DocumentParseError("EMBEDDING_FAILED", "嵌入推理服务调用失败或响应异常") from exc
    finally:
        if owns_client:
            await bound_client.aclose()
    if not isinstance(data, list) or len(data) != len(texts):
        raise DocumentParseError("EMBEDDING_FAILED", "嵌入推理返回数量与请求不一致")
    out: list[list[float]] = []
    for row in data:
        if not isinstance(row, list) or len(row) != SHARED_EMBEDDING_DIMENSION:
            raise DocumentParseError("EMBEDDING_FAILED", "嵌入推理返回向量维度异常")
        try:
            vec = [float(v) for v in row]
        except (TypeError, ValueError) as exc:
            raise DocumentParseError("EMBEDDING_FAILED", "嵌入推理返回非数值向量") from exc
        if not all(math.isfinite(v) for v in vec):
            raise DocumentParseError("EMBEDDING_FAILED", "嵌入推理返回非有限数值")
        out.append(vec)
    return out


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
    if len(vector) != EMBEDDING_DIMENSION or sum(v * v for v in vector) <= 0:
        raise ValueError("向量必须为 1024 维非零值")
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"
