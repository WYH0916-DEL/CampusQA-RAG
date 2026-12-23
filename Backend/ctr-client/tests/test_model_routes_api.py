"FR-A08 管理端 4 个契约接口验收测试（真实 PG + MockTransport 上游）。"

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import pytest
from campusqa_shared.model_route_rules import (
    RouteHealthView,
    RouteRuleError,
    assert_last_effective_route,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_access_token
from app.main import app

ADMIN_TOKEN = create_access_token("admin-1", role="admin")
USER_TOKEN = create_access_token("user-1", role="user")
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
USER_HEADERS = {"Authorization": f"Bearer {USER_TOKEN}"}

BASE_URL = "http://127.0.0.1:9911/v1"
ROUTES_URL = "/api/v1/admin/model-routes"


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
    session_factory: async_sessionmaker[AsyncSession],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = 5.0,
) -> AsyncIterator[httpx.AsyncClient]:
    app.state.model_route_session_factory = session_factory
    app.state.model_route_probe_transport = transport
    app.state.llm_self_check_timeout_seconds = timeout
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client
    app.state.model_route_probe_transport = None
    app.state.llm_self_check_timeout_seconds = None


def _create_payload(**overrides: object) -> dict:
    base = {
        "name": "backup-a",
        "provider": "openai-compatible",
        "modelName": "backup-model",
        "baseUrl": BASE_URL,
        "apiKeyRef": "TEST_BACKUP_KEY_A",
        "priority": 2,
    }
    base.update(overrides)
    return base


async def _create(client: httpx.AsyncClient, **overrides: object) -> dict:
    response = await client.post(
        ROUTES_URL, json=_create_payload(**overrides), headers=ADMIN_HEADERS
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _list(client: httpx.AsyncClient) -> dict:
    return (await client.get(ROUTES_URL, headers=ADMIN_HEADERS)).json()


async def _test_route(
    client: httpx.AsyncClient, route_id: str, headers: dict | None = None
) -> httpx.Response:
    return await client.post(
        f"{ROUTES_URL}/{route_id}/test",
        json={},
        headers=headers or ADMIN_HEADERS,
    )


async def test_auth_roles_not_found_and_d01_post_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with api_client(session_factory) as client:
        for method, path in [
            ("GET", ROUTES_URL),
            ("POST", ROUTES_URL),
            ("PATCH", f"{ROUTES_URL}/1"),
            ("POST", f"{ROUTES_URL}/1/test"),
        ]:
            body = _create_payload() if method == "POST" and path == ROUTES_URL else {}
            r_anon = await client.request(method, path, json=body)
            assert r_anon.status_code == 401 and r_anon.json()["code"] == "AUTH_EXPIRED"
            r_user = await client.request(method, path, json=body, headers=USER_HEADERS)
            assert r_user.status_code == 403 and r_user.json()["code"] == "FORBIDDEN"
            assert "X-Request-Id" in r_anon.headers

        r_admin = await client.get(ROUTES_URL, headers=ADMIN_HEADERS)
        assert r_admin.status_code == 200 and r_admin.json() == {"items": []}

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

    spec = app.openapi()
    assert "post" in spec["paths"]["/api/v1/admin/model-routes/{id}/test"]
    assert "get" not in spec["paths"]["/api/v1/admin/model-routes/{id}/test"]


async def test_create_list_contract_and_input_validation_atomicity(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_value = "sk-live-SUPERSECRET-123456"
    monkeypatch.setenv("TEST_BACKUP_KEY_A", secret_value)
    monkeypatch.setenv("TEST_BACKUP_KEY_B", secret_value)
    monkeypatch.setenv("EMPTY_KEY_VAR", "")

    async with api_client(session_factory) as client:
        second = await _create(
            client, name="later", priority=5, apiKeyRef="TEST_BACKUP_KEY_B"
        )
        first = await _create(client, name="earlier", priority=2)
        disabled_dup = await _create(
            client, name="disabled-same-prio", priority=2, enabled=False
        )

        assert second["id"].isdigit() and isinstance(second["id"], str)
        assert first["revision"] == 1 and first["healthStatus"] == "unknown"
        assert first["enabled"] is False and first["apiKeyRef"] == "TEST_BACKUP_KEY_A"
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
            (_create_payload(name="x", apiKeyRef="MISSING_ENV_REF"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", apiKeyRef="EMPTY_KEY_VAR"), 422, "INVALID_ROUTE"),
            (
                _create_payload(name="x", apiKeyRef="sk-abc123plaintext"),
                422,
                "INVALID_ROUTE",
            ),
            (_create_payload(name="x", apiKeyRef="lower-env-name"), 422, "INVALID_ROUTE"),
            (_create_payload(name="x", priority=True), 422, "VALIDATION_ERROR"),
            (_create_payload(name="x", priority=False), 422, "VALIDATION_ERROR"),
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
            (_create_payload(name="   "), 422, "VALIDATION_ERROR"),
        ]
        for payload, expected_status, expected_code in bad_cases:
            resp = await client.post(ROUTES_URL, json=payload, headers=ADMIN_HEADERS)
            assert resp.status_code == expected_status, payload
            assert resp.json()["code"] == expected_code, payload
            assert secret_value not in resp.text

        extra_field = _create_payload(name="x", apiSecret="forbidden")
        resp_extra = await client.post(ROUTES_URL, json=extra_field, headers=ADMIN_HEADERS)
        assert resp_extra.status_code == 422
        assert resp_extra.json()["code"] == "VALIDATION_ERROR"

        assert await _list(client) == before

        resp_reserved = await client.post(
            ROUTES_URL,
            json=_create_payload(name="res", priority=1, enabled=True),
            headers=ADMIN_HEADERS,
        )
        assert resp_reserved.status_code == 409
        assert resp_reserved.json()["code"] == "ROUTE_CONFLICT"


async def test_enable_probe_rule_and_priority_conflict_tc51(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_value = "sk-upstream-secret-777"
    monkeypatch.setenv("TEST_BACKUP_KEY_A", secret_value)
    monkeypatch.setenv("TEST_BACKUP_KEY_B", secret_value)

    def handler(request: httpx.Request) -> httpx.Response:
        if "9912" in str(request.url):
            return httpx.Response(500, text=f"vendor raw failure {secret_value}")
        return httpx.Response(200, json=_ok_body())

    async with api_client(
        session_factory, transport=httpx.MockTransport(handler)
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

        post_conflict = await client.post(
            ROUTES_URL,
            json=_create_payload(
                name="three", priority=2, apiKeyRef="TEST_BACKUP_KEY_B", enabled=True
            ),
            headers=ADMIN_HEADERS,
        )
        assert post_conflict.status_code == 409

        fail_create = await client.post(
            ROUTES_URL,
            json=_create_payload(
                name="fail-route",
                baseUrl="http://127.0.0.1:9912/v1",
                priority=4,
                enabled=True,
            ),
            headers=ADMIN_HEADERS,
        )
        assert fail_create.status_code == 409 and fail_create.json()["code"] == "NOT_READY"
        assert await _list(client) == listed_before


async def test_patch_if_match_validation_and_concurrency(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_BACKUP_KEY_A", "sk-key-value")
    async with api_client(session_factory) as client:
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

        r_empty = await client.patch(
            url, json={}, headers={**ADMIN_HEADERS, "If-Match": "1"}
        )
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
        final = await _list(client)
        assert final["items"][0]["revision"] == 3
        assert final["items"][0]["priority"] in (4, 5)


async def test_patch_atomic_failure_preserves_old_values_and_health(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_BACKUP_KEY_A", "sk-key-aaa")
    monkeypatch.setenv("TEST_BACKUP_KEY_B", "sk-key-bbb")
    ok_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_ok_body()))

    async with api_client(session_factory, transport=ok_transport) as client:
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
            json={"apiKeyRef": "ENV_NOT_SET_AT_ALL"},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
        )
        assert resp_env.status_code == 422 and resp_env.json()["code"] == "INVALID_ROUTE"
        assert await _list(client) == before

        resp_disabled_base = await client.patch(
            f"{ROUTES_URL}/{r2['id']}",
            json={"enabled": False, "baseUrl": "https://other-llm.example.com/v1"},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r2["revision"]}"'},
        )
        assert resp_disabled_base.status_code == 200, resp_disabled_base.text
        assert resp_disabled_base.json()["healthStatus"] == "unknown"

        bad_transport = httpx.MockTransport(
            lambda req: httpx.Response(500, json={"error": "boom"})
        )
        app.state.model_route_probe_transport = bad_transport
        items = (await _list(client))["items"]
        r1_fresh = next(item for item in items if item["id"] == r1["id"])
        resp_bad_base = await client.patch(
            f"{ROUTES_URL}/{r1_fresh['id']}",
            json={"baseUrl": "https://new-endpoint.example.com/v1"},
            headers={**ADMIN_HEADERS, "If-Match": f'"{r1_fresh["revision"]}"'},
        )
        assert resp_bad_base.status_code == 409
        items_after = (await _list(client))["items"]
        assert next(item for item in items_after if item["id"] == r1["id"]) == r1_fresh


async def test_last_effective_primary_protection_pure_and_concurrent(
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

    monkeypatch.setenv("TEST_BACKUP_KEY_A", "sk-key-aaa")
    monkeypatch.setenv("TEST_BACKUP_KEY_B", "sk-key-bbb")
    ok_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_ok_body()))

    async with api_client(session_factory, transport=ok_transport) as client:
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


async def test_probe_endpoint_contract_health_persistence_and_leak_safety(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_value = "sk-live-LEAK-CHECK-ABCDEF987654"
    vendor_marker = "VENDOR_RAW_BODY_SHOULD_NEVER_LEAK"
    monkeypatch.setenv("TEST_BACKUP_KEY_A", secret_value)

    mode = {"status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == f"Bearer {secret_value}"
        body = json.loads(request.content.decode())
        assert body["max_tokens"] <= 16 and body["stream"] is False
        if mode["status"] == 200:
            return httpx.Response(200, json=_ok_body())
        if mode["status"] == 599:
            raise httpx.ReadTimeout(f"timeout with {secret_value} {vendor_marker}", request=request)
        return httpx.Response(
            mode["status"],
            headers={"X-Vendor-Header": vendor_marker},
            text=f"{vendor_marker} bad key {secret_value}",
        )

    async with api_client(
        session_factory, transport=httpx.MockTransport(handler), timeout=0.3
    ) as client:
        row = await _create(client)
        route_url = f"{ROUTES_URL}/{row['id']}"

        r_extra = await client.post(
            f"{route_url}/test", json={"verbose": True}, headers=ADMIN_HEADERS
        )
        assert r_extra.status_code == 422

        r_unauth = await client.post(f"{route_url}/test", json={})
        assert r_unauth.status_code == 401

        caplog.set_level(logging.DEBUG)
        ok_resp = await _test_route(client, row["id"])
        assert ok_resp.status_code == 200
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
        assert (await _list(client))["items"][0]["healthStatus"] == "healthy"

        for bad_status in (401, 500, 599):
            mode["status"] = bad_status
            caplog.clear()
            fail_resp = await _test_route(client, row["id"])
            assert fail_resp.status_code == 200
            fail_data = fail_resp.json()
            assert fail_data["healthy"] is False
            assert fail_data["errorCode"] in {"LLM_UNAVAILABLE", "INVALID_ROUTE"}
            assert isinstance(fail_data["latencyMs"], int) and fail_data["latencyMs"] >= 0
            assert secret_value not in fail_resp.text
            assert vendor_marker not in fail_resp.text
            assert secret_value not in caplog.text
            assert vendor_marker not in caplog.text
            assert (await _list(client))["items"][0]["healthStatus"] == "unhealthy"

        monkeypatch.setenv("TEST_BACKUP_KEY_A", "")
        caplog.clear()
        missing_env_resp = await _test_route(client, row["id"])
        assert missing_env_resp.status_code == 200
        assert missing_env_resp.json()["healthy"] is False
        assert missing_env_resp.json()["errorCode"] == "INVALID_ROUTE"
        assert secret_value not in missing_env_resp.text and secret_value not in caplog.text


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
        "ref": "GOOD_KEY",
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
        "VALUES (:n, 'openai-compatible', 'https://a.example.com', 'm', 'GOOD_KEY', 9, :e)"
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
