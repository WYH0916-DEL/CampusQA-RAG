"""用户纠错的请求/响应模型（FR-U07，含 AC-U07-01～04）。

对应契约：
- POST /messages/{id}/correction  提交纠错或补充依据（1～500 字）
- GET  /profile/corrections      本人纠错分页列表

约定：
- 提交后初始状态固定为 pending；accepted/rejected 裁决与 reply（处理说明）由
  管理端 PATCH /admin/corrections/{id} 写入（梁展榕负责），两边按纠错 ID 对齐；
- 纠错与投票独立，不直接修改知识库或原回答；
- 本文件只做字段与校验，不访问数据库、不处理权限。
"""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from app.core.types import CamelModel, IdStr, ResponseModel, Timestamp

# 纠错类型：correction 表示指出错误，supplement 表示补充依据
CorrectionKind = Literal["correction", "supplement"]

# 处理状态：初始 pending，仅管理员可转 accepted / rejected
CorrectionStatus = Literal["pending", "accepted", "rejected"]

CONTENT_MIN_LENGTH = 1
CONTENT_MAX_LENGTH = 500


class CorrectionCreate(CamelModel):
    """POST /messages/{id}/correction 请求体。

    content 去掉首尾空白后按 Unicode 码点计数，必须为 1～500 字：
    空串、纯空白、501 字都在这里拦截（AC-U07-01），错误由全局处理器转为
    422 VALIDATION_ERROR，details 中 field 为 ``content``。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"kind": "correction", "content": "示例条款已修订，请复核引用版本。"}
        }
    )

    kind: CorrectionKind = Field(description="correction 纠错，或 supplement 补充依据")
    content: str = Field(description="纠错或补充说明，去首尾空白后 1～500 字")

    @field_validator("kind", mode="before")
    @classmethod
    def _check_kind(cls, value: object) -> object:
        if value not in ("correction", "supplement"):
            raise PydanticCustomError("invalid_kind", "kind 只能取 correction 或 supplement")
        return value

    @field_validator("content")
    @classmethod
    def _normalize_content(cls, value: str) -> str:
        value = value.strip()
        if len(value) < CONTENT_MIN_LENGTH:
            raise PydanticCustomError("content_empty", "说明不能为空，也不能只包含空白字符")
        if len(value) > CONTENT_MAX_LENGTH:
            raise PydanticCustomError("content_too_long", "说明不能超过 500 字")
        return value


class CorrectionCreated(ResponseModel):
    """提交成功回执：只返回纠错 ID 与初始状态 pending。"""

    model_config = ConfigDict(json_schema_extra={"example": {"id": "76", "status": "pending"}})

    id: IdStr = Field(description="纠错记录 ID")
    status: CorrectionStatus = Field(default="pending", description="固定为 pending，待管理员审核")


class CorrectionItem(ResponseModel):
    """本人纠错列表项。

    - reply：管理端处理说明（库表 corrections.resolution），待审时为 null；
    - updatedAt：已办结取办结时间，未办结取提交时间。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "76",
                "messageId": "80",
                "status": "accepted",
                "reply": "已核对原文并修订引用版本，感谢反馈。",
                "updatedAt": "2026-09-01T10:01:00+08:00",
            }
        }
    )

    id: IdStr
    messageId: IdStr = Field(description="被纠错的助手消息 ID")
    status: CorrectionStatus
    reply: str | None = Field(default=None, description="管理员处理说明；未处理为 null")
    updatedAt: Timestamp


__all__ = [
    "CorrectionKind",
    "CorrectionStatus",
    "CONTENT_MIN_LENGTH",
    "CONTENT_MAX_LENGTH",
    "CorrectionCreate",
    "CorrectionCreated",
    "CorrectionItem",
]
