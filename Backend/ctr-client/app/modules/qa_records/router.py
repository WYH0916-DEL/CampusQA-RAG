"""FR-A04 管理端问答记录只读审计接口（API-049/050）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.modules.documents.idempotency import run_idempotent
from app.modules.qa_records import service
from app.modules.qa_records.schemas import (
    QaRecordDetail,
    QaRecordPage,
    QualityMarkCreated,
    QualityMarkCreateRequest,
    QualityMarkItem,
    QualityMarkPage,
    QualityMarkUpdateRequest,
)

QA_RECORD_ENDPOINT_IDS = frozenset({"API-049", "API-050", "API-051", "API-053", "API-054"})

router = APIRouter(
    tags=["管理端·问答审计"],
    dependencies=[Depends(require_admin_principal)],
)


@router.get("/qa-records", response_model=QaRecordPage)
async def list_qa_records(
    request: Request,
    principal: AdminPrincipal,
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
    user_id: Annotated[str | None, Query(alias="userId")] = None,
    topic_id: Annotated[str | None, Query(alias="topicId")] = None,
    keyword: str | None = None,
    satisfaction: str | None = None,
    outcome: str | None = None,
    status: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> QaRecordPage:
    """API-049：按提问时间/用户/主题/关键词/满意度/终态交集筛选并写访问审计。"""

    return await service.list_qa_records(
        from_value=from_value,
        to_value=to_value,
        user_id=user_id,
        topic_id=topic_id,
        keyword=keyword,
        satisfaction=satisfaction,
        outcome=outcome,
        status=status,
        page=page,
        page_size=page_size,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )


@router.get("/qa-records/{messageId}", response_model=QaRecordDetail)
async def get_qa_record(
    request: Request,
    principal: AdminPrincipal,
    message_id: str = Path(alias="messageId", description="助手消息 ID"),
) -> QaRecordDetail:
    """API-050：按助手 messageId 查看完整问答、引用快照、已有质量标记与纠错。"""

    return await service.get_qa_record(
        raw_message_id=message_id,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )


@router.post("/qa-records/{messageId}/mark", status_code=201, response_model=QualityMarkCreated)
async def create_quality_mark(
    request: Request,
    principal: AdminPrincipal,
    body: QualityMarkCreateRequest,
    message_id: str = Path(alias="messageId", description="助手消息 ID"),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-051：管理员对助手消息提交低质量标记，UUID 幂等键必填。"""

    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = parse_idempotency_key(idempotency_key)

    async def operation() -> tuple[int, Any]:
        result = await service.create_quality_mark(
            raw_message_id=message_id,
            body=body,
            actor_id=int(principal.subject),
            request_id=str(request.state.request_id),
        )
        return 201, result

    status_code, result = await run_idempotent(
        actor_id=int(principal.subject),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status_code, content=result)


@router.get("/quality-marks", response_model=QualityMarkPage)
async def list_quality_marks(
    request: Request,
    principal: AdminPrincipal,
    status: str | None = None,
    reason: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> QualityMarkPage:
    """API-053：按状态/原因分页查看低质量标记。"""

    return await service.list_quality_marks(
        status=status,
        reason=reason,
        page=page,
        page_size=page_size,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )


@router.patch("/quality-marks/{id}", response_model=QualityMarkItem)
async def update_quality_mark(
    id: str,
    body: QualityMarkUpdateRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> QualityMarkItem:
    """API-054：If-Match 处理为 resolved 或重开 open，required note 记录处理依据。"""

    return await service.update_quality_mark(
        raw_mark_id=id,
        body=body,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=str(request.state.request_id),
    )
