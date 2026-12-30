"""FR-U09 收藏服务编排与错误码映射。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

from app.core.errors import AppError
from app.modules.favorites.repository import (
    FavoriteIdempotencyConflictError,
    FavoriteIdempotencyInProgressError,
    FavoriteIdempotentTargetMissingError,
    FavoriteRecord,
    FavoritesRepository,
    FavoriteStoreUnavailable,
    FavoriteTargetNotFoundError,
    FavoriteTargetNotReadyError,
    build_favorite_request_hash,
)
from app.modules.favorites.schemas import FavoriteItem, FavoritePage, TargetType
from app.modules.knowledge.service import current_business_date

_MAX_BIGINT = 9223372036854775807


def _parse_row_id(raw: str) -> int | None:
    if not raw.isdigit() or raw.startswith("0") or len(raw) > 19:
        return None
    value = int(raw)
    return value if value <= _MAX_BIGINT else None


def _to_item(record: FavoriteRecord) -> FavoriteItem:
    return FavoriteItem(
        id=str(record.id),
        targetType=record.target_type,  # type: ignore[arg-type]
        targetId=str(record.target_id),
        title=record.title,
        available=record.available,
        invalidatedAt=record.invalidated_at,
        createdAt=record.created_at,
        sessionId=str(record.session_id) if record.session_id is not None else None,
        summary=record.summary,
    )


class FavoritesService:
    def __init__(
        self,
        repository: FavoritesRepository,
        *,
        today_provider: Callable[[], date] = current_business_date,
        now_provider: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._repository = repository
        self._today_provider = today_provider
        self._now_provider = now_provider

    async def list_favorites(
        self,
        *,
        actor_id: int,
        target_type: TargetType | None,
        page: int,
        page_size: int,
        keyword: str = "",
        target_ids: list[str] | None = None,
    ) -> FavoritePage:
        ids: list[int] = []
        for raw in target_ids or []:
            parsed = _parse_row_id(raw) if raw.isascii() else None
            if parsed is None:
                raise AppError(422, "VALIDATION_ERROR", "收藏目标编号无效")
            ids.append(parsed)
        try:
            rows, total = await self._repository.list_user_favorites(
                user_id=actor_id,
                target_type=target_type,
                page=page,
                page_size=page_size,
                target_ids=ids or None,
                keyword=keyword,
                today=self._today_provider(),
                now=self._now_provider(),
            )
        except FavoriteStoreUnavailable as exc:
            raise AppError(503, "UNAVAILABLE", "收藏服务暂不可用，请稍后重试") from exc
        return FavoritePage(
            items=[_to_item(row) for row in rows],
            page=page,
            pageSize=page_size,
            total=total,
        )

    async def add_favorite(
        self,
        *,
        actor_id: int,
        target_type: TargetType,
        target_id: str,
        request_id: str,
    ) -> tuple[int, FavoriteItem]:
        parsed_target = _parse_row_id(target_id)
        if parsed_target is None:
            raise AppError(404, "NOT_FOUND", "收藏目标不存在")
        try:
            record, created = await self._repository.add_user_favorite(
                user_id=actor_id,
                target_type=target_type,
                target_id=parsed_target,
                today=self._today_provider(),
                request_id=request_id,
            )
        except FavoriteTargetNotFoundError as exc:
            raise AppError(404, "NOT_FOUND", "收藏目标不存在") from exc
        except FavoriteTargetNotReadyError as exc:
            raise AppError(
                409, "MESSAGE_NOT_READY", "仅本人未删会话内已完成的助手消息可收藏"
            ) from exc
        except FavoriteStoreUnavailable as exc:
            raise AppError(503, "UNAVAILABLE", "收藏服务暂不可用，请稍后重试") from exc
        return (201 if created else 200), _to_item(record)

    async def add_favorite_idempotent(
        self,
        *,
        actor_id: int,
        target_type: TargetType,
        target_id: str,
        idempotency_key: str,
        path: str,
        request_id: str,
    ) -> tuple[int, FavoriteItem]:
        parsed_target = _parse_row_id(target_id)
        if parsed_target is None:
            raise AppError(404, "NOT_FOUND", "收藏目标不存在")
        request_hash = build_favorite_request_hash(target_type, target_id)
        try:
            status_code, record = await self._repository.add_user_favorite_idempotent(
                user_id=actor_id,
                target_type=target_type,
                target_id=parsed_target,
                idempotency_key=idempotency_key,
                path=path,
                request_hash=request_hash,
                today=self._today_provider(),
                now=self._now_provider(),
                request_id=request_id,
            )
        except FavoriteTargetNotFoundError as exc:
            raise AppError(404, "NOT_FOUND", "收藏目标不存在") from exc
        except FavoriteTargetNotReadyError as exc:
            raise AppError(
                409, "MESSAGE_NOT_READY", "仅本人未删会话内已完成的助手消息可收藏"
            ) from exc
        except FavoriteIdempotencyConflictError as exc:
            raise AppError(
                409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容"
            ) from exc
        except FavoriteIdempotencyInProgressError as exc:
            raise AppError(409, "IN_PROGRESS", "该请求正在处理中，请稍后重试") from exc
        except FavoriteIdempotentTargetMissingError as exc:
            raise AppError(404, "NOT_FOUND", "原收藏关系已取消，收藏记录不存在") from exc
        except FavoriteStoreUnavailable as exc:
            raise AppError(503, "UNAVAILABLE", "收藏服务暂不可用，请稍后重试") from exc
        return status_code, _to_item(record)

    async def remove_favorite(
        self,
        *,
        actor_id: int,
        favorite_id: str,
        request_id: str,
    ) -> None:
        parsed_id = _parse_row_id(favorite_id)
        if parsed_id is None:
            raise AppError(404, "NOT_FOUND", "收藏记录不存在")
        try:
            deleted = await self._repository.remove_user_favorite(
                favorite_id=parsed_id,
                user_id=actor_id,
                request_id=request_id,
            )
        except FavoriteStoreUnavailable as exc:
            raise AppError(503, "UNAVAILABLE", "收藏服务暂不可用，请稍后重试") from exc
        if not deleted:
            raise AppError(404, "NOT_FOUND", "收藏记录不存在")


__all__ = ["FavoritesService"]
