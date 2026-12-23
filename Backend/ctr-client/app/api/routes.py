"将管理端接口清单的每一行注册在管理员角色校验之后。"

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from typing import Any

from fastapi import Depends, FastAPI, Path, Request

from app.api.registry import Endpoint
from app.core.config import get_settings
from app.core.errors import not_implemented
from app.schemas.common import ErrorResponse

_PATH_PARAM = re.compile(r"{([A-Za-z_][A-Za-z0-9_]*)}")


def _slug(path: str) -> str:
    last = [part for part in path.split("/") if part and not part.startswith("{")]
    return re.sub(r"[^a-z0-9]+", "_", (last[-1] if last else "root").lower()).strip("_") or "root"


def _make_handler(entry: Endpoint) -> Callable[..., Any]:
    parameters = ["request: Request"]
    for name in _PATH_PARAM.findall(entry["path"]):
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
    exec(source, namespace)  # noqa: S102 - 标识符已在上面通过正则校验
    handler = namespace["endpoint"]
    handler.__name__ = f"api_{entry['id'].lower().replace('-', '_')}_{_slug(entry['path'])}"
    handler.__doc__ = f"{entry['id']} {entry['method']} {entry['path']} — TODO: {entry['purpose']}"
    return handler


def _responses(entry: Endpoint) -> dict[int | str, dict[str, Any]]:
    responses: dict[int | str, dict[str, Any]] = {
        401: {
            "model": ErrorResponse,
            "description": "AUTH_EXPIRED：缺少、无效或过期的 Bearer 令牌。",
        },
        403: {
            "model": ErrorResponse,
            "description": "FORBIDDEN：已登录但不是管理员。",
        },
        501: {
            "model": ErrorResponse,
            "description": "脚手架占位：接口尚未实现（TODO），统一返回 NOT_IMPLEMENTED。",
        },
    }
    if entry["method"] == "DELETE":
        responses[204] = {"description": "实现后约定为 204 No Content。"}
    return responses


def register_contract_routes(
    app: FastAPI,
    endpoints: tuple[Endpoint, ...],
    auth_dependency: Callable[..., Any],
    *,
    skip_ids: Collection[str] = (),
) -> None:
    prefix = get_settings().api_v1_prefix.rstrip("/")
    skipped = frozenset(skip_ids)
    for entry in endpoints:
        if entry["id"] in skipped:
            continue
        handler = _make_handler(entry)
        description = (
            f"{entry['purpose']}\n\n"
            f"状态：TODO（尚未实现，当前调用返回 501 NOT_IMPLEMENTED）。\n\n"
            f"负责人：{entry['owner']}；优先级：{entry['priority']}；计划阶段：{entry['stage']}。\n\n"
            f"契约备注：{entry['notes'] or '无'}"
        )
        app.add_api_route(
            f"{prefix}{entry['path']}",
            handler,
            methods=[entry["method"]],
            name=handler.__name__,
            dependencies=[Depends(auth_dependency)],
            response_model=None,
            responses=_responses(entry),
            operation_id=handler.__name__,
            tags=[entry["group"]],
            summary=f"{entry['method']} {entry['path']}",
            description=description,
            include_in_schema=True,
        )
