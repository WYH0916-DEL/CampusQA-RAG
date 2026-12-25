"""FR-A09 运行统计路由（API-072/073/074，管理员只读、拒绝未知或重复查询参数）。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin_principal
from app.core.errors import AppError
from app.db.session import get_db_session
from app.modules.stats.repository import PostgresStatsRepository
from app.modules.stats.schemas import StatsOverviewOut, StatsSatisfactionOut, StatsTrendsOut
from app.modules.stats.service import StatsService
from app.schemas.common import ErrorResponse

STATS_ENDPOINT_IDS = frozenset({"API-072", "API-073", "API-074"})

router = APIRouter(
    prefix="/stats",
    tags=["管理端·配置、统计与模型"],
    dependencies=[Depends(require_admin_principal)],
)

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "AUTH_EXPIRED：缺少、无效或过期令牌。"},
    403: {"model": ErrorResponse, "description": "FORBIDDEN：非管理员角色不可访问。"},
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：时间窗/粒度非法、窗口超限或存在未知、重复查询参数。",
    },
    503: {"model": ErrorResponse, "description": "UNAVAILABLE：数据库未配置或统计读取异常。"},
}


def _reject_invalid_query(allowed: frozenset[str]) -> Callable[[Request], None]:
    def _guard(request: Request) -> None:
        items = list(request.query_params.multi_items())
        unknown = sorted({key for key, _ in items} - allowed)
        seen: set[str] = set()
        duplicates: list[str] = []
        for key, _ in items:
            if key in seen and key not in duplicates:
                duplicates.append(key)
            seen.add(key)
        if unknown or duplicates:
            details = [
                {"loc": ["query", name], "msg": "不支持的查询参数", "type": "extra_forbidden"}
                for name in unknown
            ] + [
                {
                    "loc": ["query", name],
                    "msg": "查询参数不能重复",
                    "type": "duplicate_parameter",
                }
                for name in duplicates
            ]
            raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)

    return _guard


def get_stats_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> StatsService:
    return StatsService(PostgresStatsRepository(session))


@router.get(
    "/overview",
    response_model=StatsOverviewOut,
    operation_id="api_api_072_get_stats_overview",
    summary="GET /admin/stats/overview",
    description=(
        "FR-A09 运行统计总览：排除已软删会话，按提问创建时间左闭右开区间统计；"
        "coverage=有据 answered/partial 数除以成功终态 N，分母为零返回 null；"
        "error/cancelled/streaming 独立计数不进分母。"
    ),
    dependencies=[Depends(_reject_invalid_query(frozenset({"from", "to"})))],
    responses=_ERROR_RESPONSES,
)
async def get_stats_overview(
    response: Response,
    service: Annotated[StatsService, Depends(get_stats_service)],
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
) -> StatsOverviewOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_overview(from_value=from_value, to_value=to_value)


@router.get(
    "/trends",
    response_model=StatsTrendsOut,
    operation_id="api_api_073_get_stats_trends",
    summary="GET /admin/stats/trends",
    description=(
        "FR-A09 运行趋势：granularity 仅支持 day/week（默认 day，周一起算），"
        "按北京时区日历脊柱补齐空桶（计数为 0、coverage 为 null），排除软删会话。"
    ),
    dependencies=[Depends(_reject_invalid_query(frozenset({"from", "to", "granularity"})))],
    responses=_ERROR_RESPONSES,
)
async def get_stats_trends(
    response: Response,
    service: Annotated[StatsService, Depends(get_stats_service)],
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
    granularity: Annotated[str | None, Query()] = None,
) -> StatsTrendsOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_trends(
        from_value=from_value, to_value=to_value, granularity=granularity
    )


@router.get(
    "/satisfaction",
    response_model=StatsSatisfactionOut,
    operation_id="api_api_074_get_stats_satisfaction",
    summary="GET /admin/stats/satisfaction",
    description=(
        "FR-A09 满意度：返回最新有效票 up/down、未评 unrated 与 satisfaction=up/(up+down)；"
        "改票/撤票/软删会话实时反映，有效投票为零时 satisfaction 返回 null。"
    ),
    dependencies=[Depends(_reject_invalid_query(frozenset({"from", "to"})))],
    responses=_ERROR_RESPONSES,
)
async def get_stats_satisfaction(
    response: Response,
    service: Annotated[StatsService, Depends(get_stats_service)],
    from_value: Annotated[str | None, Query(alias="from")] = None,
    to_value: Annotated[str | None, Query(alias="to")] = None,
) -> StatsSatisfactionOut:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_satisfaction(from_value=from_value, to_value=to_value)
