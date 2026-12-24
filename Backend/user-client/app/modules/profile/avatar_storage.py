"""头像图片完整解码校验、受控文件卷落盘与原子替换保护（API-021，AC-U10-01）。

口径（04 册与 G1-D 签署契约）：
- 仅收 JPG / PNG / WebP 且 ≤2 MB；先按魔数初筛（不信文件名与 Content-Type），
  落盘前再用 Pillow 完整解码（``verify`` + 像素 ``load``），拒绝伪造魔数或截断损坏文件；
- 地址形如 ``/api/v1/media/avatars/<userId>.<ext>``，文件落在 ``<file_root>/avatars/``；
- 新文件先写临时文件，再以 ``os.replace`` 原子替换；DB 更新失败时恢复原文件，旧图不被覆盖。
"""

from __future__ import annotations

import os
import re
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from PIL.Image import DecompressionBombError, DecompressionBombWarning

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.profile.schemas import AVATAR_MAX_BYTES, detect_avatar_type

EXT_BY_MIME: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
MIME_BY_EXT: dict[str, str] = {ext: mime for mime, ext in EXT_BY_MIME.items()}
_PIL_FORMAT_BY_MIME: dict[str, str] = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}
_ALL_EXTS = ("jpg", "png", "webp")
_FILENAME_RE = re.compile(r"^(?P<uid>[1-9][0-9]{0,18})\.(?P<ext>jpg|png|webp)$")
_NO_STORE = {"Cache-Control": "no-store"}


def _validate_container_end(data: bytes, mime: str) -> None:
    import struct

    if mime == "image/png":
        # PNG 最后一个块必须为 12 字节 IEND（长度 0 + 类型 IEND + CRC AE426082）。
        if len(data) < 12 or data[-12:] != b"\x00\x00\x00\x00IEND\xaeB\x60\x82":
            raise ValueError("missing PNG IEND chunk")
    elif mime == "image/jpeg":
        # JPEG 必须以 EOI (FF D9) 结束。
        if len(data) < 2 or data[-2:] != b"\xff\xd9":
            raise ValueError("missing JPEG EOI marker")
    elif mime == "image/webp":
        # RIFF size 为文件除前 8 字节外的长度（末尾可有 1 字节奇数对齐填充）。
        if len(data) < 12:
            raise ValueError("truncated WebP header")
        riff_size = struct.unpack("<I", data[4:8])[0]
        total = riff_size + 8
        if len(data) != total and len(data) != total + (1 if total % 2 == 1 else 0):
            raise ValueError("WebP RIFF size mismatch")


def validate_avatar_bytes(data: bytes) -> str:
    """校验大小、魔数与完整图片解码，返回真实 MIME；非法时抛 413/415 且不碰旧文件。"""

    if len(data) > AVATAR_MAX_BYTES:
        raise AppError(
            413,
            "TOO_LARGE",
            "头像不能超过 2 MB",
            headers=_NO_STORE,
        )
    mime = detect_avatar_type(data)
    if mime is None or not data:
        raise AppError(
            415,
            "UNSUPPORTED_TYPE",
            "头像仅支持 JPG、PNG 或 WebP，请替换文件后重试",
            headers=_NO_STORE,
        )
    expected_format = _PIL_FORMAT_BY_MIME[mime]
    try:
        # Pillow 默认宽容处理缺 IEND / EOI 或 WebP RIFF 长度不符的文件，这里先做容器收尾严格校验。
        _validate_container_end(data, mime)
        # 局部把像素炸弹告警升级为异常，避免超大像素图片消耗大量内存解码。
        with warnings.catch_warnings():
            warnings.simplefilter("error", DecompressionBombWarning)
            with Image.open(BytesIO(data)) as probe:
                if probe.format != expected_format:
                    raise ValueError("image format mismatch")
                probe.verify()
            # verify 后重新打开句柄完整解码像素，拦截仅头部完整但像素截断的文件。
            with Image.open(BytesIO(data)) as decoded:
                if decoded.format != expected_format:
                    raise ValueError("image format mismatch after verify")
                decoded.load()
    except (
        UnidentifiedImageError,
        DecompressionBombError,
        DecompressionBombWarning,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise AppError(
            415,
            "UNSUPPORTED_TYPE",
            "头像图片内容不完整或已损坏，请更换有效图片",
            headers=_NO_STORE,
        ) from exc
    return mime


def avatar_dir() -> Path:
    return Path(get_settings().file_root).resolve() / "avatars"


def avatar_public_url(user_id: int, ext: str) -> str:
    prefix = get_settings().api_v1_prefix.rstrip("/")
    return f"{prefix}/media/avatars/{user_id}.{ext}"


def stage_avatar_file(*, user_id: int, data: bytes) -> Path:
    """将已通过校验的字节流写入头像目录下的临时文件（尚未替换正式文件）。"""

    directory = avatar_dir()
    directory.mkdir(parents=True, exist_ok=True)
    tmp_path = directory / f".avatar-{user_id}-{uuid4().hex}.tmp"
    with tmp_path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return tmp_path


@contextmanager
def atomic_avatar_swap(*, user_id: int, ext: str, tmp_path: Path) -> Iterator[None]:
    """原子替换正式头像文件；代码块内抛异常时恢复原文件，成功后清理备份与旧扩展名文件。"""

    directory = avatar_dir()
    final_path = directory / f"{user_id}.{ext}"
    backup_path = directory / f".backup-{user_id}-{uuid4().hex}.tmp"
    had_previous = final_path.exists()
    try:
        if had_previous:
            os.replace(final_path, backup_path)
        os.replace(tmp_path, final_path)
    except OSError as exc:
        # 尽量恢复原文件并清理临时文件。
        if had_previous and backup_path.exists() and not final_path.exists():
            try:
                os.replace(backup_path, final_path)
            except OSError:
                pass
        tmp_path.unlink(missing_ok=True)
        raise AppError(
            503,
            "UNAVAILABLE",
            "头像文件存储暂不可用，请稍后重试",
            headers=_NO_STORE,
        ) from exc

    try:
        yield
    except BaseException:
        try:
            if had_previous and backup_path.exists():
                os.replace(backup_path, final_path)
            else:
                final_path.unlink(missing_ok=True)
        except OSError:
            pass
        tmp_path.unlink(missing_ok=True)
        raise
    else:
        backup_path.unlink(missing_ok=True)
        # 扩展名变化时清理旧格式文件，避免旧 URL 继续访问到历史头像。
        for other_ext in _ALL_EXTS:
            if other_ext != ext:
                try:
                    (directory / f"{user_id}.{other_ext}").unlink(missing_ok=True)
                except OSError:
                    pass
    finally:
        tmp_path.unlink(missing_ok=True)


def read_avatar_by_filename(filename: str) -> tuple[bytes, str] | None:
    """按严格文件名正则读取头像；任何路径穿越或非法命名直接返回 None（不接触文件系统）。"""

    match = _FILENAME_RE.fullmatch(filename)
    if match is None:
        return None
    ext = match.group("ext")
    file_path = avatar_dir() / filename
    try:
        if not file_path.is_file():
            return None
        data = file_path.read_bytes()
    except OSError:
        return None
    return data, MIME_BY_EXT[ext]
