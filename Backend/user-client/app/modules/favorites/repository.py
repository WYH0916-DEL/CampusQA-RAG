"""用户收藏的仓储端口与 PostgreSQL 实现。

权限与可见性规则：
- user_id 一律来自服务端鉴权 principal，不信任请求参数；
- 问答目标校验沿用 G3-C feedback 口径：他人目标返回不存在，本人非已完成助手消息
  （含未删会话判断）返回 MESSAGE_NOT_READY；
- 文档可见性谓词与 knowledge.repository.PostgresKnowledgeRepository 完全一致；
- 读取收藏列表时实时重查目标状态，失效仅保留占位并持久化 invalidated_at。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any, Protocol

from campusqa_platform.db import Database, DatabaseUnavailable

from app.modules.favorites.schemas import TargetType


class FavoriteStoreUnavailable(RuntimeError):
    """收藏存储未配置或暂时不可用。"""


class FavoriteTargetNotFoundError(RuntimeError):
    """目标不存在、非本人或对本人不可见（防探测统一 404）。"""


class FavoriteTargetNotReadyError(RuntimeError):
    """目标存在但状态不允许收藏（409 MESSAGE_NOT_READY）。"""


class FavoriteIdempotencyConflictError(RuntimeError):
    """同一 Idempotency-Key 对应不同请求体（409 IDEMPOTENCY_CONFLICT）。"""


class FavoriteIdempotencyInProgressError(RuntimeError):
    """同一 Idempotency-Key 正在处理中（409 IN_PROGRESS）。"""


class FavoriteIdempotentTargetMissingError(RuntimeError):
    """幂等回放对应的原收藏关系已取消（404 NOT_FOUND）。"""


@dataclass(frozen=True, slots=True)
class FavoriteRecord:
    id: int
    target_type: str
    target_id: int
    title: str
    available: bool
    invalidated_at: datetime | None
    created_at: datetime
    session_id: int | None
    summary: str | None


class FavoritesRepository(Protocol):
    async def list_user_favorites(
        self,
        *,
        user_id: int,
        target_type: TargetType | None,
        keyword: str = "",
        target_ids: list[int] | None = None,
        page: int,
        page_size: int,
        today: date,
        now: datetime,
    ) -> tuple[Sequence[FavoriteRecord], int]:
        """返回本人一页收藏与总数，逐条实时判定目标可用性。"""
        ...

    async def add_user_favorite(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        today: date,
        request_id: str,
    ) -> tuple[FavoriteRecord, bool]:
        """新增或返回已有收藏；返回 (记录, 是否本次新建)。"""
        ...

    async def add_user_favorite_idempotent(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        idempotency_key: str,
        path: str,
        request_hash: str,
        today: date,
        now: datetime,
        request_id: str,
    ) -> tuple[int, FavoriteRecord]:
        """单事务原子完成收藏新增/幂等预留与极简回执保存；回放按当前归属与可见性实时组装。"""
        ...

    async def remove_user_favorite(
        self,
        *,
        favorite_id: int,
        user_id: int,
        request_id: str,
    ) -> bool:
        """仅删除本人该收藏关系行，返回是否确实删除。"""
        ...


def _excerpt(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    compact = " ".join(text.split())
    if not compact:
        return None
    return compact if len(compact) <= limit else compact[: limit - 1] + "…"


def _document_visible(
    *,
    publish_status: str | None,
    current_version: int | None,
    version_status: str | None,
    chunk_count: int | None,
    valid_from: date | None,
    valid_to: date | None,
    today: date,
) -> bool:
    if (
        publish_status != "published"
        or current_version is None
        or version_status != "ready"
        or chunk_count is None
        or chunk_count <= 0
    ):
        return False
    if valid_from is not None and valid_from > today:
        return False
    return not (valid_to is not None and valid_to < today)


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

# 搜索必须在分页前排除失效内容，避免通过命中数量推断不可见的标题或正文。
_FAVORITE_FILTER = """
    WHERE f.user_id = $1 AND ($2::text IS NULL OR f.target_type = $2)
      AND ($3::bigint[] IS NULL OR f.target_id = ANY($3))
      AND ($4::text = '' OR (
          s.user_id = $1 AND NOT s.is_deleted AND m.role = 'assistant' AND m.status = 'done'
          AND (strpos(lower(m.content), lower($4)) > 0
               OR (q.session_id = s.id AND strpos(lower(q.content), lower($4)) > 0))
      ) OR (
          d.publish_status = 'published' AND v.status = 'ready' AND v.chunk_count > 0
          AND (v.valid_from IS NULL OR v.valid_from <= $5::date)
          AND (v.valid_to IS NULL OR v.valid_to >= $5::date)
          AND strpos(lower(d.title), lower($4)) > 0
      ))
"""

_FAVORITE_SELECT_BASE = """
    SELECT
        f.id AS favorite_id, f.target_type, f.target_id, f.created_at,
        f.invalidated_at, m.id AS msg_id, m.role AS msg_role,
        m.status AS msg_status, m.content AS msg_content,
        s.user_id AS msg_user_id, s.is_deleted AS session_deleted,
        s.id AS msg_session_id, q.content AS question_text,
        d.id AS doc_id, d.title AS doc_title, d.publish_status AS doc_publish_status,
        d.current_version AS doc_version_no, v.status AS doc_version_status,
        v.chunk_count AS doc_chunk_count, v.valid_from AS doc_valid_from,
        v.valid_to AS doc_valid_to,
        count(*) OVER() AS total_count
    FROM public.favorites AS f
    LEFT JOIN public.chat_messages AS m
      ON f.target_type = 'message' AND m.id = f.target_id
    LEFT JOIN public.chat_sessions AS s ON m.session_id = s.id
    LEFT JOIN public.chat_messages AS q ON q.id = m.reply_to
    LEFT JOIN public.documents AS d
      ON f.target_type = 'document' AND d.id = f.target_id
    LEFT JOIN public.document_versions AS v
      ON v.document_id = d.id AND v.version_no = d.current_version
"""


def build_favorite_request_hash(target_type: TargetType, target_id: str) -> str:
    """与契约一致的规范化请求摘要（不含鉴权信息，仅 targetType/targetId）。"""
    canonical = json.dumps(
        {"targetType": target_type, "targetId": target_id},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


async def _insert_idempotency_receipt(
    connection: Any,
    *,
    actor_id: int,
    reservation_id: int,
    status_code: int,
    favorite_id: int,
) -> int:
    """写入极简幂等回执：只含 statusCode 与 favoriteId，绝不持久化标题/摘要/正文。"""
    audit_id = await connection.fetchval(
        "INSERT INTO public.audit_logs(actor_id,action,target_type,target_id,detail) "
        "VALUES ($1,'idempotency.result','operation_key',$2,$3::jsonb) RETURNING id",
        actor_id,
        reservation_id,
        json.dumps(
            {"statusCode": status_code, "favoriteId": favorite_id},
            ensure_ascii=False,
        ),
    )
    return int(audit_id)


async def _add_favorite_in_tx(
    connection: Any,
    *,
    user_id: int,
    target_type: TargetType,
    target_id: int,
    today: date,
    request_id: str,
) -> tuple[int, bool]:
    if target_type == "message":
        row = await connection.fetchrow(
            """
            SELECT m.role, m.status, s.user_id, s.is_deleted
            FROM public.chat_messages AS m
            JOIN public.chat_sessions AS s ON s.id = m.session_id
            WHERE m.id = $1
            """,
            target_id,
        )
        if row is None or int(row["user_id"]) != user_id:
            raise FavoriteTargetNotFoundError("目标消息不存在")
        if row["is_deleted"] or row["role"] != "assistant" or row["status"] != "done":
            raise FavoriteTargetNotReadyError("消息状态不可收藏")
    else:
        row = await connection.fetchrow(
            """
            SELECT d.publish_status, d.current_version,
                   v.status AS version_status, v.chunk_count,
                   v.valid_from, v.valid_to
            FROM public.documents AS d
            LEFT JOIN public.document_versions AS v
              ON v.document_id = d.id AND v.version_no = d.current_version
            WHERE d.id = $1
            """,
            target_id,
        )
        if row is None or not _document_visible(
            publish_status=row["publish_status"],
            current_version=row["current_version"],
            version_status=row["version_status"],
            chunk_count=row["chunk_count"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            today=today,
        ):
            raise FavoriteTargetNotFoundError("目标文档不可见")

    inserted = await connection.fetchrow(
        """
        INSERT INTO public.favorites (user_id, target_type, target_id)
        VALUES ($1, $2, $3)
        ON CONFLICT (user_id, target_type, target_id) DO NOTHING
        RETURNING id, created_at
        """,
        user_id,
        target_type,
        target_id,
    )
    created = inserted is not None
    if created:
        favorite_id = int(inserted["id"])
        await connection.execute(
            """
            INSERT INTO public.audit_logs
                (actor_id, action, target_type, target_id, detail)
            VALUES ($1, 'favorite.add', 'favorite', $2, $3::jsonb)
            """,
            user_id,
            favorite_id,
            json.dumps(
                {
                    "requestId": request_id,
                    "targetType": target_type,
                    "targetId": str(target_id),
                },
                ensure_ascii=False,
            ),
        )
    else:
        existing = await connection.fetchrow(
            """
            UPDATE public.favorites
            SET invalidated_at = NULL
            WHERE user_id = $1 AND target_type = $2 AND target_id = $3
            RETURNING id
            """,
            user_id,
            target_type,
            target_id,
        )
        assert existing is not None
        favorite_id = int(existing["id"])
    return favorite_id, created


async def _assemble_favorite_records(
    connection: Any,
    rows: Sequence[Any],
    *,
    user_id: int,
    today: date,
    now: datetime,
) -> list[FavoriteRecord]:
    to_mark_invalid: list[int] = []
    to_clear_invalid: list[int] = []
    records: list[FavoriteRecord] = []
    for row in rows:
        fid = int(row["favorite_id"])
        t_type = str(row["target_type"])
        t_id = int(row["target_id"])
        if t_type == "message":
            target_ok = (
                row["msg_id"] is not None
                and row["msg_user_id"] is not None
                and int(row["msg_user_id"]) == user_id
                and not bool(row["session_deleted"])
                and row["msg_role"] == "assistant"
                and row["msg_status"] == "done"
            )
            title = _excerpt(row["question_text"], 50) or "问答收藏"
            summary = _excerpt(row["msg_content"], 160)
            session_id = int(row["msg_session_id"]) if row["msg_session_id"] is not None else None
        else:
            target_ok = row["doc_id"] is not None and _document_visible(
                publish_status=row["doc_publish_status"],
                current_version=row["doc_version_no"],
                version_status=row["doc_version_status"],
                chunk_count=row["doc_chunk_count"],
                valid_from=row["doc_valid_from"],
                valid_to=row["doc_valid_to"],
                today=today,
            )
            title = str(row["doc_title"]) if row["doc_title"] else "文档收藏"
            summary = None
            session_id = None

        if target_ok:
            invalid_at = None
            if row["invalidated_at"] is not None:
                to_clear_invalid.append(fid)
        else:
            invalid_at = row["invalidated_at"] or now
            if row["invalidated_at"] is None:
                to_mark_invalid.append(fid)
            title = "已失效的问答收藏" if t_type == "message" else "已失效的文档收藏"
            summary = None
            session_id = None

        records.append(
            FavoriteRecord(
                id=fid,
                target_type=t_type,
                target_id=t_id,
                title=title,
                available=target_ok,
                invalidated_at=invalid_at,
                created_at=row["created_at"],
                session_id=session_id,
                summary=summary,
            )
        )
    if to_mark_invalid:
        await connection.execute(
            """
            UPDATE public.favorites
            SET invalidated_at = $1
            WHERE id = ANY($2::bigint[]) AND user_id = $3
              AND invalidated_at IS NULL
            """,
            now,
            to_mark_invalid,
            user_id,
        )
    if to_clear_invalid:
        await connection.execute(
            """
            UPDATE public.favorites
            SET invalidated_at = NULL
            WHERE id = ANY($1::bigint[]) AND user_id = $2
            """,
            to_clear_invalid,
            user_id,
        )
    return records


async def _get_user_favorite_record_in_tx(
    connection: Any,
    *,
    favorite_id: int,
    user_id: int,
    today: date,
    now: datetime,
) -> FavoriteRecord | None:
    rows = await connection.fetch(
        _FAVORITE_SELECT_BASE
        + "WHERE f.user_id = $1 AND f.id = $2\nORDER BY f.created_at DESC, f.id DESC",
        user_id,
        favorite_id,
    )
    records = await _assemble_favorite_records(
        connection, rows, user_id=user_id, today=today, now=now
    )
    return records[0] if records else None


class PostgresFavoritesRepository:
    """基于 campusqa_app 运行角色的 PostgreSQL 实现。"""

    def __init__(self, database_url: str) -> None:
        self._database = Database(database_url)

    async def add_user_favorite(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        today: date,
        request_id: str,
    ) -> tuple[FavoriteRecord, bool]:
        now = datetime.now(UTC)
        try:
            async with self._database.connection() as connection:
                async with connection.transaction():
                    favorite_id, created = await _add_favorite_in_tx(
                        connection,
                        user_id=user_id,
                        target_type=target_type,
                        target_id=target_id,
                        today=today,
                        request_id=request_id,
                    )
                    record = await _get_user_favorite_record_in_tx(
                        connection,
                        favorite_id=favorite_id,
                        user_id=user_id,
                        today=today,
                        now=now,
                    )
                    assert record is not None
                    return record, created
        except DatabaseUnavailable as exc:
            raise FavoriteStoreUnavailable("收藏存储暂不可用") from exc

    async def add_user_favorite_idempotent(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        idempotency_key: str,
        path: str,
        request_hash: str,
        today: date,
        now: datetime,
        request_id: str,
    ) -> tuple[int, FavoriteRecord]:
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
                            raise FavoriteStoreUnavailable("幂等预留状态不可用")
                        if existing["request_hash"] != request_hash:
                            raise FavoriteIdempotencyConflictError("幂等键请求内容不一致")
                        if existing["status"] != "done" or existing["result_ref"] is None:
                            raise FavoriteIdempotencyInProgressError("幂等请求仍在处理中")
                        detail = await connection.fetchval(
                            "SELECT CAST(detail AS text) FROM public.audit_logs "
                            "WHERE id=$1 AND action='idempotency.result'",
                            int(existing["result_ref"]),
                        )
                        if detail is None:
                            raise FavoriteStoreUnavailable("幂等回执不存在")
                        minimal = json.loads(detail)
                        if (
                            not isinstance(minimal, dict)
                            or not isinstance(minimal.get("favoriteId"), int)
                            or not isinstance(minimal.get("statusCode"), int)
                        ):
                            raise FavoriteStoreUnavailable("幂等回执格式异常")
                        replay_record = await _get_user_favorite_record_in_tx(
                            connection,
                            favorite_id=int(minimal["favoriteId"]),
                            user_id=user_id,
                            today=today,
                            now=now,
                        )
                        if replay_record is None:
                            raise FavoriteIdempotentTargetMissingError("原收藏关系已取消")
                        return int(minimal["statusCode"]), replay_record

                    reservation_id = int(claimed["id"])
                    favorite_id, created = await _add_favorite_in_tx(
                        connection,
                        user_id=user_id,
                        target_type=target_type,
                        target_id=target_id,
                        today=today,
                        request_id=request_id,
                    )
                    record = await _get_user_favorite_record_in_tx(
                        connection,
                        favorite_id=favorite_id,
                        user_id=user_id,
                        today=today,
                        now=now,
                    )
                    assert record is not None
                    status_code = 201 if created else 200
                    audit_id = await _insert_idempotency_receipt(
                        connection,
                        actor_id=user_id,
                        reservation_id=reservation_id,
                        status_code=status_code,
                        favorite_id=favorite_id,
                    )
                    finished = await connection.fetchval(
                        "UPDATE public.operation_keys SET status='done', result_ref=$2 "
                        "WHERE id=$1 AND status='processing' RETURNING id",
                        reservation_id,
                        str(audit_id),
                    )
                    if finished is None:
                        raise FavoriteStoreUnavailable("幂等预留状态更新失败")
                    return status_code, record
        except DatabaseUnavailable as exc:
            raise FavoriteStoreUnavailable("收藏存储暂不可用") from exc

    async def list_user_favorites(
        self,
        *,
        user_id: int,
        target_type: TargetType | None,
        keyword: str = "",
        target_ids: list[int] | None = None,
        page: int,
        page_size: int,
        today: date,
        now: datetime,
    ) -> tuple[Sequence[FavoriteRecord], int]:
        offset = (page - 1) * page_size
        try:
            async with self._database.connection() as connection:
                async with connection.transaction():
                    query = _FAVORITE_SELECT_BASE + _FAVORITE_FILTER
                    args = (user_id, target_type, target_ids, keyword, today)
                    rows = await connection.fetch(
                        query + " ORDER BY f.created_at DESC, f.id DESC LIMIT $6 OFFSET $7",
                        *args, page_size, offset,
                    )
                    if not rows and page > 1:
                        total = int(await connection.fetchval(
                            "SELECT count(*) FROM (" + query + ") AS matched", *args
                        ))
                    else:
                        total = int(rows[0]["total_count"]) if rows else 0
                    records = await _assemble_favorite_records(
                        connection, rows, user_id=user_id, today=today, now=now
                    )
        except DatabaseUnavailable as exc:
            raise FavoriteStoreUnavailable("收藏存储暂不可用") from exc
        return records, total

    async def remove_user_favorite(
        self,
        *,
        favorite_id: int,
        user_id: int,
        request_id: str,
    ) -> bool:
        try:
            async with self._database.connection() as connection:
                async with connection.transaction():
                    deleted = await connection.fetchrow(
                        """
                        DELETE FROM public.favorites
                        WHERE id = $1 AND user_id = $2
                        RETURNING id, target_type, target_id
                        """,
                        favorite_id,
                        user_id,
                    )
                    if deleted is None:
                        return False
                    await connection.execute(
                        """
                        INSERT INTO public.audit_logs
                            (actor_id, action, target_type, target_id, detail)
                        VALUES ($1, 'favorite.remove', 'favorite', $2, $3::jsonb)
                        """,
                        user_id,
                        favorite_id,
                        json.dumps(
                            {
                                "requestId": request_id,
                                "targetType": str(deleted["target_type"]),
                                "targetId": str(deleted["target_id"]),
                            },
                            ensure_ascii=False,
                        ),
                    )
                    return True
        except DatabaseUnavailable as exc:
            raise FavoriteStoreUnavailable("收藏存储暂不可用") from exc


def get_favorites_repository() -> FavoritesRepository:
    from app.core.config import get_settings

    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableFavoritesRepository()
    return PostgresFavoritesRepository(database_url)


class UnavailableFavoritesRepository:
    async def list_user_favorites(
        self,
        *,
        user_id: int,
        target_type: TargetType | None,
        keyword: str = "",
        target_ids: list[int] | None = None,
        page: int,
        page_size: int,
        today: date,
        now: datetime,
    ) -> tuple[Sequence[FavoriteRecord], int]:
        raise FavoriteStoreUnavailable("收藏数据库未配置")

    async def add_user_favorite(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        today: date,
        request_id: str,
    ) -> tuple[FavoriteRecord, bool]:
        raise FavoriteStoreUnavailable("收藏数据库未配置")

    async def add_user_favorite_idempotent(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        idempotency_key: str,
        path: str,
        request_hash: str,
        today: date,
        now: datetime,
        request_id: str,
    ) -> tuple[int, FavoriteRecord]:
        raise FavoriteStoreUnavailable("收藏数据库未配置")

    async def remove_user_favorite(
        self,
        *,
        favorite_id: int,
        user_id: int,
        request_id: str,
    ) -> bool:
        raise FavoriteStoreUnavailable("收藏数据库未配置")
