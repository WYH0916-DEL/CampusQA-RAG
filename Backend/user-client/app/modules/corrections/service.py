"""用户纠错提交与本人纠错列表业务逻辑（API-015 / API-022）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from app.core.errors import AppError
from app.modules.corrections.repository import (
    CorrectionIdempotencyConflictError,
    CorrectionIdempotencyInProgressError,
    CorrectionIdempotentRecordMissingError,
    CorrectionRecord,
    CorrectionsRepository,
    CorrectionStoreUnavailable,
    CorrectionTargetNotFoundError,
    CorrectionTargetNotReadyError,
    build_correction_request_hash,
)
from app.modules.corrections.schemas import (
    CorrectionCreated,
    CorrectionItem,
    CorrectionStatus,
)

_MAX_BIGINT = 9223372036854775807
_NO_STORE = {"Cache-Control": "no-store"}


def parse_message_id(raw: str) -> int:
    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19:
        raise AppError(404, "NOT_FOUND", "消息不存在", headers=_NO_STORE)
    value = int(raw)
    if value > _MAX_BIGINT:
        raise AppError(404, "NOT_FOUND", "消息不存在", headers=_NO_STORE)
    return value


def _to_item(row: CorrectionRecord) -> CorrectionItem:
    return CorrectionItem(
        id=str(row.id),
        messageId=str(row.message_id),
        status=cast(CorrectionStatus, row.status),
        reply=row.reply,
        updatedAt=row.updated_at,
    )


class CorrectionsService:
    def __init__(self, repository: CorrectionsRepository) -> None:
        self._repository = repository

    async def submit_correction(
        self,
        *,
        actor_id: int,
        raw_message_id: str,
        kind: str,
        content: str,
        idempotency_key: str,
        path: str,
        request_id: str,
    ) -> tuple[int, CorrectionCreated]:
        message_id = parse_message_id(raw_message_id)
        request_hash = build_correction_request_hash(kind, content, message_id)
        try:
            status_code, correction_id = await self._repository.create_correction_idempotent(
                user_id=actor_id,
                message_id=message_id,
                kind=kind,
                content=content,
                idempotency_key=idempotency_key,
                path=path,
                request_hash=request_hash,
                request_id=request_id,
            )
        except CorrectionTargetNotFoundError as exc:
            raise AppError(404, "NOT_FOUND", "消息不存在", headers=_NO_STORE) from exc
        except CorrectionTargetNotReadyError as exc:
            raise AppError(
                409,
                "MESSAGE_NOT_READY",
                "助手回复尚未完成，请完成后再提交纠错",
                headers=_NO_STORE,
            ) from exc
        except CorrectionIdempotencyConflictError as exc:
            raise AppError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "该 Idempotency-Key 已用于不同请求内容",
                headers=_NO_STORE,
            ) from exc
        except CorrectionIdempotencyInProgressError as exc:
            raise AppError(
                409, "IN_PROGRESS", "该请求正在处理中，请稍后重试", headers=_NO_STORE
            ) from exc
        except CorrectionIdempotentRecordMissingError as exc:
            raise AppError(404, "NOT_FOUND", "原纠错记录不存在", headers=_NO_STORE) from exc
        except CorrectionStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "纠错服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        return status_code, CorrectionCreated(id=str(correction_id), status="pending")

    async def list_corrections(
        self, *, actor_id: int, page: int, page_size: int
    ) -> tuple[Sequence[CorrectionItem], int]:
        try:
            rows, total = await self._repository.list_user_corrections(
                user_id=actor_id, page=page, page_size=page_size
            )
        except CorrectionStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "纠错服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        return [_to_item(row) for row in rows], total
