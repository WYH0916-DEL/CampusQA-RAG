"""FR-A11 管理端知识缺口 API-058～061。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.modules.documents.idempotency import run_idempotent
from app.modules.gaps import service
from app.modules.gaps.schemas import GapCreateRequest, GapDetail, GapPage, GapPatchRequest

GAP_ENDPOINT_IDS = frozenset({"API-058", "API-059", "API-060", "API-061"})
router = APIRouter(tags=["管理端·知识缺口"], dependencies=[Depends(require_admin_principal)])


@router.get("/gaps", response_model=GapPage)
async def list_gaps(
    request: Request,
    principal: AdminPrincipal,
    status: str | None = None,
    keyword: Annotated[str | None, Query(max_length=200)] = None,
    topic_id: Annotated[str | None, Query(alias="topicId")] = None,
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> GapPage:
    return await service.list_gaps(
        status=status,
        keyword=keyword,
        topic_id=topic_id,
        from_value=from_value,
        to_value=to_value,
        page=page,
        page_size=page_size,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )


@router.post(
    "/gaps",
    status_code=201,
    response_model=GapDetail,
    responses={
        200: {
            "description": "同主题规范化摘要已存在则合并到已有缺口",
            "model": GapDetail,
        }
    },
)
async def create_gap(
    request: Request,
    principal: AdminPrincipal,
    body: GapCreateRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = parse_idempotency_key(idempotency_key)

    async def operation() -> tuple[int, Any]:
        code, detail = await service.create_gap(
            body=body,
            actor_id=int(principal.subject),
            request_id=str(request.state.request_id),
        )
        return code, detail

    code, result = await run_idempotent(
        actor_id=int(principal.subject),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=code, content=result)


@router.get("/gaps/{id}", response_model=GapDetail)
async def get_gap(id: str) -> GapDetail:
    return await service.get_gap(raw_gap_id=id)


@router.patch("/gaps/{id}", response_model=GapDetail)
async def patch_gap(
    id: str,
    body: GapPatchRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> GapDetail:
    return await service.transition_gap(
        raw_gap_id=id,
        body=body,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )
