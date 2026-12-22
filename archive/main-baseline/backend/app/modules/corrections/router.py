"""用户纠错路由（FR-U07）。

挂载前缀 /api/v1，路径相对前缀：
- POST /messages/{id}/correction  提交纠错或补充（201，回 id、status）
- GET  /profile/corrections      本人纠错分页列表（包含 pending 与已办结）

G1-D 阶段说明：签名、模型、依赖与可见错误码按 04 册固定；落库与审核流转属于
G4，当前业务实现统一抛 503 UNAVAILABLE。管理端 PATCH /admin/corrections/{id}
由梁展榕实现，本模块只负责用户侧提交与查询。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.core.deps import UserCtx, get_current_user, idempotency_key
from app.core.errors import ApiError
from app.core.types import IdStr, Page, PageParams, pagination
from app.modules.corrections.schemas import (
    CorrectionCreate,
    CorrectionCreated,
    CorrectionItem,
)

router = APIRouter(tags=["用户纠错"])

_NOT_IMPLEMENTED = "接口契约已定义，业务实现待 G4 接入"

_AUTH_RESPONSES = {401: {"description": "未登录或令牌失效（AUTH_EXPIRED）"}}
_UNAVAILABLE_RESPONSE = {503: {"description": "服务暂不可用或依赖未接入（UNAVAILABLE）"}}


@router.post(
    "/messages/{id}/correction",
    response_model=CorrectionCreated,
    status_code=201,
    summary="提交纠错或补充依据",
    response_description="已受理，返回纠错 ID 与初始状态 pending",
    responses={
        400: {"description": "缺少或非法 Idempotency-Key（BAD_REQUEST）"},
        404: {"description": "消息不存在、非本人消息、非助手消息或所属会话已删（NOT_FOUND）"},
        409: {"description": "消息仍在生成中，不能提交纠错（MESSAGE_NOT_READY）"},
        422: {"description": "kind 非法，或 content 去空白后为空/超过 500 字（VALIDATION_ERROR）"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def create_correction(
    id: Annotated[IdStr, Path(description="被纠错的助手消息 ID，十进制正整数字符串")],
    payload: CorrectionCreate,
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    _idempotency_key: Annotated[str, Depends(idempotency_key)],
) -> CorrectionCreated:
    # 实现时校验顺序：消息存在且属于 current_user（否则 404）→ 为已完成助手消息
    # （生成中 409 MESSAGE_NOT_READY）→ 同 Idempotency-Key 同内容重放返回原 id。
    # 待审文本只入库，不参与回答（AC-U07-02）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.get(
    "/profile/corrections",
    response_model=Page[CorrectionItem],
    summary="本人纠错记录",
    response_description="本人纠错分页列表，按提交时间、ID 降序；含处理状态与回复",
    responses={**_AUTH_RESPONSES, **_UNAVAILABLE_RESPONSE},
)
async def list_my_corrections(
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    params: Annotated[PageParams, Depends(pagination)],
) -> Page[CorrectionItem]:
    # 只查 current_user.id 的记录；通知开关关闭不影响查看处理结果（AC-U10-07）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)
