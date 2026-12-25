"""FR-A13 对照实验台 HTTP 路由（API-081～085，全响应 no-store 与 query 白名单）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from campusqa_platform.db import DatabaseUnavailable
from fastapi import APIRouter, Body, Depends, Header, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.db.session import get_db_session
from app.modules.experiments.repository import PostgresExperimentRepository
from app.modules.experiments.schemas import (
    CancelRequest,
    ExperimentAcceptedOut,
    ExperimentCancelOut,
    ExperimentCreateRequest,
    ExperimentDetailOut,
    ExperimentListOut,
    RatingCreateRequest,
    RatingOut,
)
from app.modules.experiments.service import ExperimentService
from app.modules.experiments.validation import (
    parse_if_match_header,
    seconds_to_next_beijing_midnight,
)
from app.schemas.common import ErrorResponse

EXPERIMENT_ENDPOINT_IDS = frozenset({"API-081", "API-082", "API-083", "API-084", "API-085"})


def _error_payload(
    request: Request, code: str, message: str, details: Any | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
        "requestId": str(getattr(request.state, "request_id", "unknown")),
    }
    if details is not None:
        payload["details"] = details
    return payload


def _json_error(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
) -> JSONResponse:
    headers: dict[str, str] = {"Cache-Control": "no-store"}
    if status_code == 429:
        headers["Retry-After"] = str(seconds_to_next_beijing_midnight())
    return JSONResponse(
        status_code=status_code,
        content=_error_payload(request, code, message, details),
        headers=headers,
    )


class ExperimentRoute(APIRoute):
    """为成功与错误响应统一附加 Cache-Control: no-store 与稳定错误体。"""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        original = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            try:
                resp = await original(request)
                if isinstance(resp, Response):
                    resp.headers["Cache-Control"] = "no-store"
                return resp
            except AppError as exc:
                return _json_error(request, exc.status_code, exc.code, exc.message, exc.details)
            except RequestValidationError as exc:
                errors = exc.errors()
                if any(e.get("type") == "json_invalid" for e in errors):
                    return _json_error(request, 400, "BAD_REQUEST", "请求正文不是有效的 JSON")
                details = [
                    {
                        "loc": list(e.get("loc", [])),
                        "msg": e.get("msg", ""),
                        "type": e.get("type", ""),
                    }
                    for e in errors
                ]
                return _json_error(request, 422, "VALIDATION_ERROR", "请求参数校验失败", details)
            except DatabaseUnavailable:
                return _json_error(request, 503, "UNAVAILABLE", "数据库暂不可用")

        return custom_route_handler


router = APIRouter(
    prefix="/experiments",
    tags=["管理端·版本差异与对比实验"],
    dependencies=[Depends(require_admin_principal)],
    route_class=ExperimentRoute,
)

_BASE_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：缺少、无效、过期或重复的令牌。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：普通用户无对照实验访问权限。"},
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：查询或请求字段非法、含未知或重复参数。",
    },
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：存储未配置、连接失败或锁等待超时。"},
}

_LIST_ERRORS: dict[int | str, dict[str, Any]] = dict(_BASE_ERRORS)
_CREATE_ERRORS: dict[int | str, dict[str, Any]] = {
    **_BASE_ERRORS,
    400: {
        "model": ErrorResponse,
        "description": "BAD_REQUEST：Idempotency-Key 缺失、非 UUID 或重复头。",
    },
    404: {
        "model": ErrorResponse,
        "description": "NOT_FOUND：parentRunId 指向不可见或不存在的沙盒批次。",
    },
    409: {
        "model": ErrorResponse,
        "description": "IDEMPOTENCY_CONFLICT / IN_PROGRESS / VERSION_CHANGED / NOT_READY。",
    },
    429: {
        "model": ErrorResponse,
        "description": "RATE_LIMITED：超出当日沙盒 LLM 调用预约上限（带 Retry-After）。",
    },
}
_DETAIL_ERRORS: dict[int | str, dict[str, Any]] = {
    **_BASE_ERRORS,
    404: {"model": ErrorResponse, "description": "NOT_FOUND：批次不存在或非本人沙盒。"},
}
_CANCEL_ERRORS: dict[int | str, dict[str, Any]] = dict(_DETAIL_ERRORS)
_RATING_ERRORS: dict[int | str, dict[str, Any]] = {
    **_DETAIL_ERRORS,
    400: {"model": ErrorResponse, "description": "BAD_REQUEST：If-Match 缺失、重复或格式非法。"},
    409: {
        "model": ErrorResponse,
        "description": "REVISION_CONFLICT 或 INVALID_TRANSITION（明细非 succeeded）。",
    },
}

_LIST_QUERY_ALLOWED = frozenset({"page", "pageSize", "status", "kind", "createdBy"})


def _reject_query_for(allowed: frozenset[str]) -> Callable[[Request], None]:
    def _guard(request: Request) -> None:
        items = list(request.query_params.multi_items())
        unknown = sorted({k for k, _ in items} - allowed)
        seen: set[str] = set()
        duplicates: list[str] = []
        for k, _ in items:
            if k in seen and k not in duplicates:
                duplicates.append(k)
            seen.add(k)
        if unknown or duplicates:
            details = [
                {"loc": ["query", name], "msg": "不支持的查询参数", "type": "extra_forbidden"}
                for name in unknown
            ] + [
                {"loc": ["query", name], "msg": "查询参数不能重复", "type": "duplicate_parameter"}
                for name in duplicates
            ]
            raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)

    return _guard


def get_experiment_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ExperimentService:
    registry = getattr(request.app.state, "experiment_registry", None)
    notifier = registry.request_cancel if registry is not None else None
    return ExperimentService(
        PostgresExperimentRepository(session),
        get_settings(),
        cancel_notifier=notifier,
    )


@router.get(
    "",
    response_model=ExperimentListOut,
    status_code=200,
    operation_id="api_api_081_get_experiments",
    summary="GET /admin/experiments",
    description=(
        "按创建人/状态/kind 分页查看获授权实验批次（沙盒仅本人可见，offline 共享只读归档）；"
        "附带当前语料快照 currentSnapshot 与运行预览参数 runtimeDefaults。"
    ),
    responses=_LIST_ERRORS,
    dependencies=[Depends(_reject_query_for(_LIST_QUERY_ALLOWED))],
)
async def list_experiments(
    response: Response,
    service: Annotated[ExperimentService, Depends(get_experiment_service)],
    principal: AdminPrincipal,
    page: Annotated[int, Query(ge=1, le=1000000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    status: Annotated[str | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    created_by: Annotated[str | None, Query(alias="createdBy")] = None,
) -> ExperimentListOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_runs(
        actor_id=int(principal.subject),
        page=page,
        page_size=page_size,
        status=status,
        kind=kind,
        created_by_raw=created_by,
    )


@router.post(
    "",
    response_model=ExperimentAcceptedOut,
    status_code=202,
    operation_id="api_api_082_post_experiments",
    summary="POST /admin/experiments",
    description=(
        "创建在线隔离沙盒对照批次（仅 B～F 至少 2 组，夹带 A 组 422），同事务写入 24h 幂等键、"
        "冻结 A07 快照与 frozen_spec，返回 202 受理结果并异步后台执行。"
    ),
    responses=_CREATE_ERRORS,
    dependencies=[Depends(_reject_query_for(frozenset()))],
)
async def create_experiment(
    request: Request,
    response: Response,
    body: ExperimentCreateRequest,
    principal: AdminPrincipal,
    service: Annotated[ExperimentService, Depends(get_experiment_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ExperimentAcceptedOut:
    response.headers["Cache-Control"] = "no-store"
    if len(request.headers.getlist("idempotency-key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = parse_idempotency_key(idempotency_key)
    route_path = (
        str(request.scope.get("route").path)
        if request.scope.get("route") is not None
        else request.url.path
    )
    result = await service.create_run(
        actor_id=int(principal.subject),
        body=body,
        idempotency_key=key,
        path=route_path,
        request_id=str(getattr(request.state, "request_id", "")),
    )
    if not result.replayed:
        wakeup = getattr(request.app.state, "experiment_wakeup", None)
        if wakeup is not None:
            wakeup.set()
    return result


@router.get(
    "/{id}",
    response_model=ExperimentDetailOut,
    status_code=200,
    operation_id="api_api_083_get_experiment",
    summary="GET /admin/experiments/{id}",
    description=(
        "读取获授权批次完整详情：冻结配置白名单投影、各组输出/候选/引用/阶段耗时与评分；"
        "盲测未解封仅下发匿名别名、本人评分与分歧布尔值，绝不泄露组名映射或金标。"
    ),
    responses=_DETAIL_ERRORS,
    dependencies=[Depends(_reject_query_for(frozenset()))],
)
async def get_experiment(
    response: Response,
    service: Annotated[ExperimentService, Depends(get_experiment_service)],
    principal: AdminPrincipal,
    id: str = Path(description="实验批次 ID（十进制正整数字符串）"),
) -> ExperimentDetailOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_detail(raw_run_id=id, actor_id=int(principal.subject))


@router.post(
    "/{id}/cancel",
    response_model=ExperimentCancelOut,
    status_code=200,
    operation_id="api_api_084_cancel_experiment",
    summary="POST /admin/experiments/{id}/cancel",
    description=(
        "只取消沙盒批次中 queued/running 未完成明细，保留已成功或已失败项；"
        "已终态与离线批次幂等返回 200 原状态不改写，豁免 If-Match 与 Idempotency-Key。"
    ),
    responses=_CANCEL_ERRORS,
    dependencies=[Depends(_reject_query_for(frozenset()))],
)
async def cancel_experiment(
    response: Response,
    body: Annotated[CancelRequest | None, Body()] = None,
    *,
    principal: AdminPrincipal,
    service: Annotated[ExperimentService, Depends(get_experiment_service)],
    id: str = Path(description="实验批次 ID"),
    request: Request,
) -> ExperimentCancelOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.cancel_run(
        raw_run_id=id,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )


@router.post(
    "/{id}/ratings",
    response_model=RatingOut,
    status_code=200,
    operation_id="api_api_085_create_rating",
    summary="POST /admin/experiments/{id}/ratings",
    description=(
        "对可见批次内 succeeded 明细提交人工评分（reviewer_id 取当前令牌用户）；"
        "同内容幂等 200 不改行，首次创建 201，不同内容改票需 If-Match 当前评分 revision，"
        "第 3 位不同复核人首次评分触发一次 final_verdict 仲裁写入。"
    ),
    responses={**_RATING_ERRORS, 201: {"model": RatingOut, "description": "首次创建评分成功"}},
    dependencies=[Depends(_reject_query_for(frozenset()))],
)
async def create_experiment_rating(
    request: Request,
    response: Response,
    body: RatingCreateRequest,
    principal: AdminPrincipal,
    service: Annotated[ExperimentService, Depends(get_experiment_service)],
    id: str = Path(description="实验批次 ID"),
) -> RatingOut:
    response.headers["Cache-Control"] = "no-store"
    if_match = parse_if_match_header(request.headers.getlist("if-match"))
    out, is_new = await service.create_rating(
        raw_run_id=id,
        body=body,
        if_match=if_match,
        actor_id=int(principal.subject),
        request_id=str(getattr(request.state, "request_id", "")),
    )
    response.status_code = 201 if is_new else 200
    return out
