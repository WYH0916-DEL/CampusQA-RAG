"""DOCX/PPTX 到统一预览 PDF 的隔离 LibreOffice headless 转换。"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.modules.documents.parsing import DocumentParseError

OFFICE_PREVIEW_TYPES = frozenset({"docx", "pptx"})
_WINDOWS_LIBREOFFICE_PATHS = (
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
)


def resolve_libreoffice_binary(configured: str | None = None) -> str:
    candidate = (configured or get_settings().libreoffice_binary).strip()
    if candidate:
        path = Path(candidate).expanduser()
        if path.is_file():
            return str(path)
        found = shutil.which(candidate)
        if found:
            return found
    if os.name == "nt":
        for path in _WINDOWS_LIBREOFFICE_PATHS:
            if path.is_file():
                return str(path)
    raise DocumentParseError(
        "PREVIEW_UNAVAILABLE",
        "文档预览转换组件未安装或不可用，请联系管理员配置 LibreOffice",
    )


def _validate_pdf(pdf: bytes) -> bytes:
    if not pdf.startswith(b"%PDF-"):
        raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "预览转换未生成有效 PDF")
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf))
        if len(reader.pages) < 1:
            raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "预览 PDF 页数无效")
    except DocumentParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 第三方 PDF 读取错误统一脱敏
        raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "预览 PDF 无法读取") from exc
    return pdf


def convert_office_to_pdf(
    file_type: str,
    data: bytes,
    *,
    settings: Any | None = None,
) -> bytes:
    if file_type not in OFFICE_PREVIEW_TYPES:
        raise ValueError(f"unsupported office preview type: {file_type}")
    if not data:
        raise DocumentParseError("NO_TEXT", "空文件无法转换预览")

    cfg = settings or get_settings()
    binary = resolve_libreoffice_binary(getattr(cfg, "libreoffice_binary", "soffice"))
    timeout = float(getattr(cfg, "office_preview_timeout_seconds", 60.0))
    max_bytes = int(getattr(cfg, "office_preview_max_bytes", 50 * 1024 * 1024))

    with tempfile.TemporaryDirectory(prefix="campusqa-office-preview-") as temp_root:
        workdir = Path(temp_root)
        source = workdir / f"source.{file_type}"
        source.write_bytes(data)
        outdir = workdir / "output"
        outdir.mkdir()
        profile = workdir / "profile"
        profile.mkdir()
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(profile),
                "USERPROFILE": str(profile),
                "TMPDIR": str(workdir),
                "TEMP": str(workdir),
                "TMP": str(workdir),
                "SAL_USE_VCLPLUGIN": "svp",
            }
        )
        command = [
            binary,
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(outdir),
            str(source),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(workdir),
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise DocumentParseError(
                "PREVIEW_UNAVAILABLE", "文档预览转换组件未安装或不可用"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise DocumentParseError("PREVIEW_TIMEOUT", "文档预览转换超时") from exc
        except OSError as exc:
            raise DocumentParseError(
                "PREVIEW_UNAVAILABLE", "文档预览转换组件无法启动"
            ) from exc

        if completed.returncode != 0:
            raise DocumentParseError(
                "PREVIEW_CONVERSION_FAILED", "文档预览转换失败，请检查文件结构后重试"
            )
        output = outdir / "source.pdf"
        candidates = list(outdir.glob("*.pdf"))
        if not output.is_file():
            if len(candidates) != 1 or not candidates[0].is_file():
                raise DocumentParseError(
                    "PREVIEW_CONVERSION_FAILED", "文档预览转换未产出 PDF"
                )
            output = candidates[0]
        if output.is_symlink():
            raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "文档预览输出路径非法")
        size = output.stat().st_size
        if size <= 0:
            raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "文档预览 PDF 为空")
        if size > max_bytes:
            raise DocumentParseError("PREVIEW_TOO_LARGE", "文档预览 PDF 超出大小限制")
        return _validate_pdf(output.read_bytes())
