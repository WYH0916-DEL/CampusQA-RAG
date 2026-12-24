"""FR-A11：缺口按主题+规范化摘要聚合、按不同有效回答计数、复测证据与重开留痕。"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any

from app.core.errors import AppError
from app.modules.documents.service import _audit, _db
from app.modules.gaps.schemas import (
    GapCreateRequest,
    GapDetail,
    GapHistoryItem,
    GapItem,
    GapPage,
    GapPatchRequest,
)
from app.modules.qa_records.service import _date_bound

_STATUSES = {"open", "working", "verified", "closed"}
_TRANSITIONS = {
    "open": {"working"},
    "working": {"verified"},
    "verified": {"closed", "working"},
    "closed": {"open"},
}


def _id(raw: str, label: str = "id") -> int:
    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19 or int(raw) > 2**63 - 1:
        raise AppError(404, "NOT_FOUND", f"{label}不存在")
    return int(raw)


def _normalized_title(title: str) -> str:
    folded = unicodedata.normalize("NFKC", title).casefold()
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", folded).replace("_", "")
    if not normalized:
        raise AppError(422, "VALIDATION_ERROR", "title 规范化后为空，请填写可读摘要")
    return normalized[:500]


async def _detail(connection: Any, gap_id: int) -> GapDetail:
    row = await connection.fetchrow(
        "SELECT g.*, (SELECT count(DISTINCT o.message_id) FROM public.gap_occurrences o "
        "JOIN public.chat_messages m ON m.id=o.message_id "
        "JOIN public.chat_sessions s ON s.id=m.session_id "
        "WHERE o.gap_id=g.id AND m.role='assistant' AND m.status='done' "
        "AND NOT s.is_deleted) AS occurrence_count "
        "FROM public.knowledge_gaps g WHERE g.id=$1",
        gap_id,
    )
    if row is None:
        raise AppError(404, "NOT_FOUND", "知识缺口不存在")
    messages = await connection.fetch(
        "SELECT DISTINCT o.message_id FROM public.gap_occurrences o "
        "JOIN public.chat_messages m ON m.id=o.message_id "
        "JOIN public.chat_sessions s ON s.id=m.session_id "
        "WHERE o.gap_id=$1 AND m.role='assistant' AND m.status='done' "
        "AND NOT s.is_deleted ORDER BY o.message_id",
        gap_id,
    )
    audit_rows = await connection.fetch(
        "SELECT action,actor_id,detail,created_at FROM public.audit_logs "
        "WHERE target_type='gap' AND target_id=$1 ORDER BY created_at ASC,id ASC",
        gap_id,
    )
    verification = row["verification"]
    if isinstance(verification, str):
        verification = json.loads(verification)
    history = []
    for audit in audit_rows:
        detail = audit["detail"]
        if isinstance(detail, str):
            detail = json.loads(detail)
        history.append(
            GapHistoryItem(
                action=audit["action"],
                actorId=str(audit["actor_id"]) if audit["actor_id"] is not None else None,
                detail=detail,
                createdAt=audit["created_at"],
            )
        )
    return GapDetail(
        id=str(row["id"]),
        title=row["summary"],
        topicId=str(row["topic_id"]),
        count=int(row["occurrence_count"]),
        status=row["status"],
        ownerId=str(row["assigned_to"]) if row["assigned_to"] is not None else None,
        revision=row["revision"],
        lastSeenAt=row["last_seen_at"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
        messageIds=[str(item["message_id"]) for item in messages],
        resolution=row["resolution"],
        verification=verification,
        verifiedBy=str(row["verified_by"]) if row["verified_by"] is not None else None,
        verifiedAt=row["verified_at"],
        closedAt=row["closed_at"],
        history=history,
    )


def _reason_from_signals(
    outcome: str | None,
    feedback_type: str | None,
    has_correction: bool,
    has_open_mark: bool,
) -> str:
    if feedback_type == "down":
        return "down"
    if has_correction:
        return "correction"
    if outcome == "refused":
        return "refused"
    if outcome == "partial":
        return "partial"
    return "quality"


async def create_gap(
    *,
    body: GapCreateRequest,
    actor_id: int,
    request_id: str,
) -> tuple[int, GapDetail]:
    """API-059：相同主题+规范化摘要合并，同消息同原因仅记一次；新条目201/已有200。"""

    message_id = _id(body.message_id, "消息")
    topic_id = _id(body.topic_id, "主题")
    normalized = _normalized_title(body.title)
    async with _db() as connection:
        async with connection.transaction():
            source = await connection.fetchrow(
                "SELECT m.outcome, m.created_at FROM public.chat_messages m "
                "JOIN public.chat_sessions s ON s.id=m.session_id "
                "WHERE m.id=$1 AND m.role='assistant' AND m.status='done' AND NOT s.is_deleted",
                message_id,
            )
            if source is None:
                raise AppError(404, "NOT_FOUND", "来源回答不存在或未完成")
            if (
                await connection.fetchval(
                    "SELECT 1 FROM public.topics WHERE id=$1 AND enabled=true", topic_id
                )
                is None
            ):
                raise AppError(422, "VALIDATION_ERROR", "topicId 必须引用启用主题")
            outcome = str(source["outcome"])
            if outcome in {"clarify", "unsupported"}:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "单纯澄清（clarify）与个人超范围（unsupported）提问不计入知识缺口",
                )
            feedback_type = await connection.fetchval(
                "SELECT f.type FROM public.feedbacks f JOIN public.chat_messages m "
                "ON m.id=f.message_id JOIN public.chat_sessions s ON s.id=m.session_id "
                "WHERE f.message_id=$1 AND f.user_id=s.user_id",
                message_id,
            )
            has_correction = (
                await connection.fetchval(
                    "SELECT 1 FROM public.corrections WHERE message_id=$1 LIMIT 1", message_id
                )
                is not None
            )
            has_open_mark = (
                await connection.fetchval(
                    "SELECT 1 FROM public.quality_marks "
                    "WHERE message_id=$1 AND status='open' LIMIT 1",
                    message_id,
                )
                is not None
            )
            if outcome not in {"refused", "partial"} and not (
                feedback_type == "down" or has_correction or has_open_mark
            ):
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "仅拒答/部分回答或有点踩、纠错、开放低质量标记的回答可进入缺口",
                )
            reason = _reason_from_signals(
                source["outcome"], feedback_type, has_correction, has_open_mark
            )
            existing = await connection.fetchrow(
                "SELECT id FROM public.knowledge_gaps WHERE topic_id=$1 AND normalized_key=$2 "
                "FOR UPDATE",
                topic_id,
                normalized,
            )
            created = existing is None
            if created:
                gap_id = int(
                    await connection.fetchval(
                        "INSERT INTO public.knowledge_gaps "
                        "(topic_id,summary,normalized_key,last_seen_at) "
                        "VALUES ($1,$2,$3,$4) RETURNING id",
                        topic_id,
                        body.title,
                        normalized,
                        source["created_at"],
                    )
                )
            else:
                gap_id = int(existing["id"])
            occurrence = await connection.fetchval(
                "INSERT INTO public.gap_occurrences (gap_id,message_id,reason) "
                "VALUES ($1,$2,$3) ON CONFLICT (gap_id,message_id,reason) DO NOTHING RETURNING id",
                gap_id,
                message_id,
                reason,
            )
            action = (
                "gap.create"
                if created
                else ("gap.contribute" if occurrence else "gap.contribute_duplicate")
            )
            if not created and occurrence:
                await connection.execute(
                    "UPDATE public.knowledge_gaps SET last_seen_at=GREATEST(last_seen_at,$2), "
                    "revision=revision+1, updated_at=now() WHERE id=$1",
                    gap_id,
                    source["created_at"],
                )
            await _audit(
                connection,
                actor_id=actor_id,
                action=action,
                target_type="gap",
                target_id=gap_id,
                request_id=request_id,
                detail={"messageId": message_id, "topicId": topic_id, "reason": reason},
            )
            detail = await _detail(connection, gap_id)
    return (201 if created else 200), detail


async def list_gaps(
    *,
    status: str | None,
    topic_id: str | None,
    from_value: str | None,
    to_value: str | None,
    page: int,
    page_size: int,
    actor_id: int,
    request_id: str,
) -> GapPage:
    conditions: list[str] = []
    args: list[Any] = []

    def add(template: str, value: Any) -> str:
        args.append(value)
        return template.replace("$n", f"${len(args)}")

    if status:
        if status not in _STATUSES:
            raise AppError(422, "VALIDATION_ERROR", "status 非法")
        conditions.append(add("g.status=$n", status))
    if topic_id:
        if (
            not topic_id.isdigit()
            or topic_id.startswith("0")
            or len(topic_id) > 19
            or int(topic_id) > 2**63 - 1
        ):
            raise AppError(422, "VALIDATION_ERROR", "topicId 必须为正整数字符串")
        conditions.append(add("g.topic_id=$n", int(topic_id)))
    from_bound = _date_bound(from_value, "from")
    to_bound = _date_bound(to_value, "to")
    if from_bound and to_bound:
        if from_bound[1] is False and to_bound[1] is False:
            if from_bound[0] > to_bound[0]:
                raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
        elif from_bound[0] >= to_bound[0]:
            raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
    if from_bound:
        conditions.append(add("g.created_at >= $n", from_bound[0]))
    if to_bound:
        args.append(to_bound[0])
        operator = "<" if to_bound[1] and to_bound[2] else "<="
        conditions.append(f"g.created_at {operator} ${len(args)}")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    count_args = list(args)
    args.extend([page_size, (page - 1) * page_size])
    count_expr = (
        "(SELECT count(DISTINCT o.message_id) FROM public.gap_occurrences o "
        "JOIN public.chat_messages m ON m.id=o.message_id "
        "JOIN public.chat_sessions s ON s.id=m.session_id "
        "WHERE o.gap_id=g.id AND m.role='assistant' AND m.status='done' "
        "AND NOT s.is_deleted)"
    )
    async with _db() as connection:
        async with connection.transaction():
            total = int(
                await connection.fetchval(
                    f"SELECT count(*) FROM public.knowledge_gaps g {where}", *count_args
                )
            )
            rows = await connection.fetch(
                f"SELECT g.*,{count_expr} AS occurrence_count FROM public.knowledge_gaps g "
                f"{where} ORDER BY occurrence_count DESC,g.last_seen_at DESC,g.id DESC "
                f"LIMIT ${len(args) - 1} OFFSET ${len(args)}",
                *args,
            )
            await _audit(
                connection,
                actor_id=actor_id,
                action="gap.list",
                target_type="gap_query",
                target_id=actor_id,
                request_id=request_id,
                detail={"status": status, "topicId": topic_id, "total": total},
            )
    return GapPage(
        items=[
            GapItem(
                id=str(row["id"]),
                title=row["summary"],
                topicId=str(row["topic_id"]),
                count=int(row["occurrence_count"]),
                status=row["status"],
                ownerId=str(row["assigned_to"]) if row["assigned_to"] is not None else None,
                revision=row["revision"],
                lastSeenAt=row["last_seen_at"],
                createdAt=row["created_at"],
                updatedAt=row["updated_at"],
            )
            for row in rows
        ],
        page=page,
        pageSize=page_size,
        total=total,
    )


async def get_gap(*, raw_gap_id: str) -> GapDetail:
    gap_id = _id(raw_gap_id, "知识缺口")
    async with _db() as connection:
        return await _detail(connection, gap_id)


async def transition_gap(
    *,
    raw_gap_id: str,
    body: GapPatchRequest,
    if_match: str | None,
    actor_id: int,
    request_id: str,
) -> GapDetail:
    """API-061：open→working→verified→closed；verified 可退回 working；closed 仅重开 open。"""

    from app.modules.documents.service import _require_revision, parse_if_match

    expected = parse_if_match(if_match)
    gap_id = _id(raw_gap_id, "知识缺口")
    async with _db() as connection:
        async with connection.transaction():
            row = await connection.fetchrow(
                "SELECT * FROM public.knowledge_gaps WHERE id=$1 FOR UPDATE", gap_id
            )
            if row is None:
                raise AppError(404, "NOT_FOUND", "知识缺口不存在")
            _require_revision(int(row["revision"]), expected)
            current, target = str(row["status"]), body.status
            if target not in _TRANSITIONS.get(current, set()):
                raise AppError(409, "INVALID_TRANSITION", f"缺口状态不允许 {current} → {target}")
            owner_id = int(row["assigned_to"]) if row["assigned_to"] is not None else None
            if body.owner_id is not None:
                owner_id = _id(body.owner_id, "负责人")
                if (
                    await connection.fetchval(
                        "SELECT 1 FROM public.users WHERE id=$1 AND role='admin'", owner_id
                    )
                    is None
                ):
                    raise AppError(422, "VALIDATION_ERROR", "ownerId 必须引用管理员账号")
            now = datetime.now(UTC)
            resolution: str | None = row["resolution"]
            verification: dict[str, Any] | None = row["verification"]
            if isinstance(verification, str):
                verification = json.loads(verification)
            before_verification = verification
            verified_by = row["verified_by"]
            verified_at = row["verified_at"]
            closed_at = row["closed_at"]
            if target == "verified":
                if body.verification_message_id is None:
                    raise AppError(
                        422, "VALIDATION_ERROR", "verified 必须提供 verificationMessageId"
                    )
                verify_id = _id(body.verification_message_id, "复测回答")
                proof = await connection.fetchrow(
                    "SELECT m.id,m.outcome,m.content,"
                    "(SELECT count(*) FROM public.message_citations c "
                    "WHERE c.message_id=m.id) AS citations "
                    "FROM public.chat_messages m JOIN public.chat_sessions s ON s.id=m.session_id "
                    "JOIN public.chat_messages q ON q.id=m.reply_to AND q.session_id=m.session_id "
                    "WHERE m.id=$1 AND m.role='assistant' AND m.status='done' "
                    "AND m.outcome = 'answered' AND NOT s.is_deleted "
                    "AND m.created_at > $2 AND q.topic_id = $3",
                    verify_id,
                    row["updated_at"],
                    row["topic_id"],
                )
                if proof is None or int(proof["citations"]) <= 0:
                    raise AppError(
                        422,
                        "VALIDATION_ERROR",
                        "复测必须是认领后新产生的同主题、有引用的 answered 回答",
                    )
                verification = {
                    "messageId": str(verify_id),
                    "outcome": proof["outcome"],
                    "citationCount": int(proof["citations"]),
                    "note": body.note,
                    "verifiedAt": now.isoformat(),
                }
                resolution = body.note
                verified_by, verified_at = actor_id, now
                closed_at = None
            elif target == "closed":
                closed_at = now
            elif target == "working":
                if current == "verified":
                    verification, resolution = None, None
                    verified_by, verified_at, closed_at = None, None, None
            elif target == "open":
                verification, resolution = None, None
                verified_by, verified_at, closed_at = None, None, None
                if body.owner_id is None:
                    owner_id = None
            revision = int(
                await connection.fetchval(
                    "UPDATE public.knowledge_gaps SET status=$2,assigned_to=$3,resolution=$4,"
                    "verification=$5::jsonb,verified_by=$6,verified_at=$7,closed_at=$8,"
                    "revision=revision+1,updated_at=now() WHERE id=$1 RETURNING revision",
                    gap_id,
                    target,
                    owner_id,
                    resolution,
                    json.dumps(verification, ensure_ascii=False)
                    if verification is not None
                    else None,
                    verified_by,
                    verified_at,
                    closed_at,
                )
            )
            await _audit(
                connection,
                actor_id=actor_id,
                action="gap.transition",
                target_type="gap",
                target_id=gap_id,
                request_id=request_id,
                detail={
                    "from": current,
                    "to": target,
                    "note": body.note,
                    "ownerId": owner_id,
                    "verificationMessageId": body.verification_message_id,
                    "before": {
                        "status": current,
                        "assignedTo": row["assigned_to"],
                        "resolution": row["resolution"],
                        "verification": before_verification,
                        "verifiedBy": row["verified_by"],
                        "verifiedAt": row["verified_at"].isoformat()
                        if row["verified_at"]
                        else None,
                        "closedAt": row["closed_at"].isoformat() if row["closed_at"] else None,
                    },
                    "afterRevision": revision,
                },
            )
            detail = await _detail(connection, gap_id)
    return detail
