"OpenAI 兼容 Chat Completions 适配器：非流式/流式、有限重试、尝试与用量采集。"

from __future__ import annotations

import asyncio
import codecs
import json
import logging
import math
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from campusqa_shared.llm.llm_errors import (
    LlmConfigurationError,
    LlmError,
    LlmHttpStatusError,
    LlmResponseFormatError,
    LlmStreamInterruptedError,
    LlmTransportError,
)
from campusqa_shared.llm.llm_types import (
    LlmAttemptRecord,
    LlmCompletion,
    LlmRouteConfig,
    LlmStreamEvent,
    LlmStreamEventType,
    LlmUsage,
)
from campusqa_shared.llm.outbound_pii import redact_outbound_messages

logger = logging.getLogger(__name__)

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_VERSION_SUFFIX = re.compile(r"/v\d+(?:\.\d+)?(?:beta)?$", re.IGNORECASE)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_RETRY_AFTER_SECONDS = 5.0
_OPENCODE_GO_SESSION_ID = f"ses_{uuid4().hex[:24]}"

# 建连/连接池阶段失败：请求确定未到达模型服务，可安全有限重试。
_RETRYABLE_TRANSPORT = (httpx.ConnectTimeout, httpx.ConnectError, httpx.PoolTimeout)
# 读阶段失败：上游可能已受理并开始计费，结果未知，禁止盲目重发（AC-A08-06、02:406）。
_AMBIGUOUS_TIMEOUT = (httpx.ReadTimeout, httpx.WriteTimeout)
# 仅 429（限流未受理）与 503（网关无可用上游未受理）可按 HTTP 状态有限重试；
# 500/502/504/408 均存在上游已处理的可能，按结果未知处理不自动重发。
_RETRYABLE_HTTP_STATUS = {429, 503}


def chat_completions_url(base_url: str) -> str:
    "把根地址或版本前缀统一规范为 .../chat/completions 完整路径。"

    trimmed = base_url.strip().rstrip("/")
    if trimmed.endswith("/chat/completions"):
        return trimmed
    if _VERSION_SUFFIX.search(trimmed):
        return f"{trimmed}/chat/completions"
    return f"{trimmed}/v1/chat/completions"


def validate_base_url(base_url: str, *, route_name: str, model: str) -> str:
    "校验模型地址不含凭据、非本机强制 https（对齐 05:427 与受控服务地址约束）。"

    trimmed = base_url.strip()
    try:
        parts = urlsplit(trimmed)
    except ValueError as exc:
        raise LlmConfigurationError(
            "模型 Base URL 格式非法", route_name=route_name, model=model
        ) from exc

    scheme = parts.scheme.lower()
    hostname = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not hostname:
        raise LlmConfigurationError(
            "模型 Base URL 必须以 http:// 或 https:// 开头且包含有效主机名",
            route_name=route_name,
            model=model,
        )
    if parts.username is not None or parts.password is not None:
        raise LlmConfigurationError(
            "模型 Base URL 禁止携带用户名或密码凭据",
            route_name=route_name,
            model=model,
        )
    if parts.query or parts.fragment:
        raise LlmConfigurationError(
            "模型 Base URL 禁止携带查询参数或片段，凭据只允许走环境变量请求头",
            route_name=route_name,
            model=model,
        )
    if scheme == "http" and hostname not in _LOCAL_HOSTS:
        raise LlmConfigurationError(
            "非本机模型服务地址必须使用 https:// 加密传输",
            route_name=route_name,
            model=model,
        )
    return trimmed


class SseFrameParser:
    "按空行分帧的增量 SSE 解析器，处理跨块半行、汉字截断与注释行。"

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
        self._text_buffer = ""
        self._data_lines: list[str] = []

    def feed(self, chunk: bytes) -> list[str]:
        text = self._decoder.decode(chunk)
        self._text_buffer += text
        frames: list[str] = []
        while (idx := self._text_buffer.find("\n")) != -1:
            line = self._text_buffer[:idx].rstrip("\r")
            self._text_buffer = self._text_buffer[idx + 1 :]
            self._consume_line(line, frames)
        return frames

    def _consume_line(self, line: str, frames: list[str]) -> None:
        if line == "":
            if self._data_lines:
                frames.append("\n".join(self._data_lines))
                self._data_lines = []
            return
        if line.startswith(":"):
            return
        field, sep, value = line.partition(":")
        if field != "data" or not sep:
            return
        if value.startswith(" "):
            value = value[1:]
        self._data_lines.append(value)


class OpenAICompatibleChatClient:
    "封装单个主/备模型路由的 OpenAI 兼容客户端；实现 LlmProvider 端口。"

    def __init__(
        self,
        route: LlmRouteConfig,
        *,
        connect_timeout: float = 5.0,
        read_timeout: float = 60.0,
        max_retries: int = 1,
        retry_backoff: float = 0.5,
        default_max_tokens: int = 2048,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.route = route
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.default_max_tokens = default_max_tokens
        self._client = client
        if self._client is not None:
            # 显式禁止跟随 3xx，绝不把模型密钥转发到第二个地址。
            self._client.follow_redirects = False
        self._owns_client = client is None
        self._transport = transport
        self._sleeper = sleeper

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # 与检索客户端一致，避免系统代理的 [::1] 例外项阻断模型预检。
            self._client = httpx.AsyncClient(
                transport=self._transport, follow_redirects=False, trust_env=False
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> OpenAICompatibleChatClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    def _endpoint_and_headers(self, request_id: str | None) -> tuple[str, dict[str, str]]:
        base = validate_base_url(
            self.route.base_url, route_name=self.route.name, model=self.route.model
        )
        key = self.route.api_key.get_secret_value().strip()
        if not key:
            raise LlmConfigurationError(
                f"环境变量 {self.route.api_key_env} 未配置或为空",
                route_name=self.route.name,
                model=self.route.model,
            )
        url = chat_completions_url(base)
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        endpoint = urlsplit(url)
        if (endpoint.hostname or "").lower() == "opencode.ai" and endpoint.path.startswith(
            "/inference/go/"
        ):
            headers["User-Agent"] = "CampusQA-RAG/1.0"
            headers["x-opencode-session"] = _OPENCODE_GO_SESSION_ID
        if request_id and _SAFE_REQUEST_ID.fullmatch(request_id):
            headers["X-Request-Id"] = request_id
        return url, headers

    @staticmethod
    def _validate_payload_args(
        messages: Sequence[dict[str, str]], model: str, temperature: float, max_tokens: int
    ) -> None:
        if not messages or any(
            not isinstance(m, dict) or not isinstance(m.get("content"), str) for m in messages
        ):
            raise ValueError("messages 必须是非空对话数组且 content 为字符串")
        if not model.strip():
            raise ValueError("model 不能为空")
        if not math.isfinite(temperature) or not 0 <= temperature <= 2:
            raise ValueError("temperature 必须在 0～2 之间")
        if isinstance(max_tokens, bool) or max_tokens < 1:
            raise ValueError("max_tokens 必须为正整数")

    def _http_timeout(self, read_timeout: float | None) -> httpx.Timeout:
        read_s = read_timeout if read_timeout is not None else self.read_timeout
        return httpx.Timeout(
            connect=self.connect_timeout,
            read=read_s,
            write=min(30.0, max(10.0, read_s)),
            pool=self.connect_timeout,
        )

    def _payload(
        self,
        *,
        messages: Sequence[dict[str, str]],
        model: str | None,
        temperature: float,
        max_tokens: int | None,
        stream: bool,
    ) -> dict[str, Any]:
        resolved_model = (model or self.route.model).strip()
        resolved_max = max_tokens if max_tokens is not None else self.default_max_tokens
        safe_messages = redact_outbound_messages(messages)
        self._validate_payload_args(safe_messages, resolved_model, temperature, resolved_max)
        return {
            "model": resolved_model,
            "messages": safe_messages,
            "temperature": temperature,
            "max_tokens": resolved_max,
            "stream": stream,
        }

    @staticmethod
    def _status_rule(status_code: int) -> tuple[str, bool]:
        if status_code in (401, 403):
            return "auth", False
        if status_code == 429:
            return "rate_limit", True
        if status_code == 503:
            return "upstream", True
        if status_code in (400, 404, 405, 409, 413, 415, 422):
            return "bad_request", False
        return "upstream", False

    async def _backoff(self, attempt: int, retry_after: str | None = None) -> None:
        delay = self.retry_backoff * (2 ** (attempt - 1))
        if retry_after:
            try:
                delay = min(max(float(retry_after), 0.0), _MAX_RETRY_AFTER_SECONDS)
            except ValueError:
                pass
        if delay > 0:
            await self._sleeper(delay)

    @staticmethod
    def _elapsed_ms(start: float) -> int:
        return max(0, round((time.monotonic() - start) * 1000))

    def _record_attempt(
        self,
        records: list[LlmAttemptRecord],
        *,
        model: str,
        ok: bool,
        category: str,
        latency_ms: int,
        upstream_status: int | None = None,
        usage: LlmUsage | None = None,
    ) -> None:
        records.append(
            LlmAttemptRecord(
                attempt_no=len(records) + 1,
                route_name=self.route.name,
                model=model,
                ok=ok,
                category=category,
                latency_ms=latency_ms,
                upstream_status=upstream_status,
                usage=usage,
            )
        )

    async def complete(
        self,
        *,
        messages: Sequence[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        request_id: str | None = None,
        read_timeout: float | None = None,
        attempt_log: list[LlmAttemptRecord] | None = None,
    ) -> LlmCompletion:
        "非流式补全；每次真实发出的 HTTP 请求（含内部重试）均记入 attempts。"

        payload = self._payload(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )
        req_model = str(payload["model"])
        url, headers = self._endpoint_and_headers(request_id)
        client = self._get_client()
        timeout = self._http_timeout(read_timeout)
        max_attempts = self.max_retries + 1
        records = attempt_log if attempt_log is not None else []

        try:
            for attempt in range(1, max_attempts + 1):
                started = time.monotonic()
                try:
                    response = await client.post(
                        url, json=payload, headers=headers, timeout=timeout
                    )
                except _RETRYABLE_TRANSPORT as exc:
                    latency_ms = self._elapsed_ms(started)
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="connection",
                        latency_ms=latency_ms,
                    )
                    if attempt < max_attempts:
                        await self._backoff(attempt)
                        continue
                    raise LlmTransportError(
                        "模型连接失败",
                        category="connection",
                        route_name=self.route.name,
                        model=req_model,
                        retryable=True,
                        latency_ms=latency_ms,
                    ) from exc
                except _AMBIGUOUS_TIMEOUT as exc:
                    latency_ms = self._elapsed_ms(started)
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="timeout",
                        latency_ms=latency_ms,
                    )
                    raise LlmTransportError(
                        "模型响应超时，结果未知未重发",
                        category="timeout",
                        route_name=self.route.name,
                        model=req_model,
                        latency_ms=latency_ms,
                    ) from exc
                except httpx.HTTPError as exc:
                    latency_ms = self._elapsed_ms(started)
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="transport",
                        latency_ms=latency_ms,
                    )
                    raise LlmTransportError(
                        "模型网络请求失败",
                        category="transport",
                        route_name=self.route.name,
                        model=req_model,
                        latency_ms=latency_ms,
                    ) from exc

                latency_ms = self._elapsed_ms(started)
                if not 200 <= response.status_code < 300:
                    category, retryable = self._status_rule(response.status_code)
                    status_code = response.status_code
                    retry_after = response.headers.get("Retry-After")
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category=category,
                        latency_ms=latency_ms,
                        upstream_status=status_code,
                    )
                    if retryable and attempt < max_attempts:
                        await self._backoff(attempt, retry_after)
                        continue
                    raise LlmHttpStatusError(
                        upstream_status=status_code,
                        category=category,
                        route_name=self.route.name,
                        model=req_model,
                        retryable=retryable,
                        latency_ms=latency_ms,
                    )

                try:
                    body = response.json()
                except ValueError as exc:
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="invalid_response",
                        latency_ms=latency_ms,
                        upstream_status=response.status_code,
                    )
                    raise LlmResponseFormatError(
                        route_name=self.route.name,
                        model=req_model,
                        reason="非 JSON 响应",
                        latency_ms=latency_ms,
                    ) from exc
                try:
                    parsed = self._parse_completion(body, req_model, latency_ms)
                except LlmResponseFormatError:
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="invalid_response",
                        latency_ms=latency_ms,
                        upstream_status=response.status_code,
                    )
                    raise
                self._record_attempt(
                    records,
                    model=parsed.model,
                    ok=True,
                    category="ok",
                    latency_ms=latency_ms,
                    upstream_status=response.status_code,
                    usage=parsed.usage,
                )
                return LlmCompletion(
                    text=parsed.text,
                    model=parsed.model,
                    finish_reason=parsed.finish_reason,
                    usage=parsed.usage,
                    route_name=parsed.route_name,
                    latency_ms=parsed.latency_ms,
                    attempts=tuple(records),
                )
        except LlmError as exc:
            exc.attempts = tuple(records)
            raise

        raise LlmTransportError(  # pragma: no cover - 循环必然返回或抛错
            "模型调用失败", category="transport", route_name=self.route.name, model=req_model
        )

    def _parse_completion(self, body: object, req_model: str, latency_ms: int) -> LlmCompletion:
        choices = body.get("choices") if isinstance(body, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LlmResponseFormatError(
                route_name=self.route.name,
                model=req_model,
                reason="缺少 choices",
                latency_ms=latency_ms,
            )
        message = choices[0].get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise LlmResponseFormatError(
                route_name=self.route.name,
                model=req_model,
                reason="缺少 message.content",
                latency_ms=latency_ms,
            )
        actual_model = body.get("model")
        return LlmCompletion(
            text=message["content"],
            model=actual_model if isinstance(actual_model, str) and actual_model else req_model,
            finish_reason=(
                choices[0]["finish_reason"]
                if isinstance(choices[0].get("finish_reason"), str)
                else None
            ),
            usage=LlmUsage.from_payload(body.get("usage")),
            route_name=self.route.name,
            latency_ms=latency_ms,
        )

    async def stream_events(
        self,
        *,
        messages: Sequence[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        request_id: str | None = None,
        read_timeout: float | None = None,
        attempt_log: list[LlmAttemptRecord] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        "流式补全：开流前有限重试；开流后不重发。FINISHED 汇总累计 attempts。"

        payload = self._payload(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        req_model = str(payload["model"])
        url, headers = self._endpoint_and_headers(request_id)
        client = self._get_client()
        timeout = self._http_timeout(read_timeout)
        max_attempts = self.max_retries + 1
        started = time.monotonic()  # 原始首块计时：包含建连、排队与响应头等待
        records = attempt_log if attempt_log is not None else []

        response: httpx.Response | None = None
        http_stream_opened = False
        success_recorded = False
        model_seen = req_model
        usage: LlmUsage | None = None
        try:
            for attempt in range(1, max_attempts + 1):
                open_started = time.monotonic()
                try:
                    request = client.build_request(
                        "POST", url, json=payload, headers=headers, timeout=timeout
                    )
                    response = await client.send(request, stream=True)
                except _RETRYABLE_TRANSPORT as exc:
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="connection",
                        latency_ms=self._elapsed_ms(open_started),
                    )
                    if attempt < max_attempts:
                        await self._backoff(attempt)
                        continue
                    raise LlmTransportError(
                        "模型连接失败",
                        category="connection",
                        route_name=self.route.name,
                        model=req_model,
                        retryable=True,
                        latency_ms=self._elapsed_ms(open_started),
                    ) from exc
                except _AMBIGUOUS_TIMEOUT as exc:
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="timeout",
                        latency_ms=self._elapsed_ms(open_started),
                    )
                    raise LlmTransportError(
                        "模型首字节响应超时，未重发",
                        category="timeout",
                        route_name=self.route.name,
                        model=req_model,
                    ) from exc
                except httpx.HTTPError as exc:
                    self._record_attempt(
                        records,
                        model=req_model,
                        ok=False,
                        category="transport",
                        latency_ms=self._elapsed_ms(open_started),
                    )
                    raise LlmTransportError(
                        "模型网络请求失败",
                        category="transport",
                        route_name=self.route.name,
                        model=req_model,
                    ) from exc

                if 200 <= response.status_code < 300:
                    content_type = response.headers.get("Content-Type", "").lower()
                    if "text/event-stream" not in content_type:
                        await response.aclose()
                        self._record_attempt(
                            records,
                            model=req_model,
                            ok=False,
                            category="invalid_response",
                            latency_ms=self._elapsed_ms(open_started),
                            upstream_status=response.status_code,
                        )
                        raise LlmResponseFormatError(
                            route_name=self.route.name,
                            model=req_model,
                            reason="非 SSE 内容类型",
                        )
                    break

                category, retryable = self._status_rule(response.status_code)
                status_code = response.status_code
                retry_after = response.headers.get("Retry-After")
                await response.aclose()
                response = None
                self._record_attempt(
                    records,
                    model=req_model,
                    ok=False,
                    category=category,
                    latency_ms=self._elapsed_ms(open_started),
                    upstream_status=status_code,
                )
                if retryable and attempt < max_attempts:
                    await self._backoff(attempt, retry_after)
                    continue
                raise LlmHttpStatusError(
                    upstream_status=status_code,
                    category=category,
                    route_name=self.route.name,
                    model=req_model,
                    retryable=retryable,
                )

            assert response is not None  # 循环成功 break 后必然有已打开的 2xx 响应
            http_stream_opened = True
            parser = SseFrameParser()
            finish_reason: str | None = None
            first_raw_token_ms: int | None = None
            content_emitted = False
            saw_done = False

            try:
                async for raw in response.aiter_bytes():
                    for frame in parser.feed(raw):
                        if frame == "[DONE]":
                            saw_done = True
                            break
                        try:
                            data = json.loads(frame)
                            if not isinstance(data, dict):
                                raise ValueError("frame is not an object")
                        except ValueError as exc:
                            raise LlmStreamInterruptedError(
                                route_name=self.route.name,
                                model=model_seen,
                                reason="流帧非合法 JSON",
                                content_emitted=content_emitted,
                                latency_ms=self._elapsed_ms(started),
                            ) from exc

                        if isinstance(data.get("error"), dict):
                            raise LlmStreamInterruptedError(
                                route_name=self.route.name,
                                model=model_seen,
                                reason="上游流内返回错误对象",
                                content_emitted=content_emitted,
                                latency_ms=self._elapsed_ms(started),
                            )

                        chunk_model = data.get("model")
                        if isinstance(chunk_model, str) and chunk_model:
                            model_seen = chunk_model
                        chunk_usage = LlmUsage.from_payload(data.get("usage"))
                        if chunk_usage is not None:
                            usage = chunk_usage

                        choices = data.get("choices")
                        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                            fr = choices[0].get("finish_reason")
                            if isinstance(fr, str):
                                finish_reason = fr
                            delta_obj = choices[0].get("delta")
                            text = delta_obj.get("content") if isinstance(delta_obj, dict) else None
                            if isinstance(text, str) and text:
                                if first_raw_token_ms is None:
                                    first_raw_token_ms = self._elapsed_ms(started)
                                content_emitted = True
                                yield LlmStreamEvent(
                                    type=LlmStreamEventType.DELTA,
                                    delta=text,
                                    model=model_seen,
                                )
                    if saw_done:
                        break

                if not saw_done and finish_reason is None:
                    raise LlmStreamInterruptedError(
                        route_name=self.route.name,
                        model=model_seen,
                        reason="流提前关闭且未收到终态",
                        content_emitted=content_emitted,
                        latency_ms=self._elapsed_ms(started),
                    )
            except asyncio.CancelledError:
                raise
            except LlmError:
                raise
            except UnicodeDecodeError as exc:
                raise LlmStreamInterruptedError(
                    route_name=self.route.name,
                    model=model_seen,
                    reason="流编码非合法 UTF-8",
                    content_emitted=content_emitted,
                    latency_ms=self._elapsed_ms(started),
                ) from exc
            except httpx.HTTPError as exc:
                raise LlmStreamInterruptedError(
                    route_name=self.route.name,
                    model=model_seen,
                    reason="流连接中断",
                    content_emitted=content_emitted,
                    latency_ms=self._elapsed_ms(started),
                ) from exc
            finally:
                await response.aclose()

            total_ms = self._elapsed_ms(started)
            self._record_attempt(
                records,
                model=model_seen,
                ok=True,
                category="ok",
                latency_ms=total_ms,
                upstream_status=200,
                usage=usage,
            )
            success_recorded = True
            yield LlmStreamEvent(
                type=LlmStreamEventType.FINISHED,
                model=model_seen,
                finish_reason=finish_reason,
                usage=usage,
                first_raw_token_ms=first_raw_token_ms,
                latency_ms=total_ms,
                attempts=tuple(records),
            )
        except LlmError as exc:
            if http_stream_opened and not success_recorded:
                self._record_attempt(
                    records,
                    model=model_seen,
                    ok=False,
                    category=exc.category,
                    latency_ms=self._elapsed_ms(started),
                    upstream_status=200,
                    usage=usage,
                )
            exc.attempts = tuple(records)
            raise

    async def stream(
        self, *, messages: Sequence[dict[str, str]], model: str, temperature: float
    ) -> AsyncIterator[str]:
        "LlmProvider 端口实现：只输出增量文本。"

        async for event in self.stream_events(
            messages=messages, model=model, temperature=temperature
        ):
            if event.type is LlmStreamEventType.DELTA and event.delta:
                yield event.delta
