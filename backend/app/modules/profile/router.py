"""个人资料与站内通知路由（FR-U10）。

挂载前缀 /api/v1，路径相对前缀：
- GET   /profile                 读取本人资料
- PATCH /profile                 修改昵称、身份、通知开关（至少一项）
- POST  /profile/avatar          上传头像（JPG/PNG/WebP ≤2MB，按内容校验）
- GET   /notifications           本人通知分页列表（unreadOnly 可选）
- PATCH /notifications/{id}      标记本人通知已读（read=true）

G1-D 阶段说明：路由签名、请求模型、响应模型、依赖与错误码按 04 册固定；
真正读写数据库与生成通知属于 G3/G4，当前统一抛 503 UNAVAILABLE（不造假数据）。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Path, Query, UploadFile

from app.core.deps import UserCtx, get_current_user, idempotency_key
from app.core.errors import ApiError, too_large, unsupported_type
from app.core.types import IdStr, Page, PageParams, pagination
from app.modules.profile.schemas import (
    AVATAR_MAX_BYTES,
    AvatarOut,
    NotificationItem,
    NotificationPatch,
    ProfileOut,
    ProfileUpdate,
    detect_avatar_type,
)

router = APIRouter(tags=["个人资料与站内通知"])

# 未接入实现的统一占位提示，不泄露内部堆栈
_NOT_IMPLEMENTED = "接口契约已定义，业务实现待 G3/G4 接入"

_AUTH_RESPONSES = {401: {"description": "未登录或令牌失效（AUTH_EXPIRED）"}}
_UNAVAILABLE_RESPONSE = {503: {"description": "服务暂不可用或依赖未接入（UNAVAILABLE）"}}


@router.get(
    "/profile",
    response_model=ProfileOut,
    summary="读取本人资料",
    response_description="本人资料（不含角色修改入口与密码信息）",
    responses={**_AUTH_RESPONSES, **_UNAVAILABLE_RESPONSE},
)
async def get_profile(
    current_user: Annotated[UserCtx, Depends(get_current_user)],
) -> ProfileOut:
    # 只读 current_user.id 对应的本人资料，不返回密码哈希、不提供 role 修改入口。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.patch(
    "/profile",
    response_model=ProfileOut,
    summary="修改本人资料",
    response_description="更新后的本人资料",
    responses={
        422: {"description": "字段校验失败（VALIDATION_ERROR），如昵称长度不合法或未提交任何字段"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def update_profile(
    payload: ProfileUpdate,
    current_user: Annotated[UserCtx, Depends(get_current_user)],
) -> ProfileOut:
    # 校验规则：昵称 2～20 字、identity 四选一、至少一项且不得为 null；
    # 修改 identity 只影响政策适用范围判断，绝不修改 role（实现时禁止写角色字段）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.post(
    "/profile/avatar",
    response_model=AvatarOut,
    summary="上传头像",
    response_description="新头像地址；校验失败时不覆盖旧图",
    responses={
        400: {"description": "缺少或非法 Idempotency-Key（BAD_REQUEST）"},
        413: {"description": "文件超过 2 MB（TOO_LARGE）"},
        415: {"description": "实际内容不是 JPG/PNG/WebP（UNSUPPORTED_TYPE）"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def upload_avatar(
    file: Annotated[UploadFile, File(description="JPG、PNG 或 WebP，≤2 MB，按实际文件内容判断类型")],
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    _idempotency_key: Annotated[str, Depends(idempotency_key)],
) -> AvatarOut:
    # 只读上限 +1 字节即可判断是否超限，避免把超大文件全部读入内存
    data = await file.read(AVATAR_MAX_BYTES + 1)
    await file.close()
    if len(data) > AVATAR_MAX_BYTES:
        raise too_large("头像不能超过 2 MB")
    if not data or detect_avatar_type(data) is None:
        raise unsupported_type("头像仅支持 JPG、PNG 或 WebP，请替换文件后重试")
    # TODO(G4): 落盘或对象存储、生成头像地址、更新 users.avatar_url；
    #   任何校验失败都必须保留旧图（AC-U10-01）。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.get(
    "/notifications",
    response_model=Page[NotificationItem],
    summary="本人站内通知列表",
    response_description="分页通知列表，按创建时间、ID 降序；未读项 readAt 为 null",
    responses={**_AUTH_RESPONSES, **_UNAVAILABLE_RESPONSE},
)
async def list_notifications(
    current_user: Annotated[UserCtx, Depends(get_current_user)],
    params: Annotated[PageParams, Depends(pagination)],
    unread_only: Annotated[
        bool, Query(alias="unreadOnly", description="true 只返回未读通知，默认 false 返回全部")
    ] = False,
) -> Page[NotificationItem]:
    # 只允许查询 current_user.id 的通知；关闭通知开关不阻止查看已有通知与处理结果。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)


@router.patch(
    "/notifications/{id}",
    response_model=NotificationItem,
    summary="标记本人通知已读",
    response_description="更新后的通知项；重复标记保留首次 readAt",
    responses={
        404: {"description": "通知不存在或非本人通知（NOT_FOUND，不暴露是否属于他人）"},
        422: {"description": "请求体校验失败，如 read 不为 true 或 body 为空"},
        **_AUTH_RESPONSES,
        **_UNAVAILABLE_RESPONSE,
    },
)
async def mark_notification_read(
    id: Annotated[IdStr, Path(description="通知 ID，十进制正整数字符串")],
    payload: NotificationPatch,
    current_user: Annotated[UserCtx, Depends(get_current_user)],
) -> NotificationItem:
    # 重复标记已读必须保留首次 read_at；非本人或不存在统一返回 404。
    raise ApiError("UNAVAILABLE", _NOT_IMPLEMENTED)
