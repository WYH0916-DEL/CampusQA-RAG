from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.registry import ENDPOINTS
from app.core.config import get_settings
from app.main import app, create_app
from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig, parse_rag_config_submission

client = TestClient(app)


@pytest.fixture
def authenticated_client(monkeypatch) -> Iterator[tuple[TestClient, AsyncMock, str]]:
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    # 离线契约检查不能连接开发者 .env 中的数据库。
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)
    test_app.state.auth_store = store
    try:
        with TestClient(test_app) as test_client:
            yield test_client, store, secret
    finally:
        get_settings.cache_clear()


def _session_headers(user: User, secret: str) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=8),
        secret=secret,
    )
    return {"Authorization": f"Bearer {token}"}


def _operations() -> list[tuple[str, str, dict]]:
    spec = app.openapi()
    result: list[tuple[str, str, dict]] = []
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                result.append((path, method.upper(), operation))
    return result


def test_openapi_exposes_exactly_the_53_admin_contract_operations() -> None:
    operations = _operations()
    assert len(ENDPOINTS) == 53
    assert len(operations) == 53
    assert len({op["operationId"] for _, _, op in operations}) == 53

    actual = {(method, path.removeprefix("/api/v1")) for path, method, _ in operations}
    expected = {(row["method"], row["path"]) for row in ENDPOINTS}
    assert actual == expected
    assert all(path.startswith("/api/v1/admin/") for path in app.openapi()["paths"])
    assert "API-080" not in {row["id"] for row in ENDPOINTS}


def test_no_token_is_401_not_501() -> None:
    response = client.get("/api/v1/admin/documents")
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_EXPIRED"


def test_regular_user_is_forbidden_on_admin_routes(authenticated_client) -> None:
    test_client, store, secret = authenticated_client
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    store.resolve.return_value = account
    response = test_client.post(
        "/api/v1/admin/documents/upload", headers=_session_headers(account, secret)
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert response.json()["requestId"] == response.headers["X-Request-Id"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/admin/documents/101/versions"),
        ("GET", "/api/v1/admin/documents/101/versions/diff?from=1&to=2"),
        ("POST", "/api/v1/admin/documents/101/versions/1/rollback"),
    ],
)
def test_regular_user_cannot_read_or_restore_versions(
    authenticated_client, method: str, path: str
) -> None:
    test_client, store, secret = authenticated_client
    account = User(id=1, username="demo01", role="user", nickname="学生甲")
    store.resolve.return_value = account
    headers = _session_headers(account, secret)
    if method == "POST":
        headers.update({"If-Match": "1", "Idempotency-Key": str(uuid4())})
    body = {"reason": "版本恢复权限测试"} if method == "POST" else None
    response = test_client.request(method, path, headers=headers, json=body)
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_admin_token_reaches_faq_handler_instead_of_todo_stub(authenticated_client) -> None:
    test_client, store, secret = authenticated_client
    account = User(id=3, username="admin", role="admin", nickname="管理员")
    store.resolve.return_value = account
    response = test_client.get(
        "/api/v1/admin/faqs",
        headers={**_session_headers(account, secret), "X-Request-Id": "req-admin-001"},
    )
    assert response.status_code == 503
    assert response.headers["X-Request-Id"] != "req-admin-001"
    body = response.json()
    assert body["code"] == "UNAVAILABLE"
    assert body["requestId"] == response.headers["X-Request-Id"]


def test_extant_token_requires_a_current_admin_login_session(authenticated_client) -> None:
    test_client, store, secret = authenticated_client
    account = User(id=3, username="admin", role="admin", nickname="管理员")
    headers = _session_headers(account, secret)
    store.resolve.return_value = None
    assert test_client.get("/api/v1/admin/faqs", headers=headers).status_code == 401

    store.resolve.return_value = User(id=3, username="admin", role="user", nickname="普通用户")
    assert test_client.get("/api/v1/admin/faqs", headers=headers).status_code == 401


def test_rag_config_has_exactly_the_seven_a07_keys() -> None:
    dumped = RagConfig().model_dump(by_alias=True)
    assert tuple(dumped) == RAG_CONFIG_KEYS
    assert dumped["topK"] == 5
    assert dumped["similarityThreshold"] == 0.45
    assert dumped["temperature"] == 0.2


def test_rag_config_whole_group_rejects_missing_or_unknown_keys() -> None:
    full = RagConfig().model_dump(by_alias=True)
    missing = dict(full)
    missing.pop("faqHitThreshold")
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission(missing)
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission({**full, "fulltextTopK": 50})
    with pytest.raises(ValueError, match="七个白名单键"):
        parse_rag_config_submission({**full, "rrfK": 60})
    assert parse_rag_config_submission(full).top_k == 5


@pytest.mark.parametrize(
    "patch",
    [
        {"topK": 0},
        {"topK": "5"},
        {"rerankEnabled": 1},
        {"similarityThreshold": 1.01},
        {"contextTurns": 11},
    ],
)
def test_rag_config_field_validation(patch: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RagConfig.model_validate(patch)
