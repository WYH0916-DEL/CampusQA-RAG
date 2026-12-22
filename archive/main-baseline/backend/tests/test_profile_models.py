"""G1-D 契约与模型校验测试（个人资料/通知、纠错、收藏）。

运行方式（在 backend 目录下）：
    ./.venv/Scripts/python.exe -m pytest tests -q

覆盖范围：
- 路由已挂载到 /api/v1，OpenAPI 可见；
- 未登录 401；带测试用户时业务占位返回 503（不造假数据）；
- 各模型的字段校验与中文错误消息（422）；
- POST 写入头 Idempotency-Key 校验（400）；
- 头像实际内容判断（413 / 415）；
- 错误体与 X-Request-Id 契约。

说明：跨账号隔离（甲读/删乙的收藏、通知等）依赖真实认证与数据库，见
tests/test_isolation_cases.md，待认证与落库接入后补充为集成测试。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.deps import UserCtx, get_current_user
from app.main import app
from app.modules.corrections.schemas import CorrectionCreate
from app.modules.favorites.schemas import FavoriteCreate
from app.modules.profile.schemas import (
    AVATAR_MAX_BYTES,
    NotificationItem,
    ProfileUpdate,
)

API = "/api/v1"
IDEMPOTENCY_KEY = {"Idempotency-Key": "11111111-2222-4333-8444-555555555555"}
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture()
def client():
    test_client = TestClient(app)
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def auth_client(client):
    """注入已登录测试用户；真实认证尚未接入，业务占位统一返回 503。"""
    app.dependency_overrides[get_current_user] = lambda: UserCtx(
        id="21", role="user", username="demo01", nickname="青禾"
    )
    return client


def _assert_error_body(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert set(body) == {"code", "message", "requestId", "details"}
    assert body["code"] == code
    assert body["requestId"]
    assert resp.headers.get("x-request-id") == body["requestId"]
    return body


def _field_of(resp) -> str | None:
    details = resp.json().get("details") or []
    return details[0].get("field") if details else None


# ---------------------------------------------------------------------------
# 应用与路由
# ---------------------------------------------------------------------------

def test_health_is_public(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers.get("x-request-id", "").startswith("r-")


def test_routes_are_registered_under_api_v1():
    paths = app.openapi()["paths"]
    expected = {
        "/api/v1/profile": {"get", "patch"},
        "/api/v1/profile/avatar": {"post"},
        "/api/v1/profile/corrections": {"get"},
        "/api/v1/notifications": {"get"},
        "/api/v1/notifications/{id}": {"patch"},
        "/api/v1/messages/{id}/correction": {"post"},
        "/api/v1/favorites": {"get", "post"},
        "/api/v1/favorites/{id}": {"delete"},
    }
    for path, methods in expected.items():
        assert path in paths, path
        assert methods <= set(paths[path]), (path, sorted(paths[path]))


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/profile", {}),
        ("patch", "/profile", {"json": {"nickname": "青禾"}}),
        ("post", "/profile/avatar", {"files": {"file": ("a.png", PNG_BYTES, "image/png")}, "headers": IDEMPOTENCY_KEY}),
        ("get", "/notifications", {}),
        ("patch", "/notifications/301", {"json": {"read": True}}),
        ("post", "/messages/80/correction", {"json": {"kind": "correction", "content": "示例"}, "headers": IDEMPOTENCY_KEY}),
        ("get", "/profile/corrections", {}),
        ("get", "/favorites", {}),
        ("post", "/favorites", {"json": {"targetType": "message", "targetId": "80"}, "headers": IDEMPOTENCY_KEY}),
        ("delete", "/favorites/55", {}),
    ],
)
def test_all_endpoints_require_login(client, method, path, kwargs):
    resp = getattr(client, method)(API + path, **kwargs)
    _assert_error_body(resp, 401, "AUTH_EXPIRED")


# ---------------------------------------------------------------------------
# profile 模型校验
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"nickname": None},
        {"nickname": " a "},
        {"nickname": "   "},
        {"nickname": "字" * 21},
        {"identity": "teacher"},
        {"identity": None},
        {"notifyEnabled": "true"},
        {"notifyEnabled": 1},
        {"notifyEnabled": None},
        {"role": "admin"},
        {"userId": "99"},
    ],
)
def test_profile_update_rejects_invalid_payload(payload):
    with pytest.raises(Exception):
        ProfileUpdate.model_validate(payload)


def test_profile_update_trims_nickname_and_allows_edge_lengths():
    assert ProfileUpdate.model_validate({"nickname": "  青禾  "}).nickname == "青禾"
    assert ProfileUpdate.model_validate({"nickname": "字" * 20}).nickname
    parsed = ProfileUpdate.model_validate({"identity": "unset", "notifyEnabled": False})
    assert parsed.identity == "unset" and parsed.notifyEnabled is False


def test_profile_update_does_not_accept_role():
    assert set(ProfileUpdate.model_fields) == {"nickname", "identity", "notifyEnabled"}


def test_patch_profile_validation_over_http(auth_client):
    resp = auth_client.patch(API + "/profile", json={})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert "至少提交" in resp.json()["message"]

    resp = auth_client.patch(API + "/profile", json={"nickname": " 青 "})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "nickname"

    resp = auth_client.patch(API + "/profile", json={"role": "admin"})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "role"

    resp = auth_client.patch(API + "/profile", json={"identity": "teacher"})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "identity"


def test_patch_profile_valid_reaches_placeholder(auth_client):
    resp = auth_client.patch(
        API + "/profile", json={"nickname": " 青禾 ", "identity": "graduate", "notifyEnabled": False}
    )
    # 校验通过后进入业务占位（G4 前不落库、不造假数据）
    _assert_error_body(resp, 503, "UNAVAILABLE")


# ---------------------------------------------------------------------------
# 头像
# ---------------------------------------------------------------------------

def test_avatar_requires_idempotency_key(auth_client):
    resp = auth_client.post(API + "/profile/avatar", files={"file": ("a.png", PNG_BYTES, "image/png")})
    _assert_error_body(resp, 400, "BAD_REQUEST")
    assert _field_of(resp) == "Idempotency-Key"


def test_avatar_type_is_checked_by_content_not_filename(auth_client):
    # 文件名和 Content-Type 都伪装成 PNG，但内容不是图片
    resp = auth_client.post(
        API + "/profile/avatar",
        files={"file": ("a.png", b"not an image at all", "image/png")},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 415, "UNSUPPORTED_TYPE")


def test_avatar_rejects_oversize(auth_client):
    big = PNG_BYTES + b"0" * AVATAR_MAX_BYTES
    resp = auth_client.post(
        API + "/profile/avatar",
        files={"file": ("a.png", big, "image/png")},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 413, "TOO_LARGE")


def test_avatar_valid_png_reaches_placeholder(auth_client):
    resp = auth_client.post(
        API + "/profile/avatar",
        files={"file": ("a.png", PNG_BYTES, "image/png")},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 503, "UNAVAILABLE")


# ---------------------------------------------------------------------------
# 站内通知
# ---------------------------------------------------------------------------

def test_notifications_query_and_body_validation(auth_client):
    resp = auth_client.get(API + "/notifications?pageSize=101")
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "pageSize"

    resp = auth_client.get(API + "/notifications?page=0")
    _assert_error_body(resp, 422, "VALIDATION_ERROR")

    resp = auth_client.patch(API + "/notifications/abc", json={"read": True})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "id"

    resp = auth_client.patch(API + "/notifications/301", json={"read": False})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "read"

    resp = auth_client.patch(API + "/notifications/301", json={})
    _assert_error_body(resp, 422, "VALIDATION_ERROR")


def test_notifications_valid_request_reaches_placeholder(auth_client):
    resp = auth_client.patch(API + "/notifications/301", json={"read": True})
    _assert_error_body(resp, 503, "UNAVAILABLE")

    resp = auth_client.get(API + "/notifications?unreadOnly=true&pageSize=10")
    _assert_error_body(resp, 503, "UNAVAILABLE")


def test_notification_item_time_format_is_beijing_rfc3339():
    from datetime import datetime, timezone

    item = NotificationItem(
        id="301",
        kind="correction_result",
        correctionId=None,
        summary="摘要",
        createdAt=datetime(2026, 9, 1, 2, 1, 0, tzinfo=timezone.utc),
        readAt=None,
    )
    dumped = item.model_dump(mode="json", by_alias=True)
    assert dumped["createdAt"] == "2026-09-01T10:01:00+08:00"
    assert dumped["readAt"] is None
    assert dumped["correctionId"] is None


# ---------------------------------------------------------------------------
# 纠错
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"kind": "correction", "content": ""}, "content"),
        ({"kind": "correction", "content": "   \n\t "}, "content"),
        ({"kind": "correction", "content": "字" * 501}, "content"),
        ({"kind": "other", "content": "示例"}, "kind"),
        ({"content": "示例"}, "kind"),
        ({"kind": "correction"}, "content"),
    ],
)
def test_correction_create_rejects_invalid(payload, field):
    with pytest.raises(Exception) as exc_info:
        CorrectionCreate.model_validate(payload)
    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_correction_content_allows_1_to_500_chars_after_strip():
    one = CorrectionCreate.model_validate({"kind": "supplement", "content": " 好 "})
    assert one.content == "好"
    full = CorrectionCreate.model_validate({"kind": "correction", "content": "字" * 500})
    assert len(full.content) == 500


def test_correction_http_validation_and_idempotency(auth_client):
    resp = auth_client.post(
        API + "/messages/80/correction",
        json={"kind": "correction", "content": "示例"},
    )
    _assert_error_body(resp, 400, "BAD_REQUEST")
    assert _field_of(resp) == "Idempotency-Key"

    resp = auth_client.post(
        API + "/messages/80/correction",
        json={"kind": "correction", "content": "字" * 501},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "content"

    resp = auth_client.post(
        API + "/messages/80/correction",
        json={"kind": "correction", "content": "示例条款已修订，请复核引用版本。"},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 503, "UNAVAILABLE")

    resp = auth_client.get(API + "/profile/corrections?page=1&pageSize=20")
    _assert_error_body(resp, 503, "UNAVAILABLE")


# ---------------------------------------------------------------------------
# 收藏
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"targetType": "chunk", "targetId": "80"}, "targetType"),
        ({"targetType": "message", "targetId": 80}, "targetId"),
        ({"targetType": "message", "targetId": "0"}, "targetId"),
        ({"targetType": "message", "targetId": "abc"}, "targetId"),
        ({"targetType": "message"}, "targetId"),
        ({"targetId": "80"}, "targetType"),
    ],
)
def test_favorite_create_rejects_invalid(payload, field):
    with pytest.raises(Exception) as exc_info:
        FavoriteCreate.model_validate(payload)
    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_favorite_create_accepts_both_target_types():
    msg = FavoriteCreate.model_validate({"targetType": "message", "targetId": "80"})
    doc = FavoriteCreate.model_validate({"targetType": "document", "targetId": "80"})
    assert (msg.targetType, doc.targetId) == ("message", "80")


def test_favorites_http_validation_and_idempotency(auth_client):
    resp = auth_client.post(API + "/favorites", json={"targetType": "message", "targetId": "80"})
    _assert_error_body(resp, 400, "BAD_REQUEST")

    resp = auth_client.post(
        API + "/favorites",
        json={"targetType": "chunk", "targetId": "80"},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 422, "VALIDATION_ERROR")
    assert _field_of(resp) == "targetType"

    resp = auth_client.get(API + "/favorites?targetType=chunk")
    _assert_error_body(resp, 422, "VALIDATION_ERROR")

    resp = auth_client.post(
        API + "/favorites",
        json={"targetType": "message", "targetId": "80"},
        headers=IDEMPOTENCY_KEY,
    )
    _assert_error_body(resp, 503, "UNAVAILABLE")

    resp = auth_client.get(API + "/favorites")
    _assert_error_body(resp, 503, "UNAVAILABLE")

    resp = auth_client.delete(API + "/favorites/55")
    _assert_error_body(resp, 503, "UNAVAILABLE")
