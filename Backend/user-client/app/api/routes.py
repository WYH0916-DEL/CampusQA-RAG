"""将接口清单中的每一行注册为需要鉴权的 TODO 接口。"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Path, Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from app.api.registry import Endpoint
from app.core.config import get_settings
from app.core.errors import not_implemented
from app.schemas.common import ErrorResponse

# 在用户端接口范围内，只有健康检查和登录接口公开。
PUBLIC_USER_ENDPOINT_IDS = frozenset({"API-001", "API-002"})
_PATH_PARAM = re.compile(r"{([A-Za-z_][A-Za-z0-9_]*)}")


def _path_params(template: str) -> list[str]:
    return _PATH_PARAM.findall(template)


def _slug(path: str) -> str:
    last = [part for part in path.split("/") if part and not part.startswith("{")]
    return re.sub(r"[^a-z0-9]+", "_", (last[-1] if last else "root").lower()).strip("_") or "root"


def _make_handler(entry: Endpoint) -> Callable[..., Any]:
    "构造带类型的函数签名，使 FastAPI 能生成路径参数文档并校验其是否存在。"

    parameters = ["request: Request"]
    for name in _path_params(entry["path"]):
        parameters.append(
            f"{name}: str = Path(..., description='TODO: define format and validation.')"
        )
    source = (
        f"async def endpoint({', '.join(parameters)}) -> None:\n"
        "    raise not_implemented(api_id, purpose)\n"
    )
    namespace: dict[str, Any] = {
        "Request": Request,
        "Path": Path,
        "not_implemented": not_implemented,
        "api_id": entry["id"],
        "purpose": entry["purpose"],
    }
    exec(source, namespace)  # noqa: S102 - 路径参数标识符已在上面通过正则校验
    handler = namespace["endpoint"]
    handler.__name__ = f"api_{entry['id'].lower().replace('-', '_')}_{_slug(entry['path'])}"
    handler.__doc__ = f"{entry['id']} {entry['method']} {entry['path']} — TODO: {entry['purpose']}"
    return handler


def _responses(entry: Endpoint, *, public: bool, admin: bool) -> dict[int | str, dict[str, Any]]:
    responses: dict[int | str, dict[str, Any]] = {
        501: {
            "model": ErrorResponse,
            "description": "脚手架占位：接口尚未实现（TODO），统一返回 NOT_IMPLEMENTED。",
        }
    }
    if entry["id"] == "API-010":
        responses[200] = {
            "description": "实现后返回 SSE 流（text/event-stream，POST，非 EventSource）。",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    elif entry["id"] == "API-029":
        responses[200] = {
            "description": "实现后返回受权限控制的 PDF 预览，并支持 Range 请求。",
            "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
        }
    elif entry["method"] == "DELETE":
        responses[204] = {"description": "实现后约定为 204 No Content。"}
    if not public:
        responses[401] = {
            "model": ErrorResponse,
            "description": "AUTH_EXPIRED：缺少、无效或过期的 Bearer 令牌。",
        }
    if admin:
        responses[403] = {
            "model": ErrorResponse,
            "description": "FORBIDDEN：已登录但不是管理员。",
        }
    return responses


def register_contract_routes(
    app: FastAPI,
    endpoints: tuple[Endpoint, ...],
    auth_dependency: Callable[..., Any],
    *,
    public_ids: frozenset[str] = frozenset(),
    admin: bool = False,
    skip_ids: frozenset[str] = frozenset(),
) -> None:
    "挂载清单中尚未被真实实现替换的接口；未实现接口返回 501。"

    prefix = get_settings().api_v1_prefix.rstrip("/")
    for entry in endpoints:
        api_id = entry["id"]
        if api_id in skip_ids:
            continue
        public = api_id in public_ids
        handler = _make_handler(entry)
        full_path = f"{prefix}{entry['path']}"
        dependencies = [] if public else [Depends(auth_dependency)]
        description = (
            f"{entry['purpose']}\n\n"
            f"状态：TODO（尚未实现，当前调用返回 501 NOT_IMPLEMENTED）。\n\n"
            f"负责人：{entry['owner']}；优先级：{entry['priority']}；计划阶段：{entry['stage']}。\n\n"
            f"契约备注：{entry['notes'] or '无'}"
        )
        app.add_api_route(
            full_path,
            handler,
            methods=[entry["method"]],
            name=handler.__name__,
            dependencies=dependencies,
            response_model=None,
            responses=_responses(entry, public=public, admin=admin),
            operation_id=handler.__name__,
            tags=[entry["group"]],
            summary=f"{entry['method']} {entry['path']}",
            description=description,
            include_in_schema=True,
        )

    # FastAPI 可以推断 200/204 的响应文档类型；保留这些导入供契约提示使用。
    _ = (JSONResponse, Response, StreamingResponse)
