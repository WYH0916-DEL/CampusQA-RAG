"""FR-U09 收藏接口路由：API-016 GET /favorites、API-017 POST /favorites、API-018 DELETE。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.modules.favorites.repository import (
    FavoritesRepository,
    get_favorites_repository,
)
from app.modules.favorites.schemas import (
    FavoriteCreate,
    FavoriteItem,
    FavoritePage,
    TargetType,
)
from app.modules.favorites.service import FavoritesService
from app.modules.feedback.idempotency import parse_idempotency_key
from app.schemas.common import ErrorResponse

FAVORITES_ENDPOINT_IDS = frozenset({"API-016", "API-017", "API-018"})
ALLOWED_FAVORITE_QUERY_PARAMS = frozenset({"targetType", "targetId", "keyword", "page", "pageSize"})

router = APIRouter(tags=["收藏"])


def get_favorites_service(
    repository: Annotated[FavoritesRepository, Depends(get_favorites_repository)],
) -> FavoritesService:
    return FavoritesService(repository)


def _reject_query_params(request: Request) -> None:
    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - ALLOWED_FAVORITE_QUERY_PARAMS)
    if unknown:
        details: list[dict[str, object]] = []
        for name in unknown:
            details.append(
                {
                    "loc": ["query", name],
                    "msg": "不支持的查询参数",
                    "type": "extra_forbidden",
                }
            )
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)
    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _ in items:
        if key != "targetId" and key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        details = [
            {
                "loc": ["query", name],
                "msg": "查询参数不能重复",
                "type": "duplicate_parameter",
            }
            for name in duplicates
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：未登录或令牌失效。"},
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR：参数非法或包含未知参数。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：收藏存储未就绪或暂不可用。"},
}


@router.get(
    "/favorites",
    response_model=FavoritePage,
    operation_id="api_api_016_favorites_list",
    summary="GET /favorites",
    description=(
        "分页查看本人收藏（targetType 可选 message/document）。每次读取实时校验目标可见性，"
        "可重复传入 targetId 筛选至多 100 个目标，keyword 仅搜索可用的问答和文档标题。"
        "目标失效返回 available=false 与 invalidatedAt 占位，不返回已删正文。"
    ),
    dependencies=[Depends(get_current_principal), Depends(_reject_query_params)],
    responses=_ERROR_RESPONSES,
)
async def list_favorites(
    response: Response,
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
    target_type: Annotated[
        TargetType | None,
        Query(alias="targetType", description="收藏目标类型：message 或 document"),
    ] = None,
    keyword: Annotated[str, Query(max_length=80)] = "",
    target_ids: Annotated[
        list[str] | None, Query(alias="targetId", max_length=100)
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> FavoritePage:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_favorites(
        actor_id=int(principal.subject),
        target_type=target_type,
        keyword=keyword.strip(),
        target_ids=target_ids,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/favorites",
    response_model=FavoriteItem,
    status_code=201,
    operation_id="api_api_017_favorites_create",
    summary="POST /favorites",
    description=(
        "收藏本人问答消息或可见文档。首次创建返回 201；已收藏重复新增返回原项 200，"
        "不触发取消。message 仅允许本人未删会话内 status=done 的助手消息，未完成状态返回 409 "
        "MESSAGE_NOT_READY，越权/不可见目标返回 404。需 UUID 格式 Idempotency-Key，24h 回放。"
    ),
    responses={
        200: {"model": FavoriteItem, "description": "已收藏，返回原项。"},
        400: {"model": ErrorResponse, "description": "BAD_REQUEST：缺少或非法 Idempotency-Key。"},
        404: {"model": ErrorResponse, "description": "NOT_FOUND：目标不存在或不可见。"},
        409: {
            "model": ErrorResponse,
            "description": "MESSAGE_NOT_READY / IDEMPOTENCY_CONFLICT / IN_PROGRESS。",
        },
        **_ERROR_RESPONSES,
    },
)
async def create_favorite(
    body: FavoriteCreate,
    request: Request,
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = parse_idempotency_key(idempotency_key)
    actor_id = int(principal.subject)
    request_id = str(getattr(request.state, "request_id", "unknown"))

    status_code, result = await service.add_favorite_idempotent(
        actor_id=actor_id,
        target_type=body.target_type,
        target_id=body.target_id,
        idempotency_key=key,
        path=request.url.path,
        request_id=request_id,
    )
    return JSONResponse(
        status_code=status_code,
        content=result.model_dump(mode="json", by_alias=True),
        headers={"Cache-Control": "no-store"},
    )


@router.delete(
    "/favorites/{id}",
    status_code=204,
    operation_id="api_api_018_favorites_remove",
    summary="DELETE /favorites/{id}",
    description=(
        "仅解除本人该条收藏关系，不删除原问答或文档；非本人或不存在返回 404 NOT_FOUND。"
        "成功返回 204 No Content。"
    ),
    responses={
        204: {"description": "已取消收藏。"},
        404: {"model": ErrorResponse, "description": "NOT_FOUND：收藏不存在或不属于本人。"},
        **_ERROR_RESPONSES,
    },
)
async def remove_favorite(
    id: str,
    request: Request,
    service: Annotated[FavoritesService, Depends(get_favorites_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Response:
    await service.remove_favorite(
        actor_id=int(principal.subject),
        favorite_id=id,
        request_id=str(getattr(request.state, "request_id", "unknown")),
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
