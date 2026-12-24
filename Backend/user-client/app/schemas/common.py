"该服务 API 模式共用的基础模型、ID 与时间类型。"

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer
from pydantic_core import PydanticCustomError

# 对外时间统一换算为北京时间（UTC+8，无夏令时），不依赖系统 IANA 时区库。
BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def format_beijing_timestamp(value: datetime) -> str:
    """输出带偏移的 RFC 3339 北京时间字符串，例如 2026-09-01T10:01:00+08:00。

    拒绝无时区 datetime：库表列为 timestamptz，正常应传入带时区对象；把无时区
    时间静默当作北京时间或 UTC 都会在落库映射出错时偏移 8 小时，因此显式报错。
    """

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间戳必须带时区（如 UTC 或 +08:00），不接受无时区 datetime")
    return value.astimezone(BEIJING_TZ).isoformat(timespec="seconds")


Timestamp = Annotated[
    datetime,
    PlainSerializer(format_beijing_timestamp, return_type=str, when_used="json"),
    Field(description="带偏移的 RFC 3339 时间，按北京时间（+08:00）输出"),
]

MAX_BIGINT = 9223372036854775807
_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,18}$")


def _validate_id(value: str) -> str:
    if not _ID_PATTERN.fullmatch(value) or int(value) > MAX_BIGINT:
        raise PydanticCustomError(
            "id_format",
            "ID 必须是 1～{max} 的十进制正整数字符串",
            {"max": MAX_BIGINT},
        )
    return value


IdStr = Annotated[str, AfterValidator(_validate_id)]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Page[T](Schema):
    items: list[T]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100, alias="pageSize")
    total: int = Field(ge=0)


class ErrorResponse(Schema):
    code: str
    message: str
    request_id: str = Field(alias="requestId")
    details: Any | None = None
