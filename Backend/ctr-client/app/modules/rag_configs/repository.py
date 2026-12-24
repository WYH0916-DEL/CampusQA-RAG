"""A07 配置快照仓储端口与 PostgreSQL 实现（事务级咨询锁串行化写、快照不可变、同事务审计）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig

_ADVISORY_LOCK_SQL = (
    "SELECT pg_catalog.pg_advisory_xact_lock("
    "pg_catalog.hashtext('campusqa.rag_config_versions'), 1)"
)

_SELECT_ACTIVE_SQL = """
    SELECT id, version_no, CAST(config_snapshot AS text) AS config_snapshot,
           change_reason, created_by, created_at
    FROM public.rag_config_versions
    WHERE is_active = true
"""

_MAX_VERSION_SQL = "SELECT COALESCE(MAX(version_no), 0) + 1 FROM public.rag_config_versions"

_DEACTIVATE_SQL = "UPDATE public.rag_config_versions SET is_active = false WHERE is_active = true"

_INSERT_VERSION_SQL = """
    INSERT INTO public.rag_config_versions (
        version_no, config_snapshot, is_active, change_reason, created_by
    ) VALUES (
        :version_no, CAST(:snapshot AS jsonb), true, :reason, :created_by
    )
    RETURNING id, version_no, CAST(config_snapshot AS text) AS config_snapshot,
              change_reason, created_by, created_at
"""

_INSERT_AUDIT_SQL = """
    INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail)
    VALUES (:actor_id, 'rag_config.update', 'rag_config', :target_id, CAST(:detail AS jsonb))
"""


class ConfigStoreError(RuntimeError):
    """配置存储读写异常或数据损坏（映射为 503）。"""


class SnapshotConflictError(RuntimeError):
    """If-Match 与当前激活集合版本号不一致（映射为 409 REVISION_CONFLICT）。"""

    def __init__(self, current_version_no: int) -> None:
        super().__init__(f"current active version is {current_version_no}")
        self.current_version_no = current_version_no


@dataclass(frozen=True, slots=True)
class SnapshotRecord:
    row_id: int
    version_no: int
    values: dict[str, Any]
    change_reason: str
    created_by: int | None
    created_at: datetime


class RagConfigRepository(Protocol):
    """A07 配置快照仓储端口。"""

    async def get_active_snapshot(self) -> SnapshotRecord | None:
        """读取当前唯一激活的配置快照；不存在时返回 None。"""
        ...

    async def save_snapshot(
        self,
        *,
        expected_version_no: int,
        config: RagConfig,
        change_reason: str,
        actor_id: int,
        request_id: str,
        is_default_values: bool,
    ) -> SnapshotRecord:
        """在单事务内按 If-Match 乐观锁插入新版本、切激活位并写审计。"""
        ...


def _row_to_record(row: Any) -> SnapshotRecord:
    raw_snapshot = row["config_snapshot"]
    values = json.loads(raw_snapshot) if isinstance(raw_snapshot, str) else dict(raw_snapshot)
    return SnapshotRecord(
        row_id=int(row["id"]),
        version_no=int(row["version_no"]),
        values=values,
        change_reason=str(row["change_reason"]),
        created_by=int(row["created_by"]) if row["created_by"] is not None else None,
        created_at=row["created_at"],
    )


class PostgresRagConfigRepository:
    """基于 SQLAlchemy AsyncSession 的真实 PostgreSQL 仓储（运行角色 campusqa_app）。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_snapshot(self) -> SnapshotRecord | None:
        try:
            async with self._session.begin():
                result = await self._session.execute(text(_SELECT_ACTIVE_SQL))
                row = result.mappings().one_or_none()
        except SQLAlchemyError as exc:
            raise ConfigStoreError("read active config failed") from exc
        return _row_to_record(row) if row is not None else None

    async def save_snapshot(
        self,
        *,
        expected_version_no: int,
        config: RagConfig,
        change_reason: str,
        actor_id: int,
        request_id: str,
        is_default_values: bool,
    ) -> SnapshotRecord:
        snapshot_dict = config.model_dump(by_alias=True)
        snapshot_json = json.dumps(
            snapshot_dict, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        try:
            async with self._session.begin():
                await self._session.execute(text(_ADVISORY_LOCK_SQL))
                result = await self._session.execute(text(_SELECT_ACTIVE_SQL))
                active = result.mappings().one_or_none()
                if active is None:
                    raise ConfigStoreError("no active config row")

                current_version = int(active["version_no"])
                if current_version != expected_version_no:
                    raise SnapshotConflictError(current_version)

                before_dict = json.loads(str(active["config_snapshot"]))
                changed_keys = [
                    key for key in RAG_CONFIG_KEYS if before_dict.get(key) != snapshot_dict[key]
                ]
                next_version = int(await self._session.scalar(text(_MAX_VERSION_SQL)))
                await self._session.execute(text(_DEACTIVATE_SQL))
                inserted = (
                    (
                        await self._session.execute(
                            text(_INSERT_VERSION_SQL),
                            {
                                "version_no": next_version,
                                "snapshot": snapshot_json,
                                "reason": change_reason,
                                "created_by": actor_id,
                            },
                        )
                    )
                    .mappings()
                    .one()
                )

                detail = {
                    "requestId": request_id,
                    "versionNo": next_version,
                    "previousVersionNo": current_version,
                    "changeReason": change_reason,
                    "before": before_dict,
                    "after": snapshot_dict,
                    "changedKeys": changed_keys,
                    "resetToDefault": is_default_values,
                }
                detail_json = json.dumps(detail, ensure_ascii=False, allow_nan=False)
                await self._session.execute(
                    text(_INSERT_AUDIT_SQL),
                    {
                        "actor_id": actor_id,
                        "target_id": int(inserted["id"]),
                        "detail": detail_json,
                    },
                )
        except SnapshotConflictError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            raise ConfigStoreError("write config snapshot failed") from exc

        return _row_to_record(inserted)
