"""个人资料路由（API-019 GET /profile、API-020 PATCH /profile）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.modules.profile.repository import ProfileRepository, get_profile_repository
from app.modules.profile.schemas import ProfileOut, ProfileUpdate
from app.modules.profile.service import ProfileService
from app.schemas.common import ErrorResponse

PROFILE_ENDPOINT_IDS = frozenset({"API-019", "API-020"})

_SESSION_ERRORS = {
    401: {"model": ErrorResponse, "description": "缺少、无效、已注销或已过期令牌。"},
}
_UPDATE_ERRORS = {
    **_SESSION_ERRORS,
    422: {"model": ErrorResponse, "description": "空 body、含 null 值、越界字段或超长昵称。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：个人资料存储暂不可用。"},
}

router = APIRouter(tags=["个人中心与通知"])


def get_profile_service(
    repository: Annotated[ProfileRepository, Depends(get_profile_repository)],
) -> ProfileService:
    return ProfileService(repository)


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
