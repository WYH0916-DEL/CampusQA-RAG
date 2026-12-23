"""A01 模型密钥外送/SSRF 与 A02 生产 JWT 配置纯单测（无 DB、MockTransport）。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.llm.llm_errors import LlmHttpStatusError
from campusqa_shared.llm.llm_types import LlmRouteConfig
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient
from campusqa_shared.model_route_rules import (
    RouteRuleError,
    resolve_registered_model_key,
)
from pydantic import SecretStr, ValidationError

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.operations import Operation, append_model_route_audit
from app.db.session import get_db_session
from app.main import create_app
from app.modules.model_routes import service

MODEL_SENTINEL = "model-key-sentinel-4c2e9a"
BASE_URL = "https://api.example.com/v1"
ROUTES_URL = "/api/v1/admin/model-routes"
MESSAGES = [{"role": "user", "content": "测试问题"}]
JWT_SECRET = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def clean_settings_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key in list(os.environ):
        if key.startswith(
            ("LLM_", "DEEPSEEK_", "AGNES_", "CAMPUSQA_", "JWT_", "A08_", "ENVIRONMENT")
        ):
            monkeypatch.delenv(key, raising=False)
    yield


@pytest.mark.parametrize("environment", ["development", "test"])
def test_non_production_empty_jwt_secret_is_allowed(environment: str) -> None:
    settings = Settings(_env_file=None, environment=environment, jwt_secret=SecretStr(""))
    assert settings.jwt_secret.get_secret_value() == ""


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "a" * 31,
        "密" * 10,
        "dev-only-" + "a" * 32,
        "change-me-" + "a" * 32,
        "password-" + "a" * 32,
        "test-only-" + "a" * 32,
        "your-secret-placeholder-example-" + "a" * 32,
    ],
)
def test_production_rejects_empty_short_and_weak_jwt_secret(secret: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", jwt_secret=SecretStr(secret))


def test_production_accepts_strong_32_byte_jwt_secret() -> None:
    strong = "abcdefghijklmnopqrstuvwxyz012345"
    settings = Settings(_env_file=None, environment="production", jwt_secret=SecretStr(strong))
    assert settings.jwt_secret.get_secret_value() == strong


def test_production_environment_variable_empty_and_weak_secret_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("JWT_SECRET", "")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "change-me-" + "a" * 32)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not-json",
        "null",
        "[]",
        '"abc"',
        '{"LLM_OK": ""}',
        '{"LLM_OK": "not-a-url"}',
        '{"LLM_OK": "https://user:pw@example.com/v1"}',
        '{"LLM_OK": "https://example.com/v1?api_key=1"}',
        '{"LLM_OK": "http://external.example.com/v1"}',
        '{"JWT_SECRET": "https://api.example.com/v1"}',
        '{"DATABASE_URL": "https://api.example.com/v1"}',
        '{"CAMPUSQA_MODEL_ROUTE_KEYS": "https://api.example.com/v1"}',
        '{"A08_USER_DATABASE_URL": "https://api.example.com/v1"}',
        '{"LEGACY_REF": "https://api.example.com/v1"}',
        '{"PLAIN_KEY": "https://api.example.com/v1"}',
        '{"lower-env-name": "https://api.example.com/v1"}',
    ],
)
def test_settings_rejects_invalid_model_route_keys(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("CAMPUSQA_MODEL_ROUTE_KEYS", raw)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_temporary_dotenv_and_process_env_load_same_model_key_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix="campusqa-route-", suffix=".env")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(
                "\n".join(
                    [
                        f"LLM_TEMP_KEY={MODEL_SENTINEL}",
                        f"DEEPSEEK_API_KEY={MODEL_SENTINEL}",
                        f"JWT_SECRET={'j' * 40}",
                        "CAMPUSQA_UNRELATED=not-a-model-key",
                        "A08_UNRELATED=not-a-model-key",
                    ]
                )
                + "\n"
            )
        env_file = Path(temporary)
        from_dotenv = Settings(_env_file=env_file)
        dotenv_values = from_dotenv.model_api_key_values()
        assert dotenv_values["LLM_TEMP_KEY"].get_secret_value() == MODEL_SENTINEL
        assert dotenv_values["DEEPSEEK_API_KEY"].get_secret_value() == MODEL_SENTINEL
        assert from_dotenv.deepseek_api_key.get_secret_value() == MODEL_SENTINEL
        assert "JWT_SECRET" not in dotenv_values
        assert "CAMPUSQA_UNRELATED" not in dotenv_values
        assert "A08_UNRELATED" not in dotenv_values
        dumped = repr(from_dotenv) + from_dotenv.model_dump_json()
        assert MODEL_SENTINEL not in dumped

        monkeypatch.setenv("LLM_TEMP_KEY", MODEL_SENTINEL)
        monkeypatch.setenv("DEEPSEEK_API_KEY", MODEL_SENTINEL)
        from_env = Settings(_env_file=None)
        env_values = from_env.model_api_key_values()
        assert (
            env_values["LLM_TEMP_KEY"].get_secret_value()
            == dotenv_values["LLM_TEMP_KEY"].get_secret_value()
        )
        assert (
            env_values["DEEPSEEK_API_KEY"].get_secret_value()
            == dotenv_values["DEEPSEEK_API_KEY"].get_secret_value()
        )
        assert (
            from_env.deepseek_api_key.get_secret_value()
            == from_dotenv.deepseek_api_key.get_secret_value()
        )
        assert MODEL_SENTINEL not in repr(from_env) + from_env.model_dump_json()
    finally:
        Path(temporary).unlink(missing_ok=True)


def test_process_env_overrides_dotenv_for_same_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix="campusqa-route-", suffix=".env")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(f"LLM_TEMP_KEY={'d' * 40}\n")
        env_file = Path(temporary)
        monkeypatch.setenv("LLM_TEMP_KEY", "e" * 40)
        settings = Settings(_env_file=env_file)
        assert settings.model_api_key_values()["LLM_TEMP_KEY"].get_secret_value() == "e" * 40
    finally:
        Path(temporary).unlink(missing_ok=True)


def test_resolve_registered_model_key_uses_only_explicit_map_and_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approved = {"LLM_OK": BASE_URL, "DEEPSEEK_API_KEY": "https://api.deepseek.com/v1"}
    source = {
        "LLM_OK": SecretStr(MODEL_SENTINEL),
        "DEEPSEEK_API_KEY": SecretStr(MODEL_SENTINEL),
    }
    assert (
        resolve_registered_model_key(
            "LLM_OK", BASE_URL, approved_map=approved, secret_source=source
        )
        == MODEL_SENTINEL
    )
    assert (
        resolve_registered_model_key(
            "DEEPSEEK_API_KEY",
            "https://api.deepseek.com/v1",
            approved_map=approved,
            secret_source=source,
        )
        == MODEL_SENTINEL
    )

    monkeypatch.setenv("LLM_ENV_ONLY", MODEL_SENTINEL)
    with pytest.raises(RouteRuleError) as exc_info:
        resolve_registered_model_key(
            "LLM_ENV_ONLY",
            BASE_URL,
            approved_map={"LLM_ENV_ONLY": BASE_URL},
            secret_source={},
        )
    assert exc_info.value.status_code == 422 and exc_info.value.field == "apiKeyRef"
    assert MODEL_SENTINEL not in str(exc_info.value)

    with pytest.raises(RouteRuleError) as unregistered:
        resolve_registered_model_key(
            "LLM_UNREGISTERED",
            BASE_URL,
            approved_map=approved,
            secret_source={**source, "LLM_UNREGISTERED": MODEL_SENTINEL},
        )
    assert unregistered.value.status_code == 422 and unregistered.value.field == "apiKeyRef"

    with pytest.raises(RouteRuleError) as mismatch:
        resolve_registered_model_key(
            "LLM_OK",
            "https://other.example.com/v1",
            approved_map=approved,
            secret_source=source,
        )
    assert mismatch.value.status_code == 422
    assert MODEL_SENTINEL not in str(mismatch.value)


@pytest.mark.parametrize(
    "ref",
    [
        "JWT_SECRET",
        "DATABASE_URL",
        "CAMPUSQA_MODEL_ROUTE_KEYS",
        "CAMPUSQA_DB_RUNTIME_PASSWORD",
        "A08_SOME_DATABASE_URL",
        "LEGACY_REF",
        "PLAIN_KEY",
        "UPPER_KEY",
    ],
)
def test_merged_fields_reject_forbidden_refs_with_422_and_no_secret(ref: str) -> None:
    approved = {"LLM_REGISTERED": BASE_URL}
    secret_source = {
        "LLM_REGISTERED": SecretStr(MODEL_SENTINEL),
        ref: SecretStr(MODEL_SENTINEL),
    }
    with pytest.raises(AppError) as exc_info:
        service._validate_merged_fields(
            name="route",
            provider="openai-compatible",
            base_url=BASE_URL,
            api_key_ref=ref,
            priority=2,
            enabled=False,
            approved_map=approved,
            secret_source=secret_source,
        )
    assert exc_info.value.status_code == 422 and exc_info.value.code == "INVALID_ROUTE"
    assert MODEL_SENTINEL not in str(exc_info.value)
    assert MODEL_SENTINEL not in json.dumps(exc_info.value.details, ensure_ascii=False)


def test_merged_fields_reject_unregistered_ref_and_base_url_mismatch() -> None:
    approved = {"LLM_REGISTERED": BASE_URL}
    secret_source = {
        "LLM_REGISTERED": SecretStr(MODEL_SENTINEL),
        "LLM_UNREGISTERED": SecretStr(MODEL_SENTINEL),
    }
    for ref, base_url, expected_field in (
        ("LLM_UNREGISTERED", BASE_URL, "apiKeyRef"),
        ("LLM_REGISTERED", "https://other.example.com/v1", "baseUrl"),
    ):
        with pytest.raises(AppError) as exc_info:
            service._validate_merged_fields(
                name="route",
                provider="openai-compatible",
                base_url=base_url,
                api_key_ref=ref,
                priority=2,
                enabled=False,
                approved_map=approved,
                secret_source=secret_source,
            )
        assert exc_info.value.status_code == 422 and exc_info.value.code == "INVALID_ROUTE"
        assert exc_info.value.details == [
            {"field": expected_field, "message": exc_info.value.message}
        ]
        assert MODEL_SENTINEL not in json.dumps(exc_info.value.details, ensure_ascii=False)


async def test_save_validation_rejects_unsafe_refs_with_422_and_zero_upstream_calls(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("CAMPUSQA_MODEL_ROUTE_KEYS", json.dumps({"LLM_REGISTERED": BASE_URL}))
    monkeypatch.setenv("LLM_REGISTERED", MODEL_SENTINEL)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@127.0.0.1:5432/db")
    monkeypatch.setenv("A08_USER_DATABASE_URL", "postgresql://user:pw@127.0.0.1:5432/db")
    get_settings.cache_clear()
    app = create_app()

    user = User(id=3, username="admin", role="admin", nickname="管理员")
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = user
    app.state.auth_store = store
    probe_calls = 0

    def probe_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal probe_calls
        probe_calls += 1
        return httpx.Response(200, json={})

    app.state.model_route_probe_transport = httpx.MockTransport(probe_handler)
    app.state.llm_self_check_timeout_seconds = 1.0

    dummy_session = AsyncMock()

    async def fake_db_session():
        yield dummy_session

    async def fake_reserve(*_args, **_kwargs) -> Operation:
        return Operation(id=1, status="processing", updated_at=datetime.now(UTC), row_version="1")

    app.dependency_overrides[get_db_session] = fake_db_session
    monkeypatch.setattr(service, "reserve_operation", fake_reserve)
    monkeypatch.setattr(service, "fail_operation", AsyncMock())

    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=JWT_SECRET,
    )
    cases = [
        ("JWT_SECRET", BASE_URL),
        ("DATABASE_URL", BASE_URL),
        ("CAMPUSQA_MODEL_ROUTE_KEYS", BASE_URL),
        ("CAMPUSQA_DB_RUNTIME_PASSWORD", BASE_URL),
        ("A08_SOME_DATABASE_URL", BASE_URL),
        ("LEGACY_REF", BASE_URL),
        ("LLM_UNREGISTERED", BASE_URL),
        ("LLM_REGISTERED", "https://other.example.com/v1"),
    ]
    caplog.set_level(logging.DEBUG)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for ref, base_url in cases:
                response = await client.post(
                    ROUTES_URL,
                    json={
                        "name": "no-db-route",
                        "provider": "openai-compatible",
                        "modelName": "model",
                        "baseUrl": base_url,
                        "apiKeyRef": ref,
                        "priority": 2,
                    },
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Idempotency-Key": str(uuid4()),
                    },
                )
                assert response.status_code == 422, (ref, response.text)
                body = response.json()
                assert body["code"] == "INVALID_ROUTE"
                assert MODEL_SENTINEL not in response.text
                assert JWT_SECRET not in response.text
                assert MODEL_SENTINEL not in caplog.text
                assert JWT_SECRET not in caplog.text
    finally:
        get_settings.cache_clear()
    assert probe_calls == 0
    assert dummy_session.execute.await_count == 0


async def test_probe_route_once_redacts_sentinel_from_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0
    raw_marker = "RAW_UPSTREAM_BODY_MARKER"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text=f"{raw_marker} {MODEL_SENTINEL}")
        raise httpx.ReadTimeout(f"{raw_marker} {MODEL_SENTINEL}", request=request)

    route = LlmRouteConfig(
        name="probe-route",
        base_url=BASE_URL,
        model="model",
        api_key_env="LLM_PROBE_KEY",
        api_key=SecretStr(MODEL_SENTINEL),
        priority=2,
    )
    caplog.set_level(logging.DEBUG)
    transport = httpx.MockTransport(handler)
    healthy, _latency, code = await service.probe_route_once(
        route, timeout_seconds=1.0, transport=transport
    )
    assert healthy is False and code == "LLM_UNAVAILABLE"
    healthy2, _latency2, code2 = await service.probe_route_once(
        route, timeout_seconds=1.0, transport=transport
    )
    assert healthy2 is False and code2 == "LLM_UNAVAILABLE"
    assert calls == 2
    assert MODEL_SENTINEL not in caplog.text and raw_marker not in caplog.text


async def test_probe_audit_whitelist_drops_sentinel_and_raw_error_fields() -> None:
    captured: dict[str, object] = {}

    class _Result:
        def scalar_one(self) -> int:
            return 7

    class _Session:
        async def execute(self, statement: object, params: dict[str, object]) -> _Result:
            captured["statement"] = statement
            captured["params"] = params
            return _Result()

    now = datetime.now(UTC).isoformat()
    audit_id = await append_model_route_audit(
        _Session(),  # type: ignore[arg-type]
        actor_id=3,
        action="test",
        target_id=1,
        request_id="a" * 32,
        detail={
            "healthy": False,
            "latencyMs": 12,
            "checkedAt": now,
            "errorCode": "LLM_UNAVAILABLE",
            "before": {
                "enabled": False,
                "priority": 2,
                "healthStatus": "unknown",
                "revision": 1,
            },
            "after": {
                "enabled": False,
                "priority": 2,
                "healthStatus": "unhealthy",
                "revision": 1,
            },
            "apiKey": MODEL_SENTINEL,
            "errorMessage": f"raw upstream diagnostic {MODEL_SENTINEL}",
        },
    )
    assert audit_id == 7
    recorded = json.dumps(captured["params"], ensure_ascii=False, default=str)
    assert MODEL_SENTINEL not in recorded
    assert "raw upstream diagnostic" not in recorded
    assert "model_route.test" in recorded


def test_client_does_not_follow_302_and_never_calls_second_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[httpx.URL] = []
    second_url = "https://redirect-target.example.com/v1/chat/completions"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if request.url.host == "api.example.com":
            return httpx.Response(
                302,
                headers={"Location": second_url},
                text=f"redirect body {MODEL_SENTINEL}",
            )
        return httpx.Response(
            200,
            json={
                "model": "m",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "不应到达"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    async def run() -> None:
        route = LlmRouteConfig(
            name="redirect-check",
            base_url=BASE_URL,
            model="m",
            api_key_env="LLM_REDIRECT_KEY",
            api_key=SecretStr(MODEL_SENTINEL),
            priority=2,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as shared:
            async with OpenAICompatibleChatClient(route, client=shared, max_retries=0) as client:
                assert client._client is not None
                assert client._client.follow_redirects is False
                await client.complete(messages=MESSAGES)

    caplog.set_level(logging.DEBUG)
    with pytest.raises(LlmHttpStatusError) as exc_info:
        asyncio.run(run())
    assert exc_info.value.upstream_status == 302
    assert exc_info.value.code == "LLM_UNAVAILABLE"
    assert len(calls) == 1 and calls[0].host == "api.example.com"
    assert all(call.host != "redirect-target.example.com" for call in calls)
    assert MODEL_SENTINEL not in str(exc_info.value)
    assert MODEL_SENTINEL not in caplog.text


def test_invalid_model_route_keys_json_raises_settings_error_not_silent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAMPUSQA_MODEL_ROUTE_KEYS", "{invalid")
    with pytest.raises(ValueError):
        Settings(_env_file=None)
