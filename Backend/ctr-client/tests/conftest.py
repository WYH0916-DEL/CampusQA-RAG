"真实 PostgreSQL 测试基座（Docker postgres:16，Alembic 迁移建表）。"

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from campusqa_platform.db import (
    TestDatabaseSuite,
    ensure_current_database_matches,
    ensure_current_user_matches,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
    validate_test_database_url,
    verify_current_database_sync,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _minimal_preview_pdf() -> bytes:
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


@pytest.fixture
def fake_office_preview(monkeypatch: pytest.MonkeyPatch):
    from app.modules.documents import service

    calls: list[tuple[str, int]] = []

    def _fake(file_type: str, data: bytes, *, settings=None) -> bytes:
        del settings
        calls.append((file_type, len(data)))
        return _minimal_preview_pdf()

    monkeypatch.setattr(service.document_preview, "convert_office_to_pdf", _fake)
    return _fake


def _load_suite_or_skip(suite_name: str) -> TestDatabaseSuite:
    missing = missing_test_database_environments(suite_name)
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 {suite_name} 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return load_test_database_suite(suite_name)


def run_alembic(database_url: str, *args: str) -> None:
    validate_test_database_url(database_url, environment_name="Alembic migration URL")
    verify_current_database_sync(database_url, environment_name="Alembic migration URL")
    env = {**os.environ, "CAMPUSQA_MIGRATION_DATABASE_URL": database_url}
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Alembic {args!r} failed rc={completed.returncode}: "
            f"stdout={completed.stdout[-1500:]!r} stderr={completed.stderr[-1500:]!r}"
        )


@pytest.fixture(scope="session")
def migrated_database() -> TestDatabaseSuite:
    suite = _load_suite_or_skip("ctr")
    run_alembic(suite.migration_url, "upgrade", "head")
    return suite


@pytest.fixture
async def session_factory(
    migrated_database: TestDatabaseSuite,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    suite = migrated_database
    owner_factory = create_session_factory(suite.migration_url)
    cleanup_factory = create_session_factory(suite.migration_url)
    owner_engine = owner_factory.kw["bind"]
    cleanup_engine = cleanup_factory.kw["bind"]
    try:
        async with cleanup_factory.begin() as cleanup_session:
            actual_database = await cleanup_session.scalar(text("SELECT current_database()"))
            ensure_current_database_matches(actual_database, suite.migration_target)
            actual_user = await cleanup_session.scalar(text("SELECT current_user"))
            ensure_current_user_matches(actual_user, suite.migration_target.username)
            await cleanup_session.execute(text("TRUNCATE model_routes RESTART IDENTITY"))
        yield owner_factory
    finally:
        await cleanup_engine.dispose()
        await owner_engine.dispose()
