"""运行时模型准入冷启动有界补齐探测纯单测（0 数据库、0 skipped）。"""

from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.integrations.route_resolver import (
    ConsecutiveHealthGate,
    RuntimeRouteResolution,
    build_primary_route_config,
)
from app.modules.chat import ask_service

JWT_SECRET = "u" * 40


def _settings() -> Settings:
    return Settings(
        jwt_secret=JWT_SECRET,
        database_url="postgresql+asyncpg://campusqa_app:test-pw@127.0.0.1:5432/campusqa",
        deepseek_base_url="https://api.deepseek.com",
        deepseek_api_key="sk-coldstart-unit-test-key",
        deepseek_model="deepseek-chat",
        llm_self_check_timeout_seconds=2.0,
        llm_connect_timeout_seconds=1.0,
        _env_file=None,
    )


class _FakeAsyncSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *args: object) -> None:
        return None


class _FakeEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture
def patched_route_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_service, "create_async_engine", lambda *a, **k: _FakeEngine())
    monkeypatch.setattr(ask_service, "AsyncSession", lambda *a, **k: _FakeAsyncSession())

    async def fake_resolve(session: object, *, settings: object) -> RuntimeRouteResolution:
        route = build_primary_route_config(settings)  # type: ignore[arg-type]
        return RuntimeRouteResolution(routes=[route], skipped=[], revisions={route.name: 1})

    monkeypatch.setattr(ask_service, "resolve_runtime_routes", fake_resolve)


def _ok_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
            ]
        },
    )


async def test_cold_start_healthy_upstream_admits_within_first_request(
    patched_route_resolution: None,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _ok_response()

    gate = ConsecutiveHealthGate()
    provider = ask_service.RuntimeModelProvider(
        _settings(), gate, transport=httpx.MockTransport(handler)
    )
    router, reason = await provider.acquire_router()
    assert router is not None and reason is None
    assert calls == gate.required_successes
    route = build_primary_route_config(_settings())
    assert gate.streak(route.name) == gate.required_successes and gate.is_admitted(route.name)


async def test_already_admitted_route_does_not_reprobe_on_each_ask(
    patched_route_resolution: None,
) -> None:
    settings = _settings()
    route = build_primary_route_config(settings)
    gate = ConsecutiveHealthGate()
    gate.reconcile([route], {route.name: 1})
    gate.record_result(route.name, True)
    gate.record_result(route.name, True)
    assert gate.admits_route(route, 1)

    def forbidden_handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("admitted route must not trigger pre-ask health probe")

    provider = ask_service.RuntimeModelProvider(
        settings, gate, transport=httpx.MockTransport(forbidden_handler)
    )
    router, reason = await provider.acquire_router()
    assert router is not None and reason is None


async def test_cold_start_persistent_upstream_failure_stays_bounded_and_unadmitted(
    patched_route_resolution: None,
) -> None:
    calls = 0

    def failing_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": "upstream down"})

    gate = ConsecutiveHealthGate()
    provider = ask_service.RuntimeModelProvider(
        _settings(), gate, transport=httpx.MockTransport(failing_handler)
    )
    router, reason = await provider.acquire_router()
    assert router is None and reason == "health_pending"
    assert calls == gate.required_successes
    route = build_primary_route_config(_settings())
    assert not gate.is_admitted(route.name)


async def test_flapping_route_alternating_success_and_failure_never_admits(
    patched_route_resolution: None,
) -> None:
    responses = [200, 503, 200, 503]
    idx = 0

    def flapping_handler(request: httpx.Request) -> httpx.Response:
        nonlocal idx
        status = responses[idx % len(responses)]
        idx += 1
        if status != 200:
            return httpx.Response(status)
        return _ok_response()

    gate = ConsecutiveHealthGate()
    provider = ask_service.RuntimeModelProvider(
        _settings(), gate, transport=httpx.MockTransport(flapping_handler)
    )
    router, reason = await provider.acquire_router()
    route = build_primary_route_config(_settings())
    assert router is None and reason == "health_pending"
    assert gate.streak(route.name) == 0 and not gate.is_admitted(route.name)


async def test_router_engine_reused_for_same_loop_and_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[object] = []

    def fake_engine(*args: object, **kwargs: object) -> _FakeEngine:
        created.append((args, kwargs))
        return _FakeEngine()

    monkeypatch.setattr(ask_service, "create_async_engine", fake_engine)
    monkeypatch.setattr(ask_service, "AsyncSession", lambda *a, **k: _FakeAsyncSession())

    async def fake_resolve(session: object, *, settings: object) -> RuntimeRouteResolution:
        route = build_primary_route_config(settings)  # type: ignore[arg-type]
        return RuntimeRouteResolution(routes=[route], skipped=[], revisions={route.name: 1})

    monkeypatch.setattr(ask_service, "resolve_runtime_routes", fake_resolve)
    ask_service._ROUTER_ENGINES.clear()

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return _ok_response()

    gate = ConsecutiveHealthGate()
    settings = _settings()
    provider = ask_service.RuntimeModelProvider(
        settings, gate, transport=httpx.MockTransport(ok_handler)
    )
    first, first_reason = await provider.acquire_router()
    second, second_reason = await provider.acquire_router()
    assert first is not None and first_reason is None
    assert second is not None and second_reason is None
    assert len(created) == 1
    assert created[0][1] == {
        "pool_pre_ping": True,
        "pool_size": 2,
        "max_overflow": 2,
        "pool_timeout": 5.0,
        "pool_recycle": 300,
    }
    await ask_service.dispose_router_engines()
