"""治理复核路由：质量标记流转与纠错查询/裁决（API-054～056）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.modules.governance import service
from app.modules.governance.schemas import (
    CorrectionPatch,
    CorrectionReviewItem,
    CorrectionReviewPage,
    IdStr,
    QualityMarkPatch,
)
from app.modules.qa_records.schemas import QualityMarkItem
from app.schemas.common import ErrorResponse

GOVERNANCE_ENDPOINT_IDS = frozenset({"API-054", "API-055", "API-056"})
_NO_STORE = {"Cache-Control": "no-store"}

router = APIRouter(
    prefix="/admin",
    tags=["管理端·审计与治理"],
    dependencies=[Depends(require_admin_principal)],
)

_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse, "description": "BAD_REQUEST：If-Match 缺失、重复或格式非法。"},
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：未登录或令牌失效。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：非管理员不可访问。"},
    404: {"model": ErrorResponse, "description": "NOT_FOUND：记录不存在。"},
    409: {
        "model": ErrorResponse,
        "description": "REVISION_CONFLICT / ALREADY_HANDLED / INVALID_TRANSITION。",
    },
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR：参数、状态或文本非法。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：治理存储暂不可用。"},
}


def _reject_query_params(request: Request, allowed: frozenset[str]) -> None:
    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - allowed)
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


def _reject_all_query(request: Request) -> None:
    _reject_query_params(request, frozenset())


def _single_header(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次", headers=_NO_STORE)
    return values[0] if values else None


@router.get(
    "/corrections",
    response_model=CorrectionReviewPage,
    operation_id="api_api_055_corrections",
    summary="GET /admin/corrections",
)
async def list_corrections(
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    status: Annotated[str | None, Query(description="pending/accepted/rejected")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> CorrectionReviewPage:
    _reject_query_params(request, frozenset({"status", "page", "pageSize"}))
    response.headers["Cache-Control"] = "no-store"
    return await service.list_corrections(
        status=status,
        page=page,
        page_size=page_size,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )


@router.patch(
    "/quality-marks/{id}",
    response_model=QualityMarkItem,
    operation_id="api_api_054_patch_quality_mark",
    summary="PATCH /admin/quality-marks/{id}",
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def patch_quality_mark(
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    id: Annotated[IdStr, Path(description="质量标记 ID（十进制正整数字符串）")],
    body: QualityMarkPatch,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> QualityMarkItem:
    _single_header(request, "If-Match")
    response.headers["Cache-Control"] = "no-store"
    return await service.patch_quality_mark(
        raw_id=id,
        if_match=if_match,
        body=body,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )


@router.patch(
    "/corrections/{id}",
    response_model=CorrectionReviewItem,
    operation_id="api_api_056_patch_correction",
    summary="PATCH /admin/corrections/{id}",
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def patch_correction(
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    id: Annotated[IdStr, Path(description="纠错 ID（十进制正整数字符串）")],
    body: CorrectionPatch,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> CorrectionReviewItem:
    _single_header(request, "If-Match")
    response.headers["Cache-Control"] = "no-store"
    return await service.patch_correction(
        raw_id=id,
        if_match=if_match,
        body=body,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )
