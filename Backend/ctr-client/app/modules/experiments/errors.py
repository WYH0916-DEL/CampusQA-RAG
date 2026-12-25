"""实验模块领域异常、存储异常与内部控制信号（HTTP 码由 service 映射）。"""

from __future__ import annotations

from typing import Any


class ExperimentStoreError(RuntimeError):
    """实验存储读写异常（映射 503 UNAVAILABLE，不携带 SQL/DSN 细节）。"""


class ExperimentDomainError(Exception):
    """带明确 HTTP 状态码与稳定错误码的领域异常。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class ExperimentNotFoundError(ExperimentDomainError):
    def __init__(self, *, item: bool = False) -> None:
        super().__init__(
            404,
            "NOT_FOUND",
            "实验明细不存在" if item else "实验批次不存在",
        )


class SnapshotStaleError(ExperimentDomainError):
    def __init__(self, current_snapshot_id: str) -> None:
        super().__init__(
            409,
            "VERSION_CHANGED",
            "语料快照已更新，请核对最新快照标识后再提交",
            {
                "field": "snapshotId",
                "currentSnapshotId": current_snapshot_id,
                "reason": "corpus_snapshot_not_current",
            },
        )


class CorpusNotReadyError(ExperimentDomainError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "NOT_READY",
            "当前无可用已发布语料版本，不能创建在线对照批次",
            {"field": "snapshotId", "reason": "empty_published_corpus"},
        )


class ExperimentConfigUnavailableError(ExperimentDomainError):
    def __init__(self) -> None:
        super().__init__(503, "UNAVAILABLE", "配置快照尚未初始化")


class DailyBudgetExceededError(ExperimentDomainError):
    def __init__(self, limit: int, used: int, requested: int) -> None:
        super().__init__(
            429,
            "RATE_LIMITED",
            "当日实验模型调用预算已达上限，请明日再试",
            {"limit": limit, "used": used, "requested": requested},
        )


class IdempotencyConflictError(ExperimentDomainError):
    def __init__(self) -> None:
        super().__init__(409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容")


class InProgressConflictError(ExperimentDomainError):
    def __init__(self) -> None:
        super().__init__(409, "IN_PROGRESS", "相同请求正在受理，请稍后重试")


class RatingRevisionConflictError(ExperimentDomainError):
    def __init__(self, current_revision: int, item_id: int) -> None:
        super().__init__(
            409,
            "REVISION_CONFLICT",
            "评分已被更新，请刷新后重试",
            {"currentRevision": current_revision, "itemId": str(item_id)},
        )


class InvalidItemStateError(ExperimentDomainError):
    def __init__(self, item_id: int, status: str) -> None:
        super().__init__(
            409,
            "INVALID_TRANSITION",
            "仅已完成的明细可提交人工评分；失败或取消列保留原状态",
            {"itemId": str(item_id), "status": status},
        )


class UnlockPreconditionError(ExperimentDomainError):
    def __init__(self, message: str = "离线批次尚未满足双人评分与仲裁条件，不能解封") -> None:
        super().__init__(409, "INVALID_TRANSITION", message)


class IdempotentReplaySignal(Exception):
    """同事务命中已完成幂等键的内部回滚信号（携带既有 run_id）。"""

    def __init__(self, run_id: int) -> None:
        super().__init__(str(run_id))
        self.run_id = int(run_id)


class ArmExecutionFailure(Exception):
    """实验臂内部受控失败（error_code 与固定安全文案）。"""

    def __init__(self, error_code: str, *, partial_answer: str = "") -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.partial_answer = partial_answer
