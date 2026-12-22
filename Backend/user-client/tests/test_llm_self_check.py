from __future__ import annotations

import asyncio
import json

import httpx
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.llm_types import LlmRouteConfig
from app.integrations.self_check import run_route_self_check, run_self_checks

SECRET = "sk-live-looking-secret-abcdef"


def test_self_check_passes_both_modes_without_leaking_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.content and b'"stream":true' in request.content.replace(b" ", b""):
            lines = [
                {"model": "agnes-3·0-flash", "choices": [{"delta": {"content": "正"}}]},
                {
                    "model": "agnes-3·0-flash",
                    "choices": [{"delta": {"content": "常"}, "finish_reason": "stop"}],
                },
            ]
            body = "".join(
                "data: " + json.dumps(line, ensure_ascii=False) + "\n\n" for line in lines
            )
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=(body + "data: [DONE]\n\n").encode(),
            )
        return httpx.Response(
            200,
            json={
                "model": "agnes-3·0-flash",
                "choices": [
                    {"message": {"role": "assistant", "content": "正常"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        )

    route = LlmRouteConfig(
        name="agnes-backup",
        base_url="https://api.agnes-ai.cn/v1",
        model="agnes-3.0-flash",
        api_key_env="AGNES_API_KEY",
        api_key=SecretStr(SECRET),
        priority=10,
    )
    report = asyncio.run(run_route_self_check(route, transport=httpx.MockTransport(handler)))
    public = json.dumps(report.to_public_dict(), ensure_ascii=False)

    assert report.ok is True
    assert report.actual_model == "agnes-3·0-flash"
    assert report.stream_chunk_count == 2
    assert report.non_stream_reply == "正常" and report.stream_reply == "正常"
    assert SECRET not in public


def test_self_check_failure_returns_report_not_exception_and_redacts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": f"invalid key {SECRET}"})

    route = LlmRouteConfig(
        name="deepseek-primary",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        api_key_env="DEEPSEEK_API_KEY",
        api_key=SecretStr(SECRET),
        priority=0,
    )
    report = asyncio.run(run_route_self_check(route, transport=httpx.MockTransport(handler)))
    public = json.dumps(report.to_public_dict(), ensure_ascii=False)

    assert report.ok is False
    assert report.error_category == "auth"
    assert SECRET not in public


def test_self_check_unconfigured_route_report() -> None:
    route = LlmRouteConfig(
        name="agnes-backup",
        base_url="https://api.agnes-ai.cn/v1",
        model="agnes-3.0-flash",
        api_key_env="AGNES_API_KEY",
        api_key=SecretStr(""),
        priority=10,
    )
    report = asyncio.run(run_route_self_check(route))
    assert report.ok is False and report.configured is False
    assert report.error_category == "configuration"


def test_run_self_checks_selects_primary_only() -> None:
    settings = Settings(
        _env_file=None,
        deepseek_api_key=SecretStr(SECRET),
        deepseek_model="deepseek-chat",
        agnes_api_key=SecretStr(""),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={})

    reports = asyncio.run(
        run_self_checks(settings=settings, route="primary", transport=httpx.MockTransport(handler))
    )
    assert len(reports) == 1
    assert reports[0].route_name == "deepseek-primary"
    assert reports[0].ok is False
