"""A01 模型密钥外送/SSRF 与 A02 生产 JWT 配置纯单测（无 DB、MockTransport）。"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from campusqa_shared.llm.llm_errors import LlmConfigurationError, LlmHttpStatusError
from campusqa_shared.llm.llm_types import LlmRouteConfig
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient
from campusqa_shared.model_route_rules import (
    RouteRuleError,
    resolve_registered_model_key,
)
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.integrations.route_resolver import PRIMARY_ROUTE_NAME, build_primary_route_config

MODEL_SENTINEL = "model-key-value-7f3a9c4e"
REGISTERED_URL = "https://api.example.com/v1"
MESSAGES = [{"role": "user", "content": "测试问题"}]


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

    monkeypatch.setenv("JWT_SECRET", "dev-only-" + "a" * 32)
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
    descriptor, temporary = tempfile.mkstemp(prefix="campusqa-config-", suffix=".env")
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
    descriptor, temporary = tempfile.mkstemp(prefix="campusqa-config-", suffix=".env")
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
    approved = {"LLM_OK": REGISTERED_URL, "DEEPSEEK_API_KEY": "https://api.deepseek.com/v1"}
    source = {
        "LLM_OK": SecretStr(MODEL_SENTINEL),
        "DEEPSEEK_API_KEY": SecretStr(MODEL_SENTINEL),
    }
    assert (
        resolve_registered_model_key(
            "LLM_OK", REGISTERED_URL, approved_map=approved, secret_source=source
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
            REGISTERED_URL,
            approved_map={"LLM_ENV_ONLY": REGISTERED_URL},
            secret_source={},
        )
    assert exc_info.value.status_code == 422 and exc_info.value.field == "apiKeyRef"
    assert MODEL_SENTINEL not in str(exc_info.value)

    with pytest.raises(RouteRuleError) as unregistered:
        resolve_registered_model_key(
            "LLM_UNREGISTERED",
            REGISTERED_URL,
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
def test_resolve_rejects_forbidden_and_non_namespaced_refs(ref: str) -> None:
    with pytest.raises(RouteRuleError) as exc_info:
        resolve_registered_model_key(
            ref,
            REGISTERED_URL,
            approved_map={ref: REGISTERED_URL},
            secret_source={ref: SecretStr(MODEL_SENTINEL)},
        )
    assert exc_info.value.status_code == 422 and exc_info.value.field == "apiKeyRef"
    assert MODEL_SENTINEL not in str(exc_info.value)


def test_primary_route_builder_uses_settings_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", MODEL_SENTINEL)
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    settings = Settings(_env_file=None)
    route = build_primary_route_config(settings)
    assert route.name == PRIMARY_ROUTE_NAME
    assert route.api_key_env == "DEEPSEEK_API_KEY"
    assert route.api_key.get_secret_value() == MODEL_SENTINEL
    assert MODEL_SENTINEL not in repr(route)

    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(LlmConfigurationError):
        build_primary_route_config(Settings(_env_file=None))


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
            base_url=REGISTERED_URL,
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
