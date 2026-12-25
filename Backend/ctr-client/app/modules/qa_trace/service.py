"""FR-A12 trace 服务：ID 校验、仓储调用与领域异常映射。"""

from __future__ import annotations

from app.core.errors import AppError
from app.modules.qa_trace.mapper import build_trace_response
from app.modules.qa_trace.repository import (
    TraceMessageNotFoundError,
    TraceRepository,
    TraceStoreError,
)
from app.modules.qa_trace.schemas import TraceOut


def parse_message_id(raw_message_id: str) -> int:
    """正整数纯数字且无前导零的字符串 ID；非法一律按 404 处理防探测。"""

    if not raw_message_id.isdigit() or raw_message_id.startswith("0") or len(raw_message_id) > 19:
        raise AppError(404, "TRACE_NOT_FOUND", "检索诊断记录不存在")
    value = int(raw_message_id)
    if value > 2**63 - 1:
        raise AppError(404, "TRACE_NOT_FOUND", "检索诊断记录不存在")
    return value


class QaTraceService:
    """检索过程只读诊断服务。"""

    def __init__(self, repository: TraceRepository) -> None:
        self._repository = repository

    async def get_trace(self, *, raw_message_id: str, actor_id: int, request_id: str) -> TraceOut:
        message_id = parse_message_id(raw_message_id)
        try:
            bundle = await self._repository.get_trace_bundle(
                message_id=message_id, actor_id=actor_id, request_id=request_id
            )
        except TraceMessageNotFoundError:
            raise AppError(404, "TRACE_NOT_FOUND", "检索诊断记录不存在") from None
        except TraceStoreError:
            raise AppError(503, "UNAVAILABLE", "诊断数据暂不可用") from None
        return build_trace_response(bundle.message, bundle.citations)
