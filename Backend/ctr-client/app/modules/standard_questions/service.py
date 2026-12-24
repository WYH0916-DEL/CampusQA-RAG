"""标准问题管理服务：规范化、主题校验、If-Match 乐观锁与 POST 幂等回放。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from campusqa_platform.db import DatabaseUnavailable, normalize_database_url
from campusqa_platform.questions import normalize_question_key

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents.idempotency import run_idempotent
from app.modules.standard_questions.schemas import (
    StandardQuestionCreate,
    StandardQuestionOut,
    StandardQuestionPage,
    StandardQuestionPatch,
)

_MAX_INT32 = 2**31 - 1


@asynccontextmanager
async def _db(*, timeout: float = 15.0) -> AsyncIterator[asyncpg.Connection]:
    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        raise DatabaseUnavailable("Standard question database unavailable")
    try:
        connection = await asyncpg.connect(
            normalize_database_url(database_url),
            timeout=5.0,
            command_timeout=timeout,
            server_settings={"search_path": "public, pg_temp"},
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
        raise DatabaseUnavailable("Standard question database unavailable") from None
    try:
        yield connection
    except asyncpg.exceptions.UniqueViolationError:
        raise AppError(409, "CONFLICT", "相同规范化问法的标准问题已存在") from None
    except (
        asyncpg.exceptions.ForeignKeyViolationError,
        asyncpg.exceptions.CheckViolationError,
        asyncpg.exceptions.NotNullViolationError,
        asyncpg.exceptions.StringDataRightTruncationError,
    ):
        raise AppError(422, "VALIDATION_ERROR", "提交的数据不满足约束") from None
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
        raise DatabaseUnavailable("Standard question database unavailable") from None
    finally:
        await connection.close()


def parse_question_id(value: str) -> int:
    """解析路径 ID；非正整数返回 422。"""

    if (
        len(value) > 19
        or not value.isascii()
        or not value.isdigit()
        or value.startswith("0")
        or int(value) > 9223372036854775807
    ):
        raise AppError(422, "VALIDATION_ERROR", "ID 必须是十进制正整数字符串")
    return int(value)


def parse_if_match(value: str | None) -> int:
    """解析必填 If-Match 修订号；缺失或非法返回 400。"""

    if value is None or not value.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 If-Match 请求头")
    token = value.strip()
    if len(token) >= 2 and token[0] == token[-1] == '"':
        token = token[1:-1].strip()
    if not token.isascii() or not token.isdigit() or token.startswith("0") or len(token) > 10:
        raise AppError(400, "BAD_REQUEST", "If-Match 必须为正整数修订号")
    revision = int(token)
    if revision > _MAX_INT32:
        raise AppError(400, "BAD_REQUEST", "If-Match 修订号超出范围")
    return revision


def _to_out(row: asyncpg.Record) -> StandardQuestionOut:
    return StandardQuestionOut(
        id=str(row["id"]),
        question=str(row["question"]),
        topic_id=str(row["topic_id"]),
        enabled=bool(row["enabled"]),
        revision=int(row["revision"]),
    )


async def _require_enabled_topic(connection: asyncpg.Connection, topic_id: int) -> None:
    exists = await connection.fetchval(
        "SELECT 1 FROM public.topics WHERE id = $1 AND enabled = true", topic_id
    )
    if exists is None:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "主题不存在或已停用",
            [{"field": "topicId", "message": "主题不存在或已停用"}],
        )


async def list_standard_questions(
    *,
    topic_id: str | None,
    enabled: bool | None,
    page: int,
    page_size: int,
) -> StandardQuestionPage:
    parsed_topic = parse_question_id(topic_id) if topic_id is not None else None
    query = """
        SELECT id, question, topic_id, enabled, revision, count(*) OVER() AS total_count
        FROM public.standard_questions
        WHERE ($1::bigint IS NULL OR topic_id = $1::bigint)
          AND ($2::boolean IS NULL OR enabled = $2::boolean)
        ORDER BY sort_order ASC, id ASC
        LIMIT $3 OFFSET $4
    """
    offset = (page - 1) * page_size
    async with _db() as connection:
        rows = await connection.fetch(query, parsed_topic, enabled, page_size, offset)
        total = int(rows[0]["total_count"]) if rows else 0
        if not rows and page > 1:
            total = int(
                await connection.fetchval(
                    """
                    SELECT count(*) FROM public.standard_questions
                    WHERE ($1::bigint IS NULL OR topic_id = $1::bigint)
                      AND ($2::boolean IS NULL OR enabled = $2::boolean)
                    """,
                    parsed_topic,
                    enabled,
                )
            )
    return StandardQuestionPage(
        items=[_to_out(row) for row in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


async def _create_standard_question(
    body: StandardQuestionCreate, *, actor_id: int
) -> StandardQuestionOut:
    normalized_key = normalize_question_key(body.question)
    topic_id = int(body.topic_id)
    async with _db() as connection, connection.transaction():
        await _require_enabled_topic(connection, topic_id)
        row = await connection.fetchrow(
            """
            INSERT INTO public.standard_questions
                (topic_id, question, normalized_key, enabled, sort_order, reviewed_by)
            VALUES ($1, $2, $3, $4, 0, $5)
            RETURNING id, question, topic_id, enabled, revision
            """,
            topic_id,
            body.question,
            normalized_key,
            bool(body.enabled),
            actor_id if body.enabled else None,
        )
        assert row is not None
        await connection.execute(
            "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
            "VALUES ($1, 'standard_question.create', 'standard_question', $2, $3::jsonb)",
            actor_id,
            int(row["id"]),
            json.dumps(
                {"topicId": str(topic_id), "enabled": bool(body.enabled)},
                ensure_ascii=False,
            ),
        )
        return _to_out(row)


async def create_standard_question(
    *,
    body: StandardQuestionCreate,
    actor_id: int,
    path: str,
    idempotency_key: str,
) -> tuple[int, Any]:
    async def operation() -> tuple[int, Any]:
        return 201, await _create_standard_question(body, actor_id=actor_id)

    return await run_idempotent(
        actor_id=actor_id,
        path=path,
        key=idempotency_key,
        payload=body.model_dump(by_alias=True),
        operation=operation,
    )


async def patch_standard_question(
    *,
    raw_id: str,
    body: StandardQuestionPatch,
    if_match: str | None,
    actor_id: int,
) -> StandardQuestionOut:
    route_id = parse_question_id(raw_id)
    expected_revision = parse_if_match(if_match)
    fields = body.model_fields_set
    async with _db() as connection, connection.transaction():
        row = await connection.fetchrow(
            """
            SELECT id, topic_id, question, normalized_key, enabled, reviewed_by, revision
            FROM public.standard_questions
            WHERE id = $1
            FOR UPDATE
            """,
            route_id,
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "标准问题不存在")
        current_revision = int(row["revision"])
        if current_revision != expected_revision:
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "标准问题版本已变化，请刷新后重试",
                {"revision": current_revision},
            )

        question = str(row["question"])
        normalized_key = str(row["normalized_key"])
        topic_id = int(row["topic_id"])
        enabled = bool(row["enabled"])
        reviewed_by = row["reviewed_by"]

        if "question" in fields:
            question = str(body.question)
            normalized_key = normalize_question_key(question)
        if "topic_id" in fields:
            topic_id = int(body.topic_id)
            await _require_enabled_topic(connection, topic_id)
        if "enabled" in fields:
            enabled = bool(body.enabled)
        reviewed_by = actor_id if enabled else reviewed_by

        updated = await connection.fetchrow(
            """
            UPDATE public.standard_questions
            SET question = $2, normalized_key = $3, topic_id = $4,
                enabled = $5, reviewed_by = $6, revision = revision + 1
            WHERE id = $1 AND revision = $7
            RETURNING id, question, topic_id, enabled, revision
            """,
            route_id,
            question,
            normalized_key,
            topic_id,
            enabled,
            reviewed_by,
            expected_revision,
        )
        if updated is None:
            latest = await connection.fetchval(
                "SELECT revision FROM public.standard_questions WHERE id = $1", route_id
            )
            if latest is None:
                raise AppError(404, "NOT_FOUND", "标准问题不存在")
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "标准问题版本已变化，请刷新后重试",
                {"revision": int(latest)},
            )
        await connection.execute(
            "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
            "VALUES ($1, 'standard_question.update', 'standard_question', $2, $3::jsonb)",
            actor_id,
            route_id,
            json.dumps(
                {
                    "changedFields": sorted(fields),
                    "revision": int(updated["revision"]),
                    "enabled": bool(updated["enabled"]),
                },
                ensure_ascii=False,
            ),
        )
        return _to_out(updated)
