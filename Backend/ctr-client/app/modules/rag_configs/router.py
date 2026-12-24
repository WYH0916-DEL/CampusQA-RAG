"""API-070/071 管理端 RAG 参数配置路由（读取整组快照与 If-Match 整组更新）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.session import get_db_session
from app.modules.rag_configs.repository import PostgresRagConfigRepository
from app.modules.rag_configs.schemas import RagConfigOut, RagConfigUpdate
from app.modules.rag_configs.service import RagConfigService
from app.schemas.common import ErrorResponse

RAG_CONFIG_ENDPOINT_IDS = frozenset({"API-070", "API-071"})

router = APIRouter(
    prefix="/rag-configs",
    tags=["管理端·配置、统计与模型"],
    dependencies=[Depends(require_admin_principal)],
)

_ALLOWED_QUERY_PARAMS: frozenset[str] = frozenset()

_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse, "description": "BAD_REQUEST：If-Match 缺失、重复或格式非法。"},
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：缺少、无效或过期令牌。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：非管理员角色不可访问。"},
    409: {
        "model": ErrorResponse,
        "description": "REVISION_CONFLICT：If-Match 与当前配置快照版本不符。",
    },
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：七键缺失/多余/类型范围非法或参数错误。",
    },
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：配置数据库未配置或存储异常。"},
}


def _reject_unexpected_query(request: Request) -> None:
    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - _ALLOWED_QUERY_PARAMS)
    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _ in items:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if unknown or duplicates:
        details = [
            {"loc": ["query", name], "msg": "不支持的查询参数", "type": "extra_forbidden"}
            for name in unknown
        ] + [
            {"loc": ["query", name], "msg": "查询参数不能重复", "type": "duplicate_parameter"}
            for name in duplicates
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


def _require_single_header(request: Request, name: str) -> None:
    if len(request.headers.getlist(name)) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")


def get_rag_config_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RagConfigService:
    return RagConfigService(PostgresRagConfigRepository(session))


@router.get(
    "",
    response_model=RagConfigOut,
    operation_id="api_api_070_get_rag_config",
    summary="GET /admin/rag-configs",
    description=(
        "读取当前激活的 A07 七键整组配置、集合级 versionNo 与快照元数据。"
        "versionNo 即 PUT 所需 If-Match 值；无库内激活配置或存储异常返回 503，绝不伪造默认值。"
    ),
    dependencies=[Depends(_reject_unexpected_query)],
    responses=_ERROR_RESPONSES,
)
async def get_rag_configs(
    response: Response,
    service: Annotated[RagConfigService, Depends(get_rag_config_service)],
) -> RagConfigOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_current()


@router.put(
    "",
    response_model=RagConfigOut,
    operation_id="api_api_071_put_rag_config",
    summary="PUT /admin/rag-configs",
    description=(
        "If-Match（当前集合 versionNo）+ 完整七键 values + changeReason 整组校验保存。"
        "每次合法提交生成新快照版本并同事务写审计（含恢复默认）；缺/多键、类型或范围错误、"
        "温度超供应商范围返回 422 且不部分生效；版本不符 409 REVISION_CONFLICT。"
    ),
    dependencies=[Depends(_reject_unexpected_query)],
    responses=_ERROR_RESPONSES,
)
async def put_rag_configs(
    body: RagConfigUpdate,
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    service: Annotated[RagConfigService, Depends(get_rag_config_service)],
) -> RagConfigOut:
    _require_single_header(request, "If-Match")
    response.headers["Cache-Control"] = "no-store"
    return await service.update_current(
        if_match=request.headers.get("if-match"),
        values=body.values,
        change_reason=body.change_reason,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )
