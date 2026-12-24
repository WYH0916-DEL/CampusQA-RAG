"""用户纠错路由（API-015 POST /messages/{id}/correction、API-022 GET /profile/corrections）。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.modules.corrections.repository import (
    CorrectionsRepository,
    get_corrections_repository,
)
from app.modules.corrections.schemas import (
    CorrectionCreate,
    CorrectionCreated,
    CorrectionPage,
)
from app.modules.corrections.service import CorrectionsService
from app.schemas.common import ErrorResponse

CORRECTIONS_ENDPOINT_IDS = frozenset({"API-015", "API-022"})

_ERROR_RESPONSES = {
    400: {"model": ErrorResponse, "description": "BAD_REQUEST：Idempotency-Key 缺失或非法。"},
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：缺少、无效或过期令牌。"},
    404: {"model": ErrorResponse, "description": "NOT_FOUND：消息不存在或非本人目标。"},
    409: {
        "model": ErrorResponse,
        "description": "MESSAGE_NOT_READY / IDEMPOTENCY_CONFLICT / IN_PROGRESS。",
    },
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR：正文、类型或分页参数非法。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：存储暂不可用。"},
}

router = APIRouter(tags=["个人中心与通知"])


def get_corrections_service(
    repository: Annotated[CorrectionsRepository, Depends(get_corrections_repository)],
) -> CorrectionsService:
    return CorrectionsService(repository)


def _reject_all_query_params(request: Request) -> None:
    for key in request.query_params:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            f"接口不支持查询参数 {key}",
            details={"field": key},
            headers={"Cache-Control": "no-store"},
        )


def _validate_page_query_params(request: Request) -> None:
    for key in request.query_params:
        if key not in ("page", "pageSize"):
            raise AppError(
                422,
                "VALIDATION_ERROR",
                f"接口不支持查询参数 {key}",
                details={"field": key},
                headers={"Cache-Control": "no-store"},
            )


def _parse_idempotency_key(raw: str | None) -> str:
    # 与 chat/feedback 保持同一 400 BAD_REQUEST 口径。
    if raw is None or not raw.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 Idempotency-Key 请求头")
    try:
        return str(UUID(raw.strip()))
    except ValueError:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 必须为 UUID") from None


@router.post(
    "/messages/{id}/correction",
    operation_id="api_api_015_correction",
    status_code=201,
    responses=_ERROR_RESPONSES,
    dependencies=[Depends(_reject_all_query_params)],
)
async def submit_correction(
    request: Request,
    id: Annotated[str, Path(description="助手消息 ID")],  # noqa: A002 - 契约路径参数名
    body: CorrectionCreate,
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[CorrectionsService, Depends(get_corrections_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CorrectionCreated:
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = _parse_idempotency_key(idempotency_key)
    status_code, created = await service.submit_correction(
        actor_id=int(principal.subject),
        raw_message_id=id,
        kind=body.kind,
        content=body.content,
        idempotency_key=key,
        path=request.url.path,
        request_id=str(request.state.request_id),
    )
    response.status_code = status_code
    response.headers["Cache-Control"] = "no-store"
    return created


@router.get(
    "/profile/corrections",
    operation_id="api_api_022_corrections",
    responses=_ERROR_RESPONSES,
    dependencies=[Depends(_validate_page_query_params)],
)
async def list_profile_corrections(
    response: Response,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[CorrectionsService, Depends(get_corrections_service)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> CorrectionPage:
    items, total = await service.list_corrections(
        actor_id=int(principal.subject), page=page, page_size=page_size
    )
    response.headers["Cache-Control"] = "no-store"
    return CorrectionPage(items=list(items), page=page, pageSize=page_size, total=total)
