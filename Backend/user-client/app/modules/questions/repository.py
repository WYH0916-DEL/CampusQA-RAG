"""热榜/推荐问题查询的端口、PostgreSQL 仓储与行模型。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import asyncpg
from campusqa_platform.db import normalize_database_url

from app.core.config import get_settings


class QuestionsStoreUnavailable(RuntimeError):
    """推荐/标准问存储尚未就绪或暂时不可用。"""


@dataclass(frozen=True, slots=True)
class QuestionRow:
    id: int
    question: str
    topic_id: int
    sort_order: int
    match_count: int


_RECENT_MATCHES_CTE = """
    WITH recent AS (
        SELECT q.standard_question_id AS question_id, count(*)::integer AS match_count
        FROM public.chat_messages AS q
        JOIN public.chat_sessions AS s
          ON s.id = q.session_id AND s.is_deleted = false AND s.deleted_at IS NULL
        JOIN public.chat_messages AS a
          ON a.session_id = q.session_id AND a.reply_to = q.id
         AND a.role = 'assistant' AND a.status = 'done'
         AND a.outcome IN ('answered', 'partial')
        WHERE q.role = 'user'
          AND q.standard_question_id IS NOT NULL
          AND q.created_at >= statement_timestamp() - interval '7 days'
        GROUP BY q.standard_question_id
    )
"""

AVAILABLE_STANDARD_QUESTIONS_JOIN = (
    "public.standard_questions AS sq "
    "JOIN public.topics AS t ON t.id = sq.topic_id"
)
AVAILABLE_STANDARD_QUESTIONS_WHERE = "sq.enabled = true AND t.enabled = true"

_HOT_QUERY = (
    _RECENT_MATCHES_CTE
    + f"""
    SELECT sq.id, sq.question, sq.topic_id, sq.sort_order,
           COALESCE(r.match_count, 0)::integer AS match_count
    FROM {AVAILABLE_STANDARD_QUESTIONS_JOIN}
    LEFT JOIN recent AS r ON r.question_id = sq.id
    WHERE {AVAILABLE_STANDARD_QUESTIONS_WHERE}
    ORDER BY COALESCE(r.match_count, 0) DESC, sq.sort_order ASC, sq.id ASC
    LIMIT $1
    """
)

_TOPIC_QUERY = (
    _RECENT_MATCHES_CTE
    + f"""
    SELECT sq.id, sq.question, sq.topic_id, sq.sort_order,
           COALESCE(r.match_count, 0)::integer AS match_count
    FROM {AVAILABLE_STANDARD_QUESTIONS_JOIN}
    LEFT JOIN recent AS r ON r.question_id = sq.id
    WHERE {AVAILABLE_STANDARD_QUESTIONS_WHERE}
      AND sq.topic_id = ANY($1::bigint[])
    ORDER BY array_position($1::bigint[], sq.topic_id) ASC,
             COALESCE(r.match_count, 0) DESC, sq.sort_order ASC, sq.id ASC
    LIMIT $2
    """
)

_HISTORY_TOPICS_QUERY = """
    SELECT q.topic_id
    FROM public.chat_messages AS q
    JOIN public.chat_sessions AS s
      ON s.id = q.session_id AND s.is_deleted = false AND s.deleted_at IS NULL
    JOIN public.topics AS t ON t.id = q.topic_id AND t.enabled = true
    WHERE q.role = 'user'
      AND q.topic_id IS NOT NULL
      AND s.user_id = $1
    GROUP BY q.topic_id
    ORDER BY count(*) DESC, max(q.created_at) DESC, q.topic_id ASC
"""


def _to_rows(rows: Sequence[asyncpg.Record]) -> list[QuestionRow]:
    return [
        QuestionRow(
            id=int(row["id"]),
            question=str(row["question"]),
            topic_id=int(row["topic_id"]),
            sort_order=int(row["sort_order"]),
            match_count=int(row["match_count"]),
        )
        for row in rows
    ]


class QuestionsRepository(Protocol):
    async def list_hot_candidates(self, *, limit: int) -> Sequence[QuestionRow]:
        """返回启用且主题启用的标准问，按近 7 天有效匹配次数、sort_order、id 排序。"""
        ...

    async def list_topic_candidates(
        self, *, topic_ids: Sequence[int], limit: int
    ) -> Sequence[QuestionRow]:
        """按给定主题顺序返回候选标准问。"""
        ...

    async def user_history_topics(self, *, user_id: int) -> Sequence[int]:
        """返回用户历史提问主题，按提问次数、最近提问时间、主题 ID 排序。"""
        ...


class UnavailableQuestionsRepository:
    async def list_hot_candidates(self, *, limit: int) -> Sequence[QuestionRow]:
        raise QuestionsStoreUnavailable("推荐问题存储尚未就绪")

    async def list_topic_candidates(
        self, *, topic_ids: Sequence[int], limit: int
    ) -> Sequence[QuestionRow]:
        raise QuestionsStoreUnavailable("推荐问题存储尚未就绪")

    async def user_history_topics(self, *, user_id: int) -> Sequence[int]:
        raise QuestionsStoreUnavailable("推荐问题存储尚未就绪")


class PostgresQuestionsRepository:
    """PostgreSQL 推荐问题仓储；只读取 enabled 标准问且不返回任何用户原话。"""

    def __init__(self, database_url: str) -> None:
        self._dsn = normalize_database_url(database_url)

    async def _connect(self) -> asyncpg.Connection:
        try:
            return await asyncpg.connect(
                self._dsn,
                timeout=5.0,
                command_timeout=5.0,
                server_settings={"search_path": "public, pg_temp"},
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
            raise QuestionsStoreUnavailable("推荐问题存储暂不可用") from None

    async def _fetch_question_rows(self, query: str, *args: object) -> Sequence[QuestionRow]:
        try:
            connection = await self._connect()
            try:
                rows = await connection.fetch(query, *args)
            finally:
                await connection.close()
        except QuestionsStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise QuestionsStoreUnavailable("推荐问题存储暂不可用") from None
        return _to_rows(rows)

    async def list_hot_candidates(self, *, limit: int) -> Sequence[QuestionRow]:
        return await self._fetch_question_rows(_HOT_QUERY, limit)

    async def list_topic_candidates(
        self, *, topic_ids: Sequence[int], limit: int
    ) -> Sequence[QuestionRow]:
        if not topic_ids:
            return []
        return await self._fetch_question_rows(_TOPIC_QUERY, list(topic_ids), limit)

    async def user_history_topics(self, *, user_id: int) -> Sequence[int]:
        try:
            connection = await self._connect()
            try:
                rows = await connection.fetch(_HISTORY_TOPICS_QUERY, user_id)
            finally:
                await connection.close()
        except QuestionsStoreUnavailable:
            raise
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise QuestionsStoreUnavailable("推荐问题存储暂不可用") from None
        return [int(row["topic_id"]) for row in rows]


def get_questions_repository() -> QuestionsRepository:
    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        return UnavailableQuestionsRepository()
    return PostgresQuestionsRepository(database_url)
