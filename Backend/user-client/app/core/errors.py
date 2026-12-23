"统一错误响应结构与异常处理器。"

from __future__ import annotations

import logging
from typing import Any

from campusqa_platform.db import DatabaseUnavailable
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    "带有稳定机器可读错误码的可预期 API 异常。"

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def not_implemented(api_id: str, purpose: str) -> AppError:
    "为尚未实现的接口返回脚手架显式 TODO 标记。"

    return AppError(
        501,
        "NOT_IMPLEMENTED",
        f"{api_id} 已登记契约但尚未实现（TODO）。",
        {"apiId": api_id, "status": "TODO", "purpose": purpose},
    )


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "unknown"))


def _error_payload(
    request: Request,
    code: str,
    message: str,
    details: Any | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
        "requestId": _request_id(request),
    }
    if details is not None:
        payload["details"] = details
    return payload


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        if exc.status_code in {401, 403, 429}:
            logger.warning("Access rejected requestId=%s code=%s", _request_id(request), exc.code)
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(request, exc.code, exc.message, exc.details),
            headers=exc.headers,
        )

    @app.exception_handler(DatabaseUnavailable)
    async def handle_database_unavailable(
        request: Request, _exc: DatabaseUnavailable
    ) -> JSONResponse:
        logger.warning("Authentication unavailable requestId=%s", _request_id(request))
        return JSONResponse(
            status_code=503,
            content=_error_payload(request, "UNAVAILABLE", "认证服务暂不可用"),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        if any(error.get("type") == "json_invalid" for error in errors):
            return JSONResponse(
                status_code=400,
                content=_error_payload(request, "BAD_REQUEST", "请求正文不是有效的 JSON"),
            )
        details = [
            {
                "loc": list(error.get("loc", [])),
                "msg": error.get("msg", ""),
                "type": error.get("type", ""),
            }
            for error in errors
        ]
        return JSONResponse(
            status_code=422,
            content=_error_payload(request, "VALIDATION_ERROR", "请求参数校验失败", details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {
            400: "BAD_REQUEST",
            401: "AUTH_EXPIRED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
        }
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                request,
                codes.get(exc.status_code, f"HTTP_{exc.status_code}"),
                "请求正文或参数格式无效" if exc.status_code == 400 else str(exc.detail),
            ),
            headers=getattr(exc, "headers", None),
        )
