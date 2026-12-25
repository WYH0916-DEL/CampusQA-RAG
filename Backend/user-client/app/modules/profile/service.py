"""个人资料读取与更新、头像上传业务编排（API-019 / API-020 / API-021）。"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from app.core.errors import AppError
from app.modules.feedback.idempotency import run_idempotent
from app.modules.profile.avatar_storage import (
    EXT_BY_MIME,
    atomic_avatar_swap,
    avatar_filename,
    avatar_public_url,
    read_avatar_by_filename,
    stage_avatar_file,
    validate_avatar_bytes,
)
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

    async def upload_avatar(
        self, *, actor_id: int, file_data: bytes, key: str, request_path: str
    ) -> tuple[int, dict[str, Any]]:
        """校验 → 24h 幂等预留/回放 → 内容寻址落盘 + 更新本人 avatar_url（失败保留旧图）。

        大小/魔数/完整解码与像素上限校验放在幂等预留之前：不合法文件不占幂等键、不碰旧文件。
        幂等回放直接返回首次缓存的 ``{"avatarUrl": ...}``，不进入 ``operation()``，
        因此同键重放不会重写头像文件、也不会重复覆盖数据库值；不同键并发上传写独立内容文件。
        """

        mime = validate_avatar_bytes(file_data)
        ext = EXT_BY_MIME[mime]
        digest_hex = sha256(file_data).hexdigest()
        filename = avatar_filename(actor_id, ext, digest_hex)
        url = avatar_public_url(actor_id, ext, digest_hex)
        payload = {
            "size": len(file_data),
            "sha256": digest_hex,
            "contentType": mime,
        }

        async def operation() -> tuple[int, dict[str, Any]]:
            tmp_path = stage_avatar_file(user_id=actor_id, data=file_data)

            async def current_avatar_url() -> str | None:
                current = await self._repository.get_profile(user_id=actor_id)
                return current.avatar_url if current is not None else None

            try:
                async with atomic_avatar_swap(
                    user_id=actor_id,
                    filename=filename,
                    tmp_path=tmp_path,
                    current_avatar_url=current_avatar_url,
                ):
                    record = await self._repository.update_avatar(user_id=actor_id, avatar_url=url)
                    if record is None:
                        raise AppError(401, "AUTH_EXPIRED", "登录状态已失效", headers=_NO_STORE)
            except ProfileStoreUnavailable as exc:
                raise AppError(
                    503, "UNAVAILABLE", "个人资料服务暂不可用，请稍后重试", headers=_NO_STORE
                ) from exc
            return 200, {"avatarUrl": record.avatar_url}

        return await run_idempotent(
            actor_id=actor_id,
            path=request_path,
            key=key,
            payload=payload,
            operation=operation,
        )

    async def read_avatar(self, *, filename: str) -> tuple[bytes, str]:
        """鉴权后读取受控头像文件；非法文件名或文件不存在统一 404。"""

        found = read_avatar_by_filename(filename)
        if found is None:
            raise AppError(404, "NOT_FOUND", "头像不存在", headers=_NO_STORE)
        return found
