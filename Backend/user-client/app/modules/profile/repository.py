"""个人资料仓储端口与 PostgreSQL 实现（API-019 / API-020）。

只读写当前 principal 本人的 ``users`` 行，且只触碰运行角色已被授予列级 UPDATE 的
``nickname`` / ``identity_type`` / ``notify_enabled`` 列（绝不写 ``role``、``username``、
``updated_at`` 等未授权列，避免列级权限拒绝），审计时间戳交给库表触发器维护。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from campusqa_platform.db import Database, DatabaseUnavailable

_SELECT_COLUMNS = "id, nickname, avatar_url, identity_type, notify_enabled"

_COLUMN_BY_ALIAS = {
    "nickname": "nickname",
    "identity": "identity_type",
    "notifyEnabled": "notify_enabled",
}


class ProfileStoreUnavailable(RuntimeError):
    """个人资料存储未配置或暂时不可用。"""


@dataclass(frozen=True, slots=True)
class ProfileRecord:
    id: int
    nickname: str
    avatar_url: str | None
    identity: str
    notify_enabled: bool


class ProfileRepository(Protocol):
    async def get_profile(self, *, user_id: int) -> ProfileRecord | None:
        """读取本人资料；账号不存在时返回 None。"""
        ...

    async def update_profile(
        self, *, user_id: int, changes: Mapping[str, Any]
    ) -> ProfileRecord | None:
        """按 camelCase 别名白名单更新提交字段并返回最新资料。"""
        ...

    async def update_avatar(self, *, user_id: int, avatar_url: str) -> ProfileRecord | None:
        """仅更新本人 ``users.avatar_url``（运行角色已有该列 UPDATE 授权）。"""
        ...


def _to_record(row: Any) -> ProfileRecord | None:
    if row is None:
        return None
    return ProfileRecord(
        id=int(row["id"]),
        nickname=str(row["nickname"]),
        avatar_url=row["avatar_url"],
        identity=str(row["identity_type"]),
        notify_enabled=bool(row["notify_enabled"]),
    )


class PostgresProfileRepository:
    """基于 campusqa_app 最小权限角色的 PostgreSQL 实现。"""

    def __init__(self, database_url: str) -> None:
        self._database = Database(database_url)

    async def get_profile(self, *, user_id: int) -> ProfileRecord | None:
        try:
            async with self._database.connection() as connection:
                row = await connection.fetchrow(
                    f"SELECT {_SELECT_COLUMNS} FROM public.users WHERE id = $1",  # noqa: S608
                    user_id,
                )
        except DatabaseUnavailable as exc:
            raise ProfileStoreUnavailable("个人资料存储暂不可用") from exc
        return _to_record(row)

    async def update_profile(
        self, *, user_id: int, changes: Mapping[str, Any]
    ) -> ProfileRecord | None:
        assignments: list[str] = []
        params: list[Any] = []
        for alias, column in _COLUMN_BY_ALIAS.items():
            if alias in changes:
                params.append(changes[alias])
                assignments.append(f"{column} = ${len(params) + 1}")
        if not assignments:
            return await self.get_profile(user_id=user_id)
        assignments_sql = ", ".join(assignments)
        query = (
            f"UPDATE public.users SET {assignments_sql} WHERE id = $1 "  # noqa: S608
            f"RETURNING {_SELECT_COLUMNS}"
        )
        try:
            async with self._database.connection() as connection:
                row = await connection.fetchrow(query, user_id, *params)
        except DatabaseUnavailable as exc:
            raise ProfileStoreUnavailable("个人资料存储暂不可用") from exc
        return _to_record(row)

    async def update_avatar(self, *, user_id: int, avatar_url: str) -> ProfileRecord | None:
        query = f"UPDATE public.users SET avatar_url = $2 WHERE id = $1 RETURNING {_SELECT_COLUMNS}"
        try:
            async with self._database.connection() as connection:
                row = await connection.fetchrow(query, user_id, avatar_url)
        except DatabaseUnavailable as exc:
            raise ProfileStoreUnavailable("个人资料存储暂不可用") from exc
        return _to_record(row)


def get_profile_repository() -> ProfileRepository:
    from app.core.config import get_settings

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableProfileRepository()
    return PostgresProfileRepository(database_url)


class UnavailableProfileRepository:
    async def get_profile(self, *, user_id: int) -> ProfileRecord | None:
        raise ProfileStoreUnavailable("个人资料数据库未配置")

    async def update_profile(
        self, *, user_id: int, changes: Mapping[str, Any]
    ) -> ProfileRecord | None:
        raise ProfileStoreUnavailable("个人资料数据库未配置")

    async def update_avatar(self, *, user_id: int, avatar_url: str) -> ProfileRecord | None:
        raise ProfileStoreUnavailable("个人资料数据库未配置")
