"""API-054～056 治理复核离线契约与服务事务测试（Fake PG 连接）。"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.governance import service

SECRET = secrets.token_hex(32)
ADMIN = User(id=9001, username="governance_admin", role="admin", nickname="治理管理员")
PLAIN = User(id=9002, username="governance_user", role="user", nickname="普通用户")


def _headers(user: User) -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def _mark(**overrides: Any) -> dict[str, Any]:
    now = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)
    base = {
        "id": 54,
        "message_id": 301,
        "admin_id": 9001,
        "reason": "bad_citation",
        "note": "引用页码与原文不符",
        "status": "open",
        "resolved_by": None,
        "resolved_at": None,
        "created_at": now,
        "updated_at": now,
        "revision": 1,
    }
    base.update(overrides)
    return base


def _correction(**overrides: Any) -> dict[str, Any]:
    now = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    base = {
        "id": 76,
        "message_id": 301,
        "user_id": 202,
        "kind": "correction",
        "content": "奖学金申请条件应为绩点 3.2 以上",
        "status": "pending",
        "handled_by": None,
        "handled_at": None,
        "resolution": None,
        "created_at": now,
        "updated_at": now,
        "revision": 1,
    }
    base.update(overrides)
    return base


class _Tx:
    async def __aenter__(self) -> _Tx:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class FakeConn:
    def __init__(
        self,
        *,
        marks: list[dict[str, Any]] | None = None,
        corrections: list[dict[str, Any]] | None = None,
        notify_enabled: bool = True,
        notification_result: str = "INSERT 0 1",
    ) -> None:
        self.marks = {int(item["id"]): item for item in (marks or [])}
        self.corrections = {int(item["id"]): item for item in (corrections or [])}
        self.notify_enabled = notify_enabled
        self.notification_result = notification_result
        self.queries: list[tuple[str, str, tuple[Any, ...]]] = []
        self.audits: list[dict[str, Any]] = []
        self.notifications: list[tuple[Any, ...]] = []
        self.closed = False
        self.tx_kwargs: list[dict[str, Any]] = []

    def transaction(self, **kwargs: Any) -> _Tx:
        self.tx_kwargs.append(kwargs)
        return _Tx()

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.queries.append(("val", sql, args))
        if "count(*) FROM public.corrections" in sql:
            status = args[0]
            return sum(
                1 for row in self.corrections.values() if status is None or row["status"] == status
            )
        if "SELECT notify_enabled" in sql:
            return self.notify_enabled
        raise AssertionError(f"unexpected fetchval: {sql}")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.queries.append(("fetch", sql, args))
        status, page_size, offset = args
        rows = [
            dict(row)
            for row in self.corrections.values()
            if status is None or row["status"] == status
        ]
        rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
        return rows[offset : offset + page_size]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.queries.append(("row", sql, args))
        if "FROM public.quality_marks WHERE id = $1 FOR UPDATE" in sql:
            row = self.marks.get(int(args[0]))
            return dict(row) if row else None
        if "UPDATE public.quality_marks SET status = 'resolved'" in sql:
            mark_id, actor_id, note = args
            row = self.marks[mark_id]
            row.update(
                status="resolved",
                resolved_by=actor_id,
                resolved_at=datetime.now(UTC),
                note=note,
                revision=row["revision"] + 1,
            )
            return dict(row)
        if "UPDATE public.quality_marks SET status = 'open'" in sql:
            mark_id, note = args
            row = self.marks[mark_id]
            row.update(
                status="open",
                resolved_by=None,
                resolved_at=None,
                note=note,
                revision=row["revision"] + 1,
            )
            return dict(row)
        if "FROM public.corrections WHERE id = $1 FOR UPDATE" in sql:
            row = self.corrections.get(int(args[0]))
            return dict(row) if row else None
        if "UPDATE public.corrections SET status = $2" in sql:
            correction_id, status, actor_id, reply = args
            row = self.corrections[correction_id]
            row.update(
                status=status,
                handled_by=actor_id,
                handled_at=datetime.now(UTC),
                resolution=reply,
                updated_at=datetime.now(UTC),
                revision=row["revision"] + 1,
            )
            return dict(row)
        raise AssertionError(f"unexpected fetchrow: {sql}")

    async def execute(self, sql: str, *args: Any) -> str:
        self.queries.append(("exec", sql, args))
        if "INSERT INTO public.audit_logs" in sql:
            self.audits.append(
                {
                    "actor_id": args[0],
                    "action": args[1],
                    "target_type": args[2],
                    "target_id": args[3],
                    "detail": json.loads(args[4]),
                }
            )
            return "INSERT 0 1"
        if "INSERT INTO public.notifications" in sql:
            self.notifications.append(args)
            return self.notification_result
        raise AssertionError(f"unexpected execute: {sql}")

    async def close(self) -> None:
        self.closed = True


@asynccontextmanager
async def _fake_db_for(conn: FakeConn) -> AsyncIterator[FakeConn]:
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()
    original_store = getattr(app.state, "auth_store", None)
    store = AsyncMock(spec=AuthStore)

    def _resolve(uid: int, _jti: Any) -> User:
        return ADMIN if int(uid) == ADMIN.id else PLAIN

    store.resolve.side_effect = _resolve
    app.state.auth_store = store
    try:
        yield
    finally:
        if original_store is not None:
            app.state.auth_store = original_store
        get_settings.cache_clear()


def _use(monkeypatch: pytest.MonkeyPatch, conn: FakeConn) -> None:
    monkeypatch.setattr(service, "_db", lambda **kwargs: _fake_db_for(conn))


def test_openapi_mounts_three_endpoints_and_admin_only(auth: Any) -> None:
    spec = app.openapi()
    ops = [
        op
        for item in spec["paths"].values()
        for method, op in item.items()
        if method in ("get", "post", "put", "patch", "delete")
    ]
    assert len(ops) == 53 and len({op["operationId"] for op in ops}) == 53
    assert spec["paths"]["/api/v1/admin/quality-marks/{id}"]["patch"]["operationId"] == (
        "api_api_054_patch_quality_mark"
    )
    assert spec["paths"]["/api/v1/admin/corrections"]["get"]["operationId"] == (
        "api_api_055_corrections"
    )
    assert spec["paths"]["/api/v1/admin/corrections/{id}"]["patch"]["operationId"] == (
        "api_api_056_patch_correction"
    )
    for spec_path, request_path, method in (
        ("/api/v1/admin/quality-marks/{id}", "/api/v1/admin/quality-marks/54", "patch"),
        ("/api/v1/admin/corrections", "/api/v1/admin/corrections", "get"),
        ("/api/v1/admin/corrections/{id}", "/api/v1/admin/corrections/76", "patch"),
    ):
        op = spec["paths"][spec_path][method]
        assert "501" not in op["responses"]
        client = TestClient(app)
        try:
            assert client.request(method.upper(), request_path).status_code == 401
            assert (
                client.request(method.upper(), request_path, headers=_headers(PLAIN)).status_code
                == 403
            )
        finally:
            client.close()


def test_list_corrections_filters_paginates_without_audit(
    auth: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = _correction()
    accepted = _correction(
        id=77,
        status="accepted",
        handled_by=9001,
        handled_at=datetime(2026, 12, 24, 10, 0, tzinfo=UTC),
        resolution="已采纳并修订说明",
        revision=2,
    )
    conn = FakeConn(corrections=[pending, accepted])
    _use(monkeypatch, conn)
    client = TestClient(app)
    try:
        response = client.get(
            "/api/v1/admin/corrections?status=pending&page=1&pageSize=20",
            headers=_headers(ADMIN),
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["total"] == 1 and body["page"] == 1 and body["pageSize"] == 20
        item = body["items"][0]
        assert item["id"] == "76" and item["messageId"] == "301" and item["kind"] == "correction"
        assert item["status"] == "pending" and item["reply"] is None and item["revision"] == 1
        assert conn.audits == []
        assert conn.queries[0][1].startswith("SELECT count(*) FROM public.corrections")
    finally:
        client.close()

    conn2 = FakeConn(corrections=[pending, accepted])
    _use(monkeypatch, conn2)
    client = TestClient(app)
    try:
        ok = client.get("/api/v1/admin/corrections?status=accepted", headers=_headers(ADMIN))
        assert ok.status_code == 200
        assert ok.json()["items"][0]["reply"] == "已采纳并修订说明"
        assert ok.json()["items"][0]["handledBy"] == "9001"
        assert conn2.audits == []
        max_page = client.get("/api/v1/admin/corrections?page=1000000", headers=_headers(ADMIN))
        assert max_page.status_code == 200 and max_page.json()["page"] == 1000000
        assert conn2.audits == []
    finally:
        client.close()

    for suffix in (
        "?status=unknown",
        "?page=0",
        "?page=1000001",
        f"?page={10**23}",
        "?pageSize=101",
        "?foo=bar",
        "?keyword=x",
        "?status=pending&status=accepted",
    ):
        conn3 = FakeConn()
        _use(monkeypatch, conn3)
        client = TestClient(app)
        try:
            bad = client.get(f"/api/v1/admin/corrections{suffix}", headers=_headers(ADMIN))
            assert bad.status_code == 422, (suffix, bad.text)
            assert bad.json()["code"] == "VALIDATION_ERROR"
            assert conn3.queries == []
        finally:
            client.close()


def test_patch_quality_mark_transitions_and_if_match(
    auth: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = FakeConn(marks=[_mark()])
    _use(monkeypatch, conn)
    client = TestClient(app)
    url = "/api/v1/admin/quality-marks/54"
    try:
        for headers, body, expected in (
            (_headers(ADMIN), {"status": "resolved", "note": "依据"}, 400),
            ({**_headers(ADMIN), "If-Match": "abc"}, {"status": "resolved", "note": "依据"}, 400),
            ({**_headers(ADMIN), "If-Match": "1"}, {"status": "resolved"}, 422),
            (
                {**_headers(ADMIN), "If-Match": "1"},
                {"status": "resolved", "note": "   "},
                422,
            ),
            (
                {**_headers(ADMIN), "If-Match": "1"},
                {"status": "resolved", "note": "依据", "extra": 1},
                422,
            ),
            (
                {**_headers(ADMIN), "If-Match": "1"},
                {"status": "open", "note": "尚未解决"},
                409,
            ),
            (
                {**_headers(ADMIN), "If-Match": "9"},
                {"status": "resolved", "note": "依据"},
                409,
            ),
        ):
            resp = client.patch(url, json=body, headers=headers)
            assert resp.status_code == expected, (headers, body, resp.text)
            assert resp.json()["code"] in {
                "BAD_REQUEST",
                "VALIDATION_ERROR",
                "INVALID_TRANSITION",
                "REVISION_CONFLICT",
            }

        resolved = client.patch(
            url,
            json={"status": "resolved", "note": " 核对原文后确认引用错误 "},
            headers={**_headers(ADMIN), "If-Match": '"1"'},
        )
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["status"] == "resolved" and body["resolvedBy"] == "9001"
        assert body["resolvedAt"] is not None and body["note"] == "核对原文后确认引用错误"
        assert body["revision"] == 2
        assert conn.audits[-1]["action"] == "quality_mark.resolve"
        assert conn.audits[-1]["target_type"] == "quality_mark"
        assert conn.audits[-1]["target_id"] == 54

        reopened = client.patch(
            url,
            json={"status": "open", "note": "复核发现仍有遗漏"},
            headers={**_headers(ADMIN), "If-Match": "2"},
        )
        assert reopened.status_code == 200, reopened.text
        reopened_body = reopened.json()
        assert reopened_body["status"] == "open"
        assert reopened_body["resolvedBy"] is None and reopened_body["resolvedAt"] is None
        assert reopened_body["revision"] == 3
        assert conn.audits[-1]["action"] == "quality_mark.reopen"
        assert len(conn.tx_kwargs) >= 2 and all(kwargs == {} for kwargs in conn.tx_kwargs)

        missing = client.patch(
            "/api/v1/admin/quality-marks/999",
            json={"status": "resolved", "note": "依据"},
            headers={**_headers(ADMIN), "If-Match": "1"},
        )
        assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"
        assert (
            client.patch(
                url + "?x=1",
                json={"status": "open", "note": "依据"},
                headers={**_headers(ADMIN), "If-Match": "3"},
            ).status_code
            == 422
        )
    finally:
        client.close()


def test_patch_correction_accept_reject_notification_audit(
    auth: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 接受并创建通知
    conn = FakeConn(corrections=[_correction()], notify_enabled=True)
    _use(monkeypatch, conn)
    client = TestClient(app)
    url = "/api/v1/admin/corrections/76"
    try:
        assert client.patch(url, json={"status": "accepted", "reply": "ok"}).status_code == 401
        dup_headers = [
            ("Authorization", _headers(ADMIN)["Authorization"]),
            ("If-Match", "1"),
            ("If-Match", "1"),
        ]
        dup_resp = client.patch(
            url, json={"status": "accepted", "reply": "ok"}, headers=dup_headers
        )
        assert dup_resp.status_code == 400 and dup_resp.json()["code"] == "BAD_REQUEST"
        assert (
            client.patch(
                url,
                json={"status": "accepted", "reply": "已核对原文并更新说明"},
                headers=_headers(ADMIN),
            ).status_code
            == 400
        )
        assert (
            client.patch(
                url,
                json={"status": "accepted", "reply": "已核对原文并更新说明"},
                headers={**_headers(ADMIN), "If-Match": "9"},
            ).status_code
            == 409
        )
        accepted = client.patch(
            url,
            json={"status": "accepted", "reply": "  已核对原文并更新说明  "},
            headers={**_headers(ADMIN), "If-Match": "1"},
        )
        assert accepted.status_code == 200, accepted.text
        body = accepted.json()
        assert body["status"] == "accepted" and body["reply"] == "已核对原文并更新说明"
        assert body["handledBy"] == "9001" and body["handledAt"] is not None
        assert body["revision"] == 2 and body["userId"] == "202"
        assert len(conn.notifications) == 1
        assert conn.notifications[0][0:2] == (202, "correction_result:76")
        assert conn.notifications[0][2].startswith("你对回答的纠错已处理：已采纳")
        assert conn.notifications[0][3] == 76
        assert conn.audits[-1]["action"] == "correction.accept"
        assert conn.audits[-1]["detail"]["notified"] is True
        assert conn.audits[-1]["target_type"] == "correction"

        duplicate = client.patch(
            url,
            json={"status": "rejected", "reply": "再次处理"},
            headers={**_headers(ADMIN), "If-Match": "2"},
        )
        assert duplicate.status_code == 409 and duplicate.json()["code"] == "ALREADY_HANDLED"
    finally:
        client.close()

    # 驳回但 notify_enabled=false：不新增通知，仍写审计
    conn2 = FakeConn(corrections=[_correction()], notify_enabled=False)
    _use(monkeypatch, conn2)
    client = TestClient(app)
    try:
        rejected = client.patch(
            url,
            json={"status": "rejected", "reply": "不符合当前政策口径"},
            headers={**_headers(ADMIN), "If-Match": "1"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert conn2.notifications == []
        assert conn2.audits[-1]["action"] == "correction.reject"
        assert conn2.audits[-1]["detail"]["notified"] is False

        missing = client.patch(
            "/api/v1/admin/corrections/999",
            json={"status": "rejected", "reply": "依据"},
            headers={**_headers(ADMIN), "If-Match": "1"},
        )
        assert missing.status_code == 404
    finally:
        client.close()

    for payload in (
        {"status": "pending", "reply": "依据"},
        {"status": "accepted", "reply": " "},
        {"status": "accepted"},
        {"status": "accepted", "reply": "依据", "extra": 1},
    ):
        conn3 = FakeConn(corrections=[_correction()])
        _use(monkeypatch, conn3)
        client = TestClient(app)
        try:
            bad = client.patch(url, json=payload, headers={**_headers(ADMIN), "If-Match": "1"})
            assert bad.status_code == 422, (payload, bad.text)
            assert conn3.queries == []
        finally:
            client.close()
