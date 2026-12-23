"FR-A08 模型路由领域服务：原子校验、乐观锁、表锁防 TOCTOU、单次连通探测。"

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from campusqa_shared.db.model_route import ModelRoute
from campusqa_shared.llm.llm_errors import LlmConfigurationError, LlmError
from campusqa_shared.llm.llm_types import LlmRouteConfig
from campusqa_shared.llm.openai_chat import OpenAICompatibleChatClient
from campusqa_shared.model_route_rules import (
    SELF_CHECK_MAX_TOKENS,
    SELF_CHECK_PROMPT,
    RouteHealthView,
    RouteRuleError,
    assert_last_effective_route,
    ensure_api_key_ref_configured,
    validate_api_key_ref_format,
    validate_priority_value,
    validate_provider,
    validate_route_base_url,
)
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.model_routes.schemas import (
    ModelRouteCreate,
    ModelRouteOut,
    ModelRoutePatch,
    ModelRouteTestOut,
)

logger = logging.getLogger(__name__)

_DECIMAL_ID = re.compile(r"^[0-9]+$")
_IF_MATCH_INT = re.compile(r"^[0-9]+$")
_MAX_BIGINT = 2**63 - 1
MAX_INT32 = 2**31 - 1

# 写事务使用 SHARE ROW EXCLUSIVE 父表锁：与自身及 ROW EXCLUSIVE（INSERT/UPDATE/DELETE）互斥，
# 但不阻塞普通 SELECT。所有管理端写事务先获取该锁，保证启用优先级与最后主路由判定无 TOCTOU。
_LOCK_TABLE_SQL = text("LOCK TABLE model_routes IN SHARE ROW EXCLUSIVE MODE")


def _to_app_error(exc: RouteRuleError) -> AppError:
    details = (
        [{"field": exc.field, "message": exc.safe_message}] if exc.field else None
    )
    return AppError(exc.status_code, exc.code, exc.safe_message, details)


def parse_route_id(raw: str) -> int:
    value = raw.strip()
    if not _DECIMAL_ID.fullmatch(value):
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    parsed = int(value)
    if parsed < 1 or parsed > _MAX_BIGINT:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    return parsed


def parse_if_match(value: str | None) -> int:
    if value is None or not value.strip():
        raise AppError(
            400,
            "BAD_REQUEST",
            "缺少 If-Match 请求头",
            [{"field": "If-Match", "message": "必须携带正整数 revision，如 \"3\""}],
        )
    token = value.strip()
    if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
        token = token[1:-1].strip()
    if not _IF_MATCH_INT.fullmatch(token):
        raise AppError(
            400,
            "BAD_REQUEST",
            "If-Match 必须为正整数版本号",
            [{"field": "If-Match", "message": "允许正整数字符串或带双引号的正整数"}],
        )
    revision = int(token)
    if revision < 1 or revision > MAX_INT32:
        raise AppError(400, "BAD_REQUEST", "If-Match 版本号超出有效范围")
    return revision


def validate_idempotency_key_header(value: str | None) -> None:
    # operation_keys 表尚未在仓库落地：仅做格式边界校验，不伪造幂等回放结果。
    if value is not None and (not value.strip() or len(value) > 128):
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 格式非法")


def route_to_out(row: ModelRoute) -> ModelRouteOut:
    return ModelRouteOut(
        id=str(row.id),
        name=row.name,
        provider=row.provider,
        model_name=row.model_name,
        enabled=row.enabled,
        priority=row.priority,
        health_status=row.health_status,
        revision=row.revision,
        base_url=row.base_url,
        api_key_ref=row.api_key_ref,
    )


def _build_probe_route(
    *,
    name: str,
    base_url: str,
    model_name: str,
    api_key_ref: str,
    priority: int,
    environ: dict[str, str] | None = None,
) -> LlmRouteConfig:
    env = os.environ if environ is None else environ
    key = env.get(api_key_ref, "")
    if not key.strip():
        raise RouteRuleError(
            422, "INVALID_ROUTE", f"环境变量 {api_key_ref} 未配置或为空", field="apiKeyRef"
        )
    return LlmRouteConfig(
        name=name,
        base_url=base_url,
        model=model_name,
        api_key_env=api_key_ref,
        api_key=SecretStr(key),
        priority=priority,
    )


async def probe_route_once(
    route: LlmRouteConfig,
    *,
    timeout_seconds: float,
    connect_timeout_seconds: float = 5.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, int, str | None]:
    "调用共享适配器单次非流式探测（max_retries=0），绝不抛出上游原文或密钥。"

    started = time.monotonic()
    try:
        if not route.enabled:
            raise LlmConfigurationError(
                f"环境变量 {route.api_key_env} 未配置或为空",
                route_name=route.name,
                model=route.model,
            )
        validate_route_base_url(route.base_url)
        client = OpenAICompatibleChatClient(
            route,
            connect_timeout=min(connect_timeout_seconds, timeout_seconds),
            read_timeout=timeout_seconds,
            max_retries=0,
            transport=transport,
        )
        try:
            await asyncio.wait_for(
                client.complete(
                    messages=[{"role": "user", "content": SELF_CHECK_PROMPT}],
                    temperature=0.0,
                    max_tokens=SELF_CHECK_MAX_TOKENS,
                    read_timeout=timeout_seconds,
                ),
                timeout=timeout_seconds + 1.0,
            )
        finally:
            await client.aclose()
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        return True, elapsed, None
    except RouteRuleError:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        return False, elapsed, "INVALID_ROUTE"
    except LlmConfigurationError as exc:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        logger.info(
            "model route probe config failure route=%s category=%s", route.name, exc.category
        )
        return False, elapsed, "INVALID_ROUTE"
    except (LlmError, httpx.HTTPError, TimeoutError) as exc:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        code = exc.code if isinstance(exc, LlmError) else "LLM_UNAVAILABLE"
        category = exc.category if isinstance(exc, LlmError) else "transport"
        logger.info(
            "model route probe failed route=%s code=%s category=%s", route.name, code, category
        )
        return False, elapsed, code
    except Exception as exc:  # noqa: BLE001 - 探测契约要求任何上游异常均转为 healthy=false
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        logger.info(
            "model route probe unexpected failure route=%s exc_type=%s",
            route.name,
            type(exc).__name__,
        )
        return False, elapsed, "LLM_UNAVAILABLE"


def _validate_merged_fields(
    *,
    name: str,
    provider: str,
    base_url: str,
    api_key_ref: str,
    priority: int,
    enabled: bool,
) -> tuple[str, str, str, str, int]:
    try:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise RouteRuleError(
                422, "VALIDATION_ERROR", "name 去空白后不能为空且不超过 80 字符", field="name"
            )
        clean_provider = validate_provider(provider)
        clean_base = validate_route_base_url(base_url)
        clean_ref = ensure_api_key_ref_configured(api_key_ref)
        clean_priority = validate_priority_value(priority, enabled=enabled)
    except RouteRuleError as exc:
        raise _to_app_error(exc) from exc
    return clean_name, clean_provider, clean_base, clean_ref, clean_priority


async def list_routes(session: AsyncSession) -> list[ModelRouteOut]:
    rows = (
        await session.scalars(
            select(ModelRoute).order_by(ModelRoute.priority.asc(), ModelRoute.id.asc())
        )
    ).all()
    return [route_to_out(row) for row in rows]


async def create_route(
    session: AsyncSession,
    body: ModelRouteCreate,
    *,
    actor_id: str,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> ModelRouteOut:
    try:
        validate_api_key_ref_format(body.api_key_ref)
        validate_priority_value(body.priority, enabled=body.enabled)
        clean_name, clean_provider, clean_base, clean_ref, clean_priority = _validate_merged_fields(
            name=body.name,
            provider=body.provider,
            base_url=body.base_url,
            api_key_ref=body.api_key_ref,
            priority=body.priority,
            enabled=body.enabled,
        )
    except RouteRuleError as exc:
        raise _to_app_error(exc) from exc

    health_status = "unknown"
    if body.enabled:
        # 外部模型探测在数据库写事务外执行（05 事务边界规范）；探测失败整次不落库。
        route_cfg = _build_probe_route(
            name=clean_name,
            base_url=clean_base,
            model_name=body.model_name,
            api_key_ref=clean_ref,
            priority=clean_priority,
        )
        ok, _latency, _code = await probe_route_once(
            route_cfg, timeout_seconds=timeout_seconds, transport=transport
        )
        if not ok:
            raise AppError(
                409,
                "NOT_READY",
                "新建路由启用前连通性探测未通过，配置未保存；可先以 enabled=false 保存后调 /test",
                [{"field": "enabled", "message": "先探测通过后再启用"}],
            )
        health_status = "healthy"

    try:
        async with session.begin():
            await session.execute(_LOCK_TABLE_SQL)
            duplicate = await session.scalar(
                select(ModelRoute.id).where(
                    (ModelRoute.name == clean_name)
                    | (
                        (ModelRoute.priority == clean_priority)
                        & (ModelRoute.enabled.is_(True))
                        & (body.enabled is True)
                    )
                )
            )
            if duplicate is not None:
                raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用路由 priority 已存在冲突")

            row = ModelRoute(
                name=clean_name,
                provider=clean_provider,
                base_url=clean_base,
                model_name=body.model_name,
                api_key_ref=clean_ref,
                priority=clean_priority,
                enabled=body.enabled,
                health_status=health_status,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
    except IntegrityError as exc:
        raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用优先级违反唯一约束") from exc

    logger.info(
        "audit action=model_route.create actor=%s route_id=%s priority=%s enabled=%s "
        "api_key_ref=%s request_id=%s",
        actor_id,
        row.id,
        row.priority,
        row.enabled,
        row.api_key_ref,
        request_id,
    )
    return route_to_out(row)


@dataclass(frozen=True, slots=True)
class _RouteSnapshot:
    id: int
    name: str
    provider: str
    model_name: str
    base_url: str
    api_key_ref: str
    priority: int
    enabled: bool
    health_status: str
    revision: int


def _snapshot(row: ModelRoute) -> _RouteSnapshot:
    return _RouteSnapshot(
        id=row.id,
        name=row.name,
        provider=row.provider,
        model_name=row.model_name,
        base_url=row.base_url,
        api_key_ref=row.api_key_ref,
        priority=row.priority,
        enabled=row.enabled,
        health_status=row.health_status,
        revision=row.revision,
    )


async def update_route(
    session: AsyncSession,
    route_id: int,
    body: ModelRoutePatch,
    *,
    if_match: str | None,
    actor_id: str,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> ModelRouteOut:
    expected_revision = parse_if_match(if_match)

    async with session.begin():
        current_row = await session.get(ModelRoute, route_id)
        current = _snapshot(current_row) if current_row is not None else None
    if current is None:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    if current.revision != expected_revision:
        raise AppError(409, "REVISION_CONFLICT", "路由版本已变化，请刷新后重试")

    merged = {
        "name": body.name if "name" in body.model_fields_set else current.name,
        "provider": body.provider if "provider" in body.model_fields_set else current.provider,
        "model_name": (
            body.model_name if "model_name" in body.model_fields_set else current.model_name
        ),
        "base_url": body.base_url if "base_url" in body.model_fields_set else current.base_url,
        "api_key_ref": (
            body.api_key_ref if "api_key_ref" in body.model_fields_set else current.api_key_ref
        ),
        "priority": body.priority if "priority" in body.model_fields_set else current.priority,
        "enabled": body.enabled if "enabled" in body.model_fields_set else current.enabled,
    }
    clean_name, clean_provider, clean_base, clean_ref, clean_priority = _validate_merged_fields(
        name=str(merged["name"]),
        provider=str(merged["provider"]),
        base_url=str(merged["base_url"]),
        api_key_ref=str(merged["api_key_ref"]),
        priority=int(merged["priority"]),
        enabled=bool(merged["enabled"]),
    )

    connection_fields_changed = any(
        field in body.model_fields_set
        and merged[field] != getattr(current, field)
        for field in ("base_url", "model_name", "api_key_ref")
    )
    needs_probe = bool(
        merged["enabled"]
        and (not current.enabled or connection_fields_changed or current.health_status != "healthy")
    )
    if needs_probe:
        route_cfg = _build_probe_route(
            name=clean_name,
            base_url=clean_base,
            model_name=merged["model_name"],  # type: ignore[arg-type]
            api_key_ref=clean_ref,
            priority=clean_priority,
        )
        ok, _latency, _code = await probe_route_once(
            route_cfg, timeout_seconds=timeout_seconds, transport=transport
        )
        if not ok:
            raise AppError(
                409,
                "NOT_READY",
                "启用或关键连接参数变更前的连通性探测未通过，既有配置与健康状态保持不变",
                [{"field": "enabled", "message": "连通性验证通过后才可启用"}],
            )
        target_health = "healthy"
    elif connection_fields_changed:
        # 关键连接参数改变但保持停用：旧健康状态不得继续为新地址背书。
        target_health = "unknown"
    else:
        target_health = current.health_status

    values = {
        "name": clean_name,
        "provider": clean_provider,
        "base_url": clean_base,
        "model_name": merged["model_name"],
        "api_key_ref": clean_ref,
        "priority": clean_priority,
        "enabled": merged["enabled"],
        "health_status": target_health,
    }

    try:
        async with session.begin():
            await session.execute(_LOCK_TABLE_SQL)
            # 表锁释放后重新读取目标行与全表健康视图，避免并发竞态使用过期快照。
            locked_row = await session.scalar(
                select(ModelRoute).where(ModelRoute.id == route_id).execution_options(
                    populate_existing=True
                )
            )
            if locked_row is None:
                raise AppError(404, "NOT_FOUND", "模型路由不存在")
            if locked_row.revision != expected_revision:
                raise AppError(409, "REVISION_CONFLICT", "路由版本已变化，请刷新后重试")

            conflict = await session.scalar(
                select(ModelRoute.id).where(
                    ModelRoute.id != route_id,
                    (
                        (ModelRoute.name == clean_name)
                        | (
                            (ModelRoute.priority == clean_priority)
                            & (ModelRoute.enabled.is_(True))
                            & (bool(merged["enabled"]))
                        )
                    ),
                )
            )
            if conflict is not None:
                raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用路由 priority 已存在冲突")

            all_rows = (
                await session.scalars(select(ModelRoute).order_by(ModelRoute.id.asc()))
            ).all()
            before = [
                RouteHealthView(id=r.id, enabled=r.enabled, health_status=r.health_status)
                for r in all_rows
            ]
            after = [
                RouteHealthView(
                    id=r.id,
                    enabled=bool(merged["enabled"]) if r.id == route_id else r.enabled,
                    health_status=target_health if r.id == route_id else r.health_status,
                )
                for r in all_rows
            ]
            try:
                assert_last_effective_route(before, after)
            except RouteRuleError as exc:
                raise _to_app_error(exc) from exc

            result = await session.execute(
                update(ModelRoute)
                .where(
                    ModelRoute.id == route_id,
                    ModelRoute.revision == expected_revision,
                )
                .values(**values, revision=ModelRoute.revision + 1, updated_at=func.now())
            )
            if result.rowcount != 1:  # type: ignore[attr-defined]
                raise AppError(409, "REVISION_CONFLICT", "路由版本已变化，请刷新后重试")
    except IntegrityError as exc:
        raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用优先级违反唯一约束") from exc

    fresh = await session.get(ModelRoute, route_id, populate_existing=True)
    assert fresh is not None
    logger.info(
        "audit action=model_route.update actor=%s route_id=%s fields=%s api_key_ref=%s "
        "revision=%s request_id=%s",
        actor_id,
        fresh.id,
        sorted(body.model_fields_set),
        fresh.api_key_ref,
        fresh.revision,
        request_id,
    )
    return route_to_out(fresh)


async def run_route_test(
    session: AsyncSession,
    route_id: int,
    *,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> ModelRouteTestOut:
    async with session.begin():
        row_obj = await session.get(ModelRoute, route_id)
        row = _snapshot(row_obj) if row_obj is not None else None
    if row is None:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")

    error_code: str | None = None
    try:
        route_cfg = _build_probe_route(
            name=row.name,
            base_url=row.base_url,
            model_name=row.model_name,
            api_key_ref=row.api_key_ref,
            priority=row.priority,
        )
    except RouteRuleError as exc:
        error_code = "INVALID_ROUTE"
        logger.info(
            "model route test invalid config route_id=%s field=%s", row.id, exc.field
        )
        healthy, latency_ms = False, 0
    else:
        healthy, latency_ms, error_code = await probe_route_once(
            route_cfg, timeout_seconds=timeout_seconds, transport=transport
        )

    next_health = "healthy" if healthy else "unhealthy"
    async with session.begin():
        await session.execute(
            update(ModelRoute)
            .where(ModelRoute.id == route_id)
            .values(health_status=next_health, updated_at=func.now())
        )

    logger.info(
        "audit action=model_route.test route_id=%s healthy=%s error_code=%s latency_ms=%s",
        route_id,
        healthy,
        error_code,
        latency_ms,
    )
    return ModelRouteTestOut(
        healthy=healthy,
        latency_ms=max(0, latency_ms),
        checked_at=datetime.now(UTC).isoformat(),
        error_code=error_code,
    )
