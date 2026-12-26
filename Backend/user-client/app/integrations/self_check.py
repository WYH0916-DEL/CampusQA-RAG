"""G1-A 脱敏连通自检：以固定短文本检查非流式与流式格式、耗时、用量与实际模型标识。

运行方式（在 Backend/user-client 目录）：
    uv run python -m app.integrations.self_check --route all --json
只从环境变量或 .env 读取密钥，输出与报告均不包含密钥和请求头。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from typing import Any, Literal

import httpx

from app.core.config import Settings, get_settings
from app.integrations.llm_errors import LlmError
from app.integrations.llm_types import LlmRouteConfig, LlmStreamEventType
from app.integrations.openai_chat import OpenAICompatibleChatClient

# 固定自检文本：不含真实学生问题、个人隐私或学校未公开材料。
SELF_CHECK_PROMPT = "请只回复两个字：正常，不要任何解释。"
SELF_CHECK_MAX_TOKENS = 256

RouteSelector = Literal["primary", "backup", "all"]


@dataclass(frozen=True, slots=True)
class RouteSelfCheckReport:
    "单个路由的自检报告，可直接归档为 G1-A 脱敏证据。"

    route_name: str
    api_key_env: str
    configured_model: str
    configured: bool
    ok: bool
    actual_model: str | None = None
    non_stream_latency_ms: int | None = None
    stream_latency_ms: int | None = None
    first_raw_token_ms: int | None = None
    stream_chunk_count: int = 0
    non_stream_reply: str = ""
    stream_reply: str = ""
    non_stream_usage: dict[str, int | None] | None = None
    stream_usage: dict[str, int | None] | None = None
    error_category: str | None = None
    error_message: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return asdict(self)


def _route_from_selector(routes: list[LlmRouteConfig], selector: str) -> list[LlmRouteConfig]:
    if selector == "primary":
        return routes[:1]
    if selector == "backup":
        return routes[1:2]
    return routes


async def run_route_self_check(
    route: LlmRouteConfig,
    *,
    timeout: float = 20.0,
    connect_timeout: float = 5.0,
    client: httpx.AsyncClient | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RouteSelfCheckReport:
    "对单条路由执行非流式 + 流式两次脱敏探测；预期失败转为报告字段不抛裸堆栈。"

    base = RouteSelfCheckReport(
        route_name=route.name,
        api_key_env=route.api_key_env,
        configured_model=route.model,
        configured=route.enabled,
        ok=False,
    )
    if not route.enabled:
        return RouteSelfCheckReport(
            **{
                **asdict(base),
                "error_category": "configuration",
                "error_message": f"未启用：请检查 {route.api_key_env} 与模型名是否已配置",
            }
        )

    async with OpenAICompatibleChatClient(
        route,
        connect_timeout=connect_timeout,
        read_timeout=timeout,
        max_retries=0,  # 自检如实反映单次连通状况，不靠重试掩盖首次失败
        client=client,
        transport=transport,
    ) as llm:
        messages = [{"role": "user", "content": SELF_CHECK_PROMPT}]
        try:
            completion = await llm.complete(
                messages=messages,
                temperature=0.0,
                max_tokens=SELF_CHECK_MAX_TOKENS,
                read_timeout=timeout,
            )
            non_stream_text = completion.text.strip()
            if not non_stream_text:
                return RouteSelfCheckReport(
                    **{
                        **asdict(base),
                        "actual_model": completion.model,
                        "non_stream_latency_ms": completion.latency_ms,
                        "error_category": "invalid_response",
                        "error_message": "非流式返回文本为空",
                    }
                )

            chunks = 0
            stream_parts: list[str] = []
            stream_model = completion.model
            stream_latency_ms: int | None = None
            first_raw_token_ms: int | None = None
            stream_usage: dict[str, int | None] | None = None
            async for event in llm.stream_events(
                messages=messages,
                temperature=0.0,
                max_tokens=SELF_CHECK_MAX_TOKENS,
                read_timeout=timeout,
            ):
                if event.type is LlmStreamEventType.DELTA:
                    if event.delta:
                        chunks += 1
                        stream_parts.append(event.delta)
                elif event.type is LlmStreamEventType.FINISHED:
                    stream_model = event.model
                    stream_latency_ms = event.latency_ms
                    first_raw_token_ms = event.first_raw_token_ms
                    if event.usage is not None:
                        stream_usage = {
                            "promptTokens": event.usage.prompt_tokens,
                            "completionTokens": event.usage.completion_tokens,
                            "totalTokens": event.usage.total_tokens,
                        }

            non_stream_usage = None
            if completion.usage is not None:
                non_stream_usage = {
                    "promptTokens": completion.usage.prompt_tokens,
                    "completionTokens": completion.usage.completion_tokens,
                    "totalTokens": completion.usage.total_tokens,
                }

            stream_text = "".join(stream_parts).strip()
            if not stream_text or stream_latency_ms is None:
                return RouteSelfCheckReport(
                    **{
                        **asdict(base),
                        "actual_model": stream_model,
                        "non_stream_latency_ms": completion.latency_ms,
                        "stream_chunk_count": chunks,
                        "error_category": "invalid_response",
                        "error_message": "流式未产生有效文本或终态事件",
                    }
                )

            return RouteSelfCheckReport(
                route_name=route.name,
                api_key_env=route.api_key_env,
                configured_model=route.model,
                configured=True,
                ok=True,
                actual_model=stream_model,
                non_stream_latency_ms=completion.latency_ms,
                stream_latency_ms=stream_latency_ms,
                first_raw_token_ms=first_raw_token_ms,
                stream_chunk_count=chunks,
                non_stream_reply=non_stream_text[:50],
                stream_reply=stream_text[:50],
                non_stream_usage=non_stream_usage,
                stream_usage=stream_usage,
            )
        except LlmError as exc:
            return RouteSelfCheckReport(
                **{
                    **asdict(base),
                    "error_category": exc.category,
                    "error_message": exc.safe_message,
                }
            )


async def run_self_checks(
    *,
    settings: Settings | None = None,
    route: RouteSelector = "all",
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[RouteSelfCheckReport]:
    from app.integrations.llm_router import build_route_configs

    cfg = settings or get_settings()
    selected = _route_from_selector(build_route_configs(cfg), route)
    results: list[RouteSelfCheckReport] = []
    for item in selected:
        results.append(
            await run_route_self_check(
                item,
                timeout=cfg.llm_self_check_timeout_seconds,
                connect_timeout=cfg.llm_connect_timeout_seconds,
                transport=transport,
            )
        )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G1-A 模型脱敏连通自检")
    parser.add_argument("--route", choices=["primary", "backup", "all"], default="all")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON 便于归档")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    reports = asyncio.run(run_self_checks(route=args.route))
    payload = [r.to_public_dict() for r in reports]
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for item in reports:
            status = "OK" if item.ok else "FAIL"
            print(
                f"[{status}] {item.route_name} 实际模型={item.actual_model} "
                f"非流式={item.non_stream_latency_ms}ms 流式={item.stream_latency_ms}ms "
                f"增量块={item.stream_chunk_count}"
            )
            if item.ok:
                print(f"     非流式回复：{item.non_stream_reply} / 流式回复：{item.stream_reply}")
            else:
                print(f"     原因：{item.error_category} - {item.error_message}")
    return 0 if payload and all(r["ok"] for r in payload) else 1


if __name__ == "__main__":
    raise SystemExit(main())
