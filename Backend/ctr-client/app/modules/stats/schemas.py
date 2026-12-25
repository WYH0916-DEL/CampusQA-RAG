"""FR-A09 统计接口响应 DTO（camelCase 契约，比率统一 0～1 或 null）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import Schema


class TopicCountOut(Schema):
    topic_id: str | None = Field(alias="topicId")
    topic_name: str | None = Field(alias="topicName")
    count: int = Field(ge=0)


class StatsOverviewOut(Schema):
    from_at: datetime = Field(alias="fromAt")
    to_at: datetime = Field(alias="toAt")
    generated_at: datetime = Field(alias="generatedAt")
    question_count: int = Field(ge=0, alias="questionCount")
    active_users: int = Field(ge=0, alias="activeUsers")
    success_count: int = Field(ge=0, alias="successCount")
    covered_count: int = Field(ge=0, alias="coveredCount")
    coverage: float | None = Field(default=None, ge=0, le=1)
    refused_count: int = Field(ge=0, alias="refusedCount")
    refusal_rate: float | None = Field(default=None, ge=0, le=1, alias="refusalRate")
    error_count: int = Field(ge=0, alias="errorCount")
    cancelled_count: int = Field(ge=0, alias="cancelledCount")
    streaming_count: int = Field(ge=0, alias="streamingCount")
    avg_latency_ms: int | None = Field(default=None, ge=0, alias="avgLatencyMs")
    topic_counts: list[TopicCountOut] = Field(alias="topicCounts")


class StatsTrendItemOut(Schema):
    start: str
    question_count: int = Field(ge=0, alias="questionCount")
    success_count: int = Field(ge=0, alias="successCount")
    covered_count: int = Field(ge=0, alias="coveredCount")
    coverage: float | None = Field(default=None, ge=0, le=1)


class StatsTrendsOut(Schema):
    granularity: Literal["day", "week"]
    from_at: datetime = Field(alias="fromAt")
    to_at: datetime = Field(alias="toAt")
    generated_at: datetime = Field(alias="generatedAt")
    items: list[StatsTrendItemOut]


class StatsSatisfactionOut(Schema):
    from_at: datetime = Field(alias="fromAt")
    to_at: datetime = Field(alias="toAt")
    generated_at: datetime = Field(alias="generatedAt")
    up: int = Field(ge=0)
    down: int = Field(ge=0)
    unrated: int = Field(ge=0)
    valid_votes: int = Field(ge=0, alias="validVotes")
    question_count: int = Field(ge=0, alias="questionCount")
    satisfaction: float | None = Field(default=None, ge=0, le=1)
