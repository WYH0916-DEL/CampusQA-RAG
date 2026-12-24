"""API-015 / API-019 / API-020 / API-022 离线路由与错误映射测试（不依赖数据库）。"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.corrections.repository import (
    CorrectionIdempotencyConflictError,
    CorrectionIdempotencyInProgressError,
    CorrectionRecord,
    CorrectionsRepository,
    CorrectionStoreUnavailable,
    CorrectionTargetNotFoundError,
    CorrectionTargetNotReadyError,
    get_corrections_repository,
)
from app.modules.corrections.router import get_corrections_service
from app.modules.corrections.service import CorrectionsService
from app.modules.profile.repository import (
    ProfileRecord,
    ProfileRepository,
    ProfileStoreUnavailable,
    get_profile_repository,
)
from app.modules.profile.router import get_profile_service
from app.modules.profile.service import ProfileService

_USER = User(id=42, username="user42", role="user", nickname="青禾")
_PROFILE = ProfileRecord(
    id=42,
    nickname="青禾",
    avatar_url=None,
    identity="undergraduate",
    notify_enabled=True,
)
_KEY = str(uuid4())


@pytest.fixture
def profile_repo() -> AsyncMock:
    repo = AsyncMock(spec=ProfileRepository)
    repo.get_profile.return_value = _PROFILE
    repo.update_profile.side_effect = lambda *, user_id, changes: ProfileRecord(
        id=42,
        nickname=changes.get("nickname", _PROFILE.nickname),
        avatar_url=_PROFILE.avatar_url,
        identity=changes.get("identity", _PROFILE.identity),
        notify_enabled=changes.get("notifyEnabled", _PROFILE.notify_enabled),
    )
    return repo


@pytest.fixture
def corrections_repo() -> AsyncMock:
    repo = AsyncMock(spec=CorrectionsRepository)
    repo.create_correction_idempotent.return_value = (201, 76)
    repo.list_user_corrections.return_value = (
        [
            CorrectionRecord(
                id=76,
                message_id=80,
                status="accepted",
                reply="已核对原文并修订引用版本，感谢反馈。",
                updated_at=datetime(2026, 9, 1, 2, 1, 0, tzinfo=UTC),
            ),
            CorrectionRecord(
                id=77,
                message_id=82,
                status="pending",
                reply=None,
                updated_at=datetime(2026, 9, 2, 0, 30, 0, tzinfo=UTC),
            ),
        ],
        2,
    )
    return repo


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, profile_repo: AsyncMock, corrections_repo: AsyncMock
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = _USER
    app.state.auth_store = store
    app.dependency_overrides[get_profile_repository] = lambda: profile_repo
    app.dependency_overrides[get_corrections_repository] = lambda: corrections_repo
    issued = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=_USER,
        jti=uuid4(),
        issued_at=issued,
        expires_at=issued + timedelta(hours=1),
        secret=secret,
    )
    try:
        with TestClient(app) as test_client:
            yield test_client, {"Authorization": f"Bearer {token}"}
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/api/v1/profile", {}),
        ("patch", "/api/v1/profile", {"json": {"nickname": "新昵称"}}),
        ("get", "/api/v1/profile/corrections", {}),
        (
            "post",
            "/api/v1/messages/80/correction",
            {"json": {"kind": "correction", "content": "示例"}},
        ),
    ],
)
def test_four_endpoints_require_login(
    client: tuple[TestClient, dict[str, str]],
    method: str,
    path: str,
    kwargs: dict[str, Any],
) -> None:
    test_client, _ = client
    response = getattr(test_client, method)(path, **kwargs)
    assert response.status_code == 401 and response.json()["code"] == "AUTH_EXPIRED"


def test_get_profile_returns_exact_fields_and_no_store(
    client: tuple[TestClient, dict[str, str]], profile_repo: AsyncMock
) -> None:
    test_client, headers = client
    response = test_client.get("/api/v1/profile", headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "id": "42",
        "nickname": "青禾",
        "avatarUrl": None,
        "identity": "undergraduate",
        "notifyEnabled": True,
    }
    assert response.headers["cache-control"] == "no-store"
    profile_repo.get_profile.assert_awaited_once_with(user_id=42)

    bad_query = test_client.get("/api/v1/profile?userId=99", headers=headers)
    assert bad_query.status_code == 422 and bad_query.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"nickname": None},
        {"nickname": " a "},
        {"nickname": "   "},
        {"nickname": "字" * 21},
        {"notifyEnabled": "true"},
        {"notifyEnabled": 1},
        {"role": "admin"},
        {"userId": "99"},
    ],
)
def test_patch_profile_rejects_invalid_payload_with_422(
    client: tuple[TestClient, dict[str, str]], payload: dict[str, Any]
) -> None:
    test_client, headers = client
    response = test_client.patch("/api/v1/profile", json=payload, headers=headers)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_patch_profile_updates_only_submitted_fields(
    client: tuple[TestClient, dict[str, str]], profile_repo: AsyncMock
) -> None:
    test_client, headers = client
    response = test_client.patch(
        "/api/v1/profile",
        json={"identity": "staff", "notifyEnabled": False},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["identity"] == "staff"
    assert response.json()["notifyEnabled"] is False
    assert response.json()["nickname"] == "青禾"
    assert "role" not in response.json()
    profile_repo.update_profile.assert_awaited_once()
    assert profile_repo.update_profile.await_args.kwargs["user_id"] == 42
    assert set(profile_repo.update_profile.await_args.kwargs["changes"]) == {
        "identity",
        "notifyEnabled",
    }


def test_profile_store_unavailable_maps_to_503(
    client: tuple[TestClient, dict[str, str]], profile_repo: AsyncMock
) -> None:
    test_client, headers = client
    profile_repo.get_profile.side_effect = ProfileStoreUnavailable("down")
    profile_repo.update_profile.side_effect = ProfileStoreUnavailable("down")
    assert test_client.get("/api/v1/profile", headers=headers).status_code == 503
    patch_resp = test_client.patch("/api/v1/profile", json={"nickname": "新昵称"}, headers=headers)
    assert patch_resp.status_code == 503 and patch_resp.json()["code"] == "UNAVAILABLE"


@pytest.mark.parametrize("content", ["", "   \n", "字" * 501])
def test_submit_correction_rejects_invalid_content(
    client: tuple[TestClient, dict[str, str]], corrections_repo: AsyncMock, content: str
) -> None:
    test_client, headers = client
    response = test_client.post(
        "/api/v1/messages/80/correction",
        json={"kind": "correction", "content": content},
        headers={**headers, "Idempotency-Key": _KEY},
    )
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    corrections_repo.create_correction_idempotent.assert_not_awaited()


@pytest.mark.parametrize("content", ["好", "字" * 500])
def test_submit_correction_accepts_boundary_lengths_and_strips(
    client: tuple[TestClient, dict[str, str]], corrections_repo: AsyncMock, content: str
) -> None:
    test_client, headers = client
    response = test_client.post(
        "/api/v1/messages/80/correction",
        json={"kind": "supplement", "content": f"  {content}  "},
        headers={**headers, "Idempotency-Key": _KEY},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"id": "76", "status": "pending"}
    assert response.headers["cache-control"] == "no-store"
    kwargs = corrections_repo.create_correction_idempotent.await_args.kwargs
    assert kwargs["content"] == content and kwargs["kind"] == "supplement"
    assert kwargs["user_id"] == 42 and kwargs["message_id"] == 80


@pytest.mark.parametrize("key_header", [None, "not-a-uuid"])
def test_submit_correction_requires_uuid_idempotency_key(
    client: tuple[TestClient, dict[str, str]],
    corrections_repo: AsyncMock,
    key_header: str | None,
) -> None:
    test_client, headers = client
    all_headers = dict(headers)
    if key_header is not None:
        all_headers["Idempotency-Key"] = key_header
    response = test_client.post(
        "/api/v1/messages/80/correction",
        json={"kind": "correction", "content": "条款已修订"},
        headers=all_headers,
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"
    corrections_repo.create_correction_idempotent.assert_not_awaited()


def test_submit_correction_rejects_duplicate_key_headers_and_query_params(
    client: tuple[TestClient, dict[str, str]], corrections_repo: AsyncMock
) -> None:
    test_client, headers = client
    response = test_client.post(
        "/api/v1/messages/80/correction?userId=99",
        json={"kind": "correction", "content": "条款已修订"},
        headers={**headers, "Idempotency-Key": _KEY},
    )
    assert response.status_code == 422
    kwargs = {
        "json": {"kind": "correction", "content": "条款已修订"},
    }
    dup_resp = test_client.post(
        "/api/v1/messages/80/correction",
        headers=[(k, v) for k, v in headers.items()]
        + [("Idempotency-Key", _KEY), ("Idempotency-Key", _KEY)],
        **kwargs,
    )
    assert dup_resp.status_code == 400
    corrections_repo.create_correction_idempotent.assert_not_awaited()


@pytest.mark.parametrize("raw_id", ["abc", "0", "080", "99999999999999999999"])
def test_submit_correction_invalid_path_id_returns_404_without_repo(
    client: tuple[TestClient, dict[str, str]], corrections_repo: AsyncMock, raw_id: str
) -> None:
    test_client, headers = client
    response = test_client.post(
        f"/api/v1/messages/{raw_id}/correction",
        json={"kind": "correction", "content": "条款已修订"},
        headers={**headers, "Idempotency-Key": _KEY},
    )
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"
    corrections_repo.create_correction_idempotent.assert_not_awaited()


@pytest.mark.parametrize(
    ("exc", "status_code", "code"),
    [
        (CorrectionTargetNotFoundError("x"), 404, "NOT_FOUND"),
        (CorrectionTargetNotReadyError("x"), 409, "MESSAGE_NOT_READY"),
        (CorrectionIdempotencyConflictError("x"), 409, "IDEMPOTENCY_CONFLICT"),
        (CorrectionIdempotencyInProgressError("x"), 409, "IN_PROGRESS"),
        (CorrectionStoreUnavailable("x"), 503, "UNAVAILABLE"),
    ],
)
def test_submit_correction_maps_domain_errors(
    client: tuple[TestClient, dict[str, str]],
    corrections_repo: AsyncMock,
    exc: Exception,
    status_code: int,
    code: str,
) -> None:
    test_client, headers = client
    corrections_repo.create_correction_idempotent.side_effect = exc
    response = test_client.post(
        "/api/v1/messages/80/correction",
        json={"kind": "correction", "content": "条款已修订"},
        headers={**headers, "Idempotency-Key": _KEY},
    )
    assert response.status_code == status_code, response.text
    assert response.json()["code"] == code
    assert response.json()["requestId"] == response.headers["x-request-id"]


def test_list_corrections_pagination_serialization_and_422(
    client: tuple[TestClient, dict[str, str]], corrections_repo: AsyncMock
) -> None:
    test_client, headers = client
    response = test_client.get("/api/v1/profile/corrections", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1 and body["pageSize"] == 20 and body["total"] == 2
    assert body["items"][0] == {
        "id": "76",
        "messageId": "80",
        "status": "accepted",
        "reply": "已核对原文并修订引用版本，感谢反馈。",
        "updatedAt": "2026-09-01T10:01:00+08:00",
    }
    assert body["items"][1]["reply"] is None
    assert body["items"][1]["updatedAt"] == "2026-09-02T08:30:00+08:00"

    for query in ("page=0", "pageSize=0", "pageSize=101", "status=accepted"):
        bad = test_client.get(f"/api/v1/profile/corrections?{query}", headers=headers)
        assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"

    corrections_repo.list_user_corrections.side_effect = CorrectionStoreUnavailable("down")
    unavailable = test_client.get("/api/v1/profile/corrections", headers=headers)
    assert unavailable.status_code == 503 and unavailable.json()["code"] == "UNAVAILABLE"


def test_service_layer_passes_repository_and_models_cleanly(
    profile_repo: AsyncMock, corrections_repo: AsyncMock
) -> None:
    # 确保直接从路由装配的 service 工厂可实例化。
    assert ProfileService(profile_repo) is not None
    assert CorrectionsService(corrections_repo) is not None
    assert get_profile_service(profile_repo) is not None
    assert get_corrections_service(corrections_repo) is not None
