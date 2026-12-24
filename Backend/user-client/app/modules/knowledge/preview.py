"""API-029 文档 PDF 预览：受控文件路径解析、单段 Range 与流式读取。"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

PREVIEW_CHUNK_SIZE = 64 * 1024
_RANGE_PATTERN = re.compile(r"bytes=([0-9]{0,19})-([0-9]{0,19})", re.IGNORECASE)


class PreviewUnavailableError(RuntimeError):
    """当前文档没有可用的 PDF 预览文件。"""


class PreviewStorageError(RuntimeError):
    """预览文件卷未配置或暂时不可访问。"""


class RangeNotSatisfiableError(RuntimeError):
    """Range 语法非法、为多段或超出文件范围。"""


@dataclass(frozen=True, slots=True)
class ByteRange:
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1


@dataclass(slots=True)
class OpenPreview:
    """已打开的预览文件句柄；由流式响应负责关闭。"""

    handle: BinaryIO
    size: int
    version_no: int


def choose_preview_relative_path(
    *, file_type: str, storage_path: str, preview_path: str | None
) -> str:
    """优先使用转换后的预览 PDF；原生 PDF 在缺少预览路径时复用原件。"""

    if isinstance(preview_path, str) and preview_path.strip():
        return preview_path.strip()
    if (
        isinstance(file_type, str)
        and file_type.strip().lower() == "pdf"
        and isinstance(storage_path, str)
        and storage_path.strip()
    ):
        return storage_path.strip()
    raise PreviewUnavailableError("preview path unavailable")


def _safe_relative_parts(relative_path: str) -> tuple[str, ...]:
    """拒绝绝对路径、Windows 盘符/UNC 与任何 .. 穿越片段。"""

    if not isinstance(relative_path, str):
        raise PreviewUnavailableError("invalid preview path")
    text = relative_path.strip()
    if not text or "\x00" in text:
        raise PreviewUnavailableError("invalid preview path")
    portable = text.replace("\\", "/")
    if portable.startswith("/") or (len(portable) >= 2 and portable[1] == ":"):
        raise PreviewUnavailableError("absolute preview path")
    parts = tuple(part for part in portable.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise PreviewUnavailableError("unsafe preview path")
    return parts


def open_preview_file(*, file_root: str, relative_path: str, version_no: int) -> OpenPreview:
    """在受控文件卷根内解析预览文件并打开；不向调用方暴露绝对路径。"""

    if not isinstance(file_root, str) or not file_root.strip():
        raise PreviewStorageError("preview file root not configured")
    parts = _safe_relative_parts(relative_path)
    try:
        root = Path(file_root.strip()).expanduser().resolve(strict=True)
    except FileNotFoundError:
        raise PreviewUnavailableError("preview root missing") from None
    except (PermissionError, OSError):
        raise PreviewStorageError("preview root inaccessible") from None
    if not root.is_dir():
        raise PreviewUnavailableError("preview root missing")

    try:
        candidate = root.joinpath(*parts).resolve(strict=True)
    except FileNotFoundError:
        raise PreviewUnavailableError("preview file missing") from None
    except (RuntimeError, PermissionError, OSError):
        raise PreviewUnavailableError("preview path unresolved") from None
    if root not in candidate.parents or not candidate.is_file():
        raise PreviewUnavailableError("preview file outside root or not a file")

    try:
        handle = candidate.open("rb")
    except (FileNotFoundError, IsADirectoryError):
        raise PreviewUnavailableError("preview file missing") from None
    except (PermissionError, OSError):
        raise PreviewStorageError("preview file inaccessible") from None
    try:
        size = int(os.fstat(handle.fileno()).st_size)
    except OSError:
        handle.close()
        raise PreviewStorageError("preview file stat failed") from None
    return OpenPreview(handle=handle, size=size, version_no=version_no)


def parse_range_header(value: str | None, size: int) -> ByteRange | None:
    """解析单段 bytes Range；无 Range 返回 None，非法/越界抛 RangeNotSatisfiableError。"""

    if value is None:
        return None
    raw = value.strip()
    match = _RANGE_PATTERN.fullmatch(raw)
    if match is None:
        raise RangeNotSatisfiableError("unsupported or malformed range")
    start_raw, end_raw = match.group(1), match.group(2)
    if not start_raw and not end_raw:
        raise RangeNotSatisfiableError("empty range")

    if not start_raw:
        suffix = int(end_raw)
        if suffix <= 0 or size <= 0:
            raise RangeNotSatisfiableError("invalid suffix range")
        start = max(0, size - suffix)
        return ByteRange(start=start, end=size - 1)

    start = int(start_raw)
    if start >= size:
        raise RangeNotSatisfiableError("range start beyond end")
    if not end_raw:
        return ByteRange(start=start, end=size - 1)
    end = int(end_raw)
    if end < start:
        raise RangeNotSatisfiableError("range end before start")
    return ByteRange(start=start, end=min(end, size - 1))


async def iter_preview_chunks(
    preview: OpenPreview,
    byte_range: ByteRange | None,
    *,
    chunk_size: int = PREVIEW_CHUNK_SIZE,
) -> AsyncIterator[bytes]:
    """按需分块读取并始终关闭句柄，不把整个文件载入内存。"""

    start = 0 if byte_range is None else byte_range.start
    remaining = preview.size if byte_range is None else byte_range.length
    try:
        if remaining <= 0:
            return
        await asyncio.to_thread(preview.handle.seek, start)
        while remaining > 0:
            chunk = await asyncio.to_thread(preview.handle.read, min(chunk_size, remaining))
            if not chunk:
                return
            remaining -= len(chunk)
            yield chunk
    finally:
        await asyncio.to_thread(preview.handle.close)
