"FR-A08 模型路由 4 个管理接口路由（仅 POST test，遵循 D-01）。"

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Header, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.db.session import get_db_session
from app.modules.model_routes.schemas import (
    ModelRouteCreate,
    ModelRouteListOut,
    ModelRouteOut,
    ModelRoutePatch,
    ModelRouteTestOut,
    RouteTestRequest,
)
from app.modules.model_routes.service import (
    create_route,
    list_routes,
    parse_route_id,
    run_route_test,
    update_route,
)

router = APIRouter(
    prefix="/model-routes",
    tags=["管理端·配置、统计与模型"],
    dependencies=[Depends(require_admin_principal)],
)


def get_probe_transport(request: Request) -> httpx.AsyncBaseTransport | None:
    return getattr(request.app.state, "model_route_probe_transport", None)


def get_probe_timeout(request: Request) -> float:
    custom = getattr(request.app.state, "llm_self_check_timeout_seconds", None)
    return float(custom) if custom is not None else get_settings().llm_self_check_timeout_seconds


def _require_single_header(request: Request, name: str) -> None:
    if len(request.headers.getlist(name)) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")


@router.get("", response_model=ModelRouteListOut)
async def get_model_routes(
    _principal: AdminPrincipal,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ModelRouteListOut:
    "API-075：按 priority、id 升序返回 items，不回显任何密钥原文。"

    return ModelRouteListOut(items=await list_routes(session))


@router.post("", status_code=201, response_model=ModelRouteOut)
async def post_model_route(
    body: ModelRouteCreate,
    request: Request,
    principal: AdminPrincipal,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ModelRouteOut:
    """API-076：201 登记路由。apiKeyRef 仅环境变量名且须已配置非空（否则 422 INVALID_ROUTE）。

    启用前连通性验证：enabled=true 时在写事务外先做单次连通探测，失败返回 409 NOT_READY 并回滚。
    priority=1 保留给环境变量主路由；启用 priority 冲突或名称冲突返回 409 ROUTE_CONFLICT。
    须携带 UUID Idempotency-Key，成功登记可在 24 小时内回放。
    """

    _require_single_header(request, "Idempotency-Key")
    settings = get_settings()
    return await create_route(
        session,
        body,
        actor_id=int(principal.subject),
        path=request.scope["route"].path,
        idempotency_key=parse_idempotency_key(idempotency_key),
        request_id=str(request.state.request_id),
        trust_env=settings.llm_trust_env,
        timeout_seconds=get_probe_timeout(request),
        transport=get_probe_transport(request),
        approved_map=settings.campusqa_model_route_keys,
        secret_source=settings.model_api_key_values(),
    )


@router.patch("/{id}", response_model=ModelRouteOut)
async def patch_model_route(
    body: ModelRoutePatch,
    request: Request,
    principal: AdminPrincipal,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    id: str = Path(description="十进制字符串路由 ID"),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ModelRouteOut:
    """API-077：If-Match 乐观锁更新。

    缺/非法 If-Match 返回 400 BAD_REQUEST，版本不符返回 409 REVISION_CONFLICT。
    关键连接参数（baseUrl/modelName/apiKeyRef）变化或重新启用时先做连通探测再落库，
    失败返回 409 NOT_READY 并整次回滚；停用时连接参数变化将 health_status 重置为 unknown。
    不得停用最后一条有效主路由（409 INVALID_TRANSITION）。
    """

    _require_single_header(request, "If-Match")
    parsed_id = parse_route_id(id)
    settings = get_settings()
    return await update_route(
        session,
        parsed_id,
        body,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
        trust_env=settings.llm_trust_env,
        timeout_seconds=get_probe_timeout(request),
        transport=get_probe_transport(request),
        approved_map=settings.campusqa_model_route_keys,
        secret_source=settings.model_api_key_values(),
    )


@router.post("/{id}/test", response_model=ModelRouteTestOut)
async def post_model_route_test(
    body: RouteTestRequest,
    request: Request,
    principal: AdminPrincipal,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    id: str = Path(description="十进制字符串路由 ID"),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ModelRouteTestOut:
    """API-078：空对象 + UUID Idempotency-Key 单次探测；不要求 If-Match，不递增 revision。"""

    _require_single_header(request, "Idempotency-Key")
    route_id = parse_route_id(id)
    settings = get_settings()
    return await run_route_test(
        session,
        route_id,
        actor_id=int(principal.subject),
        path=request.scope["route"].path.replace("{id}", str(route_id)),
        idempotency_key=parse_idempotency_key(idempotency_key),
        request_id=str(request.state.request_id),
        trust_env=settings.llm_trust_env,
        timeout_seconds=get_probe_timeout(request),
        transport=get_probe_transport(request),
        approved_map=settings.campusqa_model_route_keys,
        secret_source=settings.model_api_key_values(),
    )
