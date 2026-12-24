"""用户纠错提交与本人纠错查询仓储（API-015 / API-022）。

权限与隔离规则：
- user_id 一律来自服务端鉴权 principal，不信任请求参数；
- API-015 在**同一个数据库事务**内完成：目标消息校验（本人、未删会话、助手消息；
  他人/非本人/非助手/会话已删统一 404，未完成助手回复 409 MESSAGE_NOT_READY）→
  写入 ``corrections`` → 写审计与极简幂等回执（只含 correctionId/statusCode，不写正文）→
  标记 ``operation_keys`` done；任一步失败整体回滚，不留 processing 残留或半截数据；
- API-022 只按 ``user_id`` 查询本人纠错，``reply`` 映射 ``resolution``，``updatedAt``
  按 G1-D 契约取 ``COALESCE(handled_at, created_at)``（已办结办结时间，未办结提交时间）；
- 不读取也不修改 ``chunks`` / 知识库正文，待审文本绝不进入回答链路（AC-U07-02）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol

from campusqa_platform.db import Database, DatabaseUnavailable

_MESSAGE_TARGET_SQL = """
    SELECT m.role, m.status, s.user_id, s.is_deleted
    FROM public.chat_messages AS m
    JOIN public.chat_sessions AS s ON s.id = m.session_id
    WHERE m.id = $1
    FOR UPDATE OF m
"""

_RESERVE_KEY_SQL = """
    INSERT INTO public.operation_keys AS existing
        (actor_id, method, path, request_key, request_hash)
    VALUES ($1, 'POST', $2, $3, $4)
    ON CONFLICT (actor_id, method, path, request_key) DO UPDATE SET
        request_hash = EXCLUDED.request_hash,
        status = 'processing',
        result_ref = NULL,
        expires_at = CASE
            WHEN existing.expires_at <= statement_timestamp()
                THEN statement_timestamp() + interval '24 hours'
            ELSE existing.expires_at
        END
    WHERE existing.expires_at <= statement_timestamp()
       OR (existing.status = 'failed' AND existing.request_hash = EXCLUDED.request_hash)
    RETURNING id
"""

_ITEM_SELECT = (
    "SELECT id, message_id, status, resolution AS reply, "
    "COALESCE(handled_at, created_at) AS updated_at FROM public.corrections"
)

_LIST_SELECT = (
    "SELECT id, message_id, status, resolution AS reply, "
    "COALESCE(handled_at, created_at) AS updated_at, "
    "count(*) OVER() AS total_count FROM public.corrections"
)


class CorrectionStoreUnavailable(RuntimeError):
    """纠错存储未配置或暂时不可用。"""


class CorrectionTargetNotFoundError(RuntimeError):
    """消息不存在、非本人、非助手回复或会话已删（统一 404）。"""


class CorrectionTargetNotReadyError(RuntimeError):
    """助手回复尚未完成（409 MESSAGE_NOT_READY）。"""


class CorrectionIdempotencyConflictError(RuntimeError):
    """同一 Idempotency-Key 对应不同请求体（409 IDEMPOTENCY_CONFLICT）。"""


class CorrectionIdempotencyInProgressError(RuntimeError):
    """同一 Idempotency-Key 正在处理中（409 IN_PROGRESS）。"""


class CorrectionIdempotentRecordMissingError(RuntimeError):
    """幂等回放对应的原纠错记录已不存在（404 NOT_FOUND）。"""


@dataclass(frozen=True, slots=True)
class CorrectionRecord:
    id: int
    message_id: int
    status: str
    reply: str | None
    updated_at: datetime


def build_correction_request_hash(kind: str, content: str, message_id: int) -> str:
    """规范化请求摘要：kind + 去空白后的 content + 消息 ID（不含令牌等敏感信息）。"""
    canonical = json.dumps(
        {"content": content, "kind": kind, "messageId": str(message_id)},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


class CorrectionsRepository(Protocol):
    async def create_correction_idempotent(
        self,
        *,
        user_id: int,
        message_id: int,
        kind: str,
        content: str,
        idempotency_key: str,
        path: str,
        request_hash: str,
        request_id: str,
    ) -> tuple[int, int]:
        """单事务创建纠错并完成幂等；返回 (HTTP 状态码, 纠错 ID)。"""
        ...

    async def list_user_corrections(
        self, *, user_id: int, page: int, page_size: int
    ) -> tuple[Sequence[CorrectionRecord], int]:
        """按提交时间倒序返回本人一页纠错与总数。"""
        ...


def _to_record(row: Any) -> CorrectionRecord:
    return CorrectionRecord(
        id=int(row["id"]),
        message_id=int(row["message_id"]),
        status=str(row["status"]),
        reply=row["reply"],
        updated_at=row["updated_at"],
    )


class PostgresCorrectionsRepository:
    """基于 campusqa_app 最小权限角色的 PostgreSQL 实现。"""

    def __init__(self, database_url: str) -> None:
        self._database = Database(database_url)

    async def create_correction_idempotent(
        self,
        *,
        user_id: int,
        message_id: int,
        kind: str,
        content: str,
        idempotency_key: str,
        path: str,
        request_hash: str,
        request_id: str,
    ) -> tuple[int, int]:
        try:
            async with self._database.connection() as connection:
                async with connection.transaction():
                    claimed = await connection.fetchrow(
                        _RESERVE_KEY_SQL, user_id, path, idempotency_key, request_hash
                    )
                    if claimed is None:
                        existing = await connection.fetchrow(
                            "SELECT id,status,request_hash,result_ref FROM public.operation_keys "
                            "WHERE actor_id=$1 AND method='POST' AND path=$2 AND request_key=$3 "
                            "FOR UPDATE",
                            user_id,
                            path,
                            idempotency_key,
                        )
                        if existing is None:
                            raise CorrectionStoreUnavailable("幂等预留状态不可用")
                        if existing["request_hash"] != request_hash:
                            raise CorrectionIdempotencyConflictError("幂等键请求内容不一致")
                        if existing["status"] != "done" or existing["result_ref"] is None:
                            raise CorrectionIdempotencyInProgressError("幂等请求仍在处理中")
                        detail = await connection.fetchval(
                            "SELECT CAST(detail AS text) FROM public.audit_logs "
                            "WHERE id=$1 AND action='idempotency.result'",
                            int(existing["result_ref"]),
                        )
                        if detail is None:
                            raise CorrectionStoreUnavailable("幂等回执不存在")
                        minimal = json.loads(detail)
                        if not isinstance(minimal, dict) or not isinstance(
                            minimal.get("correctionId"), int
                        ):
                            raise CorrectionStoreUnavailable("幂等回执格式异常")
                        replay_id = int(minimal["correctionId"])
                        replay_row = await connection.fetchrow(
                            _ITEM_SELECT + " WHERE id = $1 AND user_id = $2",
                            replay_id,
                            user_id,
                        )
                        if replay_row is None:
                            raise CorrectionIdempotentRecordMissingError("原纠错记录不存在")
                        return 201, replay_id

                    reservation_id = int(claimed["id"])
                    target = await connection.fetchrow(_MESSAGE_TARGET_SQL, message_id)
                    # 非本人、非助手、会话已删统一不暴露存在性（404）。
                    if (
                        target is None
                        or int(target["user_id"]) != user_id
                        or bool(target["is_deleted"])
                        or target["role"] != "assistant"
                    ):
                        raise CorrectionTargetNotFoundError("消息不存在")
                    if target["status"] != "done":
                        raise CorrectionTargetNotReadyError("助手回复尚未完成")

                    correction_id = int(
                        await connection.fetchval(
                            """
                            INSERT INTO public.corrections (kind, message_id, user_id, content)
                            VALUES ($1, $2, $3, $4)
                            RETURNING id
                            """,
                            kind,
                            message_id,
                            user_id,
                            content,
                        )
                    )
                    await connection.execute(
                        """
                        INSERT INTO public.audit_logs
                            (actor_id, action, target_type, target_id, detail)
                        VALUES ($1, 'correction.create', 'correction', $2, $3::jsonb)
                        """,
                        user_id,
                        correction_id,
                        json.dumps(
                            {
                                "requestId": request_id,
                                "kind": kind,
                                "messageId": str(message_id),
                            },
                            ensure_ascii=False,
                        ),
                    )
                    audit_id = int(
                        await connection.fetchval(
                            "INSERT INTO public.audit_logs"
                            "(actor_id,action,target_type,target_id,detail) "
                            "VALUES ($1,'idempotency.result','operation_key',$2,$3::jsonb) "
                            "RETURNING id",
                            user_id,
                            reservation_id,
                            json.dumps(
                                {"statusCode": 201, "correctionId": correction_id},
                                ensure_ascii=False,
                            ),
                        )
                    )
                    finished = await connection.fetchval(
                        "UPDATE public.operation_keys SET status='done', result_ref=$2 "
                        "WHERE id=$1 AND status='processing' RETURNING id",
                        reservation_id,
                        str(audit_id),
                    )
                    if finished is None:
                        raise CorrectionStoreUnavailable("幂等预留状态更新失败")
                    return 201, correction_id
        except DatabaseUnavailable as exc:
            raise CorrectionStoreUnavailable("纠错存储暂不可用") from exc

    async def list_user_corrections(
        self, *, user_id: int, page: int, page_size: int
    ) -> tuple[Sequence[CorrectionRecord], int]:
        offset = (page - 1) * page_size
        try:
            async with self._database.connection() as connection:
                rows = await connection.fetch(
                    _LIST_SELECT + " WHERE user_id = $1 "
                    "ORDER BY created_at DESC, id DESC LIMIT $2 OFFSET $3",
                    user_id,
                    page_size,
                    offset,
                )
                if not rows and page > 1:
                    total = int(
                        await connection.fetchval(
                            "SELECT count(*) FROM public.corrections WHERE user_id = $1", user_id
                        )
                    )
                else:
                    total = int(rows[0]["total_count"]) if rows else 0
        except DatabaseUnavailable as exc:
            raise CorrectionStoreUnavailable("纠错存储暂不可用") from exc
        return [_to_record(row) for row in rows], total


def get_corrections_repository() -> CorrectionsRepository:
    from app.core.config import get_settings

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableCorrectionsRepository()
    return PostgresCorrectionsRepository(database_url)


class UnavailableCorrectionsRepository:
    async def create_correction_idempotent(
        self,
        *,
        user_id: int,
        message_id: int,
        kind: str,
        content: str,
        idempotency_key: str,
        path: str,
        request_hash: str,
        request_id: str,
    ) -> tuple[int, int]:
        raise CorrectionStoreUnavailable("纠错数据库未配置")

    async def list_user_corrections(
        self, *, user_id: int, page: int, page_size: int
    ) -> tuple[Sequence[CorrectionRecord], int]:
        raise CorrectionStoreUnavailable("纠错数据库未配置")
