"FR-A08 模型路由领域服务：原子校验、乐观锁、表锁防 TOCTOU、单次连通探测。"

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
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
    resolve_registered_model_key,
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
from app.db.operations import (
    Operation,
    append_model_route_audit,
    fail_operation,
    finish_operation,
    read_probe_result,
    reserve_operation,
)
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
    details = [{"field": exc.field, "message": exc.safe_message}] if exc.field else None
    return AppError(exc.status_code, exc.code, exc.safe_message, details)


def parse_route_id(raw: str) -> int:
    value = raw.strip()
    digits = value.lstrip("0")
    if not _DECIMAL_ID.fullmatch(value) or not 1 <= len(digits) <= 19:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    parsed = int(digits)
    if parsed > _MAX_BIGINT:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    return parsed


def parse_if_match(value: str | None) -> int:
    if value is None or not value.strip():
        raise AppError(
            400,
            "BAD_REQUEST",
            "缺少 If-Match 请求头",
            [{"field": "If-Match", "message": '必须携带正整数 revision，如 "3"'}],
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
    digits = token.lstrip("0")
    if not 1 <= len(digits) <= 10:
        raise AppError(400, "BAD_REQUEST", "If-Match 版本号超出有效范围")
    revision = int(digits)
    if revision > MAX_INT32:
        raise AppError(400, "BAD_REQUEST", "If-Match 版本号超出有效范围")
    return revision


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
    trust_env: bool,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> LlmRouteConfig:
    key = resolve_registered_model_key(
        api_key_ref,
        base_url,
        approved_map=approved_map,
        secret_source=secret_source,
    )
    return LlmRouteConfig(
        name=name,
        base_url=base_url,
        model=model_name,
        api_key_env=api_key_ref,
        api_key=SecretStr(key),
        priority=priority,
        trust_env=trust_env,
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
            completion = await asyncio.wait_for(
                client.complete(
                    messages=[{"role": "user", "content": SELF_CHECK_PROMPT}],
                    temperature=0.0,
                    max_tokens=SELF_CHECK_MAX_TOKENS,
                    read_timeout=timeout_seconds,
                ),
                timeout=timeout_seconds,
            )
        finally:
            await client.aclose()
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        if completion.text.strip():
            return True, elapsed, None
        return False, elapsed, "LLM_UNAVAILABLE"
    except RouteRuleError:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        return False, elapsed, "INVALID_ROUTE"
    except LlmConfigurationError as exc:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        logger.info("model route probe configuration code=INVALID_ROUTE category=%s", exc.category)
        return False, elapsed, "INVALID_ROUTE"
    except (LlmError, httpx.HTTPError, TimeoutError) as exc:
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        code = exc.code if isinstance(exc, LlmError) else "LLM_UNAVAILABLE"
        category = exc.category if isinstance(exc, LlmError) else "transport"
        logger.info("model route probe failed code=%s category=%s", code, category)
        return False, elapsed, code
    except Exception as exc:  # noqa: BLE001 - 探测契约要求任何上游异常均转为 healthy=false
        elapsed = max(0, round((time.monotonic() - started) * 1000))
        logger.info("model route probe failed code=LLM_UNAVAILABLE exc_type=%s", type(exc).__name__)
        return False, elapsed, "LLM_UNAVAILABLE"


def _validate_merged_fields(
    *,
    name: str,
    provider: str,
    base_url: str,
    api_key_ref: str,
    priority: int,
    enabled: bool,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> tuple[str, str, str, str, int]:
    try:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise RouteRuleError(
                422, "VALIDATION_ERROR", "name 去空白后不能为空且不超过 80 字符", field="name"
            )
        clean_provider = validate_provider(provider)
        clean_base = validate_route_base_url(base_url)
        clean_ref = validate_api_key_ref_format(api_key_ref)
        resolve_registered_model_key(
            clean_ref,
            clean_base,
            approved_map=approved_map,
            secret_source=secret_source,
        )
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


async def _assert_route_available(
    session: AsyncSession,
    *,
    name: str,
    priority: int,
    enabled: bool,
    exclude_id: int | None = None,
) -> None:
    matches = ModelRoute.name == name
    if enabled:
        matches |= (ModelRoute.priority == priority) & ModelRoute.enabled.is_(True)
    query = select(ModelRoute.id).where(matches).limit(1)
    if exclude_id is not None:
        query = query.where(ModelRoute.id != exclude_id)
    if await session.scalar(query) is not None:
        raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用路由 priority 已存在冲突")


def _revision_conflict(current_revision: int) -> AppError:
    return AppError(
        409, "REVISION_CONFLICT", "路由版本已变化，请刷新后重试", {"revision": current_revision}
    )


def _require_revision(expected: int, current: int) -> None:
    if expected != current:
        raise _revision_conflict(current)
    if current == MAX_INT32:
        raise AppError(409, "INVALID_TRANSITION", "路由修订号已达上限")


@asynccontextmanager
async def _release_on_failure(
    session: AsyncSession, operation: Operation, request_id: str
) -> AsyncIterator[None]:
    try:
        yield
    except (Exception, asyncio.CancelledError):
        try:
            await fail_operation(session, operation)
        except Exception:
            logger.warning("model route operation cleanup failed request_id=%s", request_id)
        raise


async def create_route(
    session: AsyncSession,
    body: ModelRouteCreate,
    *,
    actor_id: int,
    path: str,
    idempotency_key: str,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
    trust_env: bool = True,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> ModelRouteOut:
    operation = await reserve_operation(
        session,
        actor_id=actor_id,
        path=path,
        key=idempotency_key,
        payload=body.model_dump(by_alias=True),
    )
    if operation.status == "done":
        async with session.begin():
            row = await session.get(ModelRoute, operation.result_ref)
            if row is None:
                raise AppError(404, "NOT_FOUND", "模型路由不存在")
            return route_to_out(row)

    async with _release_on_failure(session, operation, request_id):
        return await _create_route(
            session,
            body,
            operation=operation,
            actor_id=actor_id,
            request_id=request_id,
            timeout_seconds=timeout_seconds,
            trust_env=trust_env,
            transport=transport,
            approved_map=approved_map,
            secret_source=secret_source,
        )


async def _create_route(
    session: AsyncSession,
    body: ModelRouteCreate,
    *,
    operation: Operation,
    actor_id: int,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
    trust_env: bool = True,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> ModelRouteOut:
    clean_name, clean_provider, clean_base, clean_ref, clean_priority = _validate_merged_fields(
        name=body.name,
        provider=body.provider,
        base_url=body.base_url,
        api_key_ref=body.api_key_ref,
        priority=body.priority,
        enabled=body.enabled,
        approved_map=approved_map,
        secret_source=secret_source,
    )

    health_status = "unknown"
    if body.enabled:
        async with session.begin():
            await _assert_route_available(
                session, name=clean_name, priority=clean_priority, enabled=True
            )
        # 外部模型探测在数据库写事务外执行（05 事务边界规范）；探测失败整次不落库。
        route_cfg = _build_probe_route(
            trust_env=trust_env,
            name=clean_name,
            base_url=clean_base,
            model_name=body.model_name,
            api_key_ref=clean_ref,
            priority=clean_priority,
            approved_map=approved_map,
            secret_source=secret_source,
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
            await _assert_route_available(
                session, name=clean_name, priority=clean_priority, enabled=body.enabled
            )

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
            await append_model_route_audit(
                session,
                actor_id=actor_id,
                action="create",
                target_id=row.id,
                request_id=request_id,
                detail={"before": None, "after": _audit_summary(row)},
            )
            await finish_operation(session, operation, result_ref=row.id)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用优先级违反唯一约束") from exc
        raise

    logger.info("model route create committed request_id=%s", request_id)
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
    updated_at: datetime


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
        updated_at=row.updated_at,
    )


def _audit_summary(row: ModelRoute | _RouteSnapshot) -> dict[str, bool | int | str]:
    return {
        "enabled": row.enabled,
        "priority": row.priority,
        "healthStatus": row.health_status,
        "revision": row.revision,
    }


async def update_route(
    session: AsyncSession,
    route_id: int,
    body: ModelRoutePatch,
    *,
    if_match: str | None,
    actor_id: int,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
    trust_env: bool = True,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> ModelRouteOut:
    expected_revision = parse_if_match(if_match)

    async with session.begin():
        current_row = await session.get(ModelRoute, route_id)
        current = _snapshot(current_row) if current_row is not None else None
    if current is None:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")
    _require_revision(expected_revision, current.revision)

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
        approved_map=approved_map,
        secret_source=secret_source,
    )

    enabled = bool(merged["enabled"])
    connection_fields_changed = (
        clean_provider != current.provider
        or clean_base != current.base_url
        or merged["model_name"] != current.model_name
        or clean_ref != current.api_key_ref
    )
    needs_probe = enabled and (not current.enabled or connection_fields_changed)
    if needs_probe:
        async with session.begin():
            await _assert_route_available(
                session, name=clean_name, priority=clean_priority, enabled=True, exclude_id=route_id
            )
        route_cfg = _build_probe_route(
            trust_env=trust_env,
            name=clean_name,
            base_url=clean_base,
            model_name=merged["model_name"],  # type: ignore[arg-type]
            api_key_ref=clean_ref,
            priority=clean_priority,
            approved_map=approved_map,
            secret_source=secret_source,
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

    values = {
        "name": clean_name,
        "provider": clean_provider,
        "base_url": clean_base,
        "model_name": merged["model_name"],
        "api_key_ref": clean_ref,
        "priority": clean_priority,
        "enabled": enabled,
    }

    try:
        async with session.begin():
            await session.execute(_LOCK_TABLE_SQL)
            # 获得写锁后读取当前版本和健康状态。
            locked_row = await session.scalar(
                select(ModelRoute)
                .where(ModelRoute.id == route_id)
                .execution_options(populate_existing=True)
            )
            if locked_row is None:
                raise AppError(404, "NOT_FOUND", "模型路由不存在")
            _require_revision(expected_revision, locked_row.revision)
            if locked_row.updated_at != current.updated_at:
                raise _revision_conflict(locked_row.revision)

            await _assert_route_available(
                session,
                name=clean_name,
                priority=clean_priority,
                enabled=enabled,
                exclude_id=route_id,
            )

            if not enabled:
                target_health = "unknown"
            elif needs_probe or connection_fields_changed:
                target_health = "healthy"
            else:
                target_health = locked_row.health_status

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
                    enabled=enabled if r.id == route_id else r.enabled,
                    health_status=target_health if r.id == route_id else r.health_status,
                )
                for r in all_rows
            ]
            try:
                assert_last_effective_route(before, after)
            except RouteRuleError as exc:
                raise _to_app_error(exc) from exc

            audit_before = _audit_summary(locked_row)
            updated = await session.scalar(
                update(ModelRoute)
                .where(
                    ModelRoute.id == route_id,
                    ModelRoute.revision == expected_revision,
                )
                .values(
                    **values,
                    health_status=target_health,
                    revision=ModelRoute.revision + 1,
                    updated_at=func.now(),
                )
                .returning(ModelRoute)
                .execution_options(populate_existing=True)
            )
            if updated is None:
                raise _revision_conflict(locked_row.revision)
            saved = route_to_out(updated)
            await append_model_route_audit(
                session,
                actor_id=actor_id,
                action="update",
                target_id=route_id,
                request_id=request_id,
                detail={
                    "before": audit_before,
                    "after": _audit_summary(updated),
                    "changedFields": sorted(body.model_dump(by_alias=True, exclude_unset=True)),
                },
            )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise AppError(409, "ROUTE_CONFLICT", "路由名称或启用优先级违反唯一约束") from exc
        raise

    logger.info("model route update committed request_id=%s", request_id)
    return saved


async def run_route_test(
    session: AsyncSession,
    route_id: int,
    *,
    actor_id: int,
    path: str,
    idempotency_key: str,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
    trust_env: bool = True,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> ModelRouteTestOut:
    operation = await reserve_operation(
        session,
        actor_id=actor_id,
        path=path,
        key=idempotency_key,
        payload={},
    )
    if operation.status == "done":
        if operation.result_ref is None:
            raise AppError(503, "UNAVAILABLE", "模型路由探测记录暂不可用")
        async with session.begin():
            saved = await read_probe_result(
                session, actor_id=actor_id, audit_id=operation.result_ref, target_id=route_id
            )
            return ModelRouteTestOut.model_validate(saved)

    async with _release_on_failure(session, operation, request_id):
        return await _run_route_test(
            session,
            route_id,
            operation=operation,
            actor_id=actor_id,
            request_id=request_id,
            timeout_seconds=timeout_seconds,
            trust_env=trust_env,
            transport=transport,
            approved_map=approved_map,
            secret_source=secret_source,
        )


async def _run_route_test(
    session: AsyncSession,
    route_id: int,
    *,
    operation: Operation,
    actor_id: int,
    request_id: str,
    timeout_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
    trust_env: bool = True,
    approved_map: Mapping[str, str],
    secret_source: Mapping[str, str | SecretStr],
) -> ModelRouteTestOut:
    async with session.begin():
        row_obj = await session.get(ModelRoute, route_id)
        row = _snapshot(row_obj) if row_obj is not None else None
    if row is None:
        raise AppError(404, "NOT_FOUND", "模型路由不存在")

    error_code: str | None = None
    try:
        route_cfg = _build_probe_route(
            trust_env=trust_env,
            name=row.name,
            base_url=row.base_url,
            model_name=row.model_name,
            api_key_ref=row.api_key_ref,
            priority=row.priority,
            approved_map=approved_map,
            secret_source=secret_source,
        )
    except RouteRuleError:
        error_code = "INVALID_ROUTE"
        logger.info("model route test invalid configuration request_id=%s", request_id)
        healthy, latency_ms = False, 0
    else:
        healthy, latency_ms, error_code = await probe_route_once(
            route_cfg, timeout_seconds=timeout_seconds, transport=transport
        )

    result = ModelRouteTestOut(
        healthy=healthy,
        latency_ms=max(0, latency_ms),
        checked_at=datetime.now(UTC).isoformat(),
        error_code=error_code,
    )
    next_health = "healthy" if healthy else "unhealthy"
    async with session.begin():
        updated = await session.scalar(
            update(ModelRoute)
            .where(
                ModelRoute.id == route_id,
                ModelRoute.revision == row.revision,
            )
            .values(health_status=next_health)
            .returning(ModelRoute)
            .execution_options(populate_existing=True)
        )
        if updated is None:
            current_revision = await session.scalar(
                select(ModelRoute.revision).where(ModelRoute.id == route_id)
            )
            if current_revision is None:
                raise AppError(404, "NOT_FOUND", "模型路由不存在")
            raise _revision_conflict(current_revision)
        audit_id = await append_model_route_audit(
            session,
            actor_id=actor_id,
            action="test",
            target_id=route_id,
            request_id=request_id,
            detail={
                **result.model_dump(by_alias=True),
                "before": _audit_summary(row),
                "after": _audit_summary(updated),
            },
        )
        await finish_operation(session, operation, result_ref=audit_id)

    logger.info(
        "model route test committed error_code=%s latency_ms=%s request_id=%s",
        error_code,
        latency_ms,
        request_id,
    )
    return result
