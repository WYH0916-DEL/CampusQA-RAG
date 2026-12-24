"""API-062～064 管理端标准问离线契约、鉴权、校验与解析边界测试。"""

from __future__ import annotations

import importlib.util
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
from app.core.errors import AppError
from app.main import create_app
from app.modules.standard_questions import service
from app.modules.standard_questions.schemas import (
    StandardQuestionCreate,
    StandardQuestionOut,
    StandardQuestionPage,
    StandardQuestionPatch,
)

SECRET = secrets.token_hex(32)
ADMIN = User(id=3, username="admin", role="admin", nickname="演示管理员")
REGULAR = User(id=4, username="demo01", role="user", nickname="普通学生")
KEY = str(uuid4())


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


def _out(id: int = 1, *, enabled: bool = False, revision: int = 1) -> StandardQuestionOut:
    return StandardQuestionOut(
        id=str(id),
        question="如何办理缓考？",
        topicId="11",
        enabled=enabled,
        revision=revision,
    )


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    accounts = {ADMIN.id: ADMIN, REGULAR.id: REGULAR}
    store.resolve.side_effect = lambda user_id, jti: accounts.get(user_id)
    app.state.auth_store = store
    try:
        with TestClient(app) as client:
            yield client, _headers(ADMIN), _headers(REGULAR)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/api/v1/admin/standard-questions", {}),
        (
            "post",
            "/api/v1/admin/standard-questions",
            {
                "json": {"question": "如何办理缓考？", "topicId": "11"},
                "headers": {"Idempotency-Key": KEY},
            },
        ),
        (
            "patch",
            "/api/v1/admin/standard-questions/1",
            {"json": {"enabled": True}, "headers": {"If-Match": '"1"'}},
        ),
    ],
)
def test_standard_questions_require_admin(
    clients: Any, method: str, path: str, kwargs: dict[str, Any]
) -> None:
    client, admin_headers, regular_headers = clients
    unauth = getattr(client, method)(path, **kwargs)
    assert unauth.status_code == 401 and unauth.json()["code"] == "AUTH_EXPIRED"
    regular_kwargs = {**kwargs}
    regular_kwargs["headers"] = {**kwargs.get("headers", {}), **regular_headers}
    forbidden = getattr(client, method)(path, **regular_kwargs)
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "FORBIDDEN"
    service_probe = getattr(client, method)(
        path, **{**kwargs, "headers": {**kwargs.get("headers", {}), **admin_headers}}
    )
    assert service_probe.status_code != 401


def test_openapi_exposes_exact_standard_question_operations() -> None:
    app = create_app()
    paths = app.openapi()["paths"]
    assert paths["/api/v1/admin/standard-questions"]["get"]["operationId"] == (
        "api_api_062_standard_questions"
    )
    assert paths["/api/v1/admin/standard-questions"]["post"]["operationId"] == (
        "api_api_063_create_standard_question"
    )
    assert paths["/api/v1/admin/standard-questions/{id}"]["patch"]["operationId"] == (
        "api_api_064_patch_standard_question"
    )


def test_list_parses_filters_and_returns_page(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_list(**kwargs: Any) -> StandardQuestionPage:
        seen.append(kwargs)
        return StandardQuestionPage(
            items=[_out(1, enabled=True, revision=2)],
            page=kwargs["page"],
            pageSize=kwargs["page_size"],
            total=1,
        )

    monkeypatch.setattr(service, "list_standard_questions", fake_list)
    response = client.get(
        "/api/v1/admin/standard-questions?topicId=11&enabled=true&page=2&pageSize=5",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert seen == [{"topic_id": "11", "enabled": True, "page": 2, "page_size": 5}]
    assert response.json() == {
        "items": [
            {
                "id": "1",
                "question": "如何办理缓考？",
                "topicId": "11",
                "enabled": True,
                "revision": 2,
            }
        ],
        "page": 2,
        "pageSize": 5,
        "total": 1,
    }


@pytest.mark.parametrize(
    "query",
    [
        "unknown=1",
        "topicId=abc",
        "topicId=01",
        "topicId=9223372036854775808",
        "enabled=maybe",
        "page=0",
        "pageSize=0",
        "pageSize=101",
        "page=1&page=2",
        "topicId=1&topicId=1",
        "page=1&unknown=1",
    ],
)
def test_list_rejects_invalid_filters_before_service(
    clients: Any, monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    client, admin_headers, _ = clients
    called = False

    async def fake_list(**kwargs: Any) -> StandardQuestionPage:
        nonlocal called
        called = True
        return StandardQuestionPage(items=[], page=1, pageSize=20, total=0)

    monkeypatch.setattr(service, "list_standard_questions", fake_list)
    response = client.get(
        f"/api/v1/admin/standard-questions?{query}", headers=admin_headers
    )
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert not called


def test_create_forwards_normalized_uuid_and_returns_service_status(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> tuple[int, dict[str, Any]]:
        seen.append(kwargs)
        return 201, _out(9, enabled=kwargs["body"].enabled).model_dump(by_alias=True)

    monkeypatch.setattr(service, "create_standard_question", fake_create)
    response = client.post(
        "/api/v1/admin/standard-questions",
        headers={**admin_headers, "Idempotency-Key": KEY.upper()},
        json={"question": "  如何办理缓考？  ", "topicId": "11", "enabled": True},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {
        "id": "9",
        "question": "如何办理缓考？",
        "topicId": "11",
        "enabled": True,
        "revision": 1,
    }
    assert len(seen) == 1
    assert seen[0]["actor_id"] == ADMIN.id
    assert seen[0]["path"] == "/api/v1/admin/standard-questions"
    assert seen[0]["idempotency_key"] == KEY
    assert seen[0]["body"].question == "如何办理缓考？"
    assert seen[0]["body"].enabled is True


@pytest.mark.parametrize(
    "header_value",
    [None, "", "not-a-uuid", "a" * 32, KEY + "x", KEY + "," + KEY],
)
def test_create_rejects_missing_or_invalid_idempotency_key(
    clients: Any, monkeypatch: pytest.MonkeyPatch, header_value: str | None
) -> None:
    client, admin_headers, _ = clients
    called = False

    async def fake_create(**kwargs: Any) -> tuple[int, dict[str, Any]]:
        nonlocal called
        called = True
        return 201, {}

    monkeypatch.setattr(service, "create_standard_question", fake_create)
    headers = dict(admin_headers)
    if header_value is not None:
        headers["Idempotency-Key"] = header_value
    response = client.post(
        "/api/v1/admin/standard-questions",
        headers=headers,
        json={"question": "如何办理缓考？", "topicId": "11"},
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"
    assert not called


def test_create_rejects_duplicate_idempotency_headers_before_service(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients

    async def fake_create(**kwargs: Any) -> tuple[int, dict[str, Any]]:
        raise AssertionError("duplicate header must not reach service")

    monkeypatch.setattr(service, "create_standard_question", fake_create)
    response = client.post(
        "/api/v1/admin/standard-questions",
        headers=[
            *admin_headers.items(),
            ("Idempotency-Key", KEY),
            ("Idempotency-Key", KEY),
        ],
        json={"question": "如何办理缓考？", "topicId": "11"},
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"


def test_patch_forwards_revision_and_validates_path_and_header(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients
    seen: list[dict[str, Any]] = []

    async def fake_patch(**kwargs: Any) -> StandardQuestionOut:
        seen.append(kwargs)
        service.parse_question_id(kwargs["raw_id"])
        service.parse_if_match(kwargs["if_match"])
        return _out(5, enabled=True, revision=4)

    monkeypatch.setattr(service, "patch_standard_question", fake_patch)
    ok = client.patch(
        "/api/v1/admin/standard-questions/5",
        headers={**admin_headers, "If-Match": '"3"'},
        json={"enabled": True, "question": "更新后的公开标准问"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["revision"] == 4 and ok.json()["enabled"] is True
    assert seen[0]["raw_id"] == "5" and seen[0]["if_match"] == '"3"'
    assert seen[0]["actor_id"] == ADMIN.id
    assert seen[0]["body"].question == "更新后的公开标准问"
    assert seen[0]["body"].enabled is True

    bad_id = client.patch(
        "/api/v1/admin/standard-questions/abc",
        headers={**admin_headers, "If-Match": '"3"'},
        json={"enabled": True},
    )
    assert bad_id.status_code == 422
    for header in (None, "", "abc", "0", '"0"', " 1.5 ", "1" * 11):
        headers = dict(admin_headers)
        if header is not None:
            headers["If-Match"] = header
        bad_header = client.patch(
            "/api/v1/admin/standard-questions/5",
            headers=headers,
            json={"enabled": True},
        )
        assert bad_header.status_code == 400, (header, bad_header.text)


def test_patch_rejects_duplicate_if_match_header(
    clients: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, admin_headers, _ = clients

    async def fake_patch(**kwargs: Any) -> StandardQuestionOut:
        raise AssertionError("duplicate header must not reach service")

    monkeypatch.setattr(service, "patch_standard_question", fake_patch)
    response = client.patch(
        "/api/v1/admin/standard-questions/1",
        headers=[
            *admin_headers.items(),
            ("If-Match", '"1"'),
            ("If-Match", '"1"'),
        ],
        json={"enabled": True},
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"topicId": "11"}, "question"),
        ({"question": "", "topicId": "11"}, "question"),
        ({"question": "   ", "topicId": "11"}, "question"),
        ({"question": "，。！？——……", "topicId": "11"}, "question"),
        ({"question": "字" * 501, "topicId": "11"}, "question"),
        ({"question": "联系我 13800138000", "topicId": "11"}, "question"),
        ({"question": "证件 441900200001011234", "topicId": "11"}, "question"),
        ({"question": "邮箱 user@example.com", "topicId": "11"}, "question"),
        ({"question": "如何办理缓考？", "topicId": "0"}, "topicId"),
        ({"question": "如何办理缓考？", "topicId": "11", "role": "admin"}, "role"),
        ({"question": "如何办理缓考？", "topicId": "11", "enabled": "true"}, "enabled"),
        ({"question": "如何办理缓考？", "topicId": "11", "enabled": 1}, "enabled"),
        ({"question": "如何办理缓考？", "topicId": "11", "enabled": None}, "enabled"),
        ({"question": None, "topicId": "11"}, "question"),
    ],
)
def test_create_schema_rejects_invalid_payload(payload: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        StandardQuestionCreate.model_validate(payload)
    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_create_schema_trims_and_defaults_disabled() -> None:
    body = StandardQuestionCreate.model_validate(
        {"question": "  如何办理缓考？  ", "topicId": "9223372036854775807"}
    )
    assert body.question == "如何办理缓考？"
    assert body.topic_id == "9223372036854775807"
    assert body.enabled is False
    assert body.model_dump(by_alias=True) == {
        "question": "如何办理缓考？",
        "topicId": "9223372036854775807",
        "enabled": False,
    }


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({}, None),
        ({"question": None}, "question"),
        ({"topicId": None}, "topicId"),
        ({"enabled": None}, "enabled"),
        ({"enabled": "true"}, "enabled"),
        ({"question": "  "}, "question"),
        ({"question": "如何办理缓考？", "userId": "99"}, "userId"),
    ],
)
def test_patch_schema_is_partial_but_rejects_null_and_unknown(
    payload: dict[str, Any], field: str | None
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        StandardQuestionPatch.model_validate(payload)
    errors = exc_info.value.errors()
    if field is None:
        assert errors[0]["type"] == "empty_update"
    else:
        assert errors[0]["loc"] == (field,)


def test_patch_schema_accepts_each_non_null_field_and_strict_bool() -> None:
    q = StandardQuestionPatch.model_validate({"question": "  新问法？ "})
    assert q.model_fields_set == {"question"} and q.question == "新问法？"
    t = StandardQuestionPatch.model_validate({"topicId": "12"})
    assert t.model_fields_set == {"topic_id"} and t.topic_id == "12"
    e = StandardQuestionPatch.model_validate({"enabled": False})
    assert e.model_fields_set == {"enabled"} and e.enabled is False


@pytest.mark.parametrize(
    "bad",
    ["", "abc", "0", "01", "9223372036854775808", "١٢٣", "9" * 5000],
)
def test_parse_question_id_rejects_invalid_with_422(bad: str) -> None:
    with pytest.raises(AppError) as exc_info:
        service.parse_question_id(bad)
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1", 1), ('"3"', 3), (' "42" ', 42), ("2147483647", 2147483647)],
)
def test_parse_if_match_accepts_positive_revision(raw: str, expected: int) -> None:
    assert service.parse_if_match(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [None, "", " ", "abc", '"abc"', "0", '"0"', "-1", "1" * 5000, "١٢٣"],
)
def test_parse_if_match_rejects_invalid_with_400(raw: str | None) -> None:
    with pytest.raises(AppError) as exc_info:
        service.parse_if_match(raw)
    assert exc_info.value.status_code == 400


def test_parse_if_match_rejects_out_of_int32_range() -> None:
    with pytest.raises(AppError) as exc_info:
        service.parse_if_match("2147483648")
    assert exc_info.value.status_code == 400


def test_question_out_uses_camel_case_and_exact_fields() -> None:
    assert _out(12, enabled=True, revision=5).model_dump(by_alias=True) == {
        "id": "12",
        "question": "如何办理缓考？",
        "topicId": "11",
        "enabled": True,
        "revision": 5,
    }


def test_standard_question_migration_is_linked_and_grants_least_privilege() -> None:
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / (
        "0009_standard_questions.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0009_standard_questions", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0009_standard_questions"
    assert module.down_revision == "0008_knowledge_gaps"

    class _Recorder:
        def __init__(self) -> None:
            self.sql: list[str] = []

        def execute(self, sql: object) -> None:
            self.sql.append(str(sql))

    up = _Recorder()
    module.op = up
    module.upgrade()
    upgrade_sql = "\n".join(up.sql)
    assert "CREATE TABLE public.standard_questions" in upgrade_sql
    assert "uq_standard_questions_normalized_key UNIQUE (normalized_key)" in upgrade_sql
    assert "ck_standard_questions_enabled_review" in upgrade_sql
    assert "enabled = false OR reviewed_by IS NOT NULL" in upgrade_sql
    assert "WHERE enabled = true" in upgrade_sql
    assert "fk_chat_messages_standard_question_id" in upgrade_sql
    assert "REFERENCES public.standard_questions(id)" in upgrade_sql
    assert "ON DELETE RESTRICT" in upgrade_sql
    assert (
        "GRANT SELECT, INSERT, UPDATE ON public.standard_questions TO campusqa_app"
        in upgrade_sql
    )
    assert "GRANT USAGE, SELECT ON SEQUENCE public.standard_questions_id_seq" in upgrade_sql
    assert "DELETE" not in upgrade_sql.replace("ON DELETE RESTRICT", "")
    assert "TRUNCATE" not in upgrade_sql

    down = _Recorder()
    module.op = down
    module.downgrade()
    downgrade_sql = "\n".join(down.sql)
    drop_fk = "DROP CONSTRAINT IF EXISTS fk_chat_messages_standard_question_id"
    assert downgrade_sql.index(drop_fk) < downgrade_sql.index(
        "DROP TABLE public.standard_questions"
    )
