"""G2-C 文档写接口 POST 幂等：operation_keys 预留、同体回放、异体/处理中冲突。"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.core.errors import AppError
from app.modules.documents.service import _db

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


@dataclass(frozen=True, slots=True)
class _Reservation:
    id: int
    row_version: str


def request_hash(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


async def run_idempotent(
    *,
    actor_id: int,
    path: str,
    key: str,
    payload: Mapping[str, Any],
    operation: Callable[[], Awaitable[tuple[int, Any]]],
) -> tuple[int, Any]:
    """先持久预留再执行副作用；同键同体成功响应回放 24 小时。"""

    digest = request_hash(payload)
    async with _db() as conn:
        async with conn.transaction():
            claimed = await conn.fetchrow(_RESERVE, actor_id, path, key, digest)
            if claimed is not None:
                reservation = _Reservation(int(claimed["id"]), str(claimed["row_version"]))
            else:
                existing = await conn.fetchrow(
                    "SELECT id, status, request_hash, result_ref, "
                    "CAST(xmin AS text) AS row_version "
                    "FROM public.operation_keys WHERE actor_id = $1 AND method = 'POST' "
                    "AND path = $2 AND request_key = $3",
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
                    raise AppError(409, "IN_PROGRESS", "该请求正在处理")
                result_id = existing["result_ref"]
                detail = (
                    await conn.fetchval(
                        "SELECT CAST(detail AS text) FROM public.audit_logs "
                        "WHERE id = $1 AND action = 'idempotency.result'",
                        int(result_id),
                    )
                    if result_id is not None
                    else None
                )
                if detail is None:
                    raise AppError(503, "UNAVAILABLE", "暂时无法查询已处理的请求结果")
                cached = json.loads(detail)
                return int(cached["statusCode"]), cached.get("body")
    try:
        status_code, result = await operation()
        body = None if status_code == 204 else jsonable_encoder(result)
    except BaseException:
        async with _db() as conn:
            await conn.execute(
                "UPDATE public.operation_keys SET status = 'failed', result_ref = NULL "
                "WHERE id = $1 AND status = 'processing' AND CAST(xmin AS text) = $2",
                reservation.id,
                reservation.row_version,
            )
        raise
    async with _db() as conn:
        async with conn.transaction():
            audit_id = await conn.fetchval(
                "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
                "VALUES ($1, 'idempotency.result', 'operation_key', $2, $3::jsonb) RETURNING id",
                actor_id,
                reservation.id,
                json.dumps({"statusCode": status_code, "body": body}, ensure_ascii=False),
            )
            finished = await conn.fetchval(
                "UPDATE public.operation_keys SET status = 'done', result_ref = $3 "
                "WHERE id = $1 AND status = 'processing' AND CAST(xmin AS text) = $2 "
                "AND expires_at > clock_timestamp() RETURNING id",
                reservation.id,
                reservation.row_version,
                str(audit_id),
            )
            if finished is None:
                raise AppError(409, "IN_PROGRESS", "请求的处理预留已失效，请重试")
    return status_code, body
