"""A07 配置管理业务服务：If-Match 解析、温度范围与异常到 HTTP 错误码映射。"""

from __future__ import annotations

import math
import re

from app.core.errors import AppError
from app.modules.rag_configs.repository import (
    ConfigStoreError,
    RagConfigRepository,
    SnapshotConflictError,
    SnapshotRecord,
)
from app.modules.rag_configs.schemas import RagConfigOut
from app.schemas.rag_config import RagConfig

_IF_MATCH_INT = re.compile(r"^[0-9]+$")
_MAX_INT32 = 2**31 - 1
# 当前 model_routes.provider 仅允许 openai-compatible，共享客户端校验温度为 0～2。
_SUPPLIER_TEMPERATURE_MIN = 0.0
_SUPPLIER_TEMPERATURE_MAX = 2.0

_DEFAULT_VALUES = RagConfig().model_dump(by_alias=True)


def parse_if_match(value: str | None) -> int:
    """解析集合级快照 If-Match：裸正整数或双引号包裹正整数，缺失/非法返回 400。"""

    if value is None or not value.strip():
        raise AppError(
            400,
            "BAD_REQUEST",
            "缺少 If-Match 请求头",
            [{"field": "If-Match", "message": '必须携带当前配置版本 versionNo，如 "3"'}],
        )
    token = value.strip()
    if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
        token = token[1:-1].strip()
    if not _IF_MATCH_INT.fullmatch(token):
        raise AppError(
            400,
            "BAD_REQUEST",
            "If-Match 必须为正整数配置版本号",
            [{"field": "If-Match", "message": "允许正整数字符串或带双引号的正整数"}],
        )
    digits = token.lstrip("0")
    if not digits or len(digits) > 10 or int(digits) > _MAX_INT32 or int(digits) < 1:
        raise AppError(400, "BAD_REQUEST", "If-Match 版本号超出有效范围")
    return int(digits)


def assert_supported_temperature(
    config: RagConfig, *, supplier_max: float = _SUPPLIER_TEMPERATURE_MAX
) -> None:
    """校验温度在当前供应商支持范围内，否则整组拒绝（422）。"""

    temp = config.temperature
    if (
        not math.isfinite(temp)
        or temp < _SUPPLIER_TEMPERATURE_MIN
        or temp > min(_SUPPLIER_TEMPERATURE_MAX, supplier_max)
    ):
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "RAG 参数校验失败",
            [{"field": "values.temperature", "message": "超出当前供应商支持的温度范围 0～2"}],
        )


def _to_out(record: SnapshotRecord) -> RagConfigOut:
    return RagConfigOut(
        version_no=record.version_no,
        values=RagConfig.model_validate(record.values),
        change_reason=record.change_reason,
        created_by=str(record.created_by) if record.created_by is not None else None,
        created_at=record.created_at,
    )


class RagConfigService:
    """A07 配置查询与整组快照保存。"""

    def __init__(self, repository: RagConfigRepository) -> None:
        self._repository = repository

    async def get_current(self) -> RagConfigOut:
        try:
            record = await self._repository.get_active_snapshot()
        except ConfigStoreError as exc:
            raise AppError(503, "UNAVAILABLE", "配置存储暂不可用，请稍后重试") from exc
        if record is None:
            raise AppError(503, "UNAVAILABLE", "配置快照尚未初始化")
        return _to_out(record)

    async def update_current(
        self,
        *,
        if_match: str | None,
        values: RagConfig,
        change_reason: str,
        actor_id: int,
        request_id: str,
    ) -> RagConfigOut:
        expected_version = parse_if_match(if_match)
        assert_supported_temperature(values)
        is_default_values = values.model_dump(by_alias=True) == _DEFAULT_VALUES
        try:
            saved = await self._repository.save_snapshot(
                expected_version_no=expected_version,
                config=values,
                change_reason=change_reason,
                actor_id=actor_id,
                request_id=request_id,
                is_default_values=is_default_values,
            )
        except SnapshotConflictError as exc:
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "配置已被其他管理员更新，请刷新后比较再提交",
                [{"field": "If-Match", "message": f"当前生效配置版本为 {exc.current_version_no}"}],
            ) from exc
        except ConfigStoreError as exc:
            raise AppError(503, "UNAVAILABLE", "配置存储暂不可用，请稍后重试") from exc
        return _to_out(saved)
