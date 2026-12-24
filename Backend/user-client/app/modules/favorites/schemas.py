"""FR-U09 收藏请求与响应 DTO（G3-D 契约）。

最小字段对齐 04 册（id/targetType/targetId/title/available）；为支持 03 册 U03
“从收藏页定位原问题和答案”与 G1-D ISO-16 失效占位口径，补充：
- createdAt：收藏时间；
- invalidatedAt：失效时间（可用时为 null，失效时非空，与 available 严格互斥）；
- sessionId：仅可用问答收藏返回原会话 ID，供定位跳转；
- summary：可用问答收藏的回答摘要，失效时强制为 null，绝不返回已删正文。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import IdStr, Page, Schema, Timestamp

TargetType = Literal["message", "document"]


class FavoriteCreate(Schema):
    target_type: TargetType = Field(alias="targetType")
    target_id: IdStr = Field(alias="targetId")


class FavoriteItem(Schema):
    id: IdStr
    target_type: TargetType = Field(alias="targetType")
    target_id: IdStr = Field(alias="targetId")
    title: str
    available: bool
    invalidated_at: Timestamp | None = Field(alias="invalidatedAt")
    created_at: Timestamp = Field(alias="createdAt")
    session_id: IdStr | None = Field(alias="sessionId")
    summary: str | None

    @model_validator(mode="after")
    def _check_availability_invariant(self) -> FavoriteItem:
        if self.available and self.invalidated_at is not None:
            raise ValueError("可用收藏不得携带失效时间")
        if not self.available and (
            self.invalidated_at is None
            or self.summary is not None
            or self.session_id is not None
        ):
            raise ValueError("失效收藏须带失效时间，且不得返回摘要或原会话定位")
        return self


class FavoritePage(Page[FavoriteItem]):
    pass
