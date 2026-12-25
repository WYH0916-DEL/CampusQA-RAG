"""API-072/073/074 统计接口纯单测：时间窗、分子分母口径、权限与错误映射（无数据库）。"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import DatabaseUnavailable
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_db_session
from app.main import create_app
from app.modules.stats.repository import (
    OverviewStatsRow,
    SatisfactionStatsRow,
    StatsStoreError,
    TrendBucketRow,
)
from app.modules.stats.router import get_stats_service
from app.modules.stats.service import StatsService
from app.modules.stats.time_window import parse_granularity, resolve_time_window

ADMIN_ID = 880001
PLAIN_ID = 880002


def _token(user_id: int, role: str) -> str:
    now = datetime.now(UTC).replace(microsecond=0)
    user = User(id=user_id, username=f"u{user_id}", role=role, nickname="测试用户")
    return encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=get_settings().jwt_secret.get_secret_value(),
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class FakeStatsRepo:
    def __init__(self, *, fail: bool = False, empty_success: bool = False) -> None:
        self.fail = fail
        self.empty_success = empty_success
        self.overview_calls: list[dict[str, datetime]] = []
        self.trend_calls: list[tuple[datetime, datetime, str]] = []
        self.sat_calls = 0

    async def get_overview(self, *, from_ts: datetime, to_ts: datetime) -> OverviewStatsRow:
        self.overview_calls.append({"from_ts": from_ts, "to_ts": to_ts})
        if self.fail:
            raise StatsStoreError("password=super-secret-canary dsn leak")
        if self.empty_success:
            return OverviewStatsRow(
                question_count=3,
                active_users=2,
                success_count=0,
                covered_count=0,
                refused_count=0,
                error_count=2,
                cancelled_count=1,
                streaming_count=0,
                avg_latency_ms=None,
                topics=[],
            )
        return OverviewStatsRow(
            question_count=15,
            active_users=4,
            success_count=10,
            covered_count=6,
            refused_count=2,
            error_count=3,
            cancelled_count=2,
            streaming_count=0,
            avg_latency_ms=1250,
            topics=[
                {"topic_id": None, "topic_name": None, "count": 2},
                {"topic_id": "9", "topic_name": "奖助贷", "count": 7},
                {"topic_id": "3", "topic_name": "教务学籍", "count": 6},
            ],
        )

    async def get_trends(
        self, *, from_ts: datetime, to_ts: datetime, granularity: str
    ) -> list[TrendBucketRow]:
        self.trend_calls.append((from_ts, to_ts, granularity))
        if self.fail:
            raise StatsStoreError("boom")
        return [
            TrendBucketRow(
                start="2026-12-21", question_count=10, success_count=10, covered_count=6
            ),
            TrendBucketRow(start="2026-12-22", question_count=0, success_count=0, covered_count=0),
        ]

    async def get_satisfaction(self, *, from_ts: datetime, to_ts: datetime) -> SatisfactionStatsRow:
        self.sat_calls += 1
        if self.fail:
            raise StatsStoreError("boom")
        return SatisfactionStatsRow(up=2, down=1, unrated=5, question_count=8)


@pytest.fixture
def env_setup(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_client(repo: Any, *, role: str = "admin") -> tuple[TestClient, Any]:
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)
    admin = role == "admin"
    store.resolve.side_effect = lambda uid, _jti: User(
        id=int(uid),
        username=f"u{uid}",
        role="admin" if int(uid) == ADMIN_ID and admin else "user",
        nickname="测试",
    )
    test_app.state.auth_store = store
    service = repo if isinstance(repo, StatsService) else StatsService(repo)
    test_app.dependency_overrides[get_stats_service] = lambda: service
    token = _token(ADMIN_ID if admin else PLAIN_ID, "admin" if admin else "user")
    client = TestClient(test_app, headers=_headers(token))
    return client, token


def test_time_window_pure_dates_left_closed_right_open() -> None:
    window = resolve_time_window("2026-12-19", "2026-12-25")
    assert window.from_ts == datetime(2026, 12, 18, 16, 0, tzinfo=UTC)
    assert window.to_ts == datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
    assert (window.to_ts - window.from_ts) == timedelta(days=7)


def test_time_window_datetime_timezone_and_boundaries() -> None:
    window = resolve_time_window("2026-12-19T08:00:00+08:00", "2026-12-20T00:00:00Z")
    assert window.from_ts == datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
    assert window.to_ts == datetime(2026, 12, 20, 0, 0, tzinfo=UTC)

    # 跨度上限 366 天为闭区间（含恰好 366 天），367 天才拒绝。
    exact_366 = resolve_time_window("2026-01-01T00:00:00Z", "2027-01-02T00:00:00Z")
    assert exact_366.to_ts - exact_366.from_ts == timedelta(days=366)
    with pytest.raises(AppError) as exc_info:
        resolve_time_window("2026-01-01T00:00:00Z", "2027-01-03T00:00:00Z")
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize(
    "from_value,to_value",
    [
        ("2026-02-30", "2026-03-01"),
        ("2026-12-25T00:00:00", "2026-12-26T00:00:00Z"),
        ("2026-12-25T00:00:00Z", "2026-12-25T00:00:00Z"),
        ("2026-12-26", "2026-12-25"),
        ("not-a-date", None),
        ("2026-12-25T00:00:00+08:00", "2099-01-01"),
    ],
)
def test_time_window_invalid_inputs_422(from_value: str | None, to_value: str | None) -> None:
    with pytest.raises(AppError) as exc_info:
        resolve_time_window(from_value, to_value)
    assert exc_info.value.status_code == 422


def test_time_window_defaults_and_granularity(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone(timedelta(hours=8)))
    default_w = resolve_time_window(None, None, now=fixed_now)
    assert default_w.from_ts == datetime(2026, 11, 25, 16, 0, tzinfo=UTC)
    assert default_w.to_ts == datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
    assert (default_w.to_ts - default_w.from_ts) == timedelta(days=30)

    only_from = resolve_time_window("2026-12-01", None, now=fixed_now)
    assert only_from.to_ts == datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
    only_to = resolve_time_window(None, "2026-12-10", now=fixed_now)
    assert only_to.to_ts - only_to.from_ts == timedelta(days=30)

    assert parse_granularity(None) == "day"
    assert parse_granularity("") == "day"
    assert parse_granularity("week") == "week"
    for bad in ("month", "Day", "WEEK"):
        with pytest.raises(AppError) as exc_info:
            parse_granularity(bad)
        assert exc_info.value.status_code == 422


def test_overview_contract_ratio_and_topics(env_setup: None) -> None:
    repo = FakeStatsRepo()
    client, _ = _make_client(repo)
    with client:
        resp = client.get("/api/v1/admin/stats/overview?from=2026-12-19&to=2026-12-25")
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["questionCount"] == 15
    assert body["activeUsers"] == 4
    assert body["successCount"] == 10
    assert body["coveredCount"] == 6
    assert body["coverage"] == pytest.approx(0.6)
    assert body["refusedCount"] == 2
    assert body["refusalRate"] == pytest.approx(0.2)
    assert body["errorCount"] == 3 and body["cancelledCount"] == 2
    assert body["avgLatencyMs"] == 1250
    assert body["topicCounts"] == [
        {"topicId": "9", "topicName": "奖助贷", "count": 7},
        {"topicId": "3", "topicName": "教务学籍", "count": 6},
        {"topicId": None, "topicName": None, "count": 2},
    ]
    assert body["fromAt"].startswith("2026-12-18T16:00:00")
    assert body["toAt"].startswith("2026-12-25T16:00:00")


def test_overview_zero_denominator_returns_null(env_setup: None) -> None:
    client, _ = _make_client(FakeStatsRepo(empty_success=True))
    with client:
        resp = client.get("/api/v1/admin/stats/overview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["coverage"] is None
    assert body["refusalRate"] is None
    assert body["avgLatencyMs"] is None
    assert body["errorCount"] == 2 and body["cancelledCount"] == 1


def test_trends_granularity_and_null_bucket_coverage(env_setup: None) -> None:
    repo = FakeStatsRepo()
    client, _ = _make_client(repo)
    with client:
        default_resp = client.get("/api/v1/admin/stats/trends")
        week_resp = client.get(
            "/api/v1/admin/stats/trends?from=2026-12-19&to=2026-12-25&granularity=week"
        )
        bad_resp = client.get("/api/v1/admin/stats/trends?granularity=month")
        dup_resp = client.get("/api/v1/admin/stats/trends?from=2026-01-01&from=2026-01-02")
        unknown_resp = client.get("/api/v1/admin/stats/overview?foo=1")
    assert default_resp.status_code == 200
    assert default_resp.json()["granularity"] == "day"
    items = default_resp.json()["items"]
    assert items[0]["coverage"] == pytest.approx(0.6)
    assert items[1]["questionCount"] == 0 and items[1]["coverage"] is None
    assert repo.trend_calls[0][2] == "day"
    assert week_resp.status_code == 200 and week_resp.json()["granularity"] == "week"
    assert repo.trend_calls[1][2] == "week"
    assert bad_resp.status_code == 422 and bad_resp.json()["code"] == "VALIDATION_ERROR"
    assert dup_resp.status_code == 422
    assert unknown_resp.status_code == 422


def test_satisfaction_contract_and_zero_votes(env_setup: None) -> None:
    client, _ = _make_client(FakeStatsRepo())
    with client:
        resp = client.get("/api/v1/admin/stats/satisfaction")
    assert resp.status_code == 200
    body = resp.json()
    assert body["up"] == 2 and body["down"] == 1 and body["unrated"] == 5
    assert body["validVotes"] == 3 and body["questionCount"] == 8
    assert body["satisfaction"] == pytest.approx(2 / 3)

    class _ZeroRepo(FakeStatsRepo):
        async def get_satisfaction(
            self, *, from_ts: datetime, to_ts: datetime
        ) -> SatisfactionStatsRow:
            return SatisfactionStatsRow(up=0, down=0, unrated=4, question_count=4)

    zero_client, _ = _make_client(_ZeroRepo())
    with zero_client:
        zero_resp = zero_client.get("/api/v1/admin/stats/satisfaction")
    assert zero_resp.status_code == 200
    assert zero_resp.json()["satisfaction"] is None
    assert zero_resp.json()["unrated"] == 4


def test_auth_and_storage_error_matrix(env_setup: None) -> None:
    repo = FakeStatsRepo(fail=True)
    client, _ = _make_client(repo)
    with client:
        no_auth = TestClient(client.app).get("/api/v1/admin/stats/overview")
        plain_client, _ = _make_client(FakeStatsRepo(), role="user")
        plain_resp = plain_client.get("/api/v1/admin/stats/overview")
        fail_resp = client.get("/api/v1/admin/stats/overview")
    assert no_auth.status_code == 401 and no_auth.json()["code"] == "AUTH_EXPIRED"
    assert plain_resp.status_code == 403 and plain_resp.json()["code"] == "FORBIDDEN"
    assert fail_resp.status_code == 503 and fail_resp.json()["code"] == "UNAVAILABLE"
    assert "super-secret-canary" not in fail_resp.text


def test_database_unavailable_dependency_maps_503(env_setup: None) -> None:
    test_app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = User(id=ADMIN_ID, username="a", role="admin", nickname="管")
    test_app.state.auth_store = store

    async def _fail_session() -> Any:
        raise DatabaseUnavailable("no dsn")
        yield

    test_app.dependency_overrides[get_db_session] = _fail_session
    with TestClient(test_app) as client:
        token = _token(ADMIN_ID, "admin")
        resp = client.get("/api/v1/admin/stats/overview", headers=_headers(token))
    assert resp.status_code == 503 and resp.json()["code"] == "UNAVAILABLE"


def test_openapi_operations_and_unique_ids(env_setup: None) -> None:
    app = create_app()
    spec = app.openapi()
    ops = [
        op
        for item in spec["paths"].values()
        for method, op in item.items()
        if method in {"get", "post", "put", "patch", "delete"}
    ]
    assert len(ops) == 53
    assert len({op["operationId"] for op in ops}) == 53
    expected = {
        "/api/v1/admin/stats/overview": "api_api_072_get_stats_overview",
        "/api/v1/admin/stats/trends": "api_api_073_get_stats_trends",
        "/api/v1/admin/stats/satisfaction": "api_api_074_get_stats_satisfaction",
        "/api/v1/admin/qa-records/{messageId}/trace": "api_api_052_get_qa_trace",
    }
    for path, op_id in expected.items():
        operation = spec["paths"][path]["get"]
        assert operation["operationId"] == op_id
        assert "200" in operation["responses"]
        assert "401" in operation["responses"]
        assert "403" in operation["responses"]
