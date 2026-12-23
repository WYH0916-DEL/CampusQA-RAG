"""管理端 POST 幂等预留与 A08 脱敏审计。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError

_RESERVE = text("""
    INSERT INTO public.operation_keys AS existing
        (actor_id, method, path, request_key, request_hash)
    VALUES (:actor_id, 'POST', :path, :key, :request_hash)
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
    RETURNING id, updated_at, CAST(xmin AS text) AS row_version
""")

_READ_OPERATION = text("""
    SELECT id, status, request_hash, result_ref
    FROM public.operation_keys
    WHERE actor_id = :actor_id AND method = 'POST' AND path = :path AND request_key = :key
""")

_SET_OUTCOME = text("""
    UPDATE public.operation_keys
    SET status = :status, result_ref = :result_ref
    WHERE id = :id AND status = 'processing'
      AND updated_at = :updated_at AND CAST(xmin AS text) = :row_version
      AND expires_at > clock_timestamp()
    RETURNING id
""")

_INSERT_AUDIT = text("""
    INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail)
    VALUES (:actor_id, :action, 'model_route', :target_id, CAST(:detail AS jsonb))
    RETURNING id
""")

_READ_PROBE = text("""
    SELECT CAST(detail AS text)
    FROM public.audit_logs
    WHERE id = :audit_id AND actor_id = :actor_id AND target_id = :target_id
      AND action = 'model_route.test' AND target_type = 'model_route'
""")

_REQUEST_ID = re.compile(r"[0-9a-f]{32}")
_AUDIT_FIELD_ALIASES = {
    "model_name": "modelName",
    "base_url": "baseUrl",
    "api_key_ref": "apiKeyRef",
    "health_status": "healthStatus",
}
_AUDIT_FIELDS = frozenset(
    {
        "name",
        "provider",
        "modelName",
        "baseUrl",
        "apiKeyRef",
        "priority",
        "enabled",
        "healthStatus",
        "revision",
    }
)


@dataclass(frozen=True, slots=True)
class Operation:
    id: int
    status: Literal["processing", "done"]
    result_ref: int | None = None
    updated_at: datetime | None = None
    row_version: str | None = None


def parse_idempotency_key(raw: str | None) -> str:
    """校验并统一 UUID 文本大小写，接受任何 UUID 版本。"""
    if raw is None or not raw.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 Idempotency-Key 请求头")
    value = raw.strip().lower()
    if len(value) == 36:
        try:
            if str(UUID(value)) == value:
                return value
        except ValueError:
            pass
    raise AppError(400, "BAD_REQUEST", "Idempotency-Key 必须为 UUID")


async def reserve_operation(
    session: AsyncSession,
    *,
    actor_id: int,
    path: str,
    key: str,
    payload: Mapping[str, Any],
) -> Operation:
    """在独立短事务中预留 POST。调用方传规范路径、已校验 UUID 和 JSON 请求体。"""
    canonical = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), allow_nan=False)
    request_hash = sha256(canonical.encode("utf-8")).hexdigest()
    scope = {"actor_id": actor_id, "path": path, "key": key}
    async with session.begin():
        result = await session.execute(_RESERVE, {**scope, "request_hash": request_hash})
        claimed = result.one_or_none()
        if claimed is not None:
            # PostgreSQL 行版本区分时间戳相同的两次预留。
            return Operation(
                id=claimed.id,
                status="processing",
                updated_at=claimed.updated_at,
                row_version=claimed.row_version,
            )

        # UPDATE 条件未满足时，UPSERT 已锁住冲突行。READ COMMITTED 在此读取已提交状态。
        existing = (await session.execute(_READ_OPERATION, scope)).one()
        if existing.request_hash != request_hash:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容")
        if existing.status != "done":
            raise AppError(409, "IN_PROGRESS", "该请求正在处理")
        if existing.result_ref is None:
            raise AppError(503, "UNAVAILABLE", "暂时无法查询已处理的请求结果")
        return Operation(id=existing.id, status="done", result_ref=int(existing.result_ref))


async def _set_outcome(
    session: AsyncSession,
    reservation: Operation,
    *,
    status: Literal["done", "failed"],
    result_ref: str | None,
) -> int | None:
    return await session.scalar(
        _SET_OUTCOME,
        {
            "id": reservation.id,
            "updated_at": reservation.updated_at,
            "row_version": reservation.row_version,
            "status": status,
            "result_ref": result_ref,
        },
    )


async def finish_operation(
    session: AsyncSession, reservation: Operation, *, result_ref: int
) -> None:
    """在业务写事务中登记资源指针。失去预留所有权时让写事务回滚。"""
    if type(result_ref) is not int or result_ref <= 0:
        raise ValueError("幂等结果须引用正整数资源编号")
    updated = await _set_outcome(session, reservation, status="done", result_ref=str(result_ref))
    if updated is None:
        raise AppError(409, "IN_PROGRESS", "请求的处理预留已失效，请重试")


async def fail_operation(session: AsyncSession, reservation: Operation) -> None:
    """业务事务回滚后释放预留，允许同内容请求在原窗口内重试。"""
    async with session.begin():
        await _set_outcome(session, reservation, status="failed", result_ref=None)


def _route_summary(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("模型路由审计摘要格式无效")
    enabled, priority = value.get("enabled"), value.get("priority")
    health, revision = value.get("healthStatus"), value.get("revision")
    if (
        type(enabled) is not bool
        or type(priority) is not int
        or priority <= 0
        or health not in ("unknown", "healthy", "unhealthy")
        or type(revision) is not int
        or revision <= 0
    ):
        raise ValueError("模型路由审计摘要字段无效")
    return {"enabled": enabled, "priority": priority, "healthStatus": health, "revision": revision}


def _probe_summary(detail: Mapping[str, Any]) -> dict[str, Any]:
    healthy, latency = detail.get("healthy"), detail.get("latencyMs")
    checked_at, error_code = detail.get("checkedAt"), detail.get("errorCode")
    if (
        type(healthy) is not bool
        or type(latency) is not int
        or latency < 0
        or not isinstance(checked_at, str)
        or error_code not in (None, "INVALID_ROUTE", "LLM_UNAVAILABLE")
    ):
        raise ValueError("模型路由探测审计字段无效")
    try:
        timestamp = datetime.fromisoformat(checked_at)
    except ValueError:
        raise ValueError("模型路由探测时间格式无效") from None
    if timestamp.tzinfo is None:
        raise ValueError("模型路由探测时间须含时区")
    return {
        "healthy": healthy,
        "latencyMs": latency,
        "checkedAt": timestamp.isoformat(),
        "errorCode": error_code,
    }


async def append_model_route_audit(
    session: AsyncSession,
    *,
    actor_id: int,
    action: Literal["create", "update", "test"],
    target_id: int,
    request_id: str,
    detail: Mapping[str, Any],
) -> int:
    """在业务写事务追加审计，仅取服务端生成的请求号与白名单摘要字段。"""
    if action not in ("create", "update", "test") or not _REQUEST_ID.fullmatch(request_id):
        raise ValueError("模型路由审计动作或请求号无效")

    safe_detail: dict[str, Any] = {"requestId": request_id}
    for field in ("before", "after"):
        if field in detail:
            safe_detail[field] = _route_summary(detail[field])

    if "changedFields" in detail:
        fields = detail["changedFields"]
        if not isinstance(fields, (list, tuple, set, frozenset)) or not all(
            isinstance(field, str) for field in fields
        ):
            raise ValueError("模型路由审计变更字段无效")
        names = {_AUDIT_FIELD_ALIASES.get(field, field) for field in fields}
        if not names <= _AUDIT_FIELDS:
            raise ValueError("模型路由审计变更字段无效")
        safe_detail["changedFields"] = sorted(names)

    if action == "test":
        safe_detail.update(_probe_summary(detail))

    result = await session.execute(
        _INSERT_AUDIT,
        {
            "actor_id": actor_id,
            "action": f"model_route.{action}",
            "target_id": target_id,
            "detail": json.dumps(safe_detail),
        },
    )
    return result.scalar_one()


async def read_probe_result(
    session: AsyncSession, *, actor_id: int, audit_id: int, target_id: int
) -> dict[str, Any]:
    """在调用方的短读事务中读取相同操作者和目标的探测结果。"""
    detail = await session.scalar(
        _READ_PROBE, {"actor_id": actor_id, "audit_id": audit_id, "target_id": target_id}
    )
    if detail is not None:
        try:
            return _probe_summary(json.loads(detail))
        except ValueError:
            pass
    raise AppError(503, "UNAVAILABLE", "暂时无法查询已处理的探测结果")
