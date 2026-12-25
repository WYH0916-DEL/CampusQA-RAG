from __future__ import annotations

import re
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid1, uuid4

import pytest
from campusqa_platform.auth import (
    AccountLocked,
    AuthStore,
    InvalidCredentials,
    LoginAttemptExpired,
    LoginResult,
    User,
)
from campusqa_platform.db import DatabaseUnavailable
from campusqa_platform.tokens import decode_access_token, encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app


@pytest.fixture
def auth_api(monkeypatch) -> Iterator[tuple[TestClient, AsyncMock, str]]:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    get_settings.cache_clear()
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)
    test_app.state.auth_store = store
    try:
        with TestClient(test_app) as client:
            yield client, store, secret
    finally:
        get_settings.cache_clear()


def test_login_me_and_logout_are_bound_to_the_persisted_session(auth_api) -> None:
    client, store, secret = auth_api
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    jti = uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    store.login.return_value = LoginResult(
        user=account, jti=jti, issued_at=now, expires_at=now + timedelta(hours=8)
    )
    # 密码原样传递，账号参数允许清理首尾空白。
    password = f" {secrets.token_hex(8)} "
    response = client.post(
        "/api/v1/auth/login", json={"username": " demo01 ", "password": password}
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    data = response.json()
    assert {"accessToken", "expiresIn", "tokenType", "user"} == set(data)
    assert data["expiresIn"] == 28800 and data["tokenType"] == "Bearer"
    user = {"id": "1", "username": "demo01", "role": "user", "nickname": "学生甲"}
    assert data["user"] == user
    store.login.assert_awaited_once_with("demo01", password, attempt_id=None)
    assert password not in response.text

    principal = decode_access_token(data["accessToken"], secret)
    assert (principal.jti, principal.subject, principal.exp) == (
        str(jti),
        "1",
        int(store.login.return_value.expires_at.timestamp()),
    )
    headers = {"Authorization": f"Bearer {data['accessToken']}"}
    # 客户端提供的账号标识不参与当前主体的判定。
    store.resolve.return_value = account
    assert client.get("/api/v1/auth/me?userId=2", headers=headers).json() == user
    store.resolve.assert_awaited_once_with(1, jti)

    # 登录态对剩余未实现脚手架契约同样生效（若仍有未挂载真实现的 501 契约则逐一验证）。
    spec = client.get("/openapi.json").json()
    for path, item in spec["paths"].items():
        for method in ("get", "post", "patch", "put", "delete"):
            if method in item and "501" in item[method].get("responses", {}):
                url = re.sub(r"\{[^}]+\}", "1", path)
                unimplemented = client.request(method, url, headers=headers)
                assert (
                    unimplemented.status_code == 501
                    and unimplemented.json()["code"] == "NOT_IMPLEMENTED"
                )
    store.logout.return_value = True
    logout = client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 204 and logout.content == b""
    store.logout.assert_awaited_once_with(1, jti)

    store.resolve.return_value = None
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 401


def test_login_rejects_an_empty_password_and_an_explicit_role(auth_api) -> None:
    client, store, _ = auth_api
    invalid_inputs = [
        {"username": "demo01", "password": ""},
        {"username": "  ", "password": "p"},
        {"username": 1, "password": "p"},
        {"username": "demo01", "password": True},
        {"username": "demo01", "password": secrets.token_hex(8), "role": "admin"},
    ]
    for payload in invalid_inputs:
        response = client.post("/api/v1/auth/login", json=payload)
        assert response.status_code == 422
        if isinstance(payload["password"], str) and len(payload["password"]) > 1:
            assert payload["password"] not in response.text
    store.login.assert_not_awaited()


@pytest.mark.parametrize("body", [b'{"test-marker": ', b'{"test-marker":"\xff"}'])
def test_login_rejects_malformed_json_without_echoing_it(auth_api, body: bytes) -> None:
    client, store, _ = auth_api
    response = client.post(
        "/api/v1/auth/login",
        headers={"Content-Type": "application/json"},
        content=body,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_REQUEST"
    assert "test-marker" not in response.text
    store.login.assert_not_awaited()


def test_login_rejects_other_media_types_without_reading_credentials(auth_api) -> None:
    client, store, _ = auth_api
    response = client.post(
        "/api/v1/auth/login",
        headers={"Content-Type": "text/plain"},
        content='{"username":"demo01","password":"synthetic-password"}',
    )
    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_TYPE"
    assert "synthetic-password" not in response.text
    store.login.assert_not_awaited()


def test_login_attempt_header_is_optional_uuid4_and_expired_replays_are_rejected(auth_api) -> None:
    client, store, secret = auth_api
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    attempt_id = uuid4()
    jti = uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    store.login.return_value = LoginResult(account, jti, now, now + timedelta(hours=8))
    password = secrets.token_urlsafe(24)
    payload = {"username": "demo01", "password": password}

    for invalid_id in ("invalid-attempt", str(uuid1())):
        invalid = client.post(
            "/api/v1/auth/login", headers={"X-Login-Attempt-Id": invalid_id}, json=payload
        )
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "VALIDATION_ERROR"
    store.login.assert_not_awaited()

    headers = {"X-Login-Attempt-Id": str(attempt_id)}
    first = client.post("/api/v1/auth/login", headers=headers, json=payload)
    assert first.status_code == 200
    assert decode_access_token(first.json()["accessToken"], secret).jti == str(jti)
    assert first.headers["X-Request-Id"] != str(attempt_id)
    store.login.assert_awaited_once_with("demo01", password, attempt_id=attempt_id)

    store.login.side_effect = LoginAttemptExpired
    replay = client.post("/api/v1/auth/login", headers=headers, json=payload)
    assert replay.status_code == 401
    assert replay.json()["code"] == "AUTH_EXPIRED"
    assert replay.headers["X-Request-Id"] != first.headers["X-Request-Id"]
    assert "accessToken" not in replay.json()


def test_logout_rejects_a_request_body_before_revoking_current_session(auth_api) -> None:
    client, store, secret = auth_api
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    jti = uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=account, jti=jti, issued_at=now, expires_at=now + timedelta(hours=8), secret=secret
    )
    store.resolve.return_value = account
    response = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {token}"},
        json={"userId": "2"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_REQUEST"
    store.logout.assert_not_awaited()


def test_login_error_keeps_the_database_message_out_of_the_response(auth_api) -> None:
    client, store, _ = auth_api
    payload = {"username": "demo01", "password": secrets.token_hex(8)}
    store.login.side_effect = InvalidCredentials
    response = client.post("/api/v1/auth/login", json=payload)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"

    internal_detail = "synthetic-database-diagnostic"
    store.login.side_effect = DatabaseUnavailable(internal_detail)
    response = client.post("/api/v1/auth/login", json=payload)
    assert response.status_code == 503
    assert response.json() == {
        "code": "UNAVAILABLE",
        "message": "认证服务暂不可用",
        "requestId": response.headers["X-Request-Id"],
    }
    assert internal_detail not in response.text


def test_locked_login_exposes_retry_time_to_the_browser(auth_api) -> None:
    client, store, _ = auth_api
    store.login.side_effect = AccountLocked(900)
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173"},
        json={"username": "demo01", "password": secrets.token_hex(8)},
    )
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "900"
    assert "Retry-After" in response.headers["Access-Control-Expose-Headers"]
    assert response.json()["code"] == "ACCOUNT_LOCKED"
    assert response.json()["details"]["retryAfterSeconds"] == 900


def test_expired_token_and_anonymous_preview_fail_before_database_lookup(auth_api) -> None:
    client, store, secret = auth_api
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=User(id=1, username="demo01", role="user", nickname="学生甲"),
        jti=uuid4(),
        issued_at=now - timedelta(hours=9),
        expires_at=now - timedelta(hours=1),
        secret=secret,
    )
    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    for path in ("/kb/documents", "/kb/search", "/kb/documents/1/preview"):
        response = client.get(f"/api/v1{path}")
        assert response.status_code == 401 and response.json()["code"] == "AUTH_EXPIRED"
    store.resolve.assert_not_awaited()


def test_ambiguous_bearer_headers_fail_before_database_lookup(auth_api) -> None:
    client, store, secret = auth_api
    now = datetime.now(UTC).replace(microsecond=0)
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    token = encode_access_token(
        user=account,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=8),
        secret=secret,
    )
    response = client.get(
        "/api/v1/auth/me",
        headers=[("Authorization", f"Bearer {token}"), ("Authorization", "Bearer wrong-token")],
    )
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"
    store.resolve.assert_not_awaited()
