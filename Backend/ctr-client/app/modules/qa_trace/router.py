"""FR-A12 检索过程诊断路由（API-052，仅管理员只读）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.session import get_db_session
from app.modules.qa_trace.repository import PostgresTraceRepository
from app.modules.qa_trace.schemas import TraceOut
from app.modules.qa_trace.service import QaTraceService
from app.schemas.common import ErrorResponse

TRACE_ENDPOINT_IDS = frozenset({"API-052"})

router = APIRouter(
    tags=["管理端·审计与治理"],
    dependencies=[Depends(require_admin_principal)],
)

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：缺少、无效或过期令牌。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：非管理员角色不可访问。"},
    404: {
        "model": ErrorResponse,
        "description": "TRACE_NOT_FOUND：助手消息或对应诊断记录不存在。",
    },
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：存在未知或重复的查询参数。",
    },
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：数据库未配置或诊断读取异常。"},
}


def _reject_all_query(request: Request) -> None:
    items = list(request.query_params.multi_items())
    if items:
        details = [
            {"loc": ["query", key], "msg": "诊断接口不支持查询参数", "type": "extra_forbidden"}
            for key, _ in items
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


def get_qa_trace_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> QaTraceService:
    return QaTraceService(PostgresTraceRepository(session))


@router.get(
    "/qa-records/{messageId}/trace",
    response_model=TraceOut,
    operation_id="api_api_052_get_qa_trace",
    summary="GET /admin/qa-records/{messageId}/trace",
    description=(
        "FR-A12 只读检索过程诊断：按助手 messageId 返回固定 5 阶段状态/耗时、双路与 RRF 摘要、"
        "重排跳过或降级事实、候选名次与最终引用对齐、句级校验与安全模型尝试白名单。"
        "只反映历史 trace 快照与不可变引用快照，绝不返回思维链、系统提示或密钥，"
        "同事务写 qa_record.trace 访问审计。"
    ),
    dependencies=[Depends(_reject_all_query)],
    responses=_ERROR_RESPONSES,
)
async def get_qa_trace(
    request: Request,
    response: Response,
    principal: AdminPrincipal,
    service: Annotated[QaTraceService, Depends(get_qa_trace_service)],
    message_id: str = Path(alias="messageId", description="助手消息 ID"),
) -> TraceOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_trace(
        raw_message_id=message_id,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )
