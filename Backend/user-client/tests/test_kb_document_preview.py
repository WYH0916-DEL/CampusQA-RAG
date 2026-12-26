"""API-029 文档 PDF 预览离线契约、Range 边界与文件卷安全测试。"""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import app
from app.modules.knowledge.preview import (
    OpenPreview,
    PreviewStorageError,
    PreviewUnavailableError,
    RangeNotSatisfiableError,
    choose_preview_relative_path,
    iter_preview_chunks,
    open_preview_file,
    parse_range_header,
)
from app.modules.knowledge.repository import DocumentDetailRow, KnowledgeStoreUnavailable
from app.modules.knowledge.router import get_knowledge_service
from app.modules.knowledge.service import KnowledgeService

TODAY = date(2026, 12, 24)
SECRET = secrets.token_hex(32)
USER = User(id=1, username="preview-user", role="user", nickname="预览测试用户")
PDF_DATA = b"%PDF-1.7\n" + bytes(range(256)) * 800


class _PreviewRepo:
    def __init__(self, row: DocumentDetailRow | None, *, fail: bool = False) -> None:
        self.row = row
        self.fail = fail
        self.detail_calls = 0

    async def list_departments(self) -> list[Any]:
        return []

    async def list_topics(self) -> list[Any]:
        return []

    async def list_visible_documents(self, **kwargs: Any) -> tuple[list[Any], int]:
        return [], 0

    async def get_visible_document_detail(self, **kwargs: Any) -> DocumentDetailRow | None:
        self.detail_calls += 1
        if self.fail:
            raise KnowledgeStoreUnavailable("down")
        assert kwargs["document_id"] == 401
        assert kwargs["today"] == TODAY
        return self.row


def _row(**overrides: Any) -> DocumentDetailRow:
    base = DocumentDetailRow(
        id=401,
        title="预览测试办法",
        dept_id=10,
        dept_name="教务处",
        topic_id=20,
        topic_name="学籍与考务",
        version_no=2,
        summary="摘要",
        policy_no=None,
        source_url=None,
        issued_on=date(2026, 9, 1),
        valid_from=None,
        valid_to=None,
        audiences=(),
        grades=(),
        campuses=(),
        chunk_count=4,
        file_type="pdf",
        storage_path="originals/401-v2.pdf",
        preview_path=None,
        updated_at=datetime(2026, 12, 20, 2, 0, tzinfo=UTC),
        pages=3,
        chapters=(),
    )
    return replace(base, **overrides)


def _headers() -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=USER,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def preview_auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = USER
    app.state.auth_store = store
    try:
        yield store
    finally:
        app.dependency_overrides.pop(get_knowledge_service, None)
        get_settings.cache_clear()


def _write(root: Path, relative: str, data: bytes) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def _client(
    root: Path, row: DocumentDetailRow | None, *, fail: bool = False
) -> tuple[TestClient, _PreviewRepo]:
    repo = _PreviewRepo(row, fail=fail)
    service = KnowledgeService(
        repo,
        today_provider=lambda: TODAY,
        file_root_provider=lambda: str(root),
    )
    app.dependency_overrides[get_knowledge_service] = lambda: service
    return TestClient(app), repo


def test_choose_preview_prefers_converted_pdf_and_only_falls_back_for_native_pdf() -> None:
    assert (
        choose_preview_relative_path(
            file_type="pdf", storage_path="originals/a.pdf", preview_path="previews/a.pdf"
        )
        == "previews/a.pdf"
    )
    assert (
        choose_preview_relative_path(
            file_type="pdf", storage_path="originals/a.pdf", preview_path=None
        )
        == "originals/a.pdf"
    )
    assert (
        choose_preview_relative_path(
            file_type="docx", storage_path="originals/a.docx", preview_path="previews/a.pdf"
        )
        == "previews/a.pdf"
    )
    assert (
        choose_preview_relative_path(
            file_type="pptx", storage_path="originals/a.pptx", preview_path="  previews/a.pdf  "
        )
        == "previews/a.pdf"
    )
    for file_type, storage, preview in (
        ("docx", "originals/a.docx", None),
        ("pptx", "originals/a.pptx", " "),
        ("pdf", "", None),
        ("pdf", "   ", "   "),
        ("pdf", "", "previews/missing.pdf"),
    ):
        if preview and preview.strip():
            assert choose_preview_relative_path(
                file_type=file_type, storage_path=storage, preview_path=preview
            )
            continue
        with pytest.raises(PreviewUnavailableError):
            choose_preview_relative_path(
                file_type=file_type, storage_path=storage, preview_path=preview
            )


@pytest.mark.parametrize(
    ("header", "size", "expected"),
    [
        (None, 100, None),
        ("bytes=0-9", 100, (0, 9)),
        ("bytes=10-", 100, (10, 99)),
        ("bytes=-10", 100, (90, 99)),
        ("bytes=-1000", 100, (0, 99)),
        ("bytes=90-1000", 100, (90, 99)),
        ("BYTES=0-0", 100, (0, 0)),
        (" bytes=5-5 ", 100, (5, 5)),
    ],
)
def test_parse_range_header_valid(
    header: str | None, size: int, expected: tuple[int, int] | None
) -> None:
    result = parse_range_header(header, size)
    if expected is None:
        assert result is None
    else:
        assert result is not None and (result.start, result.end) == expected


@pytest.mark.parametrize(
    ("header", "size"),
    [
        ("", 100),
        ("bytes=", 100),
        ("bytes=-", 100),
        ("bytes=-0", 100),
        ("bytes=0-1,3-4", 100),
        ("bytes=abc", 100),
        ("bytes=1-2-3", 100),
        ("items=0-1", 100),
        ("bytes=100-", 100),
        ("bytes=100-105", 100),
        ("bytes=10-5", 100),
        ("bytes=１２-１５", 100),
        ("bytes=0-", 0),
        ("bytes=-1", 0),
        ("bytes=" + "9" * 20 + "-", 100),
    ],
)
def test_parse_range_header_invalid_or_unsatisfiable(header: str, size: int) -> None:
    with pytest.raises(RangeNotSatisfiableError):
        parse_range_header(header, size)


def test_open_preview_file_rejects_traversal_absolute_paths_and_missing_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/doc.pdf", PDF_DATA[:4096])
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"secret")

    opened = open_preview_file(file_root=str(root), relative_path="originals/doc.pdf", version_no=2)
    try:
        assert opened.size == 4096 and opened.version_no == 2
        assert opened.handle.read(8) == PDF_DATA[:8]
    finally:
        opened.handle.close()

    for unsafe in (
        "../secret.pdf",
        "originals/../../secret.pdf",
        "originals\\..\\..\\secret.pdf",
        "/etc/passwd",
        "\\Windows\\win.ini",
        "C:/Windows/win.ini",
        "C:\\Windows\\win.ini",
        "\\\\server\\share\\x.pdf",
        "",
        "   ",
        "originals/./doc.pdf",
        "originals//doc.pdf",
        "originals/doc.pdf\x00.txt",
    ):
        with pytest.raises(PreviewUnavailableError):
            open_preview_file(file_root=str(root), relative_path=unsafe, version_no=2)

    with pytest.raises(PreviewUnavailableError):
        open_preview_file(file_root=str(root), relative_path="originals/missing.pdf", version_no=1)
    with pytest.raises(PreviewUnavailableError):
        open_preview_file(
            file_root=str(tmp_path / "missing-root"), relative_path="a.pdf", version_no=1
        )
    with pytest.raises(PreviewStorageError):
        open_preview_file(file_root="   ", relative_path="a.pdf", version_no=1)

    link = root / "escape.pdf"
    try:
        link.symlink_to(outside)
    except OSError:
        return
    with pytest.raises(PreviewUnavailableError):
        open_preview_file(file_root=str(root), relative_path="escape.pdf", version_no=1)


def test_iter_preview_chunks_streams_ranges_and_closes_handle(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/doc.pdf", PDF_DATA)

    async def collect(start: int, end: int, chunk: int) -> tuple[bytes, bool]:
        opened = open_preview_file(
            file_root=str(root), relative_path="originals/doc.pdf", version_no=1
        )
        pieces: list[bytes] = []
        async for part in iter_preview_chunks(
            opened, parse_range_header(f"bytes={start}-{end}", opened.size), chunk_size=chunk
        ):
            pieces.append(part)
        return b"".join(pieces), opened.handle.closed

    whole, closed = asyncio.run(collect(0, len(PDF_DATA) - 1, 1024))
    assert whole == PDF_DATA and closed
    partial, closed = asyncio.run(collect(65530, 65600, 16))
    assert partial == PDF_DATA[65530:65601] and closed


def test_full_preview_returns_pdf_stream_headers_without_leaking_path(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA)
    client, repo = _client(root, _row())
    response = client.get("/api/v1/kb/documents/401/preview", headers=_headers())
    try:
        assert response.status_code == 200, response.text
        assert response.content == PDF_DATA
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-length"] == str(len(PDF_DATA))
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-disposition"] == 'inline; filename="document-401.pdf"'
        assert str(root) not in str(dict(response.headers))
        assert repo.detail_calls == 1
    finally:
        client.close()


def test_preview_base64_transport_for_browser_fetch(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA)
    client, repo = _client(root, _row())
    response = client.get(
        "/api/v1/kb/documents/401/preview",
        headers={**_headers(), "X-CampusQA-Preview-Encoding": "base64"},
    )
    try:
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/json")
        assert "content-disposition" not in response.headers
        payload = response.json()
        assert payload["size"] == len(PDF_DATA)
        import base64

        assert base64.b64decode(payload["base64"]) == PDF_DATA
        assert str(root) not in response.text
        assert repo.detail_calls == 1
    finally:
        client.close()


@pytest.mark.parametrize(
    ("row_overrides", "stored_relative", "ignored_relative"),
    [
        (
            {"preview_path": "previews/401-v2.pdf"},
            "previews/401-v2.pdf",
            "originals/401-v2.pdf",
        ),
        (
            {
                "file_type": "docx",
                "storage_path": "originals/401.docx",
                "preview_path": "previews/401-v2.pdf",
            },
            "previews/401-v2.pdf",
            "originals/401.docx",
        ),
        (
            {
                "file_type": "pptx",
                "storage_path": "originals/401.pptx",
                "preview_path": "previews/401-v2.pdf",
            },
            "previews/401-v2.pdf",
            "originals/401.pptx",
        ),
    ],
)
def test_preview_serves_converted_pdf_or_pdf_preview_path(
    tmp_path: Path,
    row_overrides: dict[str, Any],
    stored_relative: str,
    ignored_relative: str,
) -> None:
    root = tmp_path / "storage"
    preview_bytes = b"%PDF-1.7\nconverted-preview"
    _write(root, stored_relative, preview_bytes)
    _write(root, ignored_relative, b"not the selected preview")
    client, _ = _client(root, _row(**row_overrides))
    response = client.get("/api/v1/kb/documents/401/preview", headers=_headers())
    try:
        assert response.status_code == 200
        assert response.content == preview_bytes
    finally:
        client.close()


@pytest.mark.parametrize(
    ("range_header", "expected_start", "expected_end"),
    [
        ("bytes=0-9", 0, 9),
        ("bytes=128-", 128, len(PDF_DATA) - 1),
        ("bytes=-100", len(PDF_DATA) - 100, len(PDF_DATA) - 1),
        ("bytes=65500-99999999", 65500, len(PDF_DATA) - 1),
        ("bytes=0-99999999", 0, len(PDF_DATA) - 1),
    ],
)
def test_single_range_returns_206_and_exact_bytes(
    tmp_path: Path, range_header: str, expected_start: int, expected_end: int
) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA)
    client, _ = _client(root, _row())
    response = client.get(
        "/api/v1/kb/documents/401/preview",
        headers={**_headers(), "Range": range_header},
    )
    try:
        assert response.status_code == 206, (range_header, response.text)
        assert response.content == PDF_DATA[expected_start : expected_end + 1]
        assert response.headers["content-range"] == (
            f"bytes {expected_start}-{expected_end}/{len(PDF_DATA)}"
        )
        assert response.headers["content-length"] == str(expected_end - expected_start + 1)
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["accept-ranges"] == "bytes"
    finally:
        client.close()


@pytest.mark.parametrize(
    "range_header",
    [
        "bytes=999999-",
        "bytes=999999-1000000",
        "bytes=10-5",
        "bytes=0-1,3-4",
        "items=0-1",
        "bytes=-0",
        "bytes=abc",
        "bytes=",
    ],
)
def test_bad_ranges_return_416_with_unsatisfied_content_range(
    tmp_path: Path, range_header: str
) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA)
    client, _ = _client(root, _row())
    response = client.get(
        "/api/v1/kb/documents/401/preview",
        headers={**_headers(), "Range": range_header},
    )
    try:
        assert response.status_code == 416, (range_header, response.text)
        assert response.json()["code"] == "RANGE_NOT_SATISFIABLE"
        assert response.headers["content-range"] == f"bytes */{len(PDF_DATA)}"
        assert response.headers["accept-ranges"] == "bytes"
    finally:
        client.close()


def test_duplicate_range_headers_return_416(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:1000])
    client, _ = _client(root, _row())
    response = client.get(
        "/api/v1/kb/documents/401/preview",
        headers=[
            ("Authorization", _headers()["Authorization"]),
            ("Range", "bytes=0-1"),
            ("Range", "bytes=2-3"),
        ],
    )
    try:
        assert response.status_code == 416
        assert response.headers["content-range"] == "bytes */1000"
    finally:
        client.close()


def test_version_no_must_match_current_online_version(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:2048])
    client, _ = _client(root, _row(version_no=2))
    try:
        ok = client.get("/api/v1/kb/documents/401/preview?versionNo=2", headers=_headers())
        assert ok.status_code == 200 and len(ok.content) == 2048
        stale = client.get("/api/v1/kb/documents/401/preview?versionNo=1", headers=_headers())
        assert stale.status_code == 409
        assert stale.json()["code"] == "VERSION_CHANGED"
        assert stale.json()["details"] == {"currentVersion": "2"}
        assert "previewAvailable" not in stale.json()
    finally:
        client.close()


@pytest.mark.parametrize(
    "query",
    [
        "x=1",
        "versionNo=abc",
        "versionNo=0",
        "versionNo=-1",
        "versionNo=2147483648",
        "versionNo=1&versionNo=2",
        "versionNo=1&x=1",
    ],
)
def test_preview_rejects_unknown_duplicate_or_invalid_query(tmp_path: Path, query: str) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:512])
    client, repo = _client(root, _row())
    response = client.get(f"/api/v1/kb/documents/401/preview?{query}", headers=_headers())
    try:
        assert response.status_code == 422, (query, response.text)
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert repo.detail_calls == 0
    finally:
        client.close()


def test_preview_requires_auth_and_rejects_invalid_path_id(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:512])
    client, repo = _client(root, _row())
    try:
        unauth = client.get("/api/v1/kb/documents/401/preview")
        assert unauth.status_code == 401 and unauth.json()["code"] == "AUTH_EXPIRED"
        for bad_id in ("abc", "0", "01", "9223372036854775808"):
            bad = client.get(f"/api/v1/kb/documents/{bad_id}/preview", headers=_headers())
            assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"
        assert repo.detail_calls == 0
    finally:
        client.close()


def test_invisible_document_returns_uniform_404_and_store_failure_503(
    tmp_path: Path,
) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:512])
    client, _ = _client(root, None)
    try:
        hidden = client.get("/api/v1/kb/documents/401/preview", headers=_headers())
        assert hidden.status_code == 404 and hidden.json()["code"] == "NOT_FOUND"
    finally:
        client.close()

    failing, _ = _client(root, None, fail=True)
    try:
        unavailable = failing.get("/api/v1/kb/documents/401/preview", headers=_headers())
        assert unavailable.status_code == 503 and unavailable.json()["code"] == "UNAVAILABLE"
    finally:
        failing.close()


@pytest.mark.parametrize(
    "row_overrides",
    [
        {"file_type": "docx", "storage_path": "originals/a.docx", "preview_path": None},
        {"file_type": "pptx", "storage_path": "originals/a.pptx", "preview_path": None},
        {"file_type": "pdf", "storage_path": "", "preview_path": None},
        {"file_type": "pdf", "storage_path": "originals/missing.pdf", "preview_path": None},
    ],
)
def test_missing_preview_or_file_returns_409_preview_unavailable(
    tmp_path: Path, row_overrides: dict[str, Any]
) -> None:
    root = tmp_path / "storage"
    root.mkdir()
    client, _ = _client(root, _row(**row_overrides))
    response = client.get("/api/v1/kb/documents/401/preview", headers=_headers())
    try:
        assert response.status_code == 409
        assert response.json()["code"] == "PREVIEW_UNAVAILABLE"
        assert str(root) not in response.text
    finally:
        client.close()


@pytest.mark.parametrize(
    "relative_path",
    ["../outside.pdf", "originals/../../outside.pdf", "/etc/passwd", "C:\\Windows\\win.ini"],
)
def test_unsafe_database_path_never_escapes_file_root(tmp_path: Path, relative_path: str) -> None:
    root = tmp_path / "storage"
    root.mkdir()
    (tmp_path / "outside.pdf").write_bytes(b"secret outside")
    client, _ = _client(root, _row(storage_path=relative_path, preview_path=None))
    response = client.get("/api/v1/kb/documents/401/preview", headers=_headers())
    try:
        assert response.status_code == 409
        assert response.json()["code"] == "PREVIEW_UNAVAILABLE"
        assert "secret outside" not in response.text
        assert str(tmp_path) not in response.text
    finally:
        client.close()


def test_file_root_not_configured_is_503_without_leaking_config(tmp_path: Path) -> None:
    repo = _PreviewRepo(_row())
    service = KnowledgeService(repo, today_provider=lambda: TODAY, file_root_provider=lambda: "")
    with pytest.raises(AppError) as exc_info:
        asyncio.run(service.open_document_preview("401"))
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "UNAVAILABLE"


def test_open_preview_returns_open_handle_for_direct_service_consumers(
    tmp_path: Path,
) -> None:
    root = tmp_path / "storage"
    _write(root, "originals/401-v2.pdf", PDF_DATA[:1024])
    service = KnowledgeService(
        _PreviewRepo(_row()), today_provider=lambda: TODAY, file_root_provider=lambda: str(root)
    )
    opened: OpenPreview = asyncio.run(service.open_document_preview("401", 2))
    try:
        assert opened.size == 1024 and opened.version_no == 2
    finally:
        opened.handle.close()
