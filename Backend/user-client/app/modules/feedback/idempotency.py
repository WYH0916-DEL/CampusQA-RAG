"""FR-U06 POST 协议幂等：operation_keys 预留、同键同体回放、异体/处理中冲突。

业务执行或回执落库（写 ``idempotency.result`` 审计并置 ``done``）失败时，均尽力按本次
预留 ``row_version``（``xmin``）守卫回写 ``status='failed'``，使同键同体请求可立即重试，
避免业务已提交但回执未写入导致 ``processing`` 卡死 24h。释放清理本身失败不覆盖原异常。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from campusqa_platform.db import Database
from fastapi.encoders import jsonable_encoder

from app.core.config import get_settings
from app.core.errors import AppError

_RESERVE = """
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
    RETURNING id, CAST(xmin AS text) AS row_version
"""


def parse_idempotency_key(raw: str | None) -> str:
    if raw is None or not raw.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 Idempotency-Key 请求头")
    try:
        return str(UUID(raw.strip()))
    except ValueError:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 必须为 UUID") from None


_MARK_FAILED_SQL = (
    "UPDATE public.operation_keys SET status='failed',result_ref=NULL "
    "WHERE id=$1 AND status='processing' AND CAST(xmin AS text)=$2"
)


def _database() -> Database:
    return Database(get_settings().database_url.get_secret_value().strip())


async def _best_effort_mark_failed(reservation_id: int, row_version: str) -> None:
    """按 ``xmin`` 守卫释放本次预留：不覆盖已被其他请求接管或已 ``done`` 的行，失败不抛出。"""
    try:
        async with _database().connection() as connection:
            await connection.execute(_MARK_FAILED_SQL, reservation_id, row_version)
    except Exception:
        # 数据库仍不可用导致无法立即回写 failed 时，向上抛原始异常，不让清理异常覆盖现场。
        return


async def run_idempotent(
    *,
    actor_id: int,
    path: str,
    key: str,
    payload: dict[str, Any],
    operation: Callable[[], Awaitable[tuple[int, Any]]],
) -> tuple[int, Any]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = sha256(canonical.encode("utf-8")).hexdigest()
    async with _database().connection() as connection:
        async with connection.transaction():
            claimed = await connection.fetchrow(_RESERVE, actor_id, path, key, digest)
            if claimed is None:
                existing = await connection.fetchrow(
                    "SELECT id,status,request_hash,result_ref,expires_at "
                    "FROM public.operation_keys "
                    "WHERE actor_id=$1 AND method='POST' AND path=$2 AND request_key=$3",
                    actor_id,
                    path,
                    key,
                )
                if existing is None:
                    raise AppError(503, "UNAVAILABLE", "幂等预留状态不可用，请重试")
                if existing["request_hash"] != digest:
                    raise AppError(
                        409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容"
                    )
                if existing["status"] != "done":
                    raise AppError(409, "IN_PROGRESS", "该请求正在处理中，请稍后重试")
                if existing["expires_at"] <= datetime.now(UTC):
                    raise AppError(409, "IDEMPOTENCY_CONFLICT", "该幂等键已过期，请使用新的键重试")
                detail = (
                    await connection.fetchval(
                        "SELECT CAST(detail AS text) FROM public.audit_logs "
                        "WHERE id=$1 AND action='idempotency.result'",
                        int(existing["result_ref"]),
                    )
                    if existing["result_ref"] is not None
                    else None
                )
                if detail is None:
                    raise AppError(503, "UNAVAILABLE", "暂时无法查询已处理的请求结果")
                cached = json.loads(detail)
                return int(cached["statusCode"]), cached.get("body")
            reservation_id = int(claimed["id"])
            row_version = str(claimed["row_version"])
    try:
        status_code, result = await operation()
        body = jsonable_encoder(result)
    except BaseException:
        await _best_effort_mark_failed(reservation_id, row_version)
        raise
    try:
        async with _database().connection() as connection:
            async with connection.transaction():
                audit_id = await connection.fetchval(
                    "INSERT INTO public.audit_logs(actor_id,action,target_type,target_id,detail) "
                    "VALUES ($1,'idempotency.result','operation_key',$2,$3::jsonb) RETURNING id",
                    actor_id,
                    reservation_id,
                    json.dumps({"statusCode": status_code, "body": body}, ensure_ascii=False),
                )
                finished = await connection.fetchval(
                    "UPDATE public.operation_keys SET status='done',result_ref=$3 "
                    "WHERE id=$1 AND status='processing' AND CAST(xmin AS text)=$2 "
                    "AND expires_at > clock_timestamp() RETURNING id",
                    reservation_id,
                    row_version,
                    str(audit_id),
                )
                if finished is None:
                    raise AppError(409, "IN_PROGRESS", "请求的处理预留已失效，请重试")
    except BaseException:
        # 业务副作用可能已提交，但回执事务已回滚：必须释放为 failed 让同键同体可立即重试，
        # 否则坑位停在 processing 直到 24h 过期，同键重试持续 409 IN_PROGRESS。
        await _best_effort_mark_failed(reservation_id, row_version)
        raise
    return status_code, body
