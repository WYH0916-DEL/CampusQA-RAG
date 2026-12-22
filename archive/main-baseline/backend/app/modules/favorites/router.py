"""收藏路由（FR-U09）。

挂载前缀 /api/v1，路径相对前缀：
- GET    /favorites             本人收藏分页列表，可按 targetType 筛选
- POST   /favorites             新增收藏：新建 201，已收藏返回原项 200
- DELETE /favorites/{id}        取消收藏：204 无正文，仅解除关系

G1-D 阶段说明：签名、模型、依赖与可见错误码按 04 册固定；读写数据库与目标
权限复核属于 G4，当前业务实现统一抛 503 UNAVAILABLE。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.core.deps import UserCtx, get_current_user, idempotency_key
from app.core.errors import ApiError
from app.core.types import IdStr, Page, PageParams, pagination
from app.modules.favorites.schemas import (
    FavoriteCreate,
    FavoriteItem,
    FavoriteTargetType,
)

router = APIRouter(tags=["收藏"])

_NOT_IMPLEMENTED = "接口契约已定义，业务实现待 G4 接入"

_AUTH_RESPONSES = {401: {"description": "未登录或令牌失效（AUTH_EXPIRED）"}}
_UNAVAILABLE_RESPONSE = {503: {"description": "服务暂不可用或依赖未接入（UNAVAILABLE）"}}


@router.get(
    "/favorites",
    response_model=Page[FavoriteItem],
    summary="本人收藏列表",
    response_description="分页收藏列表，按收藏时间、ID 降序；失效项 available=false",
    responses={**_AUTH_RESPONSES, **_UNAVAILABLE_RESPONSE},
)
async def list_favorites(
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    params: Annotated[PageParams, Depends(pagination)],
    target_type: Annotated[
        FavoriteTargetType | None,
        Query(alias="targetType", description="按 message 或 document 筛选，省略返回全部"),
    ] = None,
) -> Page[FavoriteItem]:
    # 只查 current_user.id 的收藏；读取时重新检查目标权限与当前状态，
    # 失效项返回 available=false 与失效时间，不返回已删正文（AC-U09-03）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.post(
    "/favorites",
    response_model=FavoriteItem,
    status_code=201,
    summary="新增收藏",
    response_description="新建返回 201；同一目标重复收藏返回原项 200（不新增记录）",
    responses={
        200: {"description": "已收藏，返回原收藏项（字段同 201 响应）", "model": FavoriteItem},
        400: {"description": "缺少或非法 Idempotency-Key（BAD_REQUEST）"},
        404: {"description": "目标不存在、非本人消息或当前不可访问（NOT_FOUND）"},
        422: {"description": "targetType / targetId 不合法（VALIDATION_ERROR）"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def create_favorite(
    payload: FavoriteCreate,
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    _idempotency_key: Annotated[str, Depends(idempotency_key)],
) -> FavoriteItem:
    # 实现时：唯一约束 (user_id, target_type, target_id) 冲突时读取原记录返回 200；
    # message 只能指向本人未删会话内已完成的助手消息，document 必须为已发布且可访问；
    # 不同类型相同编号允许并存（AC-U09-02）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.delete(
    "/favorites/{id}",
    status_code=204,
    summary="取消收藏",
    response_description="已取消，无正文；不删除原问答或文档",
    responses={
        204: {"description": "取消成功，无正文"},
        404: {"description": "收藏记录不存在或非本人收藏（NOT_FOUND）"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def delete_favorite(
    id: Annotated[IdStr, Path(description="收藏记录 ID，不是目标消息或文档 ID")],
    current_user: Annotated[UserCtx, Depends(get_current_user)],
) -> None:
    # 只删除 current_user.id 名下该条收藏记录；他人或不存在的 ID 一律 404。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)
