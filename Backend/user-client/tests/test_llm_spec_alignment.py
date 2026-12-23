"""按 Markdown 01～07 条款核对补齐的适配层规范测试（priority/URL/重试/命名/尝试记录）。"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from pydantic import SecretStr

from app.integrations.llm_errors import LlmConfigurationError, LlmError
from app.integrations.llm_router import LlmRouter, build_route_configs
from app.integrations.llm_types import LlmRouteConfig, LlmStreamEventType
from app.integrations.openai_chat import OpenAICompatibleChatClient

MESSAGES = [{"role": "user", "content": "借书需要带什么"}]


def make_route(
    name: str, key: str, base_url: str, priority: int, model: str = "m"
) -> LlmRouteConfig:
    return LlmRouteConfig(
        name=name,
        base_url=base_url,
        model=model,
        api_key_env="LLM_KEY_REF",
        api_key=SecretStr(key),
        priority=priority,
    )


def test_priority_defaults_follow_05_greater_than_zero() -> None:
    from app.core.config import Settings

    settings = Settings(
        _env_file=None,
        deepseek_api_key=SecretStr("k1"),
        deepseek_model="deepseek-chat",
        agnes_api_key=SecretStr("k2"),
    )
    routes = build_route_configs(settings)
    assert all(r.priority > 0 for r in routes)
    assert routes[0].priority < routes[1].priority


@pytest.mark.parametrize("bad_priority", [0, -1])
def test_router_rejects_non_positive_priority(bad_priority: int) -> None:
    with pytest.raises(LlmConfigurationError):
        LlmRouter([make_route("p", "k1", "https://api.example.com", bad_priority)])


def test_router_rejects_duplicate_enabled_priority() -> None:
    with pytest.raises(LlmConfigurationError):
        LlmRouter(
            [
                make_route("p1", "k1", "https://a.example.com", 5),
                make_route("p2", "k2", "https://b.example.com", 5),
            ]
        )


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://user:pass@api.example.com/v1",
        "https://api.example.com/v1?api_key=abc123",
        "https://api.example.com/v1#token",
        "http://api.example.com/v1",
        "ftp://api.example.com/v1",
    ],
)
def test_base_url_rejects_credentials_query_and_non_https(bad_url: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    async def run():
        route = make_route("p", "secret-key", bad_url, 1)
        async with OpenAICompatibleChatClient(
            route, transport=httpx.MockTransport(handler)
        ) as client:
            await client.complete(messages=MESSAGES)

    with pytest.raises(LlmConfigurationError):
        asyncio.run(run())
    assert calls == 0


def test_local_http_url_is_allowed_for_dev() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "m",
                "choices": [{"message": {"role": "assistant", "content": "正常"}}],
            },
        )

    async def run():
        route = make_route("local", "k", "http://127.0.0.1:11434/v1", 1)
        async with OpenAICompatibleChatClient(
            route, transport=httpx.MockTransport(handler)
        ) as client:
            return await client.complete(messages=MESSAGES)

    assert asyncio.run(run()).text == "正常"


@pytest.mark.parametrize("status", [400, 401, 408, 500, 502, 504])
def test_result_unknown_statuses_are_not_blindly_retried(status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={})

    async def run():
        async with OpenAICompatibleChatClient(
            make_route("p", "k", "https://api.example.com", 1),
            transport=httpx.MockTransport(handler),
            max_retries=3,
        ) as client:
            await client.complete(messages=MESSAGES)

    with pytest.raises(Exception) as exc_info:
        asyncio.run(run())
    assert calls == 1
    assert len(exc_info.value.attempts) == 1
    assert exc_info.value.attempts[0].upstream_status == status


@pytest.mark.parametrize("status", [429, 503])
def test_rate_limit_and_503_are_limited_retried(status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(status, json={})
        return httpx.Response(
            200,
            json={"model": "m", "choices": [{"message": {"role": "assistant", "content": "好"}}]},
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route("p", "k", "https://api.example.com", 1),
            transport=httpx.MockTransport(handler),
            max_retries=2,
            sleeper=lambda s: asyncio.sleep(0),
        ) as client:
            return await client.complete(messages=MESSAGES)

    result = asyncio.run(run())
    assert calls == 3
    assert len(result.attempts) == 3
    assert [a.ok for a in result.attempts] == [False, False, True]


def test_finished_event_is_internal_and_records_attempts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = 'data: {"model":"m","choices":[{"delta":{"content":"好"}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=body.encode()
        )

    async def run():
        async with OpenAICompatibleChatClient(
            make_route("p", "k", "https://api.example.com", 1),
            transport=httpx.MockTransport(handler),
        ) as client:
            return [e async for e in client.stream_events(messages=MESSAGES)]

    events = asyncio.run(run())
    assert LlmStreamEventType.FINISHED.value != "done"
    terminal = events[-1]
    assert terminal.type is LlmStreamEventType.FINISHED
    assert terminal.first_raw_token_ms is not None
    assert len(terminal.attempts) == 1 and terminal.attempts[0].ok is True


def test_tc52_pre_body_fault_failover_counts_two_attempts_one_business_result() -> None:
    """对齐 07 TC52：首句前注入连接故障，备用完成，业务量加一、尝试次数为二。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary" in str(request.url):
            raise httpx.ConnectError("simulated primary connection fault", request=request)
        body = (
            'data: {"model":"agnes-real","choices":[{"delta":{"content":"备用完整答案"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=body.encode()
        )

    routes = [
        make_route("primary", "k1", "https://primary.example.com/v1", 1, "deepseek-chat"),
        make_route("backup", "k2", "https://backup.example.com/v1", 10, "agnes-3.0-flash"),
    ]

    async def run():
        router = LlmRouter(routes, transport=httpx.MockTransport(handler), max_retries=0)
        business_completed = 0
        text = ""
        async with router:
            events = [e async for e in router.stream_events(messages=MESSAGES)]
            finished = [e for e in events if e.type is LlmStreamEventType.FINISHED]
            if len(finished) == 1 and finished[0].model:
                business_completed += 1
                text = "".join(e.delta for e in events if e.type is LlmStreamEventType.DELTA)
        return business_completed, text, finished[0]

    business_count, text, terminal = asyncio.run(run())
    assert business_count == 1
    assert text == "备用完整答案"
    assert len(terminal.attempts) == 2
    first, second = terminal.attempts
    assert first.attempt_no == 1 and first.ok is False and first.category == "connection"
    assert second.attempt_no == 2 and second.ok is True and second.model == "agnes-real"


def test_ac_a08_06_failed_attempts_usage_recorded_separately_on_total_failure() -> None:
    """主备均失败时异常携带每次尝试的分项记录（无用量记 None，不混记）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary" in str(request.url):
            return httpx.Response(503, json={})
        return httpx.Response(401, json={})

    routes = [
        make_route("primary", "k1", "https://primary.example.com/v1", 1),
        make_route("backup", "k2", "https://backup.example.com/v1", 10),
    ]

    async def run():
        router = LlmRouter(routes, transport=httpx.MockTransport(handler), max_retries=0)
        async with router:
            return [e async for e in router.stream_events(messages=MESSAGES)]

    with pytest.raises(LlmError) as exc_info:
        asyncio.run(run())
    attempts = exc_info.value.attempts
    assert len(attempts) == 2
    assert attempts[0].upstream_status == 503 and attempts[1].upstream_status == 401
    assert all(a.usage is None for a in attempts)


def test_non_stream_invalid_response_failover_records_both_attempts() -> None:
    """主路由 200 但结构非法后切备用，仍须记录两次真实上游请求。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "primary" in str(request.url):
            return httpx.Response(200, json={"unexpected": []})
        return httpx.Response(
            200,
            json={
                "model": "backup-served",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "备用结果"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
            },
        )

    routes = [
        make_route("primary", "k1", "https://primary.example.com/v1", 1),
        make_route("backup", "k2", "https://backup.example.com/v1", 10),
    ]

    async def run():
        async with LlmRouter(
            routes, transport=httpx.MockTransport(handler), max_retries=0
        ) as router:
            return await router.complete(messages=MESSAGES)

    result = asyncio.run(run())
    assert result.text == "备用结果"
    assert result.route_name == "backup"
    assert len(result.attempts) == 2

    first, second = result.attempts
    assert first.attempt_no == 1
    assert first.route_name == "primary"
    assert first.ok is False
    assert first.category == "invalid_response"
    assert first.upstream_status == 200
    assert first.usage is None

    assert second.attempt_no == 2
    assert second.route_name == "backup"
    assert second.ok is True
    assert second.category == "ok"
    assert second.model == "backup-served"
    assert second.upstream_status == 200
    assert second.usage is not None
    assert second.usage.total_tokens == 13
