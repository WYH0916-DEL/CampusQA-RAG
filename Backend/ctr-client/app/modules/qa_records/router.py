"""FR-A04 管理端问答记录只读审计接口（API-049/050）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from app.api.deps import AdminPrincipal, require_admin_principal
from app.modules.qa_records import service
from app.modules.qa_records.schemas import QaRecordDetail, QaRecordPage

QA_RECORD_ENDPOINT_IDS = frozenset({"API-049", "API-050"})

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
