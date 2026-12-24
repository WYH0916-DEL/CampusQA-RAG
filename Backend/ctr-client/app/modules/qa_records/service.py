"""FR-A04 问答记录审计：关联提问/回答、只读展示软删标识，并写访问审计。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any

from campusqa_platform.db import Database

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.qa_records.schemas import (
    CitationItem,
    CorrectionItem,
    QaRecordDetail,
    QaRecordItem,
    QaRecordPage,
    QualityMarkCreated,
    QualityMarkCreateRequest,
    QualityMarkItem,
    QualityMarkPage,
    QualityMarkUpdateRequest,
)

# 中国自 1991 年起无夏令时；使用固定 UTC+8 避免运行环境缺少 IANA tzdata。
BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")
_STATUSES = {"streaming", "done", "error", "cancelled"}
_OUTCOMES = {"answered", "partial", "clarify", "refused", "unsupported"}
_SATISFACTIONS = {"up", "down", "none"}


def _database() -> Database:
    return Database(get_settings().database_url.get_secret_value().strip())


def _positive_filter(raw: str | None, field: str) -> int | None:
    if raw is None or raw == "":
        return None
    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19:
        raise AppError(422, "VALIDATION_ERROR", f"{field} 必须为正整数字符串")
    value = int(raw)
    if value > 2**63 - 1:
        raise AppError(422, "VALIDATION_ERROR", f"{field} 超出范围")
    return value


def _date_bound(raw: str | None, field: str) -> tuple[datetime, bool, bool] | None:
    """返回 (边界时间, 是否纯日期, 是否to)。纯日期按北京时间整日闭区间处理。"""

    if raw is None or raw.strip() == "":
        return None
    value = raw.strip()
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
            start = datetime.combine(day, time.min, BEIJING)
            if field == "to":
                return (start + timedelta(days=1)).astimezone(UTC), True, True
            return start.astimezone(UTC), True, False
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise AppError(
            422, "VALIDATION_ERROR", f"{field} 必须为 ISO8601 日期或含时区时间"
        ) from None
    if parsed.tzinfo is None:
        raise AppError(422, "VALIDATION_ERROR", f"{field} 时间必须包含时区")
    return parsed.astimezone(UTC), False, field == "to"


async def _audit_access(
    connection: Any,
    *,
    actor_id: int,
    request_id: str,
    action: str,
    target_id: int,
    detail: dict[str, Any],
) -> None:
    await connection.execute(
        "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
        "VALUES ($1, $2, $3, $4, $5::jsonb)",
        actor_id,
        action,
        "qa_record_query" if action.endswith(".list") else "qa_record",
        target_id,
        json.dumps({"requestId": request_id, **detail}, ensure_ascii=False),
    )


_FROM = """
    FROM public.chat_messages AS a
    JOIN public.chat_messages AS q
      ON q.id = a.reply_to AND q.session_id = a.session_id AND q.role = 'user'
    JOIN public.chat_sessions AS s ON s.id = a.session_id
    LEFT JOIN public.feedbacks AS f ON f.message_id = a.id AND f.user_id = s.user_id
"""


def _record_item(row: Any) -> QaRecordItem:
    return QaRecordItem(
        messageId=str(row["id"]),
        questionId=str(row["question_id"]),
        userId=str(row["user_id"]),
        topicId=str(row["topic_id"]) if row["topic_id"] is not None else None,
        question=row["question"],
        answer=row["answer"],
        createdAt=row["created_at"],
        status=row["status"],
        outcome=row["outcome"],
        satisfaction=row["satisfaction"],
        sessionDeleted=bool(row["session_deleted"]),
    )


async def list_qa_records(
    *,
    from_value: str | None,
    to_value: str | None,
    user_id: str | None,
    topic_id: str | None,
    keyword: str | None,
    satisfaction: str | None,
    outcome: str | None,
    status: str | None,
    page: int,
    page_size: int,
    actor_id: int,
    request_id: str,
) -> QaRecordPage:
    conditions = ["a.role = 'assistant'"]
    args: list[Any] = []

    def add(sql_template: str, value: Any) -> str:
        args.append(value)
        return sql_template.replace("$n", f"${len(args)}")

    from_bound = _date_bound(from_value, "from")
    to_bound = _date_bound(to_value, "to")
    if from_bound and to_bound:
        if from_bound[1] is False and to_bound[1] is False:
            if from_bound[0] > to_bound[0]:
                raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
        elif from_bound[0] >= to_bound[0]:
            raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
    if from_bound:
        conditions.append(add("q.created_at >= $n", from_bound[0]))
    if to_bound:
        bound, is_date, is_to = to_bound
        if to_bound[1] and is_to and is_date:
            # 纯日期 to 已转为次日零点，采用半开上界避免日界重复。
            conditions.append(add("q.created_at < $n", bound))
        else:
            conditions.append(add("q.created_at <= $n", bound))
    numeric_user = _positive_filter(user_id, "userId")
    if numeric_user is not None:
        conditions.append(add("s.user_id = $n", numeric_user))
    numeric_topic = _positive_filter(topic_id, "topicId")
    if numeric_topic is not None:
        conditions.append(add("q.topic_id = $n", numeric_topic))
    if keyword is not None and keyword.strip():
        needle = keyword.strip()
        conditions.append(
            add(
                "(position(lower($n) in lower(q.content)) > 0 "
                "OR position(lower($n) in lower(a.content)) > 0)",
                needle,
            )
        )
    if satisfaction:
        if satisfaction not in _SATISFACTIONS:
            raise AppError(422, "VALIDATION_ERROR", "satisfaction 仅支持 up/down/none")
        if satisfaction == "none":
            conditions.append("f.id IS NULL")
        else:
            conditions.append(add("f.type = $n", satisfaction))
    if outcome:
        if outcome not in _OUTCOMES:
            raise AppError(422, "VALIDATION_ERROR", "outcome 非法")
        conditions.append(add("a.outcome = $n", outcome))
    if status:
        if status not in _STATUSES:
            raise AppError(422, "VALIDATION_ERROR", "status 非法")
        conditions.append(add("a.status = $n", status))
    where = " AND ".join(conditions)
    count_args = list(args)
    count_sql = f"SELECT count(*) {_FROM} WHERE {where}"
    list_args = [*args, page_size, (page - 1) * page_size]
    list_sql = f"""
        SELECT a.id, a.status, a.outcome, a.content AS answer, a.created_at AS answer_created_at,
               q.id AS question_id, q.content AS question, q.created_at, q.topic_id,
               s.user_id, s.is_deleted AS session_deleted,
               COALESCE(f.type, 'none') AS satisfaction
        {_FROM}
        WHERE {where}
        ORDER BY q.created_at DESC, a.id DESC
        LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}
    """
    async with _database().connection() as connection:
        async with connection.transaction(isolation="repeatable_read"):
            total = int(await connection.fetchval(count_sql, *count_args))
            rows = await connection.fetch(list_sql, *list_args)
            await _audit_access(
                connection,
                actor_id=actor_id,
                request_id=request_id,
                action="qa_record.list",
                target_id=actor_id,
                detail={
                    "resultCount": len(rows),
                    "total": total,
                    "page": page,
                    "pageSize": page_size,
                    "hasKeyword": bool(keyword and keyword.strip()),
                    "from": from_value,
                    "to": to_value,
                    "userId": user_id,
                    "topicId": topic_id,
                    "satisfaction": satisfaction,
                    "outcome": outcome,
                    "status": status,
                },
            )
    return QaRecordPage(
        items=[_record_item(row) for row in rows],
        page=page,
        pageSize=page_size,
        total=total,
    )


async def get_qa_record(*, raw_message_id: str, actor_id: int, request_id: str) -> QaRecordDetail:
    if not raw_message_id.isdigit() or raw_message_id.startswith("0") or len(raw_message_id) > 19:
        raise AppError(404, "NOT_FOUND", "问答记录不存在")
    message_id = int(raw_message_id)
    if message_id > 2**63 - 1:
        raise AppError(404, "NOT_FOUND", "问答记录不存在")
    record_sql = f"""
        SELECT a.id, a.status, a.outcome, a.content AS answer, a.created_at AS answer_created_at,
               q.id AS question_id, q.content AS question, q.created_at, q.topic_id,
               s.user_id, s.is_deleted AS session_deleted,
               COALESCE(f.type, 'none') AS satisfaction
        {_FROM}
        WHERE a.id = $1 AND a.role = 'assistant'
    """
    async with _database().connection() as connection:
        async with connection.transaction(isolation="repeatable_read"):
            row = await connection.fetchrow(record_sql, message_id)
            if row is None:
                raise AppError(404, "NOT_FOUND", "问答记录不存在")
            citations = await connection.fetch(
                "SELECT id, message_id, chunk_id, document_id, version_no, doc_title, "
                "section_title, page_no, page_end, excerpt, rank, score, created_at "
                "FROM public.message_citations WHERE message_id = $1 ORDER BY rank ASC, id ASC",
                message_id,
            )
            marks = await connection.fetch(
                "SELECT id, message_id, admin_id, reason, note, status, resolved_by, "
                "resolved_at, created_at, updated_at, revision FROM public.quality_marks "
                "WHERE message_id = $1 ORDER BY created_at ASC, id ASC",
                message_id,
            )
            corrections = await connection.fetch(
                "SELECT id, message_id, user_id, kind, content, status, handled_by, "
                "handled_at, resolution, created_at, updated_at, revision "
                "FROM public.corrections WHERE message_id = $1 ORDER BY created_at ASC, id ASC",
                message_id,
            )
            await _audit_access(
                connection,
                actor_id=actor_id,
                request_id=request_id,
                action="qa_record.read",
                target_id=message_id,
                detail={
                    "citationCount": len(citations),
                    "qualityMarkCount": len(marks),
                    "correctionCount": len(corrections),
                },
            )
    base = _record_item(row)
    return QaRecordDetail(
        **base.model_dump(by_alias=True),
        citations=[
            CitationItem(
                id=str(item["id"]),
                messageId=str(item["message_id"]),
                chunkId=str(item["chunk_id"]) if item["chunk_id"] is not None else None,
                documentId=str(item["document_id"]),
                versionNo=item["version_no"],
                docTitle=item["doc_title"],
                sectionTitle=item["section_title"],
                pageStart=item["page_no"],
                pageEnd=item["page_end"],
                excerpt=item["excerpt"],
                rank=item["rank"],
                score=item["score"],
                createdAt=item["created_at"],
            )
            for item in citations
        ],
        qualityMarks=[
            QualityMarkItem(
                id=str(item["id"]),
                messageId=str(item["message_id"]),
                adminId=str(item["admin_id"]),
                reason=item["reason"],
                note=item["note"],
                status=item["status"],
                resolvedBy=str(item["resolved_by"]) if item["resolved_by"] is not None else None,
                resolvedAt=item["resolved_at"],
                createdAt=item["created_at"],
                updatedAt=item["updated_at"],
                revision=item["revision"],
            )
            for item in marks
        ],
        corrections=[
            CorrectionItem(
                id=str(item["id"]),
                messageId=str(item["message_id"]),
                userId=str(item["user_id"]),
                kind=item["kind"],
                content=item["content"],
                status=item["status"],
                handledBy=str(item["handled_by"]) if item["handled_by"] is not None else None,
                handledAt=item["handled_at"],
                resolution=item["resolution"],
                createdAt=item["created_at"],
                updatedAt=item["updated_at"],
                revision=item["revision"],
            )
            for item in corrections
        ],
    )


async def create_quality_mark(
    *,
    raw_message_id: str,
    body: QualityMarkCreateRequest,
    actor_id: int,
    request_id: str,
) -> QualityMarkCreated:
    """API-051：仅助手消息可标记；同一轮同原因已有 open 标记返回 409 MARK_EXISTS。"""

    from app.modules.documents.service import _db

    if not raw_message_id.isdigit() or raw_message_id.startswith("0") or len(raw_message_id) > 19:
        raise AppError(404, "NOT_FOUND", "问答记录不存在")
    message_id = int(raw_message_id)
    note = body.note.strip() if body.note is not None else None
    if note == "":
        note = None
    async with _db() as connection:
        async with connection.transaction():
            role = await connection.fetchval(
                "SELECT role FROM public.chat_messages WHERE id=$1 FOR SHARE", message_id
            )
            if role != "assistant":
                raise AppError(404, "NOT_FOUND", "问答记录不存在")
            existing = await connection.fetchval(
                "SELECT id FROM public.quality_marks "
                "WHERE message_id=$1 AND reason=$2 AND status='open' FOR UPDATE",
                message_id,
                body.reason,
            )
            if existing is not None:
                raise AppError(409, "MARK_EXISTS", "该回答已存在同原因开放标记")
            try:
                row = await connection.fetchrow(
                    "INSERT INTO public.quality_marks(message_id,admin_id,reason,note) "
                    "VALUES ($1,$2,$3,$4) RETURNING id,revision",
                    message_id,
                    actor_id,
                    body.reason,
                    note,
                )
            except AppError as exc:
                if exc.code == "CONFLICT":
                    raise AppError(409, "MARK_EXISTS", "该回答已存在同原因开放标记") from None
                raise
            await connection.execute(
                "INSERT INTO public.audit_logs (actor_id,action,target_type,target_id,detail) "
                "VALUES ($1,'quality_mark.create','quality_mark',$2,$3::jsonb)",
                actor_id,
                int(row["id"]),
                json.dumps(
                    {"requestId": request_id, "messageId": message_id, "reason": body.reason},
                    ensure_ascii=False,
                ),
            )
    return QualityMarkCreated(
        id=str(row["id"]),
        messageId=str(message_id),
        status="open",
        revision=row["revision"],
    )


async def list_quality_marks(
    *,
    status: str | None,
    reason: str | None,
    page: int,
    page_size: int,
    actor_id: int,
    request_id: str,
) -> QualityMarkPage:
    """API-053：管理员按状态/原因分页查看质量标记处理队列。"""

    conditions: list[str] = []
    args: list[Any] = []
    if status:
        if status not in {"open", "resolved"}:
            raise AppError(422, "VALIDATION_ERROR", "status 仅支持 open/resolved")
        args.append(status)
        conditions.append(f"status=${len(args)}")
    if reason:
        if reason not in {"inaccurate", "incomplete", "off_topic", "bad_citation"}:
            raise AppError(422, "VALIDATION_ERROR", "reason 非法")
        args.append(reason)
        conditions.append(f"reason=${len(args)}")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    count_args = list(args)
    args.extend([page_size, (page - 1) * page_size])
    async with _database().connection() as connection:
        async with connection.transaction(isolation="repeatable_read"):
            total = int(
                await connection.fetchval(
                    f"SELECT count(*) FROM public.quality_marks {where}", *count_args
                )
            )
            rows = await connection.fetch(
                "SELECT id,message_id,admin_id,reason,note,status,resolved_by,resolved_at,"
                "created_at,updated_at,revision FROM public.quality_marks "
                f"{where} ORDER BY created_at DESC, id DESC "
                f"LIMIT ${len(args) - 1} OFFSET ${len(args)}",
                *args,
            )
            await _audit_access(
                connection,
                actor_id=actor_id,
                request_id=request_id,
                action="quality_mark.list",
                target_id=actor_id,
                detail={"status": status, "reason": reason, "total": total},
            )
    return QualityMarkPage(
        items=[
            QualityMarkItem(
                id=str(item["id"]),
                messageId=str(item["message_id"]),
                adminId=str(item["admin_id"]),
                reason=item["reason"],
                note=item["note"],
                status=item["status"],
                resolvedBy=str(item["resolved_by"]) if item["resolved_by"] is not None else None,
                resolvedAt=item["resolved_at"],
                createdAt=item["created_at"],
                updatedAt=item["updated_at"],
                revision=item["revision"],
            )
            for item in rows
        ],
        page=page,
        pageSize=page_size,
        total=total,
    )


async def update_quality_mark(
    *,
    raw_mark_id: str,
    body: QualityMarkUpdateRequest,
    if_match: str | None,
    actor_id: int,
    request_id: str,
) -> QualityMarkItem:
    """API-054：标记处理/重开；If-Match 乐观锁，重开不得与同轮同原因开放标记冲突。"""

    from app.modules.documents.service import _audit, _db, _require_revision, parse_if_match

    expected = parse_if_match(if_match)
    if (
        not raw_mark_id.isdigit()
        or raw_mark_id.startswith("0")
        or len(raw_mark_id) > 19
        or int(raw_mark_id) > 2**63 - 1
    ):
        raise AppError(404, "NOT_FOUND", "质量标记不存在")
    mark_id = int(raw_mark_id)
    async with _db() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                "SELECT * FROM public.quality_marks WHERE id=$1 FOR UPDATE", mark_id
            )
            if row is None:
                raise AppError(404, "NOT_FOUND", "质量标记不存在")
            _require_revision(int(row["revision"]), expected)
            current, target = str(row["status"]), body.status
            if current == target:
                raise AppError(
                    409,
                    "ALREADY_HANDLED" if target == "resolved" else "INVALID_TRANSITION",
                    "标记已处于目标状态",
                )
            if target == "open":
                conflict = await connection.fetchval(
                    "SELECT id FROM public.quality_marks "
                    "WHERE message_id=$1 AND reason=$2 AND status='open' AND id<>$3",
                    row["message_id"],
                    row["reason"],
                    mark_id,
                )
                if conflict is not None:
                    raise AppError(409, "MARK_EXISTS", "该回答已存在同原因开放标记")
                updated = await connection.fetchrow(
                    "UPDATE public.quality_marks SET status='open',resolved_by=NULL,"
                    "resolved_at=NULL,note=$2,revision=revision+1,updated_at=now() "
                    "WHERE id=$1 RETURNING *",
                    mark_id,
                    body.note,
                )
            else:
                updated = await connection.fetchrow(
                    "UPDATE public.quality_marks SET status='resolved',resolved_by=$2,"
                    "resolved_at=now(),note=$3,revision=revision+1,updated_at=now() "
                    "WHERE id=$1 RETURNING *",
                    mark_id,
                    actor_id,
                    body.note,
                )
            await _audit(
                connection,
                actor_id=actor_id,
                action="quality_mark.transition",
                target_type="quality_mark",
                target_id=mark_id,
                request_id=request_id,
                detail={
                    "from": current,
                    "to": target,
                    "note": body.note,
                    "before": {
                        "status": current,
                        "note": row["note"],
                        "resolvedBy": row["resolved_by"],
                        "resolvedAt": row["resolved_at"].isoformat()
                        if row["resolved_at"] is not None
                        else None,
                        "revision": row["revision"],
                    },
                    "afterRevision": updated["revision"],
                },
            )
    return QualityMarkItem(
        id=str(updated["id"]),
        messageId=str(updated["message_id"]),
        adminId=str(updated["admin_id"]),
        reason=updated["reason"],
        note=updated["note"],
        status=updated["status"],
        resolvedBy=str(updated["resolved_by"]) if updated["resolved_by"] is not None else None,
        resolvedAt=updated["resolved_at"],
        createdAt=updated["created_at"],
        updatedAt=updated["updated_at"],
        revision=updated["revision"],
    )
