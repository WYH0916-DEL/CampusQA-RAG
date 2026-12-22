"""公共 DTO 底座：camelCase 命名、严格请求体、字符串 ID、北京时间与分页。

依据《04 前后端接口契约》v3.0「调用约定与数据类型」：
- JSON 字段一律 camelCase，POST/PATCH 请求体拒绝未知字段；
- ID 为十进制正整数字符串，最大 9223372036854775807，禁止当数字处理；
- 时间 T 为带偏移的 RFC 3339，统一按北京时间（+08:00）输出；
- 分页结果统一为 ``{items, page, pageSize, total}``，page 从 1 起，
  pageSize 默认 20、范围 1～100。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Generic, TypeVar

from fastapi import Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer
from pydantic.alias_generators import to_camel

# ---------------------------------------------------------------------------
# 时区：所有对外时间统一换算到北京时间输出
# ---------------------------------------------------------------------------

BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def _format_timestamp(value: datetime) -> str:
    """输出带偏移的 RFC 3339 字符串，例如 ``2026-09-01T10:01:00+08:00``。

    - 带时区的 datetime 换算到 +08:00；
    - 无时区的 datetime 按北京时间解释（数据库 timestamptz 正常应返回带时区值）。
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=BEIJING_TZ)
    return value.astimezone(BEIJING_TZ).isoformat(timespec="seconds")


Timestamp = Annotated[
    datetime,
    PlainSerializer(_format_timestamp, return_type=str, when_used="json"),
    Field(description="带偏移的 RFC 3339 时间，按北京时间输出，如 2026-09-01T10:01:00+08:00"),
]


# ---------------------------------------------------------------------------
# ID：十进制正整数字符串
# ---------------------------------------------------------------------------

MAX_ID = 9223372036854775807  # bigint 上限，契约明确的最大 ID
ID_PATTERN = r"^[1-9][0-9]{0,18}$"


def _check_id_range(value: str) -> str:
    if int(value) > MAX_ID:
        raise ValueError(f"ID 不能超过 {MAX_ID}")
    return value


IdStr = Annotated[
    str,
    Field(pattern=ID_PATTERN, description="十进制正整数字符串，最大 9223372036854775807"),
    AfterValidator(_check_id_range),
]


# ---------------------------------------------------------------------------
# 模型基类
# ---------------------------------------------------------------------------

class CamelModel(BaseModel):
    """请求模型基类：camelCase 别名、拒绝未知字段、按别名序列化。

    - 输入可用 camelCase 字段（对外契约），也可用 snake_case 属性名（Python 内部）；
    - ``extra="forbid"``：请求体出现契约外字段直接 422，防止伪造 userId/role 等；
    - 模块内只放 DTO 与校验，不放数据库字段映射、不访问数据库。
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        serialize_by_alias=True,
        str_strip_whitespace=False,  # 去空白由各字段校验器显式处理，避免影响计数口径
    )


class ResponseModel(CamelModel):
    """响应模型基类：允许 ORM/字典多出字段（客户端可忽略），支持从对象属性读取。"""

    model_config = ConfigDict(extra="ignore", from_attributes=True)


# ---------------------------------------------------------------------------
# 分页
# ---------------------------------------------------------------------------

T = TypeVar("T")


class Page(ResponseModel, Generic[T]):
    """统一分页响应体；total 为权限过滤后的总数，越页返回空数组。"""

    items: list[T]
    page: int
    pageSize: int
    total: int


@dataclass(frozen=True)
class PageParams:
    page: int
    page_size: int


def pagination(
    page: Annotated[int, Query(ge=1, description="页码，从 1 起")] = 1,
    page_size: Annotated[
        int, Query(alias="pageSize", ge=1, le=100, description="每页条数，1～100，默认 20")
    ] = 20,
) -> PageParams:
    """FastAPI 依赖：校验 page / pageSize 并打包给路由。"""
    return PageParams(page=page, page_size=page_size)


def page_of(items: list[Any], params: PageParams, total: int) -> dict[str, Any]:
    """组装分页响应字典（配合 ``Page[T]`` 使用，统一把 snake 参数转成 camel 键）。"""
    return {
        "items": items,
        "page": params.page,
        "pageSize": params.page_size,
        "total": total,
    }


__all__ = [
    "BEIJING_TZ",
    "MAX_ID",
    "ID_PATTERN",
    "Timestamp",
    "IdStr",
    "CamelModel",
    "ResponseModel",
    "Page",
    "PageParams",
    "pagination",
    "page_of",
]
