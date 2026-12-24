"""推荐问题接口 DTO（04 契约：items[].id/question/topicId/source）。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.schemas.common import IdStr, Schema

RecommendationSource = Literal["hot", "topic", "preset"]


class RecommendedQuestionItem(Schema):
    id: IdStr
    question: str
    topic_id: IdStr = Field(alias="topicId")
    source: RecommendationSource


class QuestionListOut(Schema):
    items: list[RecommendedQuestionItem]


__all__ = ["QuestionListOut", "RecommendationSource", "RecommendedQuestionItem"]
