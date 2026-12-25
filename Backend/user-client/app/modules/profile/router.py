"""个人资料与站内通知路由（API-019/020/021 资料与头像、API-023/024 通知）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, Path, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.modules.feedback.idempotency import parse_idempotency_key
from app.modules.profile.notification_repository import (
    NotificationRepository,
    get_notification_repository,
)
from app.modules.profile.notification_service import NotificationService
from app.modules.profile.repository import ProfileRepository, get_profile_repository
from app.modules.profile.schemas import (
    AVATAR_MAX_BYTES,
    AvatarOut,
    NotificationItem,
    NotificationPage,
    NotificationPatch,
    ProfileOut,
    ProfileUpdate,
)
from app.modules.profile.service import ProfileService
from app.schemas.common import ErrorResponse

PROFILE_ENDPOINT_IDS = frozenset({"API-019", "API-020", "API-021", "API-023", "API-024"})

_NO_STORE = {"Cache-Control": "no-store"}
_SESSION_ERRORS = {
    401: {"model": ErrorResponse, "description": "缺少、无效、已注销或已过期令牌。"},
}
_UPDATE_ERRORS = {
    **_SESSION_ERRORS,
    422: {"model": ErrorResponse, "description": "空 body、含 null 值、越界字段或超长昵称。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：个人资料存储暂不可用。"},
}
_AVATAR_ERRORS = {
    **_SESSION_ERRORS,
    400: {
        "model": ErrorResponse,
        "description": "缺失、非法或多值的 Idempotency-Key（BAD_REQUEST）。",
    },
    409: {
        "model": ErrorResponse,
        "description": "同键异体（IDEMPOTENCY_CONFLICT）或处理中（IN_PROGRESS）。",
    },
    413: {"model": ErrorResponse, "description": "头像超过 2 MB（TOO_LARGE）。"},
    415: {
        "model": ErrorResponse,
        "description": "非 JPG/PNG/WebP 或图片损坏无法解码（UNSUPPORTED_TYPE）。",
    },
    422: {"model": ErrorResponse, "description": "缺少 file 字段、非 multipart 或携带查询参数。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：个人资料或文件存储暂不可用。"},
}
_NOTIFICATION_ERRORS = {
    **_SESSION_ERRORS,
    404: {"model": ErrorResponse, "description": "NOT_FOUND：通知不存在或非本人。"},
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR：分页、筛选或请求体非法。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：通知存储暂不可用。"},
}
_NOTIFICATION_QUERY_KEYS = frozenset({"unreadOnly", "page", "pageSize"})

router = APIRouter(tags=["个人中心与通知"])


def get_profile_service(
    repository: Annotated[ProfileRepository, Depends(get_profile_repository)],
) -> ProfileService:
    return ProfileService(repository)


def get_notification_service(
    repository: Annotated[NotificationRepository, Depends(get_notification_repository)],
) -> NotificationService:
    return NotificationService(repository)


def _reject_query_params(request: Request) -> None:
    for key in request.query_params:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            f"接口不支持查询参数 {key}",
            details={"field": key},
            headers={"Cache-Control": "no-store"},
        )


@router.get("/profile", operation_id="api_api_019_profile", responses=_UPDATE_ERRORS)
async def get_profile(
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[ProfileService, Depends(get_profile_service)],
) -> ProfileOut:
    _reject_query_params(request)
    result = await service.get_profile(actor_id=int(principal.subject))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.patch("/profile", operation_id="api_api_020_profile", responses=_UPDATE_ERRORS)
async def update_profile(
    request: Request,
    body: ProfileUpdate,
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[ProfileService, Depends(get_profile_service)],
) -> ProfileOut:
    _reject_query_params(request)
    result = await service.update_profile(actor_id=int(principal.subject), body=body)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/profile/avatar",
    operation_id="api_api_021_profile_avatar",
    response_model=AvatarOut,
    responses=_AVATAR_ERRORS,
)
async def upload_profile_avatar(
    request: Request,
    file: Annotated[UploadFile, File(description="JPG、PNG 或 WebP 头像，≤2 MB")],
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[ProfileService, Depends(get_profile_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    _reject_query_params(request)
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(
            400,
            "BAD_REQUEST",
            "Idempotency-Key 请求头只能提供一次",
            headers=_NO_STORE,
        )
    try:
        key = parse_idempotency_key(idempotency_key)
    except AppError as exc:
        raise AppError(
            exc.status_code, exc.code, exc.message, exc.details, headers=_NO_STORE
        ) from exc

    data = await file.read(AVATAR_MAX_BYTES + 1)
    await file.close()
    status_code, body = await service.upload_avatar(
        actor_id=int(principal.subject),
        file_data=data,
        key=key,
        request_path=request.url.path,
    )
    return JSONResponse(status_code=status_code, content=body, headers=_NO_STORE)


@router.get("/media/avatars/{filename}", include_in_schema=False)
async def read_profile_avatar(
    filename: Annotated[str, Path(description="头像文件名 <userId>-<hash12>.<jpg|png|webp>")],
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[ProfileService, Depends(get_profile_service)],
) -> Response:
    """头像媒体读取（05 册：受控文件卷须走鉴权接口读取，不公开暴露存储路径）。"""

    data, media_type = await service.read_avatar(filename=filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get(
    "/notifications",
    operation_id="api_api_023_notifications",
    responses=_NOTIFICATION_ERRORS,
)
async def list_notifications(
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[NotificationService, Depends(get_notification_service)],
    unread_only: Annotated[bool, Query(alias="unreadOnly")] = False,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> NotificationPage:
    for key in request.query_params:
        if key not in _NOTIFICATION_QUERY_KEYS:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"接口不支持查询参数 {key}",
                details={"field": key},
                headers={"Cache-Control": "no-store"},
            )
    items, total = await service.list_notifications(
        actor_id=int(principal.subject),
        unread_only=unread_only,
        page=page,
        page_size=page_size,
    )
    response.headers["Cache-Control"] = "no-store"
    return NotificationPage(items=list(items), page=page, pageSize=page_size, total=total)


@router.patch(
    "/notifications/{id}",
    operation_id="api_api_024_notification",
    responses=_NOTIFICATION_ERRORS,
)
async def mark_notification_read(
    request: Request,
    id: Annotated[str, Path(description="通知 ID")],  # noqa: A002 - 契约路径参数名
    body: NotificationPatch,
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[NotificationService, Depends(get_notification_service)],
) -> NotificationItem:
    _reject_query_params(request)
    result = await service.mark_notification_read(
        actor_id=int(principal.subject), raw_notification_id=id
    )
    response.headers["Cache-Control"] = "no-store"
    return result
