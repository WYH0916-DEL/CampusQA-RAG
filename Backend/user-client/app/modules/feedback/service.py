"""FR-U06：仅本人未删除会话内已完成助手消息可投票；同票幂等、改票单行、撤票删行。"""

from __future__ import annotations

import json

from campusqa_platform.db import Database
from campusqa_platform.gap_events import record_auto_gap_event_safe
from fastapi import Request

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.feedback.schemas import FeedbackResponse


def _message_id(raw: str) -> int:
    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19:
        raise AppError(404, "NOT_FOUND", "消息不存在")
    value = int(raw)
    if value > 2**63 - 1:
        raise AppError(404, "NOT_FOUND", "消息不存在")
    return value


async def submit_feedback(
    *,
    raw_message_id: str,
    value: str | None,
    actor_id: int,
    request: Request,
) -> FeedbackResponse:
    message_id = _message_id(raw_message_id)
    database = Database(get_settings().database_url.get_secret_value().strip())
    async with database.connection() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                """
                SELECT m.role, m.status, s.user_id, s.is_deleted
                FROM public.chat_messages AS m
                JOIN public.chat_sessions AS s ON s.id = m.session_id
                WHERE m.id = $1
                FOR UPDATE OF m
                """,
                message_id,
            )
            # 他人私有消息不暴露存在性；本人消息不符合角色/状态才返回业务 409。
            if row is None or int(row["user_id"]) != actor_id:
                raise AppError(404, "NOT_FOUND", "消息不存在")
            if row["is_deleted"] or row["role"] != "assistant" or row["status"] != "done":
                raise AppError(409, "MESSAGE_NOT_READY", "仅本人已完成助手消息可投票")
            changed = False
            if value is None:
                changed = (
                    await connection.fetchval(
                        "DELETE FROM public.feedbacks WHERE message_id = $1 AND user_id = $2 "
                        "RETURNING id",
                        message_id,
                        actor_id,
                    )
                    is not None
                )
            else:
                existing = await connection.fetchval(
                    "SELECT type FROM public.feedbacks WHERE message_id = $1 AND user_id = $2",
                    message_id,
                    actor_id,
                )
                if existing != value:
                    await connection.execute(
                        """
                        INSERT INTO public.feedbacks (message_id, user_id, type)
                        VALUES ($1, $2, $3)
                        ON CONFLICT (message_id, user_id)
                        DO UPDATE SET type = EXCLUDED.type
                        """,
                        message_id,
                        actor_id,
                        value,
                    )
                    changed = True
            if changed:
                await connection.execute(
                    "INSERT INTO public.audit_logs "
                    "(actor_id, action, target_type, target_id, detail) "
                    "VALUES ($1, 'feedback.vote', 'chat_message', $2, $3::jsonb)",
                    actor_id,
                    message_id,
                    json.dumps(
                        {
                            "requestId": str(request.state.request_id),
                            "type": value,
                        },
                        ensure_ascii=False,
                    ),
                )
                if value == "down":
                    await record_auto_gap_event_safe(
                        connection,
                        assistant_message_id=message_id,
                        reason="down",
                        actor_id=actor_id,
                        request_id=str(request.state.request_id),
                    )
    return FeedbackResponse(messageId=str(message_id), type=value)
