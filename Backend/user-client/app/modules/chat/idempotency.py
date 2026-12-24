"""会话创建同事务幂等：Idempotency-Key 校验与 operation_keys 指针读写 SQL。"""

from __future__ import annotations

import json
from hashlib import sha256
from uuid import UUID

import asyncpg
from fastapi import Request

from app.core.errors import AppError

SCOPE_METHOD = "POST"
SCOPE_PATH = "/api/v1/chat/sessions"

RESERVE_OPERATION_SQL = """
    INSERT INTO public.operation_keys AS existing
        (actor_id, method, path, request_key, request_hash)
    VALUES ($1, 'POST', $2, $3, $4)
    ON CONFLICT (actor_id, method, path, request_key) DO UPDATE SET
        request_hash = EXCLUDED.request_hash,
        status = 'processing',
        result_ref = NULL,
        expires_at = statement_timestamp() + interval '24 hours'
    WHERE existing.expires_at <= statement_timestamp()
    RETURNING id
"""

READ_OPERATION_SQL = """
    SELECT request_hash, status, result_ref
    FROM public.operation_keys
    WHERE actor_id = $1 AND method = 'POST' AND path = $2 AND request_key = $3
"""

COMPLETE_OPERATION_SQL = """
    UPDATE public.operation_keys
    SET status = 'done', result_ref = $2
    WHERE id = $1
"""


def single_header_value(request: Request, name: str) -> str | None:
    """读取只允许出现一次的请求头；多值头直接拒绝，不静默取第一个。"""

    values = request.headers.getlist(name)
    if len(values) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")
    return values[0] if values else None


def parse_idempotency_key(request: Request) -> str:
    """校验必填 Idempotency-Key 为单个合法 UUID，并归一化为小写标准形式。"""

    raw = single_header_value(request, "Idempotency-Key")
    if raw is None or not raw.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 Idempotency-Key 请求头")
    try:
        return str(UUID(raw.strip()))
    except ValueError:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 必须为 UUID") from None


def compute_request_hash(title: str) -> str:
    """对规范化后的有效标题计算稳定 SHA-256 指纹（64 位小写 hex）。"""

    canonical = json.dumps(
        {"title": title},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


async def reserve_operation(
    conn: asyncpg.Connection,
    *,
    actor_id: int,
    key: str,
    request_hash: str,
) -> asyncpg.Record | None:
    """在调用方事务内预留幂等键；过期键重开，未过期已有键返回 None。"""

    return await conn.fetchrow(RESERVE_OPERATION_SQL, actor_id, SCOPE_PATH, key, request_hash)


async def read_operation(
    conn: asyncpg.Connection,
    *,
    actor_id: int,
    key: str,
) -> asyncpg.Record | None:
    """在同事务内读取已存在的幂等键记录。"""

    return await conn.fetchrow(READ_OPERATION_SQL, actor_id, SCOPE_PATH, key)


async def complete_operation(
    conn: asyncpg.Connection,
    *,
    operation_id: int,
    session_id: int,
) -> None:
    """同事务将幂等键标为 done，并把 result_ref 指向新建的会话 ID。"""

    await conn.execute(COMPLETE_OPERATION_SQL, operation_id, str(session_id))
