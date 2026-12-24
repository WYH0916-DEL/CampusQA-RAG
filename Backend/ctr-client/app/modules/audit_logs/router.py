"""API-057 管理端脱敏审计日志只读接口。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import require_admin_principal
from app.modules.audit_logs import service
from app.modules.audit_logs.schemas import AuditLogPage

AUDIT_LOG_ENDPOINT_IDS = frozenset({"API-057"})

router = APIRouter(tags=["管理端·审计日志"], dependencies=[Depends(require_admin_principal)])


@router.get("/audit-logs", response_model=AuditLogPage)
async def list_audit_logs(
    actor_id: Annotated[str | None, Query(alias="actorId")] = None,
    action: str | None = None,
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> AuditLogPage:
    return await service.list_audit_logs(
        actor_id=actor_id,
        action=action,
        from_value=from_value,
        to_value=to_value,
        page=page,
        page_size=page_size,
    )
