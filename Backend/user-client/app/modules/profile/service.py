"""个人资料读取与更新业务编排（API-019 / API-020）。"""

from __future__ import annotations

from app.core.errors import AppError
from app.modules.profile.repository import (
    ProfileRecord,
    ProfileRepository,
    ProfileStoreUnavailable,
)
from app.modules.profile.schemas import ProfileOut, ProfileUpdate

_NO_STORE = {"Cache-Control": "no-store"}


def _to_out(record: ProfileRecord) -> ProfileOut:
    return ProfileOut(
        id=str(record.id),
        nickname=record.nickname,
        avatarUrl=record.avatar_url,
        identity=record.identity,  # type: ignore[arg-type]
        notifyEnabled=record.notify_enabled,
    )


class ProfileService:
    def __init__(self, repository: ProfileRepository) -> None:
        self._repository = repository

    async def get_profile(self, *, actor_id: int) -> ProfileOut:
        try:
            record = await self._repository.get_profile(user_id=actor_id)
        except ProfileStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "个人资料服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        if record is None:
            raise AppError(401, "AUTH_EXPIRED", "登录状态已失效", headers=_NO_STORE)
        return _to_out(record)

    async def update_profile(self, *, actor_id: int, body: ProfileUpdate) -> ProfileOut:
        changes = body.model_dump(by_alias=True, exclude_unset=True)
        if not changes:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "至少提交 nickname、identity 或 notifyEnabled 之一",
                headers=_NO_STORE,
            )
        try:
            record = await self._repository.update_profile(user_id=actor_id, changes=changes)
        except ProfileStoreUnavailable as exc:
            raise AppError(
                503, "UNAVAILABLE", "个人资料服务暂不可用，请稍后重试", headers=_NO_STORE
            ) from exc
        if record is None:
            raise AppError(401, "AUTH_EXPIRED", "登录状态已失效", headers=_NO_STORE)
        return _to_out(record)
