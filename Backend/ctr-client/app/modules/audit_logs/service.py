"""API-057：按操作者、动作、北京时间/含时区时间筛选审计日志并递归脱敏。"""

from __future__ import annotations

import json
import re
from typing import Any

from campusqa_platform.db import Database

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.audit_logs.schemas import AuditLogItem, AuditLogPage
from app.modules.qa_records.service import _date_bound

_SENSITIVE = re.compile(
    r"(pass(word|wd)?|secret|token|authorization|cookie|credential|api[_-]?key|jwt|salt|private[_-]?key)",
    re.IGNORECASE,
)
_CACHE_ACTIONS = {"idempotency.result"}

_VALUE_PATTERNS = (
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), "[REDACTED_JWT]"),
    (re.compile(r"sk-[A-Za-z0-9_-]{12,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[REDACTED_PHONE]"),
    (re.compile(r"(?<!\d)\d{8,10}(?!\d)"), "[REDACTED_ID]"),
)


def _redact_text(text: str) -> str:
    value = text
    for pattern, replacement in _VALUE_PATTERNS:
        value = pattern.sub(replacement, value)
    if len(value) > 500:
        value = value[:500] + "…[TRUNCATED]"
    return value


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    if _SENSITIVE.search(key):
        return "[REDACTED]"
    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {str(k): _redact(v, key=str(k), depth=depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return _redact_text(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)


def _sanitized_row(row: Any) -> AuditLogItem:
    raw = row["detail"]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    # 保留全部审计行（含幂等结果记录）不隐藏；幂等缓存正文属于完整业务响应，
    # 仅返回状态码与 redacted 标记，其余字段按 key+内容双重规则脱敏。
    if row["action"] in _CACHE_ACTIONS:
        detail = {
            "redacted": True,
            "reason": "幂等结果响应缓存正文脱敏省略",
        }
        if "statusCode" in raw and isinstance(raw["statusCode"], int):
            detail["statusCode"] = raw["statusCode"]
    else:
        detail = _redact(raw)
    return AuditLogItem(
        id=str(row["id"]),
        actorId=str(row["actor_id"]) if row["actor_id"] is not None else None,
        action=row["action"],
        targetType=row["target_type"],
        targetId=str(row["target_id"]) if row["target_id"] is not None else None,
        detail=detail,
        createdAt=row["created_at"],
    )


async def list_audit_logs(
    *,
    actor_id: str | None,
    action: str | None,
    from_value: str | None,
    to_value: str | None,
    page: int,
    page_size: int,
) -> AuditLogPage:
    conditions: list[str] = []
    args: list[Any] = []

    def add(sql_template: str, value: Any) -> str:
        args.append(value)
        return sql_template.replace("$n", f"${len(args)}")

    if actor_id is not None and actor_id != "":
        if not actor_id.isdigit() or actor_id.startswith("0") or len(actor_id) > 19:
            raise AppError(422, "VALIDATION_ERROR", "actorId 必须为正整数字符串")
        conditions.append(add("actor_id = $n", int(actor_id)))
    if action is not None and action != "":
        if len(action) > 80 or not re.fullmatch(r"[a-z][a-z0-9_.]*", action):
            raise AppError(422, "VALIDATION_ERROR", "action 格式非法")
        conditions.append(add("action = $n", action))
    from_bound = _date_bound(from_value, "from")
    to_bound = _date_bound(to_value, "to")
    if from_bound and to_bound:
        if from_bound[1] is False and to_bound[1] is False:
            if from_bound[0] > to_bound[0]:
                raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
        elif from_bound[0] >= to_bound[0]:
            raise AppError(422, "VALIDATION_ERROR", "from 不得晚于 to")
    if from_bound:
        conditions.append(add("created_at >= $n", from_bound[0]))
    if to_bound:
        args.append(to_bound[0])
        operator = "<" if to_bound[1] and to_bound[2] else "<="
        conditions.append(f"created_at {operator} ${len(args)}")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    count_args = list(args)
    args.extend([page_size, (page - 1) * page_size])
    database = Database(get_settings().database_url.get_secret_value().strip())
    async with database.connection() as connection:
        async with connection.transaction(isolation="repeatable_read", readonly=True):
            total = int(
                await connection.fetchval(
                    f"SELECT count(*) FROM public.audit_logs {where}", *count_args
                )
            )
            rows = await connection.fetch(
                "SELECT id,actor_id,action,target_type,target_id,detail,created_at "
                f"FROM public.audit_logs {where} ORDER BY created_at DESC,id DESC "
                f"LIMIT ${len(args) - 1} OFFSET ${len(args)}",
                *args,
            )
    return AuditLogPage(
        items=[_sanitized_row(row) for row in rows],
        page=page,
        pageSize=page_size,
        total=total,
    )
