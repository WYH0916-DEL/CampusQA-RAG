"""FR-A09 统计服务：窗口校验、比率分母保护（分母零回 null）与异常映射。"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.errors import AppError
from app.modules.stats.repository import StatsRepository, StatsStoreError
from app.modules.stats.schemas import (
    StatsOverviewOut,
    StatsSatisfactionOut,
    StatsTrendItemOut,
    StatsTrendsOut,
    TopicCountOut,
)
from app.modules.stats.time_window import parse_granularity, resolve_time_window


def _ratio(numerator: int, denominator: int) -> float | None:
    return (numerator / denominator) if denominator > 0 else None


class StatsService:
    """运行统计应用服务（通过仓储端口解耦 SQLAlchemy，便于纯单测）。"""

    def __init__(self, repository: StatsRepository) -> None:
        self._repository = repository

    async def get_overview(
        self, *, from_value: str | None, to_value: str | None
    ) -> StatsOverviewOut:
        window = resolve_time_window(from_value, to_value)
        try:
            row = await self._repository.get_overview(from_ts=window.from_ts, to_ts=window.to_ts)
        except StatsStoreError:
            raise AppError(503, "UNAVAILABLE", "统计数据暂不可用") from None
        topics = sorted(
            row.topics,
            key=lambda item: (
                -int(item["count"]),
                item["topic_id"] is None,
                int(item["topic_id"]) if item["topic_id"] is not None else 0,
            ),
        )
        return StatsOverviewOut(
            fromAt=window.from_ts,
            toAt=window.to_ts,
            generatedAt=datetime.now(UTC),
            questionCount=row.question_count,
            activeUsers=row.active_users,
            successCount=row.success_count,
            coveredCount=row.covered_count,
            coverage=_ratio(row.covered_count, row.success_count),
            refusedCount=row.refused_count,
            refusalRate=_ratio(row.refused_count, row.success_count),
            errorCount=row.error_count,
            cancelledCount=row.cancelled_count,
            streamingCount=row.streaming_count,
            avgLatencyMs=row.avg_latency_ms,
            topicCounts=[TopicCountOut(**item) for item in topics],
        )

    async def get_trends(
        self,
        *,
        from_value: str | None,
        to_value: str | None,
        granularity: str | None,
    ) -> StatsTrendsOut:
        resolved_granularity = parse_granularity(granularity)
        window = resolve_time_window(from_value, to_value)
        try:
            rows = await self._repository.get_trends(
                from_ts=window.from_ts,
                to_ts=window.to_ts,
                granularity=resolved_granularity,
            )
        except StatsStoreError:
            raise AppError(503, "UNAVAILABLE", "统计数据暂不可用") from None
        return StatsTrendsOut(
            granularity=resolved_granularity,
            fromAt=window.from_ts,
            toAt=window.to_ts,
            generatedAt=datetime.now(UTC),
            items=[
                StatsTrendItemOut(
                    start=item.start,
                    questionCount=item.question_count,
                    successCount=item.success_count,
                    coveredCount=item.covered_count,
                    coverage=_ratio(item.covered_count, item.success_count),
                )
                for item in rows
            ],
        )

    async def get_satisfaction(
        self, *, from_value: str | None, to_value: str | None
    ) -> StatsSatisfactionOut:
        window = resolve_time_window(from_value, to_value)
        try:
            row = await self._repository.get_satisfaction(
                from_ts=window.from_ts, to_ts=window.to_ts
            )
        except StatsStoreError:
            raise AppError(503, "UNAVAILABLE", "统计数据暂不可用") from None
        valid_votes = row.up + row.down
        return StatsSatisfactionOut(
            fromAt=window.from_ts,
            toAt=window.to_ts,
            generatedAt=datetime.now(UTC),
            up=row.up,
            down=row.down,
            unrated=row.unrated,
            validVotes=valid_votes,
            questionCount=row.question_count,
            satisfaction=_ratio(row.up, valid_votes),
        )
