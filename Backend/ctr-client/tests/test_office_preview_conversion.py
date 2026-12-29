"""LibreOffice headless 预览转换：隔离参数、错误映射与真实 OOXML 回归。"""

from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from app.modules.documents import preview
from app.modules.documents.parsing import DocumentParseError


def _pdf() -> bytes:
    stream = "BT /F1 12 Tf 72 720 Td (Preview) Tj ET"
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
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(output)


def _settings(*, max_bytes: int = 50 * 1024 * 1024) -> SimpleNamespace:
    return SimpleNamespace(
        libreoffice_binary="soffice",
        office_preview_timeout_seconds=7.5,
        office_preview_max_bytes=max_bytes,
    )


def _docx_package() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>CampusQA 文档预览转换验证</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>项目</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>结果</w:t></w:r></w:p></w:tc></w:tr>"
            "<w:tr><w:tc><w:p><w:r><w:t>预览</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>通过</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:body></w:document>",
        )
    return buffer.getvalue()


def _pptx_package() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'presentationml.presentation.main+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'presentationml.slide+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="ppt/presentation.xml"/></Relationships>',
        )
        archive.writestr(
            "ppt/presentation.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
            '<p:sldSz cx="9144000" cy="6858000"/>'
            '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>',
        )
        archive.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/slide" Target="slides/slide1.xml"/></Relationships>',
        )
        archive.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree>"
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            "<p:grpSpPr/>"
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="TextBox 1"/>'
            '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="914400" y="914400"/>'
            '<a:ext cx="7315200" cy="1828800"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p>'
            '<a:r><a:rPr lang="zh-CN" sz="2400"/><a:t>CampusQA 幻灯片预览</a:t></a:r>'
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld>"
            "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>",
        )
    return buffer.getvalue()


def test_convert_uses_isolated_headless_command(monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs):
        observed["command"] = command
        observed["kwargs"] = kwargs
        outdir = Path(command[command.index("--outdir") + 1])
        (outdir / "source.pdf").write_bytes(_pdf())
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(preview, "resolve_libreoffice_binary", lambda _: "/opt/soffice")
    monkeypatch.setattr(preview.subprocess, "run", fake_run)
    converted = preview.convert_office_to_pdf("docx", b"PKdocx", settings=_settings())
    assert converted.startswith(b"%PDF-")
    command = observed["command"]
    assert command[0] == "/opt/soffice"
    assert f"-env:UserInstallation={Path(str(observed['kwargs']['cwd'])) / 'profile'}" in str(
        command
    ) or any(str(part).startswith("-env:UserInstallation=file:") for part in command)
    assert "--headless" in command and "--convert-to" in command
    assert observed["kwargs"]["timeout"] == 7.5
    assert observed["kwargs"]["env"]["HOME"] == str(
        Path(str(observed["kwargs"]["cwd"])) / "profile"
    )


def test_missing_converter_is_reported_as_preview_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preview.shutil, "which", lambda _: None)
    monkeypatch.setattr(preview, "_WINDOWS_LIBREOFFICE_PATHS", ())
    with pytest.raises(DocumentParseError) as error:
        preview.resolve_libreoffice_binary("missing-soffice")
    assert error.value.code == "PREVIEW_UNAVAILABLE"


def test_converter_timeout_invalid_output_and_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preview, "resolve_libreoffice_binary", lambda _: "/opt/soffice")

    def timeout_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("soffice", 7.5)

    monkeypatch.setattr(preview.subprocess, "run", timeout_run)
    with pytest.raises(DocumentParseError) as timeout_error:
        preview.convert_office_to_pdf("docx", b"x", settings=_settings())
    assert timeout_error.value.code == "PREVIEW_TIMEOUT"

    def invalid_run(command: list[str], **_kwargs):
        outdir = Path(command[command.index("--outdir") + 1])
        (outdir / "source.pdf").write_bytes(b"not-pdf")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(preview.subprocess, "run", invalid_run)
    with pytest.raises(DocumentParseError) as invalid_error:
        preview.convert_office_to_pdf("docx", b"x", settings=_settings())
    assert invalid_error.value.code == "PREVIEW_CONVERSION_FAILED"

    def valid_run(command: list[str], **_kwargs):
        outdir = Path(command[command.index("--outdir") + 1])
        (outdir / "source.pdf").write_bytes(_pdf())
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(preview.subprocess, "run", valid_run)
    with pytest.raises(DocumentParseError) as size_error:
        preview.convert_office_to_pdf("pptx", b"x", settings=_settings(max_bytes=10))
    assert size_error.value.code == "PREVIEW_TOO_LARGE"


def test_converter_nonzero_exit_maps_failed_pptx_to_preview_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preview, "resolve_libreoffice_binary", lambda _: "/opt/soffice")

    def failed_run(command: list[str], **_kwargs):
        return subprocess.CompletedProcess(command, 1, "", "Error: source file could not be loaded")

    monkeypatch.setattr(preview.subprocess, "run", failed_run)
    with pytest.raises(DocumentParseError) as error:
        preview.convert_office_to_pdf("pptx", b"PK\x03\x04damaged", settings=_settings())
    assert error.value.code == "PREVIEW_CONVERSION_FAILED"


def _libreoffice_installed() -> bool:
    try:
        preview.resolve_libreoffice_binary()
        return True
    except DocumentParseError:
        return False


@pytest.mark.skipif(not _libreoffice_installed(), reason="本机未安装 LibreOffice")
@pytest.mark.parametrize(
    ("file_type", "payload"),
    [("docx", _docx_package()), ("pptx", _pptx_package())],
    ids=["docx", "pptx"],
)
def test_real_libreoffice_converts_office_files_to_readable_pdf(
    file_type: str, payload: bytes
) -> None:
    settings = SimpleNamespace(
        libreoffice_binary=preview.resolve_libreoffice_binary(),
        office_preview_timeout_seconds=90,
        office_preview_max_bytes=50 * 1024 * 1024,
    )
    output = preview.convert_office_to_pdf(file_type, payload, settings=settings)
    assert output.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(output))
    assert len(reader.pages) >= 1
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "CampusQA" in extracted
