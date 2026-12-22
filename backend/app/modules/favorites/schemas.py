"""收藏的请求/响应模型（FR-U09，含 AC-U09-01～04）。

对应契约：
- GET    /favorites?targetType=&page=&pageSize=   本人收藏分页列表
- POST   /favorites                               新增收藏（已存在返回原项 200）
- DELETE /favorites/{id}                          取消收藏（204，不删除原问答或文档）

约定：
- 同一用户、同一 targetType、同一 targetId 只存一条（AC-U09-01）；
- 不同类型相同编号可并存（AC-U09-02）；
- 问答收藏指向助手消息，展示时连同对应提问；原会话删除或文档停用后只保留
  失效占位，available=false 且不返回已删正文（AC-U09-03）；
- 本文件只做字段与校验，不访问数据库、不处理权限。
"""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from app.core.types import CamelModel, IdStr, ResponseModel, Timestamp

# 收藏目标类型：message 指本人已完成问答的助手消息，document 指可访问的知识文档
FavoriteTargetType = Literal["message", "document"]


class FavoriteCreate(CamelModel):
    """POST /favorites 请求体。

    targetId 为必填 ID 字符串；message 必须指向本人未删会话内已完成的助手消息，
    document 必须为当前可访问的已发布文档，否则 404（不暴露他人资源是否存在）。
    """

    model_config = ConfigDict(
        json_schema_extra={"example": {"targetType": "message", "targetId": "80"}}
    )

    targetType: FavoriteTargetType = Field(description="message 或 document")
    targetId: IdStr = Field(description="消息 ID（助手消息）或知识文档 ID")

    @field_validator("targetType", mode="before")
    @classmethod
    def _check_target_type(cls, value: object) -> object:
        if value not in ("message", "document"):
            raise PydanticCustomError("invalid_target_type", "targetType 只能取 message 或 document")
        return value

    @field_validator("targetId", mode="before")
    @classmethod
    def _check_target_id_type(cls, value: object) -> object:
        if not isinstance(value, str):
            raise PydanticCustomError("invalid_target_id", "targetId 必须是十进制字符串形式的 ID，不能传数字")
        return value


class FavoriteItem(ResponseModel):
    """收藏列表项。

    - title：message 取对应提问摘要，document 取文档标题；
    - available：目标当前是否可访问；false 表示原会话删除/文档停用等失效状态；
    - invalidatedAt：失效登记时间，有效时为 null（05 册字段，04 列表未列，
      作为可选附加字段返回，前端可忽略，已与曾谞炫确认后启用）。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "55",
                "targetType": "message",
                "targetId": "80",
                "title": "奖学金什么时候申请？",
                "available": True,
                "invalidatedAt": None,
            }
        }
    )

    id: IdStr = Field(description="收藏记录 ID，取消收藏时使用")
    targetType: FavoriteTargetType
    targetId: IdStr
    title: str = Field(description="问答取提问摘要，文档取文档标题")
    available: bool = Field(description="目标当前是否可访问；false 时只显示失效占位")
    invalidatedAt: Timestamp | None = Field(
        default=None, description="失效时间；有效时为 null"
    )


__all__ = [
    "FavoriteTargetType",
    "FavoriteCreate",
    "FavoriteItem",
]
