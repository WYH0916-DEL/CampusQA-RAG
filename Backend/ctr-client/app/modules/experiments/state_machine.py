"""批次状态归并纯函数（唯一状态公式，对应优先级表 P0～P7）。"""

from __future__ import annotations

from typing import Literal

RunStatus = Literal["queued", "running", "succeeded", "partial_failed", "failed", "cancelled"]
TERMINAL_RUN_STATUSES = frozenset({"succeeded", "partial_failed", "failed", "cancelled"})


def resolve_run_status(
    *,
    old_status: RunStatus,
    item_count: int,
    succeeded: int,
    failed: int,
    cancelled: int,
    non_terminal: int,
    cancel_requested: bool,
) -> RunStatus:
    """按已提交明细实读计数归并批次状态；批次终态只读。"""

    if min(item_count, succeeded, failed, cancelled, non_terminal) < 0:
        raise ValueError("item counts must be non-negative")
    if succeeded + failed + cancelled + non_terminal != item_count:
        raise ValueError("item status counts do not sum to item_count")

    if old_status in TERMINAL_RUN_STATUSES:
        return old_status

    if non_terminal > 0:
        if cancel_requested:
            return "running"
        if old_status == "queued" and (succeeded + failed + cancelled) == 0:
            return "queued"
        return "running"

    if item_count == 0:
        return old_status

    if succeeded == item_count:
        return "succeeded"

    if succeeded == 0 and cancelled > 0:
        return "cancelled"

    if succeeded == 0 and cancelled == 0:
        return "failed"

    return "partial_failed"
