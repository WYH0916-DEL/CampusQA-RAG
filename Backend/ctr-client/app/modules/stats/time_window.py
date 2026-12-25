"""统计时间窗解析：北京时区日界、统一左闭右开 [from_ts, to_ts) 区间。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Literal

from app.core.errors import AppError

BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")
MAX_WINDOW_DAYS = 366
DEFAULT_WINDOW_DAYS = 30


@dataclass(frozen=True, slots=True)
class TimeWindow:
    """已解析为 UTC 的左闭右开查询时间窗。"""

    from_ts: datetime
    to_ts: datetime


def _parse_instant(raw: str | None, field: str) -> tuple[datetime, bool] | None:
    """返回 (UTC 时刻, 是否纯日期)；纯日期 to 由调用方顺延次日零点。"""

    if raw is None or raw.strip() == "":
        return None
    value = raw.strip()
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
            if day.isoformat() != value:
                raise ValueError("non canonical date")
            start = datetime.combine(day, time.min, BEIJING)
            return start.astimezone(UTC), True
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise AppError(
            422, "VALIDATION_ERROR", f"{field} 必须为 YYYY-MM-DD 日期或含时区 ISO8601 时间"
        ) from None
    if parsed.tzinfo is None:
        raise AppError(422, "VALIDATION_ERROR", f"{field} 时间必须包含时区偏移")
    return parsed.astimezone(UTC), False


def resolve_time_window(
    from_value: str | None,
    to_value: str | None,
    *,
    now: datetime | None = None,
) -> TimeWindow:
    """解析并校验统计窗口；两端均缺省为近 30 个北京自然日，跨度上限 366 天。"""

    current = (now or datetime.now(UTC)).astimezone(BEIJING)
    today_start_bj = datetime.combine(current.date(), time.min, BEIJING)
    tomorrow_start_bj = today_start_bj + timedelta(days=1)

    parsed_from = _parse_instant(from_value, "from")
    parsed_to = _parse_instant(to_value, "to")

    from_ts = parsed_from[0] if parsed_from is not None else None

    if parsed_to is not None:
        to_ts = (parsed_to[0] + timedelta(days=1)) if parsed_to[1] else parsed_to[0]
    else:
        to_ts = None

    if from_ts is None and to_ts is None:
        from_ts = (today_start_bj - timedelta(days=DEFAULT_WINDOW_DAYS - 1)).astimezone(UTC)
        to_ts = tomorrow_start_bj.astimezone(UTC)
    elif from_ts is None and to_ts is not None:
        from_ts = to_ts - timedelta(days=DEFAULT_WINDOW_DAYS)
    elif to_ts is None and from_ts is not None:
        to_ts = tomorrow_start_bj.astimezone(UTC)

    assert from_ts is not None and to_ts is not None
    if from_ts >= to_ts:
        raise AppError(422, "VALIDATION_ERROR", "from 不得大于或等于 to（区间须非空且左闭右开）")
    if to_ts - from_ts > timedelta(days=MAX_WINDOW_DAYS):
        raise AppError(422, "VALIDATION_ERROR", f"统计窗口跨度不得超过 {MAX_WINDOW_DAYS} 天")
    return TimeWindow(from_ts=from_ts, to_ts=to_ts)


def parse_granularity(raw: str | None) -> Literal["day", "week"]:
    """解析趋势粒度，仅接受小写 day/week，空值默认 day。"""

    if raw is None or raw == "":
        return "day"
    if raw not in ("day", "week"):
        raise AppError(422, "VALIDATION_ERROR", "granularity 仅支持 day 或 week")
    return raw
