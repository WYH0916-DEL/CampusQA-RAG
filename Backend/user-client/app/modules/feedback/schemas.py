"""FR-U06 反馈投票 DTO。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.schemas.common import Schema


class FeedbackRequest(Schema):
    type: Literal["up", "down"] | None = Field(
        description="up 点赞、down 点踩、null 显式撤票；字段必须提交"
    )


class FeedbackResponse(Schema):
    message_id: str = Field(alias="messageId")
    type: Literal["up", "down"] | None
