"""FR-A05/A07 治理复核服务：标记流转、纠错查询与裁决、同事务通知与审计。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from campusqa_platform.db import normalize_database_url
from campusqa_platform.gap_events import record_auto_gap_event_safe

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents.service import _audit
from app.modules.governance.schemas import (
    CorrectionPatch,
    CorrectionReviewItem,
    CorrectionReviewPage,
    QualityMarkPatch,
)
from app.modules.qa_records.schemas import QualityMarkItem

_MAX_INT32 = 2**31 - 1
_CORRECTION_STATUSES = frozenset({"pending", "accepted", "rejected"})
_CORRECTION_SELECT = (
    "id,message_id,user_id,kind,content,status,handled_by,handled_at,"
    "resolution,created_at,updated_at,revision"
)
_MARK_SELECT = (
    "id,message_id,admin_id,reason,note,status,resolved_by,resolved_at,"
    "created_at,updated_at,revision"
)
_ACCEPTED_SUMMARY = "你对回答的纠错已处理：已采纳并修订相关政策说明"
_REJECTED_SUMMARY = "你对回答的纠错已处理：未采纳，请查看处理说明"


@asynccontextmanager
async def _db(*, timeout: float = 15.0) -> AsyncIterator[asyncpg.Connection]:
    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        raise AppError(503, "UNAVAILABLE", "治理服务暂不可用，请稍后重试")
    try:
        connection = await asyncpg.connect(
            normalize_database_url(database_url),
            timeout=5.0,
            command_timeout=timeout,
            server_settings={"search_path": "public, pg_temp"},
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
        raise AppError(503, "UNAVAILABLE", "治理服务暂不可用，请稍后重试") from None
    try:
        yield connection
    except AppError:
        raise
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
        raise AppError(503, "UNAVAILABLE", "治理服务暂不可用，请稍后重试") from None
    finally:
        await connection.close()


def _parse_id(value: str) -> int:
    if (
        not value.isascii()
        or not value.isdigit()
        or value.startswith("0")
        or len(value) > 19
        or int(value) > 9223372036854775807
    ):
        raise AppError(422, "VALIDATION_ERROR", "ID 必须是十进制正整数字符串")
    return int(value)


def parse_if_match(value: str | None) -> int:
    if value is None or not value.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 If-Match 请求头")
    token = value.strip()
    if len(token) >= 2 and token[0] == token[-1] == '"':
        token = token[1:-1].strip()
    if not token.isascii() or not token.isdigit() or token.startswith("0") or len(token) > 10:
        raise AppError(400, "BAD_REQUEST", "If-Match 必须为正整数修订号")
    revision = int(token)
    if revision > _MAX_INT32:
        raise AppError(400, "BAD_REQUEST", "If-Match 修订号超出范围")
    return revision


def _correction_item(row: Any) -> CorrectionReviewItem:
    return CorrectionReviewItem(
        id=str(row["id"]),
        messageId=str(row["message_id"]),
        userId=str(row["user_id"]),
        kind=str(row["kind"]),
        content=str(row["content"]),
        status=str(row["status"]),
        handledBy=str(row["handled_by"]) if row["handled_by"] is not None else None,
        handledAt=row["handled_at"],
        reply=row["resolution"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
        revision=int(row["revision"]),
    )


def _mark_item(row: Any) -> QualityMarkItem:
    return QualityMarkItem(
        id=str(row["id"]),
        messageId=str(row["message_id"]),
        adminId=str(row["admin_id"]),
        reason=str(row["reason"]),
        note=row["note"],
        status=str(row["status"]),
        resolvedBy=str(row["resolved_by"]) if row["resolved_by"] is not None else None,
        resolvedAt=row["resolved_at"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
        revision=int(row["revision"]),
    )


async def list_corrections(
    *,
    status: str | None,
    page: int,
    page_size: int,
    actor_id: int,
    request_id: str,
) -> CorrectionReviewPage:
    if status is not None and status not in _CORRECTION_STATUSES:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "status 仅支持 pending/accepted/rejected",
            [{"loc": ["query", "status"], "msg": "status 非法", "type": "value_error"}],
        )
    offset = (page - 1) * page_size
    async with _db() as connection:
        async with connection.transaction(isolation="repeatable_read"):
            total = int(
                await connection.fetchval(
                    "SELECT count(*) FROM public.corrections "
                    "WHERE ($1::text IS NULL OR status = $1::text)",
                    status,
                )
            )
            rows = await connection.fetch(
                f"SELECT {_CORRECTION_SELECT} FROM public.corrections "
                "WHERE ($1::text IS NULL OR status = $1::text) "
                "ORDER BY created_at DESC, id DESC LIMIT $2 OFFSET $3",
                status,
                page_size,
                offset,
            )
            await _audit(
                connection,
                actor_id=actor_id,
                action="correction.list",
                target_type="qa_record_query",
                target_id=actor_id,
                request_id=request_id,
                detail={"status": status, "page": page, "pageSize": page_size, "total": total},
            )
    return CorrectionReviewPage(
        items=[_correction_item(row) for row in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


async def patch_quality_mark(
    *,
    raw_id: str,
    if_match: str | None,
    body: QualityMarkPatch,
    actor_id: int,
    request_id: str,
) -> QualityMarkItem:
    mark_id = _parse_id(raw_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                f"SELECT {_MARK_SELECT} FROM public.quality_marks WHERE id = $1 FOR UPDATE",
                mark_id,
            )
            if row is None:
                raise AppError(404, "NOT_FOUND", "质量标记不存在")
            if int(row["revision"]) != expected_revision:
                raise AppError(409, "REVISION_CONFLICT", "质量标记版本已变化，请刷新后重试")
            previous = str(row["status"])
            if previous == body.status:
                raise AppError(409, "INVALID_TRANSITION", "质量标记状态未发生变化")
            if body.status == "resolved":
                updated = await connection.fetchrow(
                    f"UPDATE public.quality_marks SET status = 'resolved', resolved_by = $2, "
                    f"resolved_at = now(), note = $3, revision = revision + 1 "
                    f"WHERE id = $1 RETURNING {_MARK_SELECT}",
                    mark_id,
                    actor_id,
                    body.note,
                )
            else:
                updated = await connection.fetchrow(
                    f"UPDATE public.quality_marks SET status = 'open', resolved_by = NULL, "
                    f"resolved_at = NULL, note = $2, revision = revision + 1 "
                    f"WHERE id = $1 RETURNING {_MARK_SELECT}",
                    mark_id,
                    body.note,
                )
            assert updated is not None
            await _audit(
                connection,
                actor_id=actor_id,
                action="quality_mark.resolve"
                if body.status == "resolved"
                else "quality_mark.reopen",
                target_type="quality_mark",
                target_id=mark_id,
                request_id=request_id,
                detail={"fromStatus": previous, "toStatus": body.status},
            )
    return _mark_item(updated)


async def patch_correction(
    *,
    raw_id: str,
    if_match: str | None,
    body: CorrectionPatch,
    actor_id: int,
    request_id: str,
) -> CorrectionReviewItem:
    correction_id = _parse_id(raw_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                f"SELECT {_CORRECTION_SELECT} FROM public.corrections WHERE id = $1 FOR UPDATE",
                correction_id,
            )
            if row is None:
                raise AppError(404, "NOT_FOUND", "纠错记录不存在")
            if int(row["revision"]) != expected_revision:
                raise AppError(409, "REVISION_CONFLICT", "纠错记录版本已变化，请刷新后重试")
            if str(row["status"]) != "pending":
                raise AppError(409, "ALREADY_HANDLED", "该纠错已处理，不能重复裁决")
            updated = await connection.fetchrow(
                f"UPDATE public.corrections SET status = $2, handled_by = $3, "
                f"handled_at = now(), resolution = $4, revision = revision + 1 "
                f"WHERE id = $1 RETURNING {_CORRECTION_SELECT}",
                correction_id,
                body.status,
                actor_id,
                body.reply,
            )
            assert updated is not None
            notified = False
            notify_enabled = await connection.fetchval(
                "SELECT notify_enabled FROM public.users WHERE id = $1", int(row["user_id"])
            )
            if bool(notify_enabled):
                summary = _ACCEPTED_SUMMARY if body.status == "accepted" else _REJECTED_SUMMARY
                result = await connection.execute(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, correction_id, kind) "
                    "VALUES ($1, $2, 'correction_result', $3, $4, 'correction_result') "
                    "ON CONFLICT (user_id, event_key) DO NOTHING",
                    int(row["user_id"]),
                    f"correction_result:{correction_id}",
                    summary,
                    correction_id,
                )
                notified = str(result).endswith(" 1")
            await _audit(
                connection,
                actor_id=actor_id,
                action="correction.accept" if body.status == "accepted" else "correction.reject",
                target_type="correction",
                target_id=correction_id,
                request_id=request_id,
                detail={
                    "kind": str(row["kind"]),
                    "messageId": str(row["message_id"]),
                    "status": body.status,
                    "notified": notified,
                },
            )
            if body.status == "accepted":
                await record_auto_gap_event_safe(
                    connection,
                    assistant_message_id=int(row["message_id"]),
                    reason="correction",
                    actor_id=actor_id,
                    request_id=request_id,
                )
    return _correction_item(updated)
