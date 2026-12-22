"""CampusRAG 后端应用入口（G1 最小可运行骨架）。

当前负责：
- 创建 FastAPI 实例，并在 /api/v1 下挂载已定义的模块路由（profile、corrections、favorites）；
- 挂载公共请求号中间件与统一错误处理器（见 app/core/errors.py）；
- 提供公开探活 GET /health。

按《04 前后端接口契约》v3.0：/health 为公开探活，正常返回 200 与 status=ok，
依赖未就绪返回 503 与 status=unavailable；不返回密钥、数据库地址及堆栈。

数据库依赖（PostgreSQL 16 + pgvector）在接入前，/health 只报告应用进程存活，
接入后请在此处补上真实依赖检查。
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.errors import (
    ApiError,
    ErrorDetail,
    RequestIdMiddleware,
    get_request_id,
)
from app.modules.corrections.router import router as corrections_router
from app.modules.favorites.router import router as favorites_router
from app.modules.profile.router import router as profile_router

API_PREFIX = "/api/v1"

app = FastAPI(
    title="CampusRAG API",
    version="3.0.0",
    description="东莞理工学院校园智能咨询系统后端接口（契约见 04 前后端接口契约 v3.0）",
)
app.add_middleware(RequestIdMiddleware)

# 模块路由统一挂在 /api/v1 下；各 router 内部只写相对路径
app.include_router(profile_router, prefix=API_PREFIX)
app.include_router(corrections_router, prefix=API_PREFIX)
app.include_router(favorites_router, prefix=API_PREFIX)


# ---------------------------------------------------------------------------
# 统一错误响应
# ---------------------------------------------------------------------------

@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    """把业务层抛出的 ApiError 转成契约错误体，并保证 requestId 与响应头一致。"""
    status, headers, body = exc.to_response(get_request_id(request.scope))
    return JSONResponse(status_code=status, content=body, headers=headers)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Pydantic 校验失败统一映射为 422 VALIDATION_ERROR，details 给出字段定位。"""
    details: list[ErrorDetail] = []
    loc_prefixes = ("body", "query", "path", "header", "cookie")
    # Pydantic 默认英文文案统一转为中文，自定义校验器已给出中文消息时原样保留
    default_messages = {
        "missing": "缺少必填字段",
        "extra_forbidden": "不接受契约之外的字段",
        "string_type": "必须是字符串",
        "bool_type": "必须是布尔值",
        "bool_parsing": "必须是布尔值",
        "int_parsing": "必须是整数",
        "int_type": "必须是整数",
        "string_pattern_mismatch": "格式不符合要求",
        "json_invalid": "请求体不是合法的 JSON",
    }
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", ())]
        # 去掉 loc 的来源前缀，使 field 为纯字段名（如 content / pageSize / id）
        while loc and loc[0] in loc_prefixes:
            loc = loc[1:]
        message = default_messages.get(err.get("type", ""), err.get("msg", "参数校验失败"))
        details.append(ErrorDetail(field=".".join(loc) or None, message=message))
    # 顶层 message 取第一条具体错误，便于前端直接提示；无明细时用错误码默认文案
    top_message = details[0].message if details else None
    api_error = ApiError("VALIDATION_ERROR", top_message, details=details)
    status, headers, body = api_error.to_response(get_request_id(request.scope))
    return JSONResponse(status_code=status, content=body, headers=headers)


# ---------------------------------------------------------------------------
# 探活
# ---------------------------------------------------------------------------

@app.get("/health", tags=["公共"], summary="公开探活")
async def health() -> dict[str, str]:
    return {"status": "ok"}
