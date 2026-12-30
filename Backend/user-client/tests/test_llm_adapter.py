from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.llm_errors import (
    LlmConfigurationError,
    LlmHttpStatusError,
    LlmResponseFormatError,
    LlmStreamInterruptedError,
    LlmTransportError,
)
from app.integrations.llm_router import LlmRouter
from app.integrations.llm_types import (
    LlmRouteConfig,
    LlmStreamEventType,
)
from app.integrations.openai_chat import (
    OpenAICompatibleChatClient,
    SseFrameParser,
    chat_completions_url,
)

KEY = "sk-test-super-secret-key-123456"
MESSAGES = [{"role": "user", "content": "测试问题"}]


class FakeSleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


class FailingStream(httpx.AsyncByteStream):
    "按字节块吐出内容，并在指定块之后模拟断流。"

    def __init__(self, chunks: list[bytes], error: Exception | None) -> None:
        self._chunks = chunks
        self._error = error
        self.closed = False

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


def make_route(
    name: str = "deepseek-primary",
    key: str = KEY,
    base_url: str = "https://api.deepseek.com",
    model: str = "deepseek-chat",
    priority: int = 1,
) -> LlmRouteConfig:
    return LlmRouteConfig(
        name=name,
        base_url=base_url,
        model=model,
        api_key_env="DEEPSEEK_API_KEY" if priority == 0 else "AGNES_API_KEY",
        api_key=SecretStr(key),
        priority=priority,
    )


def completion_payload(text: str = "正常", model: str = "deepseek-chat") -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
    }


def sse_bytes(deltas: list[str], model: str = "deepseek-chat", finish: bool = True) -> bytes:
    def frame(obj: dict) -> str:
        return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"

    def chunk(delta: dict, reason: str | None = None) -> str:
        choice: dict = {"index": 0, "delta": delta}
        if reason is not None:
            choice["finish_reason"] = reason
        return frame({"model": model, "choices": [choice]})

    parts = [chunk({"role": "assistant", "content": ""})]
    for d in deltas:
        parts.append(chunk({"content": d}))
    if finish:
        parts.append(chunk({}, "stop"))
    parts.append("data: [DONE]\n\n")
    return "".join(parts).encode("utf-8")


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/v1/chat/completions"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/v1/chat/completions"),
        ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/chat/completions"),
        (
            "https://api.agnes-ai.cn/v1/",
            "https://api.agnes-ai.cn/v1/chat/completions",
        ),
        (
            "https://api.example.com/v1/chat/completions",
            "https://api.example.com/v1/chat/completions",
        ),
    ],
)
def test_chat_completions_url_variants(base: str, expected: str) -> None:
    assert chat_completions_url(base) == expected


def test_route_repr_and_secret_str_repr_never_expose_key() -> None:
    route = make_route()
    assert KEY not in repr(route)
    assert KEY not in repr(route.api_key)


def test_sse_parser_handles_multiline_data_and_comments() -> None:
    parser = SseFrameParser()
    raw = b': keep-alive\n\ndata: {"a":\ndata: 1}\n\nevent: message\nid: 7\n\n'
    frames = parser.feed(raw)
    assert frames == ['{"a":\n1}']


@pytest.mark.parametrize(("value", "expected"), [(None, True), ("true", True), ("false", False)])
def test_owned_client_honors_llm_trust_env(monkeypatch, value, expected) -> None:
    from app.core.config import Settings

    if value is None:
        monkeypatch.delenv("LLM_TRUST_ENV", raising=False)
    else:
        monkeypatch.setenv("LLM_TRUST_ENV", value)
    # Windows 会合并注册表代理例外，隔离系统设置以便在各平台复现实例化过程。
    proxies = {"https": "http://127.0.0.1:8080", "no": "::1" if expected else "[::1]"}
    monkeypatch.setattr("httpx._utils.getproxies", lambda: proxies)
    settings = Settings(_env_file=None, deepseek_api_key=KEY, deepseek_model="test")

    async def run():
        async with LlmRouter.from_settings(settings) as router:
            assert router.clients
            for client in router.clients:
                owned = client._get_client()
                assert owned.follow_redirects is False
                assert owned.trust_env is expected

    asyncio.run(run())


def test_complete_success_captures_actual_model_and_usage() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=completion_payload("正常", model="deepseek-served-2026"))

    async def run():
        transport = httpx.MockTransport(handler)
        async with OpenAICompatibleChatClient(make_route(), transport=transport) as client:
            return await client.complete(messages=MESSAGES, temperature=0.2, request_id="req-001")

    result = asyncio.run(run())
    assert result.text == "正常"
    assert result.model == "deepseek-served-2026"
    assert result.usage is not None and result.usage.total_tokens == 15
    assert captured[0].url == "https://api.deepseek.com/v1/chat/completions"
    assert captured[0].headers["Authorization"] == f"Bearer {KEY}"
    assert captured[0].headers["X-Request-Id"] == "req-001"


def test_opencode_go_requests_carry_session_and_user_agent() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json=completion_payload("正常", model="deepseek-v4.1-flash"),
        )

    route = make_route(
        base_url="https://opencode.ai/inference/go/openai/v1",
        model="deepseek-v4.1-flash",
    )

    async def run():
        async with OpenAICompatibleChatClient(
            route, transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    result = asyncio.run(run())
    assert result.text == "正常"
    assert captured[0].url == "https://opencode.ai/inference/go/openai/v1/chat/completions"
    assert captured[0].headers["x-opencode-session"].startswith("ses_")
    assert captured[0].headers["User-Agent"] == "CampusQA-RAG/1.0"
    assert captured[0].headers["Authorization"] == f"Bearer {KEY}"


def test_complete_missing_usage_returns_none_not_zero() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = completion_payload()
        body.pop("usage")
        return httpx.Response(200, json=body)

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    assert asyncio.run(run()).usage is None


def test_complete_retries_connection_failure_then_succeeds() -> None:
    calls = 0
    sleeper = FakeSleeper()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, json=completion_payload())

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler), sleeper=sleeper
        ) as client:
            return await client.complete(messages=MESSAGES)

    assert asyncio.run(run()).text == "正常"
    assert calls == 2
    assert sleeper.delays == [0.5]


def test_complete_503_retry_after_is_capped() -> None:
    calls = 0
    sleeper = FakeSleeper()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, headers={"Retry-After": "120"}, json={})
        return httpx.Response(200, json=completion_payload())

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler), sleeper=sleeper
        ) as client:
            return await client.complete(messages=MESSAGES)

    asyncio.run(run())
    assert sleeper.delays == [5.0]


@pytest.mark.parametrize("status", [400, 401, 422])
def test_complete_does_not_retry_client_or_auth_errors(status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={"error": "must not leak to user"})

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    with pytest.raises(LlmHttpStatusError) as exc_info:
        asyncio.run(run())
    assert calls == 1
    assert exc_info.value.code == "LLM_UNAVAILABLE"
    assert exc_info.value.upstream_status == status
    assert KEY not in str(exc_info.value) and "must not leak" not in str(exc_info.value)


def test_complete_does_not_retry_ambiguous_read_timeout() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("read timeout", request=request)

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    with pytest.raises(LlmTransportError) as exc_info:
        asyncio.run(run())
    assert calls == 1
    assert exc_info.value.category == "timeout"


def test_complete_invalid_schema_raises_format_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": []})

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    with pytest.raises(LlmResponseFormatError) as exc_info:
        asyncio.run(run())
    assert len(exc_info.value.attempts) == 1
    failed = exc_info.value.attempts[0]
    assert failed.ok is False
    assert failed.category == "invalid_response"
    assert failed.upstream_status == 200
    assert failed.usage is None


def test_stream_decodes_split_utf8_crlf_and_stops_at_done() -> None:
    raw = sse_bytes(["借书", "正常。"], model="served-model-x").replace(b"\n", b"\r\n")
    raw = b": ping\r\n\r\n" + raw
    chunks = [raw[i : i + 3] for i in range(0, len(raw), 3)]  # 强行按 3 字节切块

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream; charset=utf-8"},
            stream=FailingStream(chunks, None),
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    events = asyncio.run(run())
    deltas = [e for e in events if e.type is LlmStreamEventType.DELTA]
    done = [e for e in events if e.type is LlmStreamEventType.FINISHED]
    assert "".join(e.delta for e in deltas) == "借书正常。"
    assert all(e.model == "served-model-x" for e in deltas)
    assert len(done) == 1 and done[0].finish_reason == "stop"
    assert done[0].first_raw_token_ms is not None


def test_stream_limited_retries_503_before_open() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={})
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_bytes(["好"]),
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(),
            transport=httpx.MockTransport(handler),
            sleeper=FakeSleeper(),
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    events = asyncio.run(run())
    assert calls == 2
    assert "".join(e.delta for e in events if e.delta) == "好"


def test_stream_disconnect_after_content_marks_content_emitted() -> None:
    part = sse_bytes(["第一句"], finish=False)
    part = part[: part.index(b"[DONE]")] if b"[DONE]" in part else part

    def handler(request: httpx.Request) -> httpx.Response:
        stream = FailingStream([part], httpx.ReadError("peer closed"))
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    with pytest.raises(LlmStreamInterruptedError) as exc_info:
        asyncio.run(run())
    assert exc_info.value.content_emitted is True


def test_stream_disconnect_before_content_marks_not_emitted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        stream = FailingStream([b": keep-alive\n\n"], httpx.ReadError("peer closed"))
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    with pytest.raises(LlmStreamInterruptedError) as exc_info:
        asyncio.run(run())
    assert exc_info.value.content_emitted is False


def test_stream_premature_eof_without_done_or_finish_is_interrupted() -> None:
    raw = sse_bytes(["片段"], finish=False)
    raw = raw[: raw.index(b"data: [DONE]")]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=FailingStream([raw], None),
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    with pytest.raises(LlmStreamInterruptedError):
        asyncio.run(run())


def test_stream_cancelled_error_is_not_wrapped() -> None:
    raw = sse_bytes(["部分"], finish=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=raw,
        )

    async def run():
        client = OpenAICompatibleChatClient(make_route(), transport=httpx.MockTransport(handler))
        gen = client.stream_events(messages=MESSAGES)
        await gen.__anext__()
        await gen.aclose()
        await client.aclose()

    asyncio.run(run())


def test_llm_provider_stream_port_yields_plain_strings() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_bytes(["你好", "世界"]),
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            return [s async for s in client.stream(messages=MESSAGES, model="m", temperature=0.1)]

    assert asyncio.run(run()) == ["你好", "世界"]


def _two_routes() -> list[LlmRouteConfig]:
    return [
        make_route(name="primary", key=KEY, base_url="https://api.deepseek.com", priority=1),
        make_route(
            name="backup",
            key="sk-backup-secret",
            base_url="https://api.agnes-ai.cn/v1",
            model="agnes-3.0-flash",
            priority=10,
        ),
    ]


def test_router_failover_to_backup_before_any_body() -> None:
    backup_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal backup_calls
        if "agnes" in str(request.url):
            backup_calls += 1
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse_bytes(["备用答案"], model="agnes-served"),
            )
        return httpx.Response(503, json={})

    async def run():
        router = LlmRouter(_two_routes(), transport=httpx.MockTransport(handler), max_retries=0)
        async with router:
            events = [e async for e in router.stream_events(messages=MESSAGES)]
        return events

    events = asyncio.run(run())
    assert backup_calls == 1
    assert "".join(e.delta for e in events if e.delta) == "备用答案"
    assert all("agnes" in e.model for e in events if e.model)


def test_router_never_splices_two_models_after_body_started() -> None:
    backup_calls = 0
    primary_partial = sse_bytes(["前半句"], finish=False)
    primary_partial = primary_partial[: primary_partial.index(b"data: [DONE]")]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal backup_calls
        if "agnes" in str(request.url):
            backup_calls += 1
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse_bytes(["后半句"], model="agnes-served"),
            )
        stream = FailingStream([primary_partial], httpx.ReadError("primary dropped"))
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)

    async def run():
        router = LlmRouter(_two_routes(), transport=httpx.MockTransport(handler), max_retries=0)
        async with router:
            return [e async for e in router.stream_events(messages=MESSAGES)]

    with pytest.raises(LlmStreamInterruptedError):
        asyncio.run(run())
    assert backup_calls == 0


def test_router_without_configured_routes_raises_configuration_error() -> None:
    router = LlmRouter([])
    with pytest.raises(LlmConfigurationError):
        asyncio.run(router.complete(messages=MESSAGES))


def test_stream_first_token_latency_includes_header_wait() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.08)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_bytes(["响应"], model="m"),
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route(), transport=httpx.MockTransport(handler)
        ) as client:
            events = [e async for e in client.stream_events(messages=MESSAGES)]
        return events[-1]

    done = asyncio.run(run())
    assert done.first_raw_token_ms is not None and done.first_raw_token_ms >= 75
    assert done.latency_ms >= done.first_raw_token_ms


def test_self_check_keeps_stream_usage_none_when_missing() -> None:
    from app.integrations.self_check import run_route_self_check

    def handler(request: httpx.Request) -> httpx.Response:
        if b'"stream":true' in request.content.replace(b" ", b""):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=sse_bytes(["正常"], model="m"),
            )
        return httpx.Response(200, json=completion_payload("正常", model="m"))

    route = make_route()
    report = asyncio.run(run_route_self_check(route, transport=httpx.MockTransport(handler)))
    assert report.ok is True
    assert report.non_stream_usage is not None
    assert report.stream_usage is None
