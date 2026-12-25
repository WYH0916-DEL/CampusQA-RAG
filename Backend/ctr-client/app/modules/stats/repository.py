"""FR-A09 统计 SQL 仓储：单语句 MVCC 一致性聚合，运行角色 campusqa_app 最小权限。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession


class StatsStoreError(RuntimeError):
    """统计存储读取失败或返回结构异常（映射 503，不外泄内部错误文本）。"""


@dataclass(frozen=True, slots=True)
class OverviewStatsRow:
    question_count: int
    active_users: int
    success_count: int
    covered_count: int
    refused_count: int
    error_count: int
    cancelled_count: int
    streaming_count: int
    avg_latency_ms: int | None
    topics: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class TrendBucketRow:
    start: str
    question_count: int
    success_count: int
    covered_count: int


@dataclass(frozen=True, slots=True)
class SatisfactionStatsRow:
    up: int
    down: int
    unrated: int
    question_count: int


class StatsRepository(Protocol):
    """运行统计仓储端口。"""

    async def get_overview(self, *, from_ts: datetime, to_ts: datetime) -> OverviewStatsRow:
        """读取窗口内总览指标与主题分布。"""
        ...

    async def get_trends(
        self, *, from_ts: datetime, to_ts: datetime, granularity: str
    ) -> list[TrendBucketRow]:
        """按日历脊柱返回 day/week 趋势桶。"""
        ...

    async def get_satisfaction(self, *, from_ts: datetime, to_ts: datetime) -> SatisfactionStatsRow:
        """读取窗口内赞/踩/未评最新票计数。"""
        ...


_ROUNDS_CTE = """
    rounds AS (
        SELECT a.id AS assistant_id, s.user_id, q.topic_id, a.status, a.outcome, a.latency_ms
        FROM public.chat_messages AS a
        JOIN public.chat_messages AS q
          ON q.id = a.reply_to AND q.session_id = a.session_id AND q.role = 'user'
        JOIN public.chat_sessions AS s
          ON s.id = a.session_id AND s.is_deleted = false
        WHERE a.role = 'assistant'
          AND q.created_at >= CAST(:from_ts AS timestamptz)
          AND q.created_at <  CAST(:to_ts AS timestamptz)
    )
"""

_COUNTS_SELECT = """
        COUNT(*) AS question_count,
        COUNT(DISTINCT r.user_id) AS active_users,
        COUNT(*) FILTER (WHERE r.status = 'done') AS success_count,
        COUNT(*) FILTER (
            WHERE r.status = 'done' AND r.outcome IN ('answered', 'partial')
              AND EXISTS (
                  SELECT 1 FROM public.message_citations AS mc
                  WHERE mc.message_id = r.assistant_id
              )
        ) AS covered_count,
        COUNT(*) FILTER (WHERE r.status = 'done' AND r.outcome = 'refused') AS refused_count,
        COUNT(*) FILTER (WHERE r.status = 'error') AS error_count,
        COUNT(*) FILTER (WHERE r.status = 'cancelled') AS cancelled_count,
        COUNT(*) FILTER (WHERE r.status = 'streaming') AS streaming_count,
        AVG(r.latency_ms) FILTER (WHERE r.status = 'done' AND r.latency_ms IS NOT NULL)
            AS avg_latency_ms
"""

OVERVIEW_SQL = f"""
    WITH {_ROUNDS_CTE},
    topic_agg AS (
        SELECT r.topic_id AS topic_id, t.name AS topic_name, COUNT(*) AS topic_count
        FROM rounds AS r
        LEFT JOIN public.topics AS t ON t.id = r.topic_id
        GROUP BY r.topic_id, t.name
    )
    SELECT {_COUNTS_SELECT},
           CAST(
               COALESCE(
                   (
                       SELECT jsonb_agg(
                           jsonb_build_object(
                               'topicId', ta.topic_id,
                               'topicName', ta.topic_name,
                               'count', ta.topic_count
                           )
                           ORDER BY ta.topic_count DESC, ta.topic_id ASC NULLS LAST
                       )
                       FROM topic_agg AS ta
                   ),
                   '[]'::jsonb
               )
               AS text
           ) AS topic_counts
    FROM rounds AS r
"""

_SATISFACTION_SQL = f"""
    WITH {_ROUNDS_CTE},
    votes AS (
        SELECT f.type AS vote_type
        FROM rounds AS r
        LEFT JOIN public.feedbacks AS f
          ON f.message_id = r.assistant_id AND f.user_id = r.user_id
    )
    SELECT COUNT(*) FILTER (WHERE vote_type = 'up') AS up,
           COUNT(*) FILTER (WHERE vote_type = 'down') AS down,
           COUNT(*) FILTER (WHERE vote_type IS NULL) AS unrated,
           COUNT(*) AS question_count
    FROM votes
"""

_TRENDS_TEMPLATES: dict[str, tuple[str, str, str]] = {
    "day": (
        "CAST(date_trunc('day', q.created_at AT TIME ZONE 'Asia/Shanghai') AS date)",
        "CAST(params.from_ts AT TIME ZONE 'Asia/Shanghai' AS date)",
        "interval '1 day'",
    ),
    "week": (
        "CAST(date_trunc('week', q.created_at AT TIME ZONE 'Asia/Shanghai') AS date)",
        "CAST(date_trunc('week', params.from_ts AT TIME ZONE 'Asia/Shanghai') AS date)",
        "interval '7 days'",
    ),
}

_TRENDS_SQL_BODY = """
    WITH params AS (
        SELECT CAST(:from_ts AS timestamptz) AS from_ts,
               CAST(:to_ts AS timestamptz) AS to_ts
    ),
    spine AS (
        SELECT CAST(gs AS date) AS bucket_start
        FROM params,
             generate_series(
                 {spine_start},
                 CAST(
                     (params.to_ts - interval '1 microsecond') AT TIME ZONE 'Asia/Shanghai'
                     AS date
                 ),
                 {spine_step}
             ) AS gs
    ),
    rounds AS (
        SELECT a.id AS assistant_id, {bucket_expr} AS bucket_start, a.status, a.outcome
        FROM public.chat_messages AS a
        JOIN public.chat_messages AS q
          ON q.id = a.reply_to AND q.session_id = a.session_id AND q.role = 'user'
        JOIN public.chat_sessions AS s
          ON s.id = a.session_id AND s.is_deleted = false
        WHERE a.role = 'assistant'
          AND q.created_at >= (SELECT from_ts FROM params)
          AND q.created_at <  (SELECT to_ts FROM params)
    ),
    agg AS (
        SELECT r.bucket_start,
               COUNT(*) AS question_count,
               COUNT(*) FILTER (WHERE status = 'done') AS success_count,
               COUNT(*) FILTER (
                   WHERE status = 'done' AND outcome IN ('answered', 'partial')
                     AND EXISTS (
                         SELECT 1 FROM public.message_citations AS mc
                         WHERE mc.message_id = r.assistant_id
                     )
               ) AS covered_count
        FROM rounds AS r
        GROUP BY r.bucket_start
    )
    SELECT to_char(s.bucket_start, 'YYYY-MM-DD') AS start,
           COALESCE(a.question_count, 0) AS question_count,
           COALESCE(a.success_count, 0) AS success_count,
           COALESCE(a.covered_count, 0) AS covered_count
    FROM spine AS s
    LEFT JOIN agg AS a ON a.bucket_start = s.bucket_start
    ORDER BY s.bucket_start ASC
"""


def _parse_topics(raw: Any) -> list[dict[str, Any]]:
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, list):
        raise StatsStoreError("unexpected topic distribution shape")
    result: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            raise StatsStoreError("unexpected topic item shape")
        raw_id = item.get("topicId")
        topic_id = (
            str(int(raw_id)) if isinstance(raw_id, int) and not isinstance(raw_id, bool) else None
        )
        raw_name = item.get("topicName")
        topic_name = str(raw_name) if isinstance(raw_name, str) and raw_name.strip() else None
        result.append({"topic_id": topic_id, "topic_name": topic_name, "count": int(item["count"])})
    return result


class PostgresStatsRepository:
    """基于 SQLAlchemy AsyncSession 的真实 PostgreSQL 统计仓储。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_overview(self, *, from_ts: datetime, to_ts: datetime) -> OverviewStatsRow:
        try:
            async with self._session.begin():
                result = await self._session.execute(
                    text(OVERVIEW_SQL), {"from_ts": from_ts, "to_ts": to_ts}
                )
                row = result.mappings().one()
            return OverviewStatsRow(
                question_count=int(row["question_count"]),
                active_users=int(row["active_users"]),
                success_count=int(row["success_count"]),
                covered_count=int(row["covered_count"]),
                refused_count=int(row["refused_count"]),
                error_count=int(row["error_count"]),
                cancelled_count=int(row["cancelled_count"]),
                streaming_count=int(row["streaming_count"]),
                avg_latency_ms=(
                    int(round(float(row["avg_latency_ms"])))
                    if row["avg_latency_ms"] is not None
                    else None
                ),
                topics=_parse_topics(row["topic_counts"]),
            )
        except StatsStoreError:
            raise
        except (SQLAlchemyError, OSError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise StatsStoreError("read stats overview failed") from exc

    async def get_trends(
        self, *, from_ts: datetime, to_ts: datetime, granularity: str
    ) -> list[TrendBucketRow]:
        template = _TRENDS_TEMPLATES.get(granularity)
        if template is None:
            raise StatsStoreError("unsupported granularity")
        bucket_expr, spine_start, spine_step = template
        sql = _TRENDS_SQL_BODY.format(
            bucket_expr=bucket_expr, spine_start=spine_start, spine_step=spine_step
        )
        try:
            async with self._session.begin():
                result = await self._session.execute(
                    text(sql), {"from_ts": from_ts, "to_ts": to_ts}
                )
                rows = result.mappings().all()
            return [
                TrendBucketRow(
                    start=str(row["start"]),
                    question_count=int(row["question_count"]),
                    success_count=int(row["success_count"]),
                    covered_count=int(row["covered_count"]),
                )
                for row in rows
            ]
        except (SQLAlchemyError, OSError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise StatsStoreError("read stats trends failed") from exc

    async def get_satisfaction(self, *, from_ts: datetime, to_ts: datetime) -> SatisfactionStatsRow:
        try:
            async with self._session.begin():
                result = await self._session.execute(
                    text(_SATISFACTION_SQL), {"from_ts": from_ts, "to_ts": to_ts}
                )
                row = result.mappings().one()
            return SatisfactionStatsRow(
                up=int(row["up"]),
                down=int(row["down"]),
                unrated=int(row["unrated"]),
                question_count=int(row["question_count"]),
            )
        except (SQLAlchemyError, OSError, TimeoutError, ValueError, KeyError, TypeError) as exc:
            raise StatsStoreError("read stats satisfaction failed") from exc
