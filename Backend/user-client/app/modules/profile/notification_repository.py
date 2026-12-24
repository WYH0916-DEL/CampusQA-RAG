"""用户站内通知仓储（API-023 GET /notifications、API-024 PATCH /notifications/{id}）。

权限与隔离口径：
- ``user_id`` 一律来自服务端鉴权 principal；所有 SELECT/UPDATE 都带 ``user_id`` 条件；
- API-023 仅按 ``created_at DESC, id DESC`` 返回本人分页，支持 ``unreadOnly``；
  不按 ``users.notify_enabled`` 过滤已有通知（AC-U10-07 后半句）；
- API-024 用 ``COALESCE(read_at, GREATEST(statement_timestamp(), created_at))`` 在同一
  原子 UPDATE 内写入首次已读时间，重复标记不改首次 ``read_at``（ISO-17），非本人或
  不存在返回空集由上层映射 404（ISO-13、AC-U10-08）；只写 ``read_at`` 授权列。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from campusqa_platform.db import Database, DatabaseUnavailable

_LIST_SELECT = """
    SELECT id, kind, correction_id, content AS summary, created_at, read_at,
           count(*) OVER() AS total_count
    FROM public.notifications
    WHERE user_id = $1 AND (NOT $2::boolean OR read_at IS NULL)
"""

_COUNT_SQL = """
    SELECT count(*) FROM public.notifications
    WHERE user_id = $1 AND (NOT $2::boolean OR read_at IS NULL)
"""

_MARK_READ_SQL = """
    UPDATE public.notifications
    SET read_at = COALESCE(read_at, GREATEST(statement_timestamp(), created_at))
    WHERE id = $1 AND user_id = $2
    RETURNING id, kind, correction_id, content AS summary, created_at, read_at
"""


class NotificationStoreUnavailable(RuntimeError):
    """站内通知存储未配置或暂时不可用。"""


@dataclass(frozen=True, slots=True)
class NotificationRecord:
    id: int
    kind: str
    correction_id: int | None
    summary: str
    created_at: datetime
    read_at: datetime | None


class NotificationRepository(Protocol):
    async def list_user_notifications(
        self, *, user_id: int, unread_only: bool, page: int, page_size: int
    ) -> tuple[Sequence[NotificationRecord], int]:
        """分页读取本人通知；unread_only 为 True 时仅返回未读行。"""
        ...

    async def mark_read(self, *, user_id: int, notification_id: int) -> NotificationRecord | None:
        """将本人通知标记已读并保留首次已读时间；非本人或不存在返回 None。"""
        ...


def _to_record(row: Any) -> NotificationRecord:
    correction_id = row["correction_id"]
    return NotificationRecord(
        id=int(row["id"]),
        kind=str(row["kind"]),
        correction_id=None if correction_id is None else int(correction_id),
        summary=str(row["summary"]),
        created_at=row["created_at"],
        read_at=row["read_at"],
    )


class PostgresNotificationRepository:
    """基于 campusqa_app 最小权限角色的 PostgreSQL 实现。"""

    def __init__(self, database_url: str) -> None:
        self._database = Database(database_url)

    async def list_user_notifications(
        self, *, user_id: int, unread_only: bool, page: int, page_size: int
    ) -> tuple[Sequence[NotificationRecord], int]:
        offset = (page - 1) * page_size
        try:
            async with self._database.connection() as connection:
                rows = await connection.fetch(
                    _LIST_SELECT + " ORDER BY created_at DESC, id DESC LIMIT $3 OFFSET $4",
                    user_id,
                    unread_only,
                    page_size,
                    offset,
                )
                if not rows and page > 1:
                    total = int(await connection.fetchval(_COUNT_SQL, user_id, unread_only))
                else:
                    total = int(rows[0]["total_count"]) if rows else 0
        except DatabaseUnavailable as exc:
            raise NotificationStoreUnavailable("站内通知存储暂不可用") from exc
        return [_to_record(row) for row in rows], total

    async def mark_read(self, *, user_id: int, notification_id: int) -> NotificationRecord | None:
        try:
            async with self._database.connection() as connection:
                row = await connection.fetchrow(_MARK_READ_SQL, notification_id, user_id)
        except DatabaseUnavailable as exc:
            raise NotificationStoreUnavailable("站内通知存储暂不可用") from exc
        return _to_record(row) if row is not None else None


def get_notification_repository() -> NotificationRepository:
    from app.core.config import get_settings

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableNotificationRepository()
    return PostgresNotificationRepository(database_url)


class UnavailableNotificationRepository:
    async def list_user_notifications(
        self, *, user_id: int, unread_only: bool, page: int, page_size: int
    ) -> tuple[Sequence[NotificationRecord], int]:
        raise NotificationStoreUnavailable("站内通知数据库未配置")

    async def mark_read(self, *, user_id: int, notification_id: int) -> NotificationRecord | None:
        raise NotificationStoreUnavailable("站内通知数据库未配置")
