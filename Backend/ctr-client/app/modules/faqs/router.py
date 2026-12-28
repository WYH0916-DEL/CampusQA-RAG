"""FAQ 审核工作区路由（API-065～069）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.modules.faqs import service
from app.modules.faqs.schemas import FaqCreate, FaqOut, FaqPage, FaqPatch, FaqStatus, IdStr
from app.schemas.common import ErrorResponse

FAQ_ENDPOINT_IDS = frozenset({"API-065", "API-066", "API-067", "API-068", "API-069"})
_LIST_QUERY = frozenset({"keyword", "topicId", "status", "page", "pageSize"})

router = APIRouter(
    tags=["管理端·标准问与 FAQ"],
    dependencies=[Depends(require_admin_principal)],
)

_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse, "description": "BAD_REQUEST：请求头缺失、重复或格式非法。"},
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：未登录或令牌失效。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：非管理员不可访问。"},
    404: {"model": ErrorResponse, "description": "NOT_FOUND：FAQ 不存在。"},
    409: {
        "model": ErrorResponse,
        "description": "REVISION_CONFLICT / SOURCE_STALE / INVALID_TRANSITION / CONFLICT。",
    },
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR：参数、来源或文本非法。"},
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：FAQ 存储暂不可用。"},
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
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")
    return values[0] if values else None


def _rid(request: Request) -> str:
    return str(getattr(request.state, "request_id", ""))


@router.get(
    "/faqs",
    response_model=FaqPage,
    operation_id="api_api_065_faqs",
    summary="GET /admin/faqs",
    responses=_ERROR_RESPONSES,
)
async def list_faqs(
    request: Request,
    response: Response,
    keyword: Annotated[str | None, Query(max_length=100, description="问题或答案关键词")] = None,
    topic_id: Annotated[IdStr | None, Query(alias="topicId", description="主题 ID")] = None,
    status: Annotated[
        FaqStatus | None, Query(description="draft/published/review/disabled")
    ] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> FaqPage:
    _reject_query_params(request, _LIST_QUERY)
    response.headers["Cache-Control"] = "no-store"
    return await service.list_faqs(
        keyword=keyword,
        topic_id=topic_id,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/faqs",
    status_code=201,
    response_model=FaqOut,
    operation_id="api_api_066_create_faq",
    summary="POST /admin/faqs",
    responses=_ERROR_RESPONSES,
)
async def create_faq(
    body: FaqCreate,
    request: Request,
    principal: AdminPrincipal,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    key = parse_idempotency_key(_single_header(request, "Idempotency-Key") or idempotency_key)
    status_code, payload = await service.create_faq(
        body=body,
        actor_id=int(principal.subject),
        request_id=_rid(request),
        path=request.url.path,
        idempotency_key=key,
    )
    return JSONResponse(status_code=status_code, content=jsonable_encoder(payload))


@router.get(
    "/faqs/{id}",
    response_model=FaqOut,
    operation_id="api_api_067_faq_detail",
    summary="GET /admin/faqs/{id}",
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def get_faq(
    response: Response,
    id: Annotated[IdStr, Path(description="FAQ ID（十进制正整数字符串）")],
) -> FaqOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_faq(id)


@router.patch(
    "/faqs/{id}",
    response_model=FaqOut,
    operation_id="api_api_068_patch_faq",
    summary="PATCH /admin/faqs/{id}",
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def patch_faq(
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    id: Annotated[IdStr, Path(description="FAQ ID（十进制正整数字符串）")],
    body: FaqPatch,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> FaqOut:
    _single_header(request, "If-Match")
    response.headers["Cache-Control"] = "no-store"
    return await service.patch_faq(
        raw_id=id,
        body=body,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=_rid(request),
    )


@router.delete(
    "/faqs/{id}",
    status_code=204,
    operation_id="api_api_069_delete_faq",
    summary="DELETE /admin/faqs/{id}",
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def delete_faq(
    request: Request,
    principal: AdminPrincipal,
    id: Annotated[IdStr, Path(description="FAQ ID（十进制正整数字符串）")],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    _single_header(request, "If-Match")
    await service.delete_faq(
        raw_id=id,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=_rid(request),
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
