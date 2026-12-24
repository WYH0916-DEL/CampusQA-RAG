"""G1-D 用户纠错的请求/响应模型（FR-U07，AC-U07-01～04）。

对应契约（04 册）：
- POST /messages/{id}/correction  提交纠错或补充依据（kind + content 1～500 字）
- GET  /profile/corrections      本人纠错分页列表

冻结口径：
- kind 只能取 correction（指出错误）或 supplement（补充依据）；
- content 去首尾空白后按 Unicode 码点计 1～500 字，空串、纯空白与 501 字在模型层拦截；
- 提交回执只返回 id 与初始状态 pending；accepted/rejected 与 reply 由管理端裁决写入；
- reply 对应库表 corrections.resolution（待审为 null）；updatedAt 已办结取办结时间、
  未办结取提交时间；纠错不直接修改知识库或原回答。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.schemas.common import IdStr, Page, Schema, Timestamp

CorrectionKind = Literal["correction", "supplement"]
CorrectionStatus = Literal["pending", "accepted", "rejected"]

CONTENT_MIN_LENGTH = 1
CONTENT_MAX_LENGTH = 500


class CorrectionCreate(Schema):
    """POST /messages/{id}/correction 请求体。"""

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
        normalized = value.strip()
        if len(normalized) < CONTENT_MIN_LENGTH:
            raise PydanticCustomError("content_empty", "说明不能为空，也不能只包含空白字符")
        if len(normalized) > CONTENT_MAX_LENGTH:
            raise PydanticCustomError("content_too_long", "说明不能超过 500 字")
        return normalized


class CorrectionCreated(Schema):
    """提交成功回执：纠错 ID 与初始状态 pending。"""

    id: IdStr = Field(description="纠错记录 ID")
    status: Literal["pending"] = Field(
        default="pending", description="固定为 pending，待管理员审核"
    )


class CorrectionItem(Schema):
    """本人纠错列表项。"""

    id: IdStr
    message_id: IdStr = Field(alias="messageId", description="被纠错的助手消息 ID")
    status: CorrectionStatus
    reply: str | None = Field(default=None, description="管理员处理说明；未处理为 null")
    updated_at: Timestamp = Field(alias="updatedAt")


class CorrectionPage(Page[CorrectionItem]):
    pass


__all__ = [
    "CONTENT_MAX_LENGTH",
    "CONTENT_MIN_LENGTH",
    "CorrectionCreate",
    "CorrectionCreated",
    "CorrectionItem",
    "CorrectionKind",
    "CorrectionPage",
    "CorrectionStatus",
]
