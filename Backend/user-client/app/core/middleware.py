"在 ASGI 层实现请求标识中间件（兼容 SSE）。"

from __future__ import annotations

import logging
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Scope

logger = logging.getLogger(__name__)


class RequestIdMiddleware:
    "为每个请求分配服务端请求号，覆盖流和异常响应。"

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Callable[[], Awaitable[Message]],
        send: Callable[[Message], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = secrets.token_hex(16)
        state: dict[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            if response_started:
                raise
            logger.error("Unexpected request failure requestId=%s code=INTERNAL", request_id)
            response = JSONResponse(
                {"code": "INTERNAL", "message": "服务内部错误", "requestId": request_id},
                status_code=500,
            )
            await response(scope, receive, send_with_request_id)
