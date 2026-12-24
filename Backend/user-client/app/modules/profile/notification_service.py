"""用户站内通知查询与标已读业务逻辑（API-023 / API-024）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from app.core.errors import AppError
from app.modules.profile.notification_repository import (
    NotificationRecord,
    NotificationRepository,
    NotificationStoreUnavailable,
)
from app.modules.profile.schemas import NotificationItem, NotificationKind

_MAX_BIGINT = 9223372036854775807
_NO_STORE = {"Cache-Control": "no-store"}


def parse_notification_id(raw: str) -> int:
    """路径 ID 非正整数或超出 bigint 时按资源不存在统一 404，避免泄露有效 ID 形态。"""

    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19:
        raise AppError(404, "NOT_FOUND", "通知不存在", headers=_NO_STORE)
    value = int(raw)
    if value <= 0 or value > _MAX_BIGINT:
        raise AppError(404, "NOT_FOUND", "通知不存在", headers=_NO_STORE)
    return value


def _to_item(row: NotificationRecord) -> NotificationItem:
    return NotificationItem(
        id=str(row.id),
        kind=cast(NotificationKind, row.kind),
        correctionId=None if row.correction_id is None else str(row.correction_id),
        summary=row.summary,
        createdAt=row.created_at,
        readAt=row.read_at,
    )


class NotificationService:
    def __init__(self, repository: NotificationRepository) -> None:
        self._repository = repository

    async def list_notifications(
        self, *, actor_id: int, unread_only: bool, page: int, page_size: int
    ) -> tuple[Sequence[NotificationItem], int]:
        try:
            rows, total = await self._repository.list_user_notifications(
                user_id=actor_id, unread_only=unread_only, page=page, page_size=page_size
            )
        except NotificationStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "站内通知服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        return [_to_item(row) for row in rows], total

    async def mark_notification_read(
        self, *, actor_id: int, raw_notification_id: str
    ) -> NotificationItem:
        notification_id = parse_notification_id(raw_notification_id)
        try:
            row = await self._repository.mark_read(
                user_id=actor_id, notification_id=notification_id
            )
        except NotificationStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "站内通知服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        if row is None:
            raise AppError(404, "NOT_FOUND", "通知不存在", headers=_NO_STORE)
        return _to_item(row)
