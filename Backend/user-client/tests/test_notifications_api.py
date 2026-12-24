"""API-023/024 通知接口离线契约测试与 0010 迁移 SQL 安全检查（不依赖数据库）。"""

from __future__ import annotations

import importlib.util
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.profile.notification_repository import (
    NotificationRecord,
    NotificationStoreUnavailable,
    get_notification_repository,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_PATH = BACKEND_DIR / "migrations" / "versions" / "0010_notifications.py"

_TEST_USER = User(id=21, username="ntf-demo", role="user", nickname="通知测试员")
_T1 = datetime(2026, 9, 1, 2, 1, 0, tzinfo=UTC)  # 北京时间 10:01:00
_T0 = datetime(2026, 8, 31, 16, 1, 0, tzinfo=UTC)  # 北京时间 09-01 00:01:00

ITEM_1 = NotificationRecord(
    id=301,
    kind="correction_result",
    correction_id=76,
    summary="你的纠错已采纳并修订相关政策说明",
    created_at=_T1,
    read_at=None,
)
ITEM_2 = NotificationRecord(
    id=298,
    kind="correction_result",
    correction_id=None,
    summary="你对回答的纠错已处理：未采纳，原因见处理说明",
    created_at=_T0,
    read_at=_T0,
)


class _FakeNotificationRepo:
    def __init__(self) -> None:
        self.rows: list[NotificationRecord] = [ITEM_1, ITEM_2]
        self.list_calls: list[dict[str, Any]] = []
        self.mark_calls: list[dict[str, int]] = []
        self.fail: bool = False

    async def list_user_notifications(
        self, *, user_id: int, unread_only: bool, page: int, page_size: int
    ) -> tuple[list[NotificationRecord], int]:
        self.list_calls.append(
            {"user_id": user_id, "unread_only": unread_only, "page": page, "page_size": page_size}
        )
        if self.fail:
            raise NotificationStoreUnavailable("boom")
        filtered = [r for r in self.rows if not unread_only or r.read_at is None]
        start = (page - 1) * page_size
        return filtered[start : start + page_size], len(filtered)

    async def mark_read(self, *, user_id: int, notification_id: int) -> NotificationRecord | None:
        self.mark_calls.append({"user_id": user_id, "notification_id": notification_id})
        if self.fail:
            raise NotificationStoreUnavailable("boom")
        for row in self.rows:
            if row.id == notification_id:
                return NotificationRecord(
                    id=row.id,
                    kind=row.kind,
                    correction_id=row.correction_id,
                    summary=row.summary,
                    created_at=row.created_at,
                    read_at=row.read_at or datetime(2026, 9, 2, 1, 0, 0, tzinfo=UTC),
                )
        return None


@pytest.fixture
def offline_ctx(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    repo = _FakeNotificationRepo()
    app = create_app()
    app.state.auth_store = AsyncMock(spec=AuthStore)
    app.state.auth_store.resolve.return_value = _TEST_USER
    app.dependency_overrides[get_notification_repository] = lambda: repo
    with TestClient(app) as client:
        yield client, app, repo
    get_settings.cache_clear()


def _headers() -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_TEST_USER,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=os.environ["JWT_SECRET"],
    )
    return {"Authorization": f"Bearer {token}"}


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0010_notifications", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_notification_0010_offline_sql_and_permissions() -> None:
    module = _load_migration()
    assert module.revision == "0010_notifications"
    assert module.down_revision == "0009_standard_questions"

    statements: list[str] = []
    module.op = type("R", (), {"execute": staticmethod(lambda s: statements.append(str(s)))})()
    module.upgrade()
    upgrade_sql = "\n".join(statements)

    statements.clear()
    module.downgrade()
    downgrade_sql = "\n".join(statements)

    assert "CREATE TABLE public.notifications" in upgrade_sql
    assert "UNIQUE (user_id, event_key)" in upgrade_sql
    assert "ON DELETE SET NULL" in upgrade_sql
    assert "WHERE read_at IS NULL" in upgrade_sql
    assert "GRANT UPDATE (read_at) ON public.notifications TO campusqa_app" in upgrade_sql
    assert "GRANT DELETE" not in upgrade_sql
    assert "TRUNCATE" not in upgrade_sql
    assert not re.search(r"GRANT\s+[^;]*\b(DELETE|TRUNCATE|ALL PRIVILEGES)\b", upgrade_sql, re.I)
    assert "SECURITY DEFINER" not in upgrade_sql and "campusqa_runtime" not in upgrade_sql
    assert downgrade_sql.strip() == "DROP TABLE public.notifications"


def test_list_notifications_defaults_and_dto_shape(offline_ctx: Any) -> None:
    client, _app, repo = offline_ctx
    resp = client.get("/api/v1/notifications", headers=_headers())
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert repo.list_calls == [{"user_id": 21, "unread_only": False, "page": 1, "page_size": 20}]
    body = resp.json()
    assert body["page"] == 1 and body["pageSize"] == 20 and body["total"] == 2
    first = body["items"][0]
    assert set(first.keys()) == {
        "id",
        "kind",
        "correctionId",
        "summary",
        "createdAt",
        "readAt",
    }
    assert first == {
        "id": "301",
        "kind": "correction_result",
        "correctionId": "76",
        "summary": "你的纠错已采纳并修订相关政策说明",
        "createdAt": "2026-09-01T10:01:00+08:00",
        "readAt": None,
    }
    assert body["items"][1]["correctionId"] is None
    assert body["items"][1]["readAt"] is not None


def test_list_notifications_unread_filter_and_page(offline_ctx: Any) -> None:
    client, _app, repo = offline_ctx
    resp = client.get("/api/v1/notifications?unreadOnly=true&page=1&pageSize=1", headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1 and body["pageSize"] == 1 and len(body["items"]) == 1
    assert body["items"][0]["readAt"] is None
    assert repo.list_calls[-1] == {
        "user_id": 21,
        "unread_only": True,
        "page": 1,
        "page_size": 1,
    }

    empty = client.get(
        "/api/v1/notifications?unreadOnly=false&page=5&pageSize=10", headers=_headers()
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == [] and empty.json()["total"] == 2
    assert repo.list_calls[-1]["unread_only"] is False


@pytest.mark.parametrize(
    "query",
    [
        "userId=22",
        "unknown=1",
        "page=0",
        "page=abc",
        "pageSize=0",
        "pageSize=101",
        "unreadOnly=notabool",
    ],
)
def test_list_notifications_invalid_query_returns_422(offline_ctx: Any, query: str) -> None:
    client, _app, repo = offline_ctx
    resp = client.get(f"/api/v1/notifications?{query}", headers=_headers())
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.list_calls == []


def test_mark_notification_read_contract_and_no_idempotency_header_needed(
    offline_ctx: Any,
) -> None:
    client, _app, repo = offline_ctx
    # 04 契约写入规则只强制非豁免 POST 的 Idempotency-Key；PATCH 不带也正常 200。
    resp = client.patch("/api/v1/notifications/301", json={"read": True}, headers=_headers())
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert repo.mark_calls == [{"user_id": 21, "notification_id": 301}]
    body = resp.json()
    assert body["id"] == "301" and body["readAt"] == "2026-09-02T09:00:00+08:00"


@pytest.mark.parametrize(
    "payload",
    [
        {"read": False},
        {"read": "true"},
        {"read": 1},
        {"read": None},
        {},
        {"read": True, "extra": "no"},
    ],
)
def test_mark_notification_rejects_non_true_or_extra_body(
    offline_ctx: Any, payload: dict[str, Any]
) -> None:
    client, _app, repo = offline_ctx
    resp = client.patch("/api/v1/notifications/301", json=payload, headers=_headers())
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.mark_calls == []


def test_mark_notification_empty_body_and_query_params_rejected(offline_ctx: Any) -> None:
    client, _app, repo = offline_ctx
    empty = client.patch(
        "/api/v1/notifications/301",
        content=b"",
        headers={**_headers(), "Content-Type": "application/json"},
    )
    assert empty.status_code == 422 and empty.json()["code"] == "VALIDATION_ERROR"
    q = client.patch("/api/v1/notifications/301?foo=1", json={"read": True}, headers=_headers())
    assert q.status_code == 422 and q.json()["code"] == "VALIDATION_ERROR"
    assert repo.mark_calls == []


@pytest.mark.parametrize("raw_id", ["0", "-1", "abc", "0301", "9223372036854775808"])
def test_mark_notification_malformed_id_returns_404(offline_ctx: Any, raw_id: str) -> None:
    client, _app, repo = offline_ctx
    resp = client.patch(f"/api/v1/notifications/{raw_id}", json={"read": True}, headers=_headers())
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
    assert repo.mark_calls == []


def test_mark_notification_missing_or_other_owner_returns_404(offline_ctx: Any) -> None:
    client, _app, _repo = offline_ctx
    resp = client.patch("/api/v1/notifications/99999", json={"read": True}, headers=_headers())
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"


def test_notification_store_unavailable_returns_503(offline_ctx: Any) -> None:
    client, _app, repo = offline_ctx
    repo.fail = True
    get_resp = client.get("/api/v1/notifications", headers=_headers())
    patch_resp = client.patch("/api/v1/notifications/301", json={"read": True}, headers=_headers())
    for resp in (get_resp, patch_resp):
        assert resp.status_code == 503 and resp.json()["code"] == "UNAVAILABLE"
        assert resp.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("method", "url", "kwargs"),
    [
        ("get", "/api/v1/notifications", {}),
        ("patch", "/api/v1/notifications/301", {"json": {"read": True}}),
    ],
)
def test_notification_endpoints_require_login(
    offline_ctx: Any, method: str, url: str, kwargs: dict[str, Any]
) -> None:
    client, _app, repo = offline_ctx
    resp = getattr(client, method)(url, **kwargs)
    assert resp.status_code == 401 and resp.json()["code"] == "AUTH_EXPIRED"
    assert repo.list_calls == [] and repo.mark_calls == []
