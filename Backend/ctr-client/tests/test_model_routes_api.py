"FR-A08 管理端 4 个契约接口验收测试（真实 PG + MockTransport 上游）。"

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from campusqa_platform.auth import ACCESS_TOKEN_TTL_SECONDS, AuthStore, User
from campusqa_platform.db import (
    DatabaseUnavailable,
    ensure_current_database_matches,
    validate_test_database_url,
)
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.model_route_rules import (
    SELF_CHECK_MAX_TOKENS,
    SELF_CHECK_PROMPT,
    RouteHealthView,
    RouteRuleError,
    assert_last_effective_route,
)
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.session import create_session_factory, get_db_session
from app.main import create_app
from app.modules.model_routes import service

_TEST_SIGNING_SECRET = token_urlsafe(32)


def _synthetic_account(role: str) -> User:
    unique = uuid4()
    return User(2**62 + unique.int % 2**62, f"route_test_{unique.hex}", role, "路由测试")


_ADMIN = _synthetic_account("admin")
_OTHER_ADMIN = _synthetic_account("admin")
_USER = _synthetic_account("user")
_ADMIN_JTI = uuid4()
_OTHER_ADMIN_JTI = uuid4()
_USER_JTI = uuid4()
_LOGIN_SESSIONS = {
    (_ADMIN.id, _ADMIN_JTI): _ADMIN,
    (_OTHER_ADMIN.id, _OTHER_ADMIN_JTI): _OTHER_ADMIN,
    (_USER.id, _USER_JTI): _USER,
}

BASE_URL = "http://127.0.0.1:9911/v1"
ROUTES_URL = "/api/v1/admin/model-routes"
FAIL_ROUTE_URL = "http://127.0.0.1:9912/v1"
DISABLED_ROUTE_URL = "https://other-llm.example.com/v1"
NEW_ENDPOINT_URL = "https://new-endpoint.example.com/v1"


def _session_headers(user: User, jti: UUID) -> dict[str, str]:
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=jti,
        issued_at=issued_at,
        expires_at=issued_at + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS),
        secret=_TEST_SIGNING_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


ADMIN_HEADERS = _session_headers(_ADMIN, _ADMIN_JTI)
OTHER_ADMIN_HEADERS = _session_headers(_OTHER_ADMIN, _OTHER_ADMIN_JTI)
USER_HEADERS = _session_headers(_USER, _USER_JTI)


def _write_headers(
    headers: dict[str, str] | None = None, *, key: str | None = None
) -> dict[str, str]:
    return {**(headers or ADMIN_HEADERS), "Idempotency-Key": key or str(uuid4())}


def _setenv(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()


@pytest.fixture(scope="module", autouse=True)
def registered_model_route_keys() -> Iterator[None]:
    registered = {
        "LLM_BACKUP_KEY_A": BASE_URL,
        "LLM_BACKUP_KEY_B": BASE_URL,
        "LLM_EMPTY_KEY_VAR": BASE_URL,
        "LLM_FAIL_ROUTE_KEY": FAIL_ROUTE_URL,
        "LLM_DISABLED_ROUTE_KEY": DISABLED_ROUTE_URL,
        "LLM_NEW_ENDPOINT_KEY": NEW_ENDPOINT_URL,
    }
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("CAMPUSQA_MODEL_ROUTE_KEYS", json.dumps(registered))
        yield


@pytest.fixture
def route_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    monkeypatch.setenv("JWT_SECRET", _TEST_SIGNING_SECRET)
    get_settings.cache_clear()
    try:
        app = create_app()
        store = AsyncMock(spec=AuthStore)
        store.resolve.side_effect = lambda user_id, jti: _LOGIN_SESSIONS.get((user_id, jti))
        app.state.auth_store = store
        yield app
    finally:
        get_settings.cache_clear()


def _ok_body(text: str = "正常") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1,
        "model": "backup-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


@asynccontextmanager
async def api_client(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = 5.0,
) -> AsyncIterator[httpx.AsyncClient]:
    def reject_unexpected_probe(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Unexpected model probe without a synthetic upstream response")

    runtime_factory = None
    if session_factory is not None:
        async with session_factory.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO public.users (id, username, password_hash, role) "
                    "OVERRIDING SYSTEM VALUE VALUES (:id, :username, 'synthetic fixture', 'admin')"
                ),
                [{"id": user.id, "username": user.username} for user in (_ADMIN, _OTHER_ADMIN)],
            )
    app.state.model_route_probe_transport = transport or httpx.MockTransport(
        reject_unexpected_probe
    )
    app.state.llm_self_check_timeout_seconds = timeout
    try:
        if session_factory is not None:
            runtime_url = os.environ.get("A08_CTR_RUNTIME_DATABASE_URL", "").strip()
            if not runtime_url:
                pytest.fail(
                    "A08_CTR_RUNTIME_DATABASE_URL is required for API contract tests",
                    pytrace=False,
                )
            runtime_target = validate_test_database_url(
                runtime_url, environment_name="A08_CTR_RUNTIME_DATABASE_URL"
            )
            runtime_factory = create_session_factory(runtime_url)
            async with session_factory() as owner, runtime_factory() as runtime:
                assert await runtime.scalar(text("SELECT current_user")) == "campusqa_app"
                owner_database = await owner.scalar(text("SELECT current_database()"))
                runtime_database = await runtime.scalar(text("SELECT current_database()"))
                ensure_current_database_matches(runtime_database, runtime_target)
                assert owner_database == runtime_database
            app.state.model_route_session_factory = runtime_factory
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            yield client
    finally:
        if runtime_factory is not None:
            await runtime_factory.kw["bind"].dispose()
        if session_factory is not None:
            params = {"admin": _ADMIN.id, "other_admin": _OTHER_ADMIN.id}
            async with session_factory.begin() as session:
                await session.execute(
                    text(
                        "DELETE FROM public.operation_keys WHERE actor_id IN (:admin, :other_admin)"
                    ),
                    params,
                )
                await session.execute(
                    text("DELETE FROM public.audit_logs WHERE actor_id IN (:admin, :other_admin)"),
                    params,
                )
                await session.execute(
                    text("DELETE FROM public.users WHERE id IN (:admin, :other_admin)"), params
                )


def _create_payload(**overrides: object) -> dict:
    base = {
        "name": "backup-a",
        "provider": "openai-compatible",
        "modelName": "backup-model",
        "baseUrl": BASE_URL,
        "apiKeyRef": "LLM_BACKUP_KEY_A",
        "priority": 2,
    }
    base.update(overrides)
    return base


async def _create(client: httpx.AsyncClient, **overrides: object) -> dict:
    response = await client.post(
        ROUTES_URL, json=_create_payload(**overrides), headers=_write_headers()
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _list(client: httpx.AsyncClient) -> dict:
    return (await client.get(ROUTES_URL, headers=ADMIN_HEADERS)).json()


async def _test_route(
    client: httpx.AsyncClient,
    route_id: str,
    *,
    key: str | None = None,
    headers: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response:
    request_headers = _write_headers(headers, key=key)
    if extra_headers:
        request_headers.update(extra_headers)
    return await client.post(f"{ROUTES_URL}/{route_id}/test", json={}, headers=request_headers)


async def test_duplicate_write_headers_are_rejected_before_use(route_app: FastAPI) -> None:
    session = AsyncMock(spec=AsyncSession)

    async def no_database() -> AsyncIterator[AsyncMock]:
        yield session

    route_app.dependency_overrides[get_db_session] = no_database
    duplicate_keys = [("Idempotency-Key", str(uuid4())), ("Idempotency-Key", str(uuid4()))]
    duplicate_versions = [("If-Match", '"1"'), ("If-Match", '"2"')]
    async with api_client(route_app) as client:
        for method, url, body, duplicate_headers in (
            ("POST", ROUTES_URL, _create_payload(), duplicate_keys),
            ("POST", f"{ROUTES_URL}/1/test", {}, duplicate_keys),
            ("PATCH", f"{ROUTES_URL}/1", {"priority": 3}, duplicate_versions),
        ):
            response = await client.request(
                method, url, json=body, headers=[*ADMIN_HEADERS.items(), *duplicate_headers]
            )
            assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"
    assert not session.mock_calls


async def test_auth_roles_not_found_and_d01_post_only(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with api_client(route_app, session_factory) as client:
        for method, path in [
            ("GET", ROUTES_URL),
            ("POST", ROUTES_URL),
            ("PATCH", f"{ROUTES_URL}/1"),
            ("POST", f"{ROUTES_URL}/1/test"),
        ]:
            body = _create_payload() if method == "POST" and path == ROUTES_URL else {}
            r_anon = await client.request(
                method, path, json=body, headers={"X-Request-Id": "caller-request-id"}
            )
            assert r_anon.status_code == 401 and r_anon.json()["code"] == "AUTH_EXPIRED"
            r_user = await client.request(method, path, json=body, headers=USER_HEADERS)
            assert r_user.status_code == 403 and r_user.json()["code"] == "FORBIDDEN"
            assert r_anon.headers["X-Request-Id"] == r_anon.json()["requestId"]

        r_admin = await client.get(ROUTES_URL, headers=ADMIN_HEADERS)
        assert r_admin.status_code == 200 and r_admin.json() == {"items": []}
        r_revoked = await client.get(ROUTES_URL, headers=_session_headers(_ADMIN, uuid4()))
        assert r_revoked.status_code == 401 and r_revoked.json()["code"] == "AUTH_EXPIRED"

        r_patch = await client.patch(
            f"{ROUTES_URL}/999999",
            json={"priority": 5},
            headers={**ADMIN_HEADERS, "If-Match": '"1"'},
        )
        assert r_patch.status_code == 404 and r_patch.json()["code"] == "NOT_FOUND"
        r_test = await _test_route(client, "999999")
        assert r_test.status_code == 404 and r_test.json()["code"] == "NOT_FOUND"

        # D-01：GET .../test 严禁实现
        r_get_test = await client.get(f"{ROUTES_URL}/1/test", headers=ADMIN_HEADERS)
        assert r_get_test.status_code == 405

    spec = route_app.openapi()
    assert "post" in spec["paths"]["/api/v1/admin/model-routes/{id}/test"]
    assert "get" not in spec["paths"]["/api/v1/admin/model-routes/{id}/test"]


async def test_create_list_contract_and_input_validation_atomicity(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_value = "sk-live-SUPERSECRET-123456"
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", secret_value)
    _setenv(monkeypatch, "LLM_BACKUP_KEY_B", secret_value)
    _setenv(monkeypatch, "LLM_EMPTY_KEY_VAR", "")

    async with api_client(route_app, session_factory) as client:
        second = await _create(client, name="later", priority=5, apiKeyRef="LLM_BACKUP_KEY_B")
        first = await _create(client, name="earlier", priority=2)
        disabled_dup = await _create(client, name="disabled-same-prio", priority=2, enabled=False)

        assert second["id"].isdigit() and isinstance(second["id"], str)
        assert first["revision"] == 1 and first["healthStatus"] == "unknown"
        assert first["enabled"] is False and first["apiKeyRef"] == "LLM_BACKUP_KEY_A"
        assert first["baseUrl"] == BASE_URL and first["modelName"] == "backup-model"

        listed_resp = await client.get(ROUTES_URL, headers=ADMIN_HEADERS)
        assert listed_resp.status_code == 200
        items = listed_resp.json()["items"]
        assert [item["priority"] for item in items] == [2, 2, 5]
        assert items[0]["id"] == first["id"]
        assert items[1]["id"] == disabled_dup["id"]
        assert secret_value not in listed_resp.text

        # TC51 / AC-A08-05：各类非法保存整次失败，既有配置一行不变
        before = await _list(client)
        bad_cases: list[tuple[dict, int, str]] = [
            (_create_payload(name="x", apiKeyRef="LLM_MISSING_ENV_REF"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", apiKeyRef="LLM_EMPTY_KEY_VAR"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", apiKeyRef="JWT_SECRET"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", apiKeyRef="DATABASE_URL"), 422, "INVALID_ROUTE"),
            (
                _create_payload(name="x", apiKeyRef="CAMPUSQA_MODEL_ROUTE_KEYS"),
                422,
                "INVALID_ROUTE",
            ),
            (_create_payload(name="x", apiKeyRef="LEGACY_REF"), 422, "INVALID_ROUTE"),
            (
                _create_payload(name="x", apiKeyRef="sk-abc123plaintext"),
                422,
                "INVALID_ROUTE",
            ),
            (_create_payload(name="x", apiKeyRef="lower-env-name"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", priority=True), 422, "VALIDATION_ERROR"),
            (_create_payload(name="x", priority=False), 422, "VALIDATION_ERROR"),
            (_create_payload(name="x", priority=2**31), 422, "VALIDATION_ERROR"),
            (_create_payload(name="x", modelName="test\x00model"), 422, "VALIDATION_ERROR"),
            (_create_payload(name="x", provider="unknown-adapter"), 422, "INVALID_ROUTE"),
            (
                _create_payload(name="x", baseUrl="http://external.example.com/v1"),
                422,
                "INVALID_ROUTE",
            ),
            (
                _create_payload(name="x", baseUrl="https://user:pw@external.example.com/v1"),
                422,
                "INVALID_ROUTE",
            ),
            (
                _create_payload(name="x", baseUrl="https://external.example.com/v1?key=1"),
                422,
                "INVALID_ROUTE",
            ),
            (
                _create_payload(name="x", baseUrl="https://external.example.com:65536/v1"),
                422,
                "INVALID_ROUTE",
            ),
            (
                _create_payload(name="x", baseUrl="https://external.example.com/v1"),
                422,
                "INVALID_ROUTE",
            ),
            (_create_payload(name="   "), 422, "VALIDATION_ERROR"),
        ]
        for payload, expected_status, expected_code in bad_cases:
            resp = await client.post(ROUTES_URL, json=payload, headers=_write_headers())
            assert resp.status_code == expected_status, payload
            assert resp.json()["code"] == expected_code, payload
            assert secret_value not in resp.text

        extra_field = _create_payload(name="x", apiSecret="forbidden")
        resp_extra = await client.post(ROUTES_URL, json=extra_field, headers=_write_headers())
        assert resp_extra.status_code == 422
        assert resp_extra.json()["code"] == "VALIDATION_ERROR"

        assert await _list(client) == before

        resp_reserved = await client.post(
            ROUTES_URL,
            json=_create_payload(name="res", priority=1, enabled=True),
            headers=_write_headers(),
        )
        assert resp_reserved.status_code == 409
        assert resp_reserved.json()["code"] == "ROUTE_CONFLICT"


async def test_enable_probe_rule_and_priority_conflict_tc51(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_value = "sk-upstream-secret-777"
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", secret_value)
    _setenv(monkeypatch, "LLM_BACKUP_KEY_B", secret_value)
    _setenv(monkeypatch, "LLM_FAIL_ROUTE_KEY", secret_value)

    requests: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url)
        if request.url.port == 9912:
            return httpx.Response(500, text=f"vendor raw failure {secret_value}")
        return httpx.Response(200, json=_ok_body())

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler)
    ) as client:
        r1 = await _create(client, name="one", priority=2)
        r2 = await _create(client, name="two", priority=3)
        assert r1["enabled"] is False and r1["healthStatus"] == "unknown"

        enabled_r1 = await client.patch(
            f"{ROUTES_URL}/{r1['id']}",
            json={"enabled": True},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r1["revision"]}"'},
        )
        assert enabled_r1.status_code == 200, enabled_r1.text
        body_r1 = enabled_r1.json()
        assert body_r1["enabled"] is True and body_r1["healthStatus"] == "healthy"

        listed_before = await _list(client)
        conflict = await client.patch(
            f"{ROUTES_URL}/{r2['id']}",
            json={"enabled": True, "priority": 2},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "ROUTE_CONFLICT"
        assert await _list(client) == listed_before
        assert len(requests) == 1

        post_conflict = await client.post(
            ROUTES_URL,
            json=_create_payload(
                name="three", priority=2, apiKeyRef="LLM_BACKUP_KEY_B", enabled=True
            ),
            headers=_write_headers(),
        )
        assert post_conflict.status_code == 409
        assert post_conflict.json()["code"] == "ROUTE_CONFLICT"
        assert len(requests) == 1

        fail_create = await client.post(
            ROUTES_URL,
            json=_create_payload(
                name="fail-route",
                baseUrl=FAIL_ROUTE_URL,
                apiKeyRef="LLM_FAIL_ROUTE_KEY",
                priority=4,
                enabled=True,
            ),
            headers=_write_headers(),
        )
        assert fail_create.status_code == 409 and fail_create.json()["code"] == "NOT_READY"
        assert await _list(client) == listed_before


async def test_patch_if_match_validation_and_concurrency(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", "sk-key-value")
    async with api_client(route_app, session_factory) as client:
        row = await _create(client)
        url = f"{ROUTES_URL}/{row['id']}"

        r_missing = await client.patch(url, json={"priority": 3}, headers=ADMIN_HEADERS)
        assert r_missing.status_code == 400 and r_missing.json()["code"] == "BAD_REQUEST"

        r_bad_fmt = await client.patch(
            url, json={"priority": 3}, headers={**ADMIN_HEADERS, "If-Match": "v1"}
        )
        assert r_bad_fmt.status_code == 400 and r_bad_fmt.json()["code"] == "BAD_REQUEST"

        r_zero = await client.patch(
            url, json={"priority": 3}, headers={**ADMIN_HEADERS, "If-Match": "0"}
        )
        assert r_zero.status_code == 400

        r_stale = await client.patch(
            url, json={"priority": 3}, headers={**ADMIN_HEADERS, "If-Match": "99"}
        )
        assert r_stale.status_code == 409 and r_stale.json()["code"] == "REVISION_CONFLICT"
        assert r_stale.json()["details"] == {"revision": 1}

        r_big_priority = await client.patch(
            url, json={"priority": 2**31}, headers={**ADMIN_HEADERS, "If-Match": '"1"'}
        )
        assert r_big_priority.status_code == 422
        assert r_big_priority.json()["code"] == "VALIDATION_ERROR"

        r_empty = await client.patch(url, json={}, headers={**ADMIN_HEADERS, "If-Match": "1"})
        assert r_empty.status_code == 422 and r_empty.json()["code"] == "VALIDATION_ERROR"

        r_quoted = await client.patch(
            url, json={"priority": 3}, headers={**ADMIN_HEADERS, "If-Match": '"1"'}
        )
        assert r_quoted.status_code == 200 and r_quoted.json()["revision"] == 2
        assert r_quoted.json()["priority"] == 3

        h = {**ADMIN_HEADERS, "If-Match": "2"}
        r_a, r_b = await asyncio.gather(
            client.patch(url, json={"priority": 4}, headers=h),
            client.patch(url, json={"priority": 5}, headers=h),
        )
        assert sorted([r_a.status_code, r_b.status_code]) == [200, 409]
        conflict_resp = r_a if r_a.status_code == 409 else r_b
        assert conflict_resp.json()["code"] == "REVISION_CONFLICT"
        assert conflict_resp.json()["details"] == {"revision": 3}
        final = await _list(client)
        assert final["items"][0]["revision"] == 3
        assert final["items"][0]["priority"] in (4, 5)


async def test_patch_atomic_failure_preserves_old_values_and_health(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", "sk-key-aaa")
    _setenv(monkeypatch, "LLM_BACKUP_KEY_B", "sk-key-bbb")
    _setenv(monkeypatch, "LLM_DISABLED_ROUTE_KEY", token_urlsafe(24))
    _setenv(monkeypatch, "LLM_NEW_ENDPOINT_KEY", token_urlsafe(24))
    ok_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_ok_body()))

    async with api_client(route_app, session_factory, transport=ok_transport) as client:
        r1 = await _create(client, name="a", priority=2, enabled=True)
        r2 = await _create(client, name="b", priority=3, enabled=True)

        before = await _list(client)

        resp_prio = await client.patch(
            f"{ROUTES_URL}/{r1['id']}",
            json={"priority": 3},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r1["revision"]}"'},
        )
        assert resp_prio.status_code == 409

        resp_env = await client.patch(
            f"{ROUTES_URL}/{r2['id']}",
            json={"apiKeyRef": "LLM_ENV_NOT_SET_AT_ALL"},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
        )
        assert resp_env.status_code == 422 and resp_env.json()["code"] == "INVALID_ROUTE"
        assert await _list(client) == before

        resp_disabled_base = await client.patch(
            f"{ROUTES_URL}/{r2['id']}",
            json={
                "enabled": False,
                "baseUrl": DISABLED_ROUTE_URL,
                "apiKeyRef": "LLM_DISABLED_ROUTE_KEY",
            },
            headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
        )
        assert resp_disabled_base.status_code == 200, resp_disabled_base.text
        assert resp_disabled_base.json()["healthStatus"] == "unknown"

        bad_transport = httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "boom"}))
        route_app.state.model_route_probe_transport = bad_transport
        items = (await _list(client))["items"]
        r1_fresh = next(item for item in items if item["id"] == r1["id"])
        resp_bad_base = await client.patch(
            f"{ROUTES_URL}/{r1_fresh['id']}",
            json={"baseUrl": NEW_ENDPOINT_URL, "apiKeyRef": "LLM_NEW_ENDPOINT_KEY"},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r1_fresh["revision"]}"'},
        )
        assert resp_bad_base.status_code == 409
        items_after = (await _list(client))["items"]
        assert next(item for item in items_after if item["id"] == r1["id"]) == r1_fresh


async def test_last_effective_primary_protection_pure_and_concurrent(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    one_healthy = [RouteHealthView(id=1, enabled=True, health_status="healthy")]
    with pytest.raises(RouteRuleError):
        assert_last_effective_route(
            one_healthy, [RouteHealthView(id=1, enabled=False, health_status="healthy")]
        )
    two_views = [
        RouteHealthView(id=1, enabled=True, health_status="healthy"),
        RouteHealthView(id=2, enabled=True, health_status="healthy"),
    ]
    assert (
        assert_last_effective_route(
            two_views,
            [
                RouteHealthView(id=1, enabled=False, health_status="healthy"),
                RouteHealthView(id=2, enabled=True, health_status="healthy"),
            ],
        )
        is None
    )

    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", "sk-key-aaa")
    _setenv(monkeypatch, "LLM_BACKUP_KEY_B", "sk-key-bbb")
    ok_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_ok_body()))

    async with api_client(route_app, session_factory, transport=ok_transport) as client:
        r1 = await _create(client, name="p1", priority=2, enabled=True)
        url1 = f"{ROUTES_URL}/{r1['id']}"
        last_disable = await client.patch(
            url1,
            json={"enabled": False},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r1["revision"]}"'},
        )
        assert last_disable.status_code == 409
        assert last_disable.json()["code"] == "INVALID_TRANSITION"

        r2 = await _create(client, name="p2", priority=3, enabled=True)
        url2 = f"{ROUTES_URL}/{r2['id']}"

        ra, rb = await asyncio.gather(
            client.patch(
                url1,
                json={"enabled": False},
                headers={**ADMIN_HEADERS, "If-Match": f'"{r1["revision"]}"'},
            ),
            client.patch(
                url2,
                json={"enabled": False},
                headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
            ),
        )
        assert sorted([ra.status_code, rb.status_code]) == [200, 409]
        remaining = (await _list(client))["items"]
        assert len([item for item in remaining if item["enabled"]]) == 1
        disabled_items = [item for item in remaining if not item["enabled"]]
        assert len(disabled_items) == 1
        assert disabled_items[0]["healthStatus"] == "unknown"
        enabled_items = [item for item in remaining if item["enabled"]]
        assert len(enabled_items) == 1 and enabled_items[0]["healthStatus"] == "healthy"


async def test_probe_endpoint_contract_health_persistence_and_leak_safety(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_value = "sk-live-LEAK-CHECK-ABCDEF987654"
    vendor_marker = "VENDOR_RAW_BODY_SHOULD_NEVER_LEAK"
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", secret_value)

    mode = {"status": 200}
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers.get("Authorization") == f"Bearer {secret_value}"
        body = json.loads(request.content.decode())
        assert body["messages"] == [{"role": "user", "content": SELF_CHECK_PROMPT}]
        assert body["max_tokens"] == SELF_CHECK_MAX_TOKENS and body["stream"] is False
        if mode["status"] == 200:
            return httpx.Response(200, json=_ok_body())
        if mode["status"] == 204:
            return httpx.Response(200, json=_ok_body("  "))
        if mode["status"] in (302, 307):
            return httpx.Response(mode["status"], headers={"Location": NEW_ENDPOINT_URL})
        if mode["status"] == 599:
            raise httpx.ReadTimeout(f"timeout with {secret_value} {vendor_marker}", request=request)
        return httpx.Response(
            mode["status"],
            headers={"X-Vendor-Header": vendor_marker},
            text=f"{vendor_marker} bad key {secret_value}",
        )

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler), timeout=0.3
    ) as client:
        row = await _create(client)
        route_url = f"{ROUTES_URL}/{row['id']}"

        r_extra = await client.post(
            f"{route_url}/test",
            json={"verbose": True},
            headers={**_write_headers(), "If-Match": '"1"'},
        )
        assert r_extra.status_code == 422
        r_no_body = await client.post(f"{route_url}/test", headers=ADMIN_HEADERS)
        assert r_no_body.status_code == 422
        r_null = await client.post(
            f"{route_url}/test",
            content="null",
            headers={**ADMIN_HEADERS, "Content-Type": "application/json"},
        )
        assert r_null.status_code == 422

        r_unauth = await client.post(f"{route_url}/test", json={})
        assert r_unauth.status_code == 401
        assert calls == 0

        caplog.set_level(logging.DEBUG)
        ok_resp = await _test_route(client, row["id"])
        assert ok_resp.status_code == 200
        assert calls == 1
        ok_data = ok_resp.json()
        assert ok_data["healthy"] is True and ok_data["errorCode"] is None
        assert isinstance(ok_data["latencyMs"], int) and ok_data["latencyMs"] >= 0
        checked = datetime.fromisoformat(ok_data["checkedAt"])
        assert checked.tzinfo is not None and checked.utcoffset() is not None
        assert set(ok_data.keys()) == {
            "healthy",
            "latencyMs",
            "checkedAt",
            "errorCode",
        }
        listed_after_ok = (await _list(client))["items"][0]
        assert listed_after_ok["healthStatus"] == "healthy"
        assert listed_after_ok["revision"] == 1
        assert f"request_id={ok_resp.headers['X-Request-Id']}" in caplog.text

        bad_statuses = (204, 302, 307, 401, 500, 503, 599)
        for expected_calls, bad_status in enumerate(bad_statuses, start=2):
            mode["status"] = bad_status
            caplog.clear()
            fail_resp = await _test_route(client, row["id"])
            assert fail_resp.status_code == 200
            fail_data = fail_resp.json()
            assert fail_data["healthy"] is False
            assert fail_data["errorCode"] == "LLM_UNAVAILABLE"
            assert calls == expected_calls
            assert isinstance(fail_data["latencyMs"], int) and fail_data["latencyMs"] >= 0
            assert secret_value not in fail_resp.text
            assert vendor_marker not in fail_resp.text
            assert secret_value not in caplog.text
            assert vendor_marker not in caplog.text
            assert (await _list(client))["items"][0]["healthStatus"] == "unhealthy"

        _setenv(monkeypatch, "LLM_BACKUP_KEY_A", "")
        caplog.clear()
        missing_env_resp = await _test_route(client, row["id"])
        assert missing_env_resp.status_code == 200
        assert missing_env_resp.json()["healthy"] is False
        assert missing_env_resp.json()["errorCode"] == "INVALID_ROUTE"
        assert secret_value not in missing_env_resp.text and secret_value not in caplog.text
        assert calls == 1 + len(bad_statuses)
        final_item = (await _list(client))["items"][0]
        assert final_item["revision"] == 1
        assert final_item["healthStatus"] == "unhealthy"


async def test_stale_probe_during_config_patch_returns_conflict_and_releases_reservation(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", token_urlsafe(24))
    _setenv(monkeypatch, "LLM_NEW_ENDPOINT_KEY", token_urlsafe(24))
    first_probe_started = asyncio.Event()
    release_first_probe = asyncio.Event()
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            first_probe_started.set()
            await release_first_probe.wait()
            return httpx.Response(200, json=_ok_body())
        return httpx.Response(503)

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler)
    ) as client:
        row = await _create(client)
        test_key = str(uuid4())
        pending = asyncio.create_task(_test_route(client, row["id"], key=test_key))
        try:
            await asyncio.wait_for(first_probe_started.wait(), timeout=5)
            response = await client.patch(
                f"{ROUTES_URL}/{row['id']}",
                json={"baseUrl": NEW_ENDPOINT_URL, "apiKeyRef": "LLM_NEW_ENDPOINT_KEY"},
                headers={**ADMIN_HEADERS, "If-Match": '"1"'},
            )
            assert response.status_code == 200
            assert response.json()["revision"] == 2
        finally:
            release_first_probe.set()
            earlier_response = await pending

        assert earlier_response.status_code == 409
        assert earlier_response.json()["code"] == "REVISION_CONFLICT"
        assert earlier_response.json()["details"] == {"revision": 2}
        current = (await _list(client))["items"][0]
        assert current["healthStatus"] == "unknown"
        assert current["revision"] == 2
        assert calls == 1

        # 失败/冲突会释放幂等预留：同 key 可重试并按新配置探测，仍不递增 revision。
        retried = await _test_route(client, row["id"], key=test_key)
        assert retried.status_code == 200
        assert retried.json()["healthy"] is False
        assert retried.json()["errorCode"] == "LLM_UNAVAILABLE"
        assert calls == 2
        current = (await _list(client))["items"][0]
        assert current["healthStatus"] == "unhealthy"
        assert current["revision"] == 2


async def test_route_deleted_mid_probe_returns_404_and_releases_reservation(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", token_urlsafe(24))
    probe_started = asyncio.Event()
    release_probe = asyncio.Event()
    calls = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        probe_started.set()
        await release_probe.wait()
        return httpx.Response(200, json=_ok_body())

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler)
    ) as client:
        row = await _create(client)
        test_key = str(uuid4())
        pending = asyncio.create_task(_test_route(client, row["id"], key=test_key))
        try:
            await asyncio.wait_for(probe_started.wait(), timeout=5)
            async with session_factory.begin() as session:
                await session.execute(
                    text("DELETE FROM public.model_routes WHERE id = :id"),
                    {"id": int(row["id"])},
                )
        finally:
            release_probe.set()
            deleted_response = await pending

        assert deleted_response.status_code == 404
        assert deleted_response.json()["code"] == "NOT_FOUND"
        assert calls == 1
        retried = await _test_route(client, row["id"], key=test_key)
        assert retried.status_code == 404
        assert calls == 1


async def test_create_idempotency_is_scoped_to_actor_and_payload(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", token_urlsafe(24))
    probe_started = asyncio.Event()
    release_probe = asyncio.Event()
    calls = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        probe_started.set()
        await release_probe.wait()
        return httpx.Response(200, json=_ok_body())

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler)
    ) as client:
        payload = _create_payload(enabled=True)
        key = str(uuid4())
        headers = _write_headers(key=key)
        for invalid_headers in (ADMIN_HEADERS, _write_headers(key="not-a-uuid")):
            response = await client.post(ROUTES_URL, headers=invalid_headers, json=payload)
            assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"
        assert calls == 0

        pending = asyncio.create_task(client.post(ROUTES_URL, headers=headers, json=payload))
        try:
            await asyncio.wait_for(probe_started.wait(), timeout=5)
            in_progress = await client.post(ROUTES_URL, headers=headers, json=payload)
            assert in_progress.status_code == 409
            assert in_progress.json()["code"] == "IN_PROGRESS"
            conflict = await client.post(
                ROUTES_URL, headers=headers, json={**payload, "name": "another-route"}
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
        finally:
            release_probe.set()
            created = await pending
        assert created.status_code == 201

        replay = await client.post(
            ROUTES_URL, headers=_write_headers(key=key.upper()), json=payload
        )
        assert replay.status_code == 201 and replay.json() == created.json()
        assert calls == 1

        other_actor = await client.post(
            ROUTES_URL,
            headers=_write_headers(OTHER_ADMIN_HEADERS, key=key),
            json={**payload, "name": "other-admin-route", "priority": 3},
        )
        assert other_actor.status_code == 201 and other_actor.json()["id"] != created.json()["id"]
        assert calls == 2


async def test_probe_replay_and_mutations_share_a_transaction_with_safe_audit(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = token_urlsafe(24)
    raw_upstream_marker = "synthetic upstream diagnostic"
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", secret)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text=f"{raw_upstream_marker} {secret}")

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(handler)
    ) as client:
        headers = _write_headers()
        payload = _create_payload()
        append_audit = service.append_model_route_audit
        monkeypatch.setattr(
            service, "append_model_route_audit", AsyncMock(side_effect=DatabaseUnavailable)
        )
        failed_create = await client.post(ROUTES_URL, headers=headers, json=payload)
        assert failed_create.status_code == 503
        assert failed_create.json()["code"] == "UNAVAILABLE"
        assert await _list(client) == {"items": []}
        monkeypatch.setattr(service, "append_model_route_audit", append_audit)
        created = await client.post(ROUTES_URL, headers=headers, json=payload)
        assert created.status_code == 201
        assert calls == 0

        route_id = created.json()["id"]
        test_url = f"{ROUTES_URL}/{route_id}/test"
        missing_key = await client.post(test_url, headers=ADMIN_HEADERS, json={})
        assert missing_key.status_code == 400
        assert missing_key.json()["code"] == "BAD_REQUEST"
        assert calls == 0

        test_key = str(uuid4())
        checked = await client.post(test_url, headers=_write_headers(key=test_key), json={})
        assert checked.status_code == 200
        assert checked.json()["errorCode"] == "LLM_UNAVAILABLE"
        assert calls == 1
        assert set(checked.json().keys()) == {
            "healthy",
            "latencyMs",
            "checkedAt",
            "errorCode",
        }
        after_probe = (await _list(client))["items"][0]
        assert after_probe["revision"] == 1 and after_probe["healthStatus"] == "unhealthy"

        patched = await client.patch(
            f"{ROUTES_URL}/{route_id}",
            headers={**ADMIN_HEADERS, "If-Match": '"1"'},
            json={"modelName": "updated-test-model"},
        )
        assert patched.status_code == 200 and patched.json()["revision"] == 2
        assert patched.json()["healthStatus"] == "unknown"
        assert calls == 1

        # 同键重放：带/不带 If-Match 都返回原四字段，不重复探测，也不随配置更新失效。
        replay_without_match = await _test_route(client, route_id, key=test_key)
        assert replay_without_match.status_code == 200
        assert replay_without_match.json() == checked.json()
        replay_with_stale_match = await _test_route(
            client,
            route_id,
            key=test_key,
            extra_headers={"If-Match": '"999"'},
        )
        assert replay_with_stale_match.status_code == 200
        assert replay_with_stale_match.json() == checked.json()
        assert calls == 1
        after_replay = (await _list(client))["items"][0]
        assert after_replay["revision"] == 2 and after_replay["healthStatus"] == "unknown"

        # 新键重新探测：成功落健康状态但不递增 revision。
        new_key = str(uuid4())
        checked_again = await _test_route(
            client,
            route_id,
            key=new_key,
            extra_headers={"If-Match": '"999"'},
        )
        assert checked_again.status_code == 200
        assert checked_again.json()["errorCode"] == "LLM_UNAVAILABLE"
        assert calls == 2
        after_second = (await _list(client))["items"][0]
        assert after_second["revision"] == 2
        assert after_second["healthStatus"] == "unhealthy"

        async with session_factory() as session:
            audit_rows = (
                await session.execute(
                    text(
                        "SELECT action, detail FROM public.audit_logs "
                        "WHERE actor_id = :actor_id AND target_id = :route_id ORDER BY id"
                    ),
                    {"actor_id": _ADMIN.id, "route_id": int(route_id)},
                )
            ).all()
        assert [row.action for row in audit_rows] == [
            "model_route.create",
            "model_route.test",
            "model_route.update",
            "model_route.test",
        ]
        create_audit, probe_audit, patch_audit, probe2_audit = (
            row.detail for row in audit_rows
        )
        assert create_audit["before"] is None and create_audit["after"]["revision"] == 1
        assert probe_audit["before"]["revision"] == 1 and probe_audit["after"]["revision"] == 1
        assert probe_audit["before"]["healthStatus"] == "unknown"
        assert probe_audit["after"]["healthStatus"] == "unhealthy"
        assert patch_audit["before"]["revision"] == 1 and patch_audit["after"]["revision"] == 2
        assert patch_audit["before"]["healthStatus"] == "unhealthy"
        assert patch_audit["after"]["healthStatus"] == "unknown"
        assert patch_audit["changedFields"] == ["modelName"]
        assert probe2_audit["before"]["revision"] == 2
        assert probe2_audit["after"]["revision"] == 2
        assert probe2_audit["before"]["healthStatus"] == "unknown"
        assert probe2_audit["after"]["healthStatus"] == "unhealthy"
        for audit, response in zip(
            (create_audit, probe_audit, patch_audit, probe2_audit),
            (created, checked, patched, checked_again),
            strict=True,
        ):
            assert audit["requestId"] == response.headers["X-Request-Id"]
            recorded = json.dumps(audit)
            assert secret not in recorded and raw_upstream_marker not in recorded


async def test_database_check_constraints_enforced_directly(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    insert_tpl = (
        "INSERT INTO model_routes "
        "(name, provider, base_url, model_name, api_key_ref, priority, health_status, enabled) "
        "VALUES ('a', :provider, :base_url, 'm', :ref, :prio, :health, false)"
    )
    base_args = {
        "provider": "openai-compatible",
        "base_url": "https://a.example.com",
        "ref": "LLM_GOOD_KEY",
        "prio": 2,
        "health": "unknown",
    }
    overrides = [
        {"prio": 0},
        {"ref": "sk-plaintext"},
        {"provider": "bad-provider"},
        {"health": "weird"},
    ]
    for patch in overrides:
        args = {**base_args, **patch}
        async with session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(text(insert_tpl), args)

    partial_sql = text(
        "INSERT INTO model_routes "
        "(name, provider, base_url, model_name, api_key_ref, priority, enabled) "
        "VALUES (:n, 'openai-compatible', 'https://a.example.com', 'm', 'LLM_GOOD_KEY', 9, :e)"
    )
    async with session_factory() as session:
        async with session.begin():
            await session.execute(partial_sql, {"n": "d1", "e": False})
            await session.execute(partial_sql, {"n": "d2", "e": False})
    async with session_factory() as session:
        async with session.begin():
            await session.execute(partial_sql, {"n": "e1", "e": True})
    async with session_factory() as session:
        with pytest.raises(IntegrityError):
            async with session.begin():
                await session.execute(partial_sql, {"n": "e2", "e": True})


async def test_unregistered_model_credential_never_reaches_the_upstream(
    route_app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = token_urlsafe(24)
    _setenv(monkeypatch, "LLM_UNREGISTERED_PROCESS_CREDENTIAL", secret)
    _setenv(monkeypatch, "LLM_BACKUP_KEY_A", secret)
    transport = Mock(return_value=httpx.Response(200, json=_ok_body()))

    async with api_client(
        route_app, session_factory, transport=httpx.MockTransport(transport)
    ) as client:
        for payload in (
            _create_payload(enabled=True, apiKeyRef="LLM_UNREGISTERED_PROCESS_CREDENTIAL"),
            _create_payload(enabled=True, baseUrl=NEW_ENDPOINT_URL),
        ):
            response = await client.post(ROUTES_URL, headers=_write_headers(), json=payload)
            assert response.status_code == 422
            assert response.json()["code"] == "INVALID_ROUTE"
            assert secret not in response.text and secret not in caplog.text
        assert await _list(client) == {"items": []}

    transport.assert_not_called()


@pytest.mark.parametrize("scheme", ["postgresql", "postgresql+asyncpg"])
async def test_session_factory_accepts_both_postgresql_schemes(scheme: str) -> None:
    factory = create_session_factory(f"{scheme}://test:p%40ss@localhost/test?sslmode=require")
    engine = factory.kw["bind"]
    try:
        assert engine.url.drivername == "postgresql+asyncpg"
        assert engine.url.password == "p@ss"
        assert engine.url.query["sslmode"] == "require"
        assert engine.sync_engine.hide_parameters
    finally:
        await engine.dispose()


@pytest.mark.parametrize("configuration", ["missing", "invalid", "invalid-sslmode", "unreachable"])
async def test_model_route_database_failure_is_redacted(
    route_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    unused_tcp_port: int,
    configuration: str,
) -> None:
    secret = token_urlsafe(24)
    database_urls = {
        "missing": "",
        "invalid": f"postgresql://test:{secret}@127.0.0.1:bad-port/test",
        "invalid-sslmode": (
            f"postgresql://test:{secret}@127.0.0.1:{unused_tcp_port}/test?sslmode=invalid"
        ),
        "unreachable": f"postgresql://test:{secret}@127.0.0.1:{unused_tcp_port}/test",
    }
    monkeypatch.setenv("DATABASE_URL", database_urls[configuration])
    get_settings.cache_clear()

    async with api_client(route_app) as client:
        assert (await client.get("/livez")).status_code == 200
        response = await client.get(ROUTES_URL, headers=ADMIN_HEADERS)
        assert response.status_code == 503
        assert response.json()["code"] == "UNAVAILABLE"
        assert response.json()["requestId"] == response.headers["X-Request-Id"]
        assert secret not in response.text and secret not in caplog.text
