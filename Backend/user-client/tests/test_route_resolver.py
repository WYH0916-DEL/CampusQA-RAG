"运行时路由组装、首句前切换、断流禁拼接、attempts 落账脱敏测试。"

from __future__ import annotations

import json
import logging

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.integrations.health_gate import ConsecutiveHealthGate
from app.integrations.llm_errors import (
    LlmConfigurationError,
    LlmError,
    LlmStreamInterruptedError,
)
from app.integrations.llm_types import LlmStreamEventType
from app.integrations.route_resolver import (
    PRIMARY_ROUTE_NAME,
    build_model_attempts_trace,
    build_runtime_router,
    refresh_runtime_route_health,
    resolve_runtime_routes,
    serialize_model_attempts,
)

PRIMARY_KEY = "sk-deepseek-PRIMARY-SECRET-1111"
BACKUP_KEY = "sk-agnes-BACKUP-SECRET-2222"
PRIMARY_BASE = "https://primary.example.com/v1"
BACKUP_BASE = "https://backup.example.com/v1"
SHARED_PRIMARY_ORIGIN = "https://primary.example.com/other/v1"
MESSAGES = [{"role": "user", "content": "校园卡如何补办？"}]


def _settings(monkeypatch: pytest.MonkeyPatch, *, max_retries: int = 0) -> Settings:
    monkeypatch.setenv("DEEPSEEK_API_KEY", PRIMARY_KEY)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", PRIMARY_BASE)
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_BACKUP_KEY_REF", BACKUP_KEY)
    monkeypatch.setenv(
        "CAMPUSQA_MODEL_ROUTE_KEYS",
        json.dumps(
            {
                "LLM_BACKUP_KEY_REF": BACKUP_BASE,
                "LLM_NO_SUCH_ENV_KEY": BACKUP_BASE,
                "LLM_SHARED_ORIGIN_KEY": SHARED_PRIMARY_ORIGIN,
            }
        ),
    )
    return Settings(llm_max_retries=max_retries, llm_retry_backoff_seconds=0)


async def _insert_route(
    session: AsyncSession,
    *,
    name: str,
    priority: int,
    enabled: bool = True,
    api_key_ref: str = "LLM_BACKUP_KEY_REF",
    base_url: str = BACKUP_BASE,
    model_name: str = "backup-model",
    health_status: str = "healthy",
) -> None:
    await session.execute(
        text(
            "INSERT INTO model_routes "
            "(name, provider, base_url, model_name, api_key_ref, priority, health_status, enabled) "
            "VALUES (:n, 'openai-compatible', :b, :m, :r, :p, :h, :e)"
        ),
        {
            "n": name,
            "b": base_url,
            "m": model_name,
            "r": api_key_ref,
            "p": priority,
            "h": health_status,
            "e": enabled,
        },
    )


def _non_stream_ok(text: str, model: str = "backup-model") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "cmpl-1",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
        },
    )


async def _admitted_gate(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> ConsecutiveHealthGate:
    gate = ConsecutiveHealthGate()
    probe_transport = httpx.MockTransport(lambda _: _non_stream_ok("正常"))
    for _ in range(2):
        await refresh_runtime_route_health(
            session_factory, gate, settings=settings, transport=probe_transport
        )
    return gate


def _sse_chunk(delta: dict, finish_reason: str | None = None) -> bytes:
    choice: dict = {"index": 0, "delta": delta, "finish_reason": finish_reason}
    payload = {"model": "backup-model", "choices": [choice]}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


class FailingByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], error: Exception) -> None:
        self._chunks = chunks
        self._error = error

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        for chunk in self._chunks:
            yield chunk
        raise self._error

    async def aclose(self) -> None:
        pass


async def test_resolver_reads_db_enabled_only_and_handles_missing_key_and_primary_priority(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_TRUST_ENV", "false")
    monkeypatch.setenv("LLM_UNRELATED_CREDENTIAL", "test fixture value")
    monkeypatch.setenv("LLM_SHARED_ORIGIN_KEY", "synthetic shared origin credential")
    # Settings 是统一密钥读取源的快照：先配置进程环境，再构造本次运行时 Settings。
    settings = _settings(monkeypatch)
    async with session_factory() as session:
        await _insert_route(session, name="db-prio-5", priority=5)
        await _insert_route(session, name="db-prio-3", priority=3)
        await _insert_route(
            session, name="db-disabled", priority=4, enabled=False, api_key_ref="LLM_DISABLED_KEY"
        )
        await _insert_route(
            session, name="db-missing-key", priority=6, api_key_ref="LLM_NO_SUCH_ENV_KEY"
        )
        await _insert_route(
            session,
            name="db-unregistered-key",
            priority=7,
            api_key_ref="LLM_UNRELATED_CREDENTIAL",
        )
        await _insert_route(
            session, name="db-unregistered-address", priority=8, base_url="https://other.example/v1"
        )
        await _insert_route(session, name="db-unhealthy", priority=9, health_status="unhealthy")
        await _insert_route(session, name="db-unchecked", priority=10, health_status="unknown")
        await _insert_route(
            session,
            name="db-same-origin",
            priority=11,
            api_key_ref="LLM_SHARED_ORIGIN_KEY",
            base_url=SHARED_PRIMARY_ORIGIN,
        )
        await session.commit()

    async with session_factory() as session:
        resolution = await resolve_runtime_routes(session, settings=settings)

    assert all(not route.trust_env for route in resolution.routes)
    names = [r.name for r in resolution.routes]
    assert names == [PRIMARY_ROUTE_NAME, "db-prio-3", "db-prio-5"]
    assert [r.priority for r in resolution.routes] == [1, 3, 5]
    assert resolution.routes[2].api_key.get_secret_value() == BACKUP_KEY

    skipped_by_name = {s["routeName"]: s["reason"] for s in resolution.skipped}
    assert skipped_by_name["db-missing-key"] == "API_KEY_REF_UNCONFIGURED"
    assert skipped_by_name["db-unregistered-key"] == "API_KEY_REF_UNCONFIGURED"
    assert skipped_by_name["db-unregistered-address"] == "INVALID_BASE_URL"
    assert skipped_by_name["db-unhealthy"] == "ROUTE_NOT_HEALTHY"
    assert skipped_by_name["db-unchecked"] == "ROUTE_NOT_HEALTHY"
    assert skipped_by_name["db-same-origin"] == "SHARED_PRIMARY_ORIGIN"
    assert "db-disabled" not in skipped_by_name

    # repr 与日志不含明文 key
    for cfg in resolution.routes:
        assert cfg.api_key.get_secret_value() not in repr(cfg)


async def test_ac_a08_01_missing_primary_or_backup_explicit_error_and_no_infinite_retry(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_MODEL", "")
    with pytest.raises(LlmConfigurationError) as exc_info:
        from app.integrations.route_resolver import build_primary_route_config

        build_primary_route_config(Settings())
    assert exc_info.value.code == "LLM_UNAVAILABLE"

    # 只有环境主路由（无 DB 备用）：主失败时有限尝试后明确失败，code=LLM_UNAVAILABLE
    calls = {"primary": 0, "backup": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary.example.com" in str(request.url):
            calls["primary"] += 1
            raise httpx.ConnectError("primary down", request=request)
        calls["backup"] += 1
        return _non_stream_ok("backup")

    gate = await _admitted_gate(session_factory, settings)
    async with session_factory() as session:
        router = await build_runtime_router(
            session, health_gate=gate, settings=settings, transport=httpx.MockTransport(handler)
        )
        async with router:
            assert router.enabled_route_names == [PRIMARY_ROUTE_NAME]
            with pytest.raises(LlmError) as fail_exc:
                await router.complete(messages=MESSAGES)
            assert fail_exc.value.code == "LLM_UNAVAILABLE"
            assert calls["primary"] == 1  # max_retries=0，不无限重试

        # require_backup=True 且未配置启用备用 -> 明确报未配置备用
        with pytest.raises(LlmConfigurationError) as backup_exc:
            await build_runtime_router(
                session, health_gate=gate, settings=settings, require_backup=True
            )
        assert backup_exc.value.code == "LLM_UNAVAILABLE"


async def test_tc52_pre_body_failover_to_db_backup_with_attempt_trace(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = _settings(monkeypatch, max_retries=0)
    async with session_factory() as session:
        await _insert_route(session, name="approved-backup", priority=2)
        await session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary.example.com" in str(request.url):
            raise httpx.ConnectError(f"connect failed {PRIMARY_KEY}", request=request)
        assert "backup.example.com" in str(request.url)
        assert request.headers["Authorization"] == f"Bearer {BACKUP_KEY}"
        final_frame = (
            'data: {"model":"backup-model","choices":[{"index":0,"delta":{},'
            '"finish_reason":"stop"}],"usage":{"prompt_tokens":11,"completion_tokens":7,'
            '"total_tokens":18}}\n\ndata: [DONE]\n\n'
        )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=_sse_chunk({"content": "备用完整回答"}) + final_frame.encode(),
        )

    caplog.set_level(logging.DEBUG)
    gate = await _admitted_gate(session_factory, settings)
    async with session_factory() as session:
        router = await build_runtime_router(
            session, health_gate=gate, settings=settings, transport=httpx.MockTransport(handler)
        )
        async with router:
            chunks: list[str] = []
            finished = None
            async for event in router.stream_events(messages=MESSAGES):
                if event.type is LlmStreamEventType.DELTA:
                    chunks.append(event.delta)
                elif event.type is LlmStreamEventType.FINISHED:
                    finished = event

    assert "".join(chunks) == "备用完整回答"
    assert finished is not None
    attempts = finished.attempts
    assert len(attempts) == 2  # 恰好主失败一次 + 备用成功一次
    assert attempts[0].ok is False and attempts[1].ok is True

    serialized = serialize_model_attempts(attempts, selected_route_name="approved-backup")
    expected_keys = {
        "routeName",
        "model",
        "ok",
        "category",
        "status",
        "latencyMs",
        "promptTokens",
        "completionTokens",
        "totalTokens",
        "selected",
    }
    assert all(set(item) == expected_keys for item in serialized)
    assert serialized[0] == {
        "routeName": PRIMARY_ROUTE_NAME,
        "model": "deepseek-chat",
        "ok": False,
        "category": "connection",
        "status": None,
        "latencyMs": serialized[0]["latencyMs"],
        "promptTokens": None,
        "completionTokens": None,
        "totalTokens": None,
        "selected": False,
    }
    assert serialized[1]["selected"] is True
    assert serialized[1]["status"] == 200
    assert serialized[1]["promptTokens"] == 11
    assert serialized[1]["completionTokens"] == 7
    assert serialized[1]["totalTokens"] == 18

    trace = build_model_attempts_trace(attempts, selected_route_name="approved-backup")
    dumped = json.dumps(trace, ensure_ascii=False)
    assert "modelAttempts" in dumped
    assert PRIMARY_KEY not in dumped and BACKUP_KEY not in dumped
    assert PRIMARY_KEY not in caplog.text and BACKUP_KEY not in caplog.text


async def test_tc53_post_body_stream_abort_no_failover_no_splice_and_trace_safe(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = _settings(monkeypatch, max_retries=0)
    async with session_factory() as session:
        await _insert_route(session, name="backup-unused", priority=2)
        await session.commit()

    backup_hits = 0
    vendor_marker = "RAW_STREAM_FAILURE_BODY_SHOULD_NOT_LEAK"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal backup_hits
        if "backup.example.com" in str(request.url):
            backup_hits += 1
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=_sse_chunk({"content": "不应出现的备用文本"}) + b"data: [DONE]\n\n",
            )
        # 已产出正文“前半句”，随后上游断流（含敏感串的底层异常文本）
        stream = FailingByteStream(
            [_sse_chunk({"content": "前半句"})],
            httpx.RemoteProtocolError(f"{vendor_marker} {PRIMARY_KEY}", request=request),
        )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=stream,
        )

    caplog.set_level(logging.DEBUG)
    received: list[str] = []
    got_finished = False
    caught: LlmError | None = None
    gate = await _admitted_gate(session_factory, settings)
    async with session_factory() as session:
        router = await build_runtime_router(
            session, health_gate=gate, settings=settings, transport=httpx.MockTransport(handler)
        )
        async with router:
            try:
                async for event in router.stream_events(messages=MESSAGES):
                    if event.type is LlmStreamEventType.DELTA:
                        received.append(event.delta)
                    elif event.type is LlmStreamEventType.FINISHED:
                        got_finished = True
            except LlmError as exc:
                caught = exc

    assert "".join(received) == "前半句"
    assert backup_hits == 0  # 绝不切备用拼接
    assert got_finished is False  # 不发成功终态
    assert caught is not None and caught.code == "LLM_UNAVAILABLE"
    assert isinstance(caught, LlmStreamInterruptedError) and caught.content_emitted is True

    trace = build_model_attempts_trace(caught.attempts)
    dumped = json.dumps(trace, ensure_ascii=False)
    assert PRIMARY_KEY not in dumped and BACKUP_KEY not in dumped and vendor_marker not in dumped
    assert PRIMARY_KEY not in caplog.text and vendor_marker not in caplog.text


async def test_non_stream_attempts_serialization_unknown_usage_is_null(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, max_retries=0)
    async with session_factory() as session:
        await _insert_route(session, name="ns-backup", priority=2)
        await session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary.example.com" in str(request.url):
            return httpx.Response(503, text="upstream overloaded")
        # 备用成功但上游未提供 usage -> 用量字段必须为 None（null）而不是 0
        return httpx.Response(
            200,
            json={
                "model": "backup-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    gate = await _admitted_gate(session_factory, settings)
    async with session_factory() as session:
        router = await build_runtime_router(
            session, health_gate=gate, settings=settings, transport=httpx.MockTransport(handler)
        )
        async with router:
            completion = await router.complete(messages=MESSAGES)

    assert completion.route_name == "ns-backup" and completion.text == "ok"
    serialized = serialize_model_attempts(completion.attempts)
    assert len(serialized) == 2
    assert serialized[0]["status"] == 503 and serialized[0]["ok"] is False
    assert serialized[1]["promptTokens"] is None
    assert serialized[1]["completionTokens"] is None
    assert serialized[1]["totalTokens"] is None


async def test_two_probes_gate_new_routes_after_failure_or_revision_change(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(monkeypatch)
    gate = ConsecutiveHealthGate()
    async with session_factory.begin() as session:
        await _insert_route(session, name="approved-backup", priority=2)

    primary_healthy = True

    def probe_response(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.example.com" and not primary_healthy:
            return httpx.Response(503)
        return _non_stream_ok("正常")

    async def sample() -> list[str]:
        admitted = await refresh_runtime_route_health(
            session_factory, gate, settings=settings, transport=httpx.MockTransport(probe_response)
        )
        return [route.name for route in admitted]

    async def build() -> list[str]:
        async with session_factory() as session:
            router = await build_runtime_router(session, settings=settings, health_gate=gate)
            async with router:
                return router.enabled_route_names

    assert await sample() == []
    with pytest.raises(LlmConfigurationError):
        await build()
    assert await sample() == [PRIMARY_ROUTE_NAME, "approved-backup"]
    assert await build() == [PRIMARY_ROUTE_NAME, "approved-backup"]

    primary_healthy = False
    assert await sample() == ["approved-backup"]
    assert await build() == ["approved-backup"]
    primary_healthy = True
    assert await sample() == ["approved-backup"]
    assert await sample() == [PRIMARY_ROUTE_NAME, "approved-backup"]

    async with session_factory.begin() as session:
        await session.execute(text("UPDATE model_routes SET revision = revision + 1"))
    assert await build() == [PRIMARY_ROUTE_NAME]
    assert await sample() == [PRIMARY_ROUTE_NAME]
    assert await sample() == [PRIMARY_ROUTE_NAME, "approved-backup"]
