"""API-065～069 管理端 FAQ 离线契约、鉴权、校验与解析边界测试。"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import create_app
from app.modules.faqs import service
from app.modules.faqs.schemas import FaqOut, FaqPage

SECRET = secrets.token_hex(32)
ADMIN = User(id=3, username="admin", role="admin", nickname="演示管理员")
REGULAR = User(id=4, username="demo01", role="user", nickname="普通学生")
KEY = str(uuid4())
NOW = datetime(2026, 12, 26, 8, 0, tzinfo=UTC)
CREATE_BODY = {
    "question": "学生社区入住需要什么材料？",
    "answer": "应提交入住申请表[1]。",
    "topicId": "11",
    "documentId": "5",
    "versionNo": 1,
    "chunkIds": ["101"],
}


def _headers(user: User) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def _out(id: int = 1, *, status: str = "draft", revision: int = 1) -> FaqOut:
    published = status == "published"
    return FaqOut(
        id=str(id),
        question="学生社区入住需要什么材料？",
        answer="应提交入住申请表[1]。",
        topicId="11",
        documentId="5",
        versionNo=1,
        chunkIds=["101"],
        citationCount=1,
        status=status,
        enabled=published,
        revision=revision,
        hitCount=0,
        createdBy="3",
        createdByName="演示管理员",
        reviewedBy="3" if published else None,
        reviewedByName="演示管理员" if published else None,
        reviewedAt=NOW if published else None,
        createdAt=NOW,
        updatedAt=NOW,
    )


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    accounts = {ADMIN.id: ADMIN, REGULAR.id: REGULAR}
    store.resolve.side_effect = lambda user_id, _jti: accounts.get(user_id)
    app.state.auth_store = store
    try:
        with TestClient(app) as client:
            yield client, _headers(ADMIN), _headers(REGULAR)
    finally:
        get_settings.cache_clear()


def test_openapi_exposes_exact_faq_operations() -> None:
    paths = create_app().openapi()["paths"]
    assert paths["/api/v1/admin/faqs"]["get"]["operationId"] == "api_api_065_faqs"
    assert paths["/api/v1/admin/faqs"]["post"]["operationId"] == "api_api_066_create_faq"
    assert paths["/api/v1/admin/faqs/{id}"]["get"]["operationId"] == "api_api_067_faq_detail"
    assert paths["/api/v1/admin/faqs/{id}"]["patch"]["operationId"] == "api_api_068_patch_faq"
    assert paths["/api/v1/admin/faqs/{id}"]["delete"]["operationId"] == "api_api_069_delete_faq"


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/api/v1/admin/faqs", {}),
        (
            "post",
            "/api/v1/admin/faqs",
            {"json": CREATE_BODY, "headers": {"Idempotency-Key": KEY}},
        ),
        ("get", "/api/v1/admin/faqs/1", {}),
        (
            "patch",
            "/api/v1/admin/faqs/1",
            {"json": {"status": "disabled"}, "headers": {"If-Match": '"1"'}},
        ),
        ("delete", "/api/v1/admin/faqs/1", {"headers": {"If-Match": '"1"'}}),
    ],
)
def test_faqs_require_admin(
    clients: Any, method: str, path: str, kwargs: dict[str, Any]
) -> None:
    client, _admin_headers, regular_headers = clients
    assert getattr(client, method)(path, **kwargs).status_code == 401
    regular_kwargs = {
        **kwargs,
        "headers": {**kwargs.get("headers", {}), **regular_headers},
    }
    forbidden = getattr(client, method)(path, **regular_kwargs)
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "FORBIDDEN"


def test_list_faqs_filters_and_page_envelope(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_list(**kwargs: Any) -> FaqPage:
        seen.append(kwargs)
        return FaqPage(items=[_out(1, status="review")], page=2, pageSize=5, total=6)

    monkeypatch.setattr(service, "list_faqs", fake_list)
    response = client.get(
        "/api/v1/admin/faqs?keyword=入住&topicId=11&status=review&page=2&pageSize=5",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert seen == [
        {
            "keyword": "入住",
            "topic_id": "11",
            "status": "review",
            "page": 2,
            "page_size": 5,
        }
    ]
    body = response.json()
    assert body["page"] == 2 and body["pageSize"] == 5 and body["total"] == 6
    assert body["items"][0]["citationCount"] == 1
    assert body["items"][0]["chunkIds"] == ["101"]
    assert body["items"][0]["status"] == "review"


@pytest.mark.parametrize(
    "query",
    [
        "unknown=1",
        "topicId=abc",
        "topicId=01",
        "topicId=9223372036854775808",
        "status=unknown",
        "keyword=" + "长" * 101,
        "page=0",
        "pageSize=0",
        "pageSize=101",
        "page=1&page=2",
        "status=review&status=draft",
        "page=1&unknown=1",
    ],
)
def test_list_faqs_rejects_invalid_query_before_service(
    clients: Any, monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    client, admin_headers, _ = clients

    async def fake_list(**_kwargs: Any) -> FaqPage:
        raise AssertionError("invalid query must not reach service")

    monkeypatch.setattr(service, "list_faqs", fake_list)
    response = client.get(f"/api/v1/admin/faqs?{query}", headers=admin_headers)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_create_faq_forwards_uuid_key_and_returns_201(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> tuple[int, dict[str, Any]]:
        seen.append(kwargs)
        return 201, _out(9).model_dump(mode="json", by_alias=True)

    monkeypatch.setattr(service, "create_faq", fake_create)
    response = client.post(
        "/api/v1/admin/faqs",
        headers={**admin_headers, "Idempotency-Key": KEY.upper()},
        json={**CREATE_BODY, "question": "  学生社区入住需要什么材料？  "},
    )
    assert response.status_code == 201, response.text
    assert response.json()["id"] == "9"
    assert response.json()["status"] == "draft"
    assert len(seen) == 1
    assert seen[0]["actor_id"] == ADMIN.id
    assert seen[0]["path"] == "/api/v1/admin/faqs"
    assert seen[0]["idempotency_key"] == KEY
    assert seen[0]["body"].question == "学生社区入住需要什么材料？"
    assert seen[0]["body"].chunk_ids == ["101"]


@pytest.mark.parametrize("header_value", [None, "", "not-a-uuid", KEY + "," + KEY])
def test_create_faq_rejects_missing_or_invalid_idempotency_key(
    clients: Any, monkeypatch: pytest.MonkeyPatch, header_value: str | None
) -> None:
    client, admin_headers, _ = clients

    async def fake_create(**_kwargs: Any) -> tuple[int, dict[str, Any]]:
        raise AssertionError("invalid idempotency key must not reach service")

    monkeypatch.setattr(service, "create_faq", fake_create)
    headers = dict(admin_headers)
    if header_value is not None:
        headers["Idempotency-Key"] = header_value
    response = client.post("/api/v1/admin/faqs", headers=headers, json=CREATE_BODY)
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"


def test_create_faq_rejects_duplicate_idempotency_headers(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients

    async def fake_create(**_kwargs: Any) -> tuple[int, dict[str, Any]]:
        raise AssertionError("duplicate header must not reach service")

    monkeypatch.setattr(service, "create_faq", fake_create)
    response = client.post(
        "/api/v1/admin/faqs",
        headers=[
            *admin_headers.items(),
            ("Idempotency-Key", KEY),
            ("Idempotency-Key", KEY),
        ],
        json=CREATE_BODY,
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown": "x"},
        {"answer": "没有角标的答案"},
        {"answer": "引用[2]", "chunkIds": ["101"]},
        {"answer": "引用[1]", "chunkIds": ["101", "101"]},
        {"question": "我的手机号 13800138000"},
        {"topicId": "abc"},
        {"versionNo": 0},
        {"chunkIds": []},
        {"versionNo": None},
    ],
)
def test_create_faq_body_validation_happens_before_service(
    clients: Any, monkeypatch: pytest.MonkeyPatch, patch: dict[str, Any]
) -> None:
    client, admin_headers, _ = clients

    async def fake_create(**_kwargs: Any) -> tuple[int, dict[str, Any]]:
        raise AssertionError("invalid body must not reach service")

    monkeypatch.setattr(service, "create_faq", fake_create)
    response = client.post(
        "/api/v1/admin/faqs",
        headers={**admin_headers, "Idempotency-Key": KEY},
        json={**CREATE_BODY, **patch},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("bad_id", ["abc", "0", "01", "-1", "9223372036854775808"])
def test_faq_detail_rejects_invalid_path_id(clients: Any, bad_id: str) -> None:
    client, admin_headers, _ = clients
    response = client.get(f"/api/v1/admin/faqs/{bad_id}", headers=admin_headers)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_faq_detail_returns_out_or_404(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients

    async def fake_get(raw_id: str) -> FaqOut:
        if raw_id == "1":
            return _out(1)
        raise AppError(404, "NOT_FOUND", "FAQ 不存在")

    monkeypatch.setattr(service, "get_faq", fake_get)
    ok = client.get("/api/v1/admin/faqs/1", headers=admin_headers)
    assert ok.status_code == 200 and ok.headers["cache-control"] == "no-store"
    missing = client.get("/api/v1/admin/faqs/2", headers=admin_headers)
    assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"unknown": "x"},
        {"status": "unknown"},
        {"question": None},
        {"status": "disabled", "answer": "新答案[1]"},
    ],
)
def test_patch_faq_rejects_invalid_body_before_service(
    clients: Any, monkeypatch: pytest.MonkeyPatch, patch: dict[str, Any]
) -> None:
    client, admin_headers, _ = clients

    async def fake_patch(**_kwargs: Any) -> FaqOut:
        raise AssertionError("invalid patch body must not reach service")

    monkeypatch.setattr(service, "patch_faq", fake_patch)
    response = client.patch(
        "/api/v1/admin/faqs/1",
        headers={**admin_headers, "If-Match": '"1"'},
        json=patch,
    )
    assert response.status_code == 422, response.text


def test_patch_faq_forwards_raw_if_match_and_returns_out(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_patch(**kwargs: Any) -> FaqOut:
        seen.append(kwargs)
        return _out(1, status="disabled", revision=2)

    monkeypatch.setattr(service, "patch_faq", fake_patch)
    response = client.patch(
        "/api/v1/admin/faqs/1",
        headers={**admin_headers, "If-Match": '"1"'},
        json={"status": "disabled"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "disabled"
    assert response.json()["revision"] == 2
    assert seen[0]["raw_id"] == "1"
    assert seen[0]["if_match"] == '"1"'
    assert seen[0]["actor_id"] == ADMIN.id
    assert seen[0]["body"].status == "disabled"


def test_patch_and_delete_reject_duplicate_if_match_headers(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients

    async def fail(**_kwargs: Any) -> Any:
        raise AssertionError("duplicate If-Match must not reach service")

    monkeypatch.setattr(service, "patch_faq", fail)
    monkeypatch.setattr(service, "delete_faq", fail)
    duplicated = [
        *admin_headers.items(),
        ("If-Match", '"1"'),
        ("If-Match", '"1"'),
    ]
    patch_response = client.patch(
        "/api/v1/admin/faqs/1",
        headers=duplicated,
        json={"status": "disabled"},
    )
    delete_response = client.delete("/api/v1/admin/faqs/1", headers=duplicated)
    assert patch_response.status_code == 400
    assert delete_response.status_code == 400


def test_delete_faq_returns_204_and_forwards_id(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_delete(**kwargs: Any) -> None:
        seen.append(kwargs)

    monkeypatch.setattr(service, "delete_faq", fake_delete)
    response = client.delete(
        "/api/v1/admin/faqs/7",
        headers={**admin_headers, "If-Match": "3"},
    )
    assert response.status_code == 204 and response.content == b""
    assert response.headers["cache-control"] == "no-store"
    assert seen[0]["raw_id"] == "7"
    assert seen[0]["if_match"] == "3"
    assert seen[0]["actor_id"] == ADMIN.id


def test_service_contract_header_parsing() -> None:
    assert service.parse_faq_id("9223372036854775807") == 9223372036854775807
    with pytest.raises(AppError) as exc:
        service.parse_if_match(None)
    assert exc.value.status_code == 400
    assert service.parse_if_match(' "12" ') == 12
    for bad in ("0", "-1", "1.5", "abc", "1" * 11, "٢"):
        with pytest.raises(AppError) as bad_exc:
            service.parse_if_match(bad)
        assert bad_exc.value.status_code == 400
