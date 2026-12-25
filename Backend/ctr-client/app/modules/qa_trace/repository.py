"""FR-A12 trace 只读仓储：REPEATABLE READ 快照读取并同事务写入访问审计。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.qa_trace.mapper import summarize_trace_audit


class TraceStoreError(RuntimeError):
    """trace 存储读取或审计写入失败（映射 503）。"""


class TraceMessageNotFoundError(RuntimeError):
    """目标助手消息不存在（映射 404 TRACE_NOT_FOUND）。"""


@dataclass(frozen=True, slots=True)
class TraceBundle:
    message: Mapping[str, Any]
    citations: list[Mapping[str, Any]]


class TraceRepository(Protocol):
    """检索诊断仓储端口。"""

    async def get_trace_bundle(
        self, *, message_id: int, actor_id: int, request_id: str
    ) -> TraceBundle:
        """在单一 REPEATABLE READ 事务内读取消息与引用并写 qa_record.trace 审计。"""
        ...


TRACE_MESSAGE_SQL = """
    SELECT a.id AS message_id,
           a.session_id,
           a.status,
           a.outcome,
           a.faq_id,
           a.error_code,
           a.latency_ms,
           a.first_token_ms,
           a.created_at,
           a.finished_at,
           CAST(a.trace AS text) AS trace_json,
           CAST(a.frame_effective AS text) AS frame_effective_json,
           q.id AS question_id,
           s.is_deleted AS session_deleted
    FROM public.chat_messages AS a
    JOIN public.chat_messages AS q
      ON q.id = a.reply_to AND q.session_id = a.session_id AND q.role = 'user'
    JOIN public.chat_sessions AS s ON s.id = a.session_id
    WHERE a.id = CAST(:message_id AS bigint) AND a.role = 'assistant'
"""

TRACE_CITATIONS_SQL = """
    SELECT id, chunk_id, document_id, version_no, doc_title, section_title,
           page_no, page_end, rank, score
    FROM public.message_citations
    WHERE message_id = CAST(:message_id AS bigint)
    ORDER BY rank ASC, id ASC
"""

INSERT_TRACE_AUDIT_SQL = """
    INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail)
    VALUES (:actor_id, 'qa_record.trace', 'qa_record', :target_id, CAST(:detail AS jsonb))
"""

_SET_REPEATABLE_READ_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"


class PostgresTraceRepository:
    """基于 SQLAlchemy AsyncSession 的 trace 仓储（运行角色 campusqa_app）。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_trace_bundle(
        self, *, message_id: int, actor_id: int, request_id: str
    ) -> TraceBundle:
        try:
            async with self._session.begin():
                await self._session.execute(text(_SET_REPEATABLE_READ_SQL))
                row_result = await self._session.execute(
                    text(TRACE_MESSAGE_SQL), {"message_id": message_id}
                )
                row = row_result.mappings().one_or_none()
                if row is None:
                    raise TraceMessageNotFoundError(str(message_id))
                cit_result = await self._session.execute(
                    text(TRACE_CITATIONS_SQL), {"message_id": message_id}
                )
                citations = list(cit_result.mappings().all())
                summary = summarize_trace_audit(row, citations)
                detail = json.dumps(
                    {"requestId": request_id, **summary},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                await self._session.execute(
                    text(INSERT_TRACE_AUDIT_SQL),
                    {"actor_id": actor_id, "target_id": message_id, "detail": detail},
                )
        except TraceMessageNotFoundError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError, ValueError, TypeError, KeyError) as exc:
            raise TraceStoreError("read qa trace failed") from exc
        return TraceBundle(message=row, citations=citations)
