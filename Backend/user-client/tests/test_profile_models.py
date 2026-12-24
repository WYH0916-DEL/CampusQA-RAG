"""G1-D 个人中心与纠错契约测试：请求/响应模型、mock 样例与骨架占位。

范围：API-015、API-019～024（FR-U07、FR-U10）。
当前 API-015、API-019、API-020、API-022 已挂载真实业务实现（另见离线单测与真 PG 测试），
未登录统一返回 401 AUTH_EXPIRED；API-021、API-023、API-024 仍为 501 TODO 骨架。
跨账号隔离见 ``test_two_account_isolation.py`` 与
``docs/G1-D-个人中心与纠错契约及隔离样例.md``。
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import get_settings
from app.main import create_app
from app.modules.corrections.schemas import (
    CONTENT_MAX_LENGTH,
    CorrectionCreate,
    CorrectionCreated,
    CorrectionItem,
    CorrectionPage,
)
from app.modules.profile.schemas import (
    AVATAR_ALLOWED_TYPES,
    AVATAR_MAX_BYTES,
    AvatarOut,
    NotificationItem,
    NotificationPage,
    NotificationPatch,
    ProfileOut,
    ProfileUpdate,
    detect_avatar_type,
)
from app.schemas.common import format_beijing_timestamp

MOCK_DIR = Path(__file__).resolve().parents[3] / "docs" / "mock"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 32
_TEST_USER = User(id=21, username="profile-demo", role="user", nickname="青禾")
_TEST_JTI = uuid4()
_REMAINING_TODO_ENDPOINTS = [
    ("post", "/api/v1/profile/avatar", {"files": {"file": ("a.png", PNG_BYTES, "image/png")}}),
    ("get", "/api/v1/notifications", {}),
    ("patch", "/api/v1/notifications/301", {"json": {"read": True}}),
]


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch: pytest.MonkeyPatch) -> Any:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    get_settings.cache_clear()
    try:
        yield secret
    finally:
        get_settings.cache_clear()


@pytest.fixture
def auth_headers(jwt_secret: str) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_TEST_USER,
        jti=_TEST_JTI,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=jwt_secret,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def authed_client() -> Any:
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _TEST_USER
    test_app.state.auth_store = store
    with TestClient(test_app) as client:
        yield client


def _error_code(response: Any) -> str:
    body = response.json()
    assert body["requestId"] == response.headers["x-request-id"]
    return body["code"]


# ---------------------------------------------------------------------------
# 契约接口：未登录全部 401；未挂载的 3 个接口已登录仍为 501 TODO 骨架
# ---------------------------------------------------------------------------

_ENDPOINTS = [
    ("post", "/api/v1/messages/80/correction", {"json": {"kind": "correction", "content": "示例"}}),
    ("get", "/api/v1/profile", {}),
    ("patch", "/api/v1/profile", {"json": {"nickname": "青禾"}}),
    ("post", "/api/v1/profile/avatar", {"files": {"file": ("a.png", PNG_BYTES, "image/png")}}),
    ("get", "/api/v1/profile/corrections", {}),
    ("get", "/api/v1/notifications", {}),
    ("patch", "/api/v1/notifications/301", {"json": {"read": True}}),
]


@pytest.mark.parametrize(("method", "path", "kwargs"), _ENDPOINTS)
def test_profile_endpoints_require_login(
    authed_client: TestClient, method: str, path: str, kwargs: dict[str, Any]
) -> None:
    response = getattr(authed_client, method)(path, **kwargs)
    assert response.status_code == 401, response.text
    assert _error_code(response) == "AUTH_EXPIRED"


@pytest.mark.parametrize(("method", "path", "kwargs"), _REMAINING_TODO_ENDPOINTS)
def test_profile_endpoints_remain_todo_skeletons_after_login(
    authed_client: TestClient,
    auth_headers: dict[str, str],
    method: str,
    path: str,
    kwargs: dict[str, Any],
) -> None:
    response = getattr(authed_client, method)(path, headers=auth_headers, **kwargs)
    assert response.status_code == 501, response.text
    assert _error_code(response) == "NOT_IMPLEMENTED"
    assert response.json()["details"]["status"] == "TODO"


# ---------------------------------------------------------------------------
# PATCH /profile（API-020）请求模型
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({}, None),
        ({"nickname": None}, "nickname"),
        ({"nickname": " a "}, "nickname"),
        ({"nickname": "   "}, "nickname"),
        ({"nickname": "字" * 21}, "nickname"),
        ({"identity": "teacher"}, "identity"),
        ({"identity": None}, "identity"),
        ({"notifyEnabled": "true"}, "notifyEnabled"),
        ({"notifyEnabled": 1}, "notifyEnabled"),
        ({"notifyEnabled": None}, "notifyEnabled"),
        ({"role": "admin"}, "role"),
        ({"userId": "99"}, "userId"),
    ],
)
def test_profile_update_rejects_invalid_payload(payload: dict[str, Any], field: str | None) -> None:
    with pytest.raises(ValidationError) as exc_info:
        ProfileUpdate.model_validate(payload)
    errors = exc_info.value.errors()
    if field is None:
        assert errors[0]["type"] == "empty_update"
    else:
        assert errors[0]["loc"] == (field,), errors


def test_profile_update_trims_nickname_and_accepts_edge_lengths() -> None:
    assert ProfileUpdate.model_validate({"nickname": "  青禾  "}).nickname == "青禾"
    assert ProfileUpdate.model_validate({"nickname": "字" * 2}).nickname == "字" * 2
    assert ProfileUpdate.model_validate({"nickname": "字" * 20}).nickname == "字" * 20
    parsed = ProfileUpdate.model_validate({"identity": "unset", "notifyEnabled": False})
    assert parsed.identity == "unset" and parsed.notify_enabled is False


def test_profile_update_cannot_express_role_or_user_identity() -> None:
    # 请求模型只暴露三个可改字段，没有 role / userId 字段，也拒绝多余字段。
    assert set(ProfileUpdate.model_fields) == {"nickname", "identity", "notify_enabled"}
    for payload in ({"role": "admin"}, {"userId": "22"}, {"identity_type": "staff"}):
        with pytest.raises(ValidationError) as exc_info:
            ProfileUpdate.model_validate(payload)
        assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


def test_profile_update_openapi_fields_are_optional_but_not_nullable() -> None:
    schema = ProfileUpdate.model_json_schema()
    assert "required" not in schema
    for name in ("nickname", "identity", "notifyEnabled"):
        prop = schema["properties"][name]
        assert "anyOf" not in prop, prop
        assert prop["type"] != "null", prop
    # 运行时仍拒绝显式 null（字段定位准确，便于 422 details 返回字段名）。
    with pytest.raises(ValidationError) as exc_info:
        ProfileUpdate.model_validate({"nickname": None})
    assert exc_info.value.errors()[0]["loc"] == ("nickname",)


def test_profile_out_serializes_contract_camel_case_without_role() -> None:
    profile = ProfileOut(id="21", nickname="青禾", identity="undergraduate", notify_enabled=True)
    assert profile.model_dump(mode="json", by_alias=True) == {
        "id": "21",
        "nickname": "青禾",
        "avatarUrl": None,
        "identity": "undergraduate",
        "notifyEnabled": True,
    }
    with pytest.raises(ValidationError):
        ProfileOut(id="0", nickname="青禾", identity="unset", notify_enabled=True)


# ---------------------------------------------------------------------------
# POST /profile/avatar（API-021）约束
# ---------------------------------------------------------------------------


def test_avatar_limits_match_contract() -> None:
    assert AVATAR_MAX_BYTES == 2 * 1024 * 1024
    assert AVATAR_ALLOWED_TYPES == ("image/jpeg", "image/png", "image/webp")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"\xff\xd8\xff\xe0" + b"0" * 8, "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n" + b"0" * 8, "image/png"),
        (b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 8, "image/webp"),
        (b"GIF89a" + b"0" * 8, None),
        (b"RIFF\x00\x00\x00\x00WAVE" + b"0" * 8, None),
        (b"not an image", None),
        (b"", None),
    ],
)
def test_avatar_type_is_detected_from_content_not_filename(
    data: bytes, expected: str | None
) -> None:
    assert detect_avatar_type(data) == expected


def test_avatar_out_requires_non_empty_url() -> None:
    assert AvatarOut(avatar_url="/api/v1/media/avatars/21.webp").avatar_url
    with pytest.raises(ValidationError):
        AvatarOut(avatar_url="")


# ---------------------------------------------------------------------------
# 站内通知（API-023、API-024）模型
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [{"read": False}, {"read": None}, {"read": 1}, {"read": "true"}, {}, {"read": True, "x": 1}],
)
def test_notification_patch_accepts_only_read_true(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        NotificationPatch.model_validate(payload)


def test_notification_item_uses_beijing_rfc3339_and_nullable_fields() -> None:
    item = NotificationItem(
        id="301",
        kind="correction_result",
        correctionId=None,
        summary="摘要",
        createdAt=datetime(2026, 9, 1, 2, 1, 0, tzinfo=UTC),
        readAt=None,
    )
    dumped = item.model_dump(mode="json", by_alias=True)
    assert dumped["createdAt"] == "2026-09-01T10:01:00+08:00"
    assert dumped["readAt"] is None
    assert dumped["correctionId"] is None

    # 无时区时间直接拒绝，避免落库映射出错时静默偏移 8 小时。
    with pytest.raises(ValueError, match="必须带时区"):
        format_beijing_timestamp(datetime(2026, 9, 1, 10, 1, 0))
    with pytest.raises(ValueError, match="必须带时区"):
        NotificationItem(
            id="302",
            kind="correction_result",
            summary="摘要",
            createdAt=datetime(2026, 9, 1, 10, 1, 0),
        ).model_dump(mode="json", by_alias=True)


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "other"},
        {"summary": ""},
        {"summary": "字" * 301},
        {"createdAt": "not-a-time"},
        {"correctionId": "abc"},
        {"id": "0"},
    ],
)
def test_notification_item_rejects_invalid_fields(overrides: dict[str, Any]) -> None:
    base: dict[str, Any] = {
        "id": "301",
        "kind": "correction_result",
        "summary": "摘要",
        "createdAt": "2026-09-01T10:01:00+08:00",
    }
    with pytest.raises(ValidationError):
        NotificationItem.model_validate({**base, **overrides})


def test_notification_page_validates_pagination_bounds() -> None:
    NotificationPage.model_validate({"items": [], "page": 1, "pageSize": 20, "total": 0})
    with pytest.raises(ValidationError):
        NotificationPage.model_validate({"items": [], "page": 1, "pageSize": 101, "total": 0})
    with pytest.raises(ValidationError):
        NotificationPage.model_validate({"items": [], "page": 0, "pageSize": 20, "total": 0})


# ---------------------------------------------------------------------------
# 纠错（API-015、API-022）模型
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
        ({"kind": "correction", "content": "示例", "userId": "22"}, "userId"),
    ],
)
def test_correction_create_rejects_invalid_payload(payload: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        CorrectionCreate.model_validate(payload)
    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_correction_content_allows_one_to_500_code_points_after_strip() -> None:
    assert CONTENT_MAX_LENGTH == 500
    one = CorrectionCreate.model_validate({"kind": "supplement", "content": " 好 "})
    assert one.content == "好"
    full = CorrectionCreate.model_validate({"kind": "correction", "content": "字" * 500})
    assert len(full.content) == 500
    emoji = CorrectionCreate.model_validate({"kind": "correction", "content": "😀" * 500})
    assert len(emoji.content) == 500


def test_correction_created_defaults_to_pending_and_rejects_unknown_status() -> None:
    created = CorrectionCreated(id="76")
    assert created.model_dump(mode="json", by_alias=True) == {"id": "76", "status": "pending"}
    for invalid_status in ("done", "accepted", "rejected"):
        with pytest.raises(ValidationError):
            CorrectionCreated(id="76", status=invalid_status)


def test_correction_item_and_page_serialize_contract_fields() -> None:
    item = CorrectionItem(
        id="76",
        messageId="80",
        status="accepted",
        reply="已核对原文并修订引用版本，感谢反馈。",
        updatedAt=datetime(2026, 9, 1, 2, 1, 0, tzinfo=UTC),
    )
    assert item.model_dump(mode="json", by_alias=True) == {
        "id": "76",
        "messageId": "80",
        "status": "accepted",
        "reply": "已核对原文并修订引用版本，感谢反馈。",
        "updatedAt": "2026-09-01T10:01:00+08:00",
    }
    page = CorrectionPage(items=[item], page=1, pageSize=20, total=1)
    dumped = page.model_dump(mode="json", by_alias=True)
    assert dumped["pageSize"] == 20 and dumped["total"] == 1 and len(dumped["items"]) == 1
    with pytest.raises(ValidationError):
        CorrectionPage(items=[item], page=1, pageSize=20, total=-1)


# ---------------------------------------------------------------------------
# mock 样例与模型逐一对齐，防止样例与 DTO 漂移
# ---------------------------------------------------------------------------

_MOCK_CASES: list[tuple[str, type[Any]]] = [
    ("profile.json", ProfileOut),
    ("profile-patch.json", ProfileUpdate),
    ("avatar.json", AvatarOut),
    ("correction-create.json", CorrectionCreate),
    ("correction-created.json", CorrectionCreated),
    ("corrections-page.json", CorrectionPage),
    ("notifications-page.json", NotificationPage),
    ("notification-patch.json", NotificationPatch),
    ("notification-item.json", NotificationItem),
]


@pytest.mark.parametrize(("filename", "model"), _MOCK_CASES)
def test_mock_samples_match_frozen_models(filename: str, model: type[Any]) -> None:
    path = MOCK_DIR / filename
    assert path.is_file(), f"缺少 mock 样例：{path}"
    payload = json.loads(path.read_text(encoding="utf-8"))
    parsed = model.model_validate(payload)
    assert parsed.model_dump(mode="json", by_alias=True) == payload, filename


def test_legacy_kb_mock_samples_still_present() -> None:
    for name in ("kb-departments.json", "kb-documents.json"):
        assert (MOCK_DIR / name).is_file()
