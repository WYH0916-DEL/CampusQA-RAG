"""热榜与推荐问题编排：仅基于启用标准问，冷启动退回热榜/预置题库。"""

from __future__ import annotations

from collections.abc import Sequence

from app.core.errors import AppError
from app.modules.questions.repository import (
    QuestionRow,
    QuestionsRepository,
    QuestionsStoreUnavailable,
)
from app.modules.questions.schemas import (
    QuestionListOut,
    RecommendationSource,
    RecommendedQuestionItem,
)

HOT_LIMIT = 10


def _unavailable_error() -> AppError:
    return AppError(503, "UNAVAILABLE", "推荐服务暂不可用，请稍后重试")


def _to_item(row: QuestionRow, source: RecommendationSource) -> RecommendedQuestionItem:
    return RecommendedQuestionItem(
        id=str(row.id),
        question=row.question,
        topic_id=str(row.topic_id),
        source=source,
    )


def _hot_source(row: QuestionRow) -> RecommendationSource:
    return "hot" if row.match_count > 0 else "preset"


class QuestionsService:
    def __init__(self, repository: QuestionsRepository) -> None:
        self._repository = repository

    async def hot(self) -> QuestionListOut:
        try:
            rows = await self._repository.list_hot_candidates(limit=HOT_LIMIT)
        except QuestionsStoreUnavailable as exc:
            raise _unavailable_error() from exc
        return QuestionListOut(items=[_to_item(row, _hot_source(row)) for row in rows])

    async def recommended(
        self, *, user_id: int, topic_id: str | None = None
    ) -> QuestionListOut:
        try:
            if topic_id is not None:
                rows = await self._repository.list_topic_candidates(
                    topic_ids=[int(topic_id)], limit=HOT_LIMIT
                )
                return QuestionListOut(items=[_to_item(row, "topic") for row in rows])

            history_topics = list(await self._repository.user_history_topics(user_id=user_id))
            if not history_topics:
                rows = await self._repository.list_hot_candidates(limit=HOT_LIMIT)
                return QuestionListOut(
                    items=[_to_item(row, _hot_source(row)) for row in rows]
                )

            selected: dict[int, RecommendedQuestionItem] = {}
            topic_rows = await self._repository.list_topic_candidates(
                topic_ids=history_topics, limit=HOT_LIMIT
            )
            for row in topic_rows:
                selected[row.id] = _to_item(row, "topic")

            if len(selected) < HOT_LIMIT:
                hot_rows: Sequence[QuestionRow] = await self._repository.list_hot_candidates(
                    limit=HOT_LIMIT
                )
                for row in hot_rows:
                    if row.id in selected:
                        continue
                    selected[row.id] = _to_item(row, _hot_source(row))
                    if len(selected) == HOT_LIMIT:
                        break
            return QuestionListOut(items=list(selected.values()))
        except QuestionsStoreUnavailable as exc:
            raise _unavailable_error() from exc
