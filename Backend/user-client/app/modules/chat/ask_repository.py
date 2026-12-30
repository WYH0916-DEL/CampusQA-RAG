"""API-010 专用参数化 SQL 仓储：会话锁内去重、占位登记、终态条件写与引用快照。"""

from __future__ import annotations

import json
from typing import Any

import asyncpg
from campusqa_platform.questions import normalize_question_key

from app.modules.questions.repository import (
    AVAILABLE_STANDARD_QUESTIONS_JOIN,
    AVAILABLE_STANDARD_QUESTIONS_WHERE,
)
from app.rag.turn.contracts import RagConfigSnapshot
from app.schemas.rag_config import RagConfig

FIND_BY_CLIENT_REQUEST_SQL = """
    SELECT u.id AS user_message_id, u.content, u.topic_id, u.as_of,
           u.clarifies_message_id, u.seq_no AS user_seq_no,
           a.id AS assistant_id, a.status AS assistant_status
    FROM public.chat_messages AS u
    LEFT JOIN public.chat_messages AS a
      ON a.reply_to = u.id AND a.session_id = u.session_id AND a.role = 'assistant'
    WHERE u.session_id = $1 AND u.role = 'user' AND u.client_request_id = $2
"""

FIND_STREAMING_SQL = """
    SELECT id, updated_at,
           EXTRACT(EPOCH FROM (statement_timestamp() - updated_at)) AS age_seconds
    FROM public.chat_messages
    WHERE session_id = $1 AND role = 'assistant' AND status = 'streaming'
    ORDER BY id ASC
    LIMIT 1
"""

REAP_STALE_ONE_SQL = """
    UPDATE public.chat_messages
    SET status = 'error', outcome = NULL, error_code = 'UNAVAILABLE',
        finished_at = statement_timestamp(),
        trace = trace || '{"staleReaped":true}'::jsonb
    WHERE id = $1 AND status = 'streaming'
    RETURNING id
"""

VALIDATE_CLARIFY_SQL = """
    SELECT id FROM public.chat_messages
    WHERE id = $1 AND session_id = $2 AND role = 'assistant'
      AND status = 'done' AND outcome = 'clarify'
      AND trace->>'path' IS DISTINCT FROM 'conversation_prompt'
"""

GET_TOPIC_BY_ID_SQL = """
    SELECT id, name FROM public.topics WHERE id = $1 AND enabled = true
"""

GET_TOPIC_BY_NAME_SQL = """
    SELECT id, name FROM public.topics
    WHERE name = $1 AND enabled = true LIMIT 1
"""

MAX_SEQ_SQL = """
    SELECT COALESCE(MAX(seq_no), 0) FROM public.chat_messages WHERE session_id = $1
"""

INSERT_USER_SQL = f"""
    INSERT INTO public.chat_messages (
        session_id, role, seq_no, client_request_id, content, topic_id,
        standard_question_id, status, as_of, clarifies_message_id, frame
    ) VALUES (
        $1, 'user', $2, $3, $4, $5,
        (
            SELECT sq.id
            FROM {AVAILABLE_STANDARD_QUESTIONS_JOIN}
            WHERE {AVAILABLE_STANDARD_QUESTIONS_WHERE}
              AND sq.normalized_key = $9::text
        ),
        'done', $6::date, $7, $8::jsonb
    )
    RETURNING id, seq_no, created_at
"""

INSERT_ASSISTANT_SQL = """
    INSERT INTO public.chat_messages (
        session_id, role, seq_no, reply_to, client_request_id, content, status, trace
    ) VALUES ($1, 'assistant', $2, $3, NULL, '', 'streaming', '{}'::jsonb)
    RETURNING id, seq_no, created_at
"""

BASE_FRAME_BY_TARGET_SQL = """
    SELECT id, CAST(frame_effective AS text) AS frame_effective FROM public.chat_messages
    WHERE id = $1 AND session_id = $2 AND role = 'assistant'
"""

BASE_FRAME_LATEST_SQL = """
    SELECT id, faq_id, CAST(frame_effective AS text) AS frame_effective
    FROM public.chat_messages
    WHERE session_id = $1 AND role = 'assistant' AND status = 'done'
      AND outcome IN ('answered', 'partial', 'clarify')
      AND trace->>'path' IS DISTINCT FROM 'conversation_prompt'
      AND frame_effective IS NOT NULL
      AND id <> $2
    ORDER BY seq_no DESC, id DESC
    LIMIT 1
"""

RECENT_CONTEXT_SQL = """
    WITH recent_turns AS (
        SELECT a.id AS assistant_id, a.reply_to AS user_message_id
        FROM public.chat_messages AS a
        WHERE a.session_id = $1 AND a.role = 'assistant' AND a.status = 'done'
          AND a.outcome IN ('answered', 'partial', 'clarify')
          AND a.trace->>'path' IS DISTINCT FROM 'conversation_prompt'
          AND a.id <> $2
        ORDER BY a.seq_no DESC, a.id DESC
        LIMIT $3
    )
    SELECT q.id AS user_id, q.seq_no AS user_seq, q.content AS question,
           a.id AS assistant_id, a.seq_no AS assistant_seq,
           substring(a.content FROM 1 + coalesce((a.trace->>'toolPrefixLength')::int, 0)) AS answer,
           a.outcome, a.frame_effective ->> 'topicId' AS effective_topic_id
    FROM recent_turns rt
    JOIN public.chat_messages AS a ON a.id = rt.assistant_id
    JOIN public.chat_messages AS q
      ON q.id = rt.user_message_id AND q.session_id = $1
    ORDER BY q.seq_no ASC, a.seq_no ASC
"""

USER_IDENTITY_SQL = "SELECT identity_type FROM public.users WHERE id = $1"

LOCK_SESSION_BY_ID_SQL = "SELECT id FROM public.chat_sessions WHERE id = $1 FOR UPDATE"

TOUCH_STREAMING_SQL = """
    UPDATE public.chat_messages
    SET latency_ms = $2
    WHERE id = $1 AND status = 'streaming'
"""

FINALIZE_DONE_SQL = """
    UPDATE public.chat_messages
    SET status = 'done', content = $2, outcome = $3, error_code = NULL,
        latency_ms = $4, first_token_ms = $5,
        finished_at = statement_timestamp(),
        trace = $6::jsonb, frame_effective = $7::jsonb, faq_id = $9
    WHERE id = $1 AND session_id = $8 AND status = 'streaming'
    RETURNING id, content, outcome, latency_ms, finished_at
"""

INCREMENT_FAQ_HIT_COUNT_SQL = """
    UPDATE public.faqs AS f
    SET hit_count = f.hit_count + 1
    WHERE f.id = $1 AND f.status = 'published' AND f.enabled = true
      AND f.deleted_at IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM public.chat_messages AS m
          WHERE m.session_id = $2 AND m.role = 'assistant' AND m.status = 'done'
            AND m.faq_id = $1 AND m.id <> $3
      )
    RETURNING hit_count
"""

FINALIZE_ERROR_SQL = """
    UPDATE public.chat_messages
    SET status = 'error', content = $2, outcome = NULL, error_code = $3,
        latency_ms = $4, first_token_ms = $5,
        finished_at = statement_timestamp(), trace = $6::jsonb
    WHERE id = $1 AND session_id = $7 AND status = 'streaming'
    RETURNING id
"""

FINALIZE_CANCELLED_SQL = """
    UPDATE public.chat_messages
    SET status = 'cancelled',
        content = CASE WHEN $2 <> '' THEN $2 ELSE content END,
        outcome = NULL,
        error_code = NULL,
        latency_ms = CASE WHEN $3 > 0 THEN $3 ELSE latency_ms END,
        first_token_ms = COALESCE($4, first_token_ms),
        finished_at = statement_timestamp(),
        trace = trace || $5::jsonb
    WHERE id = $1 AND session_id = $6 AND status = 'streaming'
    RETURNING id
"""

GET_MESSAGE_STATUS_SQL = """
    SELECT status FROM public.chat_messages WHERE id = $1 AND session_id = $2
"""

INSERT_CITATION_SQL = """
    INSERT INTO public.message_citations (
        message_id, chunk_id, document_id, version_no, doc_title,
        section_title, page_no, page_end, excerpt, rank, score, doc_kind, issuer
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
    RETURNING id, message_id, chunk_id, document_id, version_no, doc_title,
              section_title, page_no, page_end, excerpt, rank, score, doc_kind, issuer
"""

REAP_STALE_BATCH_SQL = """
    UPDATE public.chat_messages AS m
    SET status = 'error', outcome = NULL, error_code = 'UNAVAILABLE',
        finished_at = statement_timestamp(),
        trace = m.trace || '{"staleReaped":true}'::jsonb
    WHERE m.id IN (
        SELECT id FROM public.chat_messages
        WHERE role = 'assistant' AND status = 'streaming'
          AND updated_at < statement_timestamp() - ($1::int * interval '1 second')
        ORDER BY updated_at ASC, id ASC
        LIMIT $2 FOR UPDATE SKIP LOCKED
    ) AND m.status = 'streaming'
"""

CHECK_RAG_CONFIG_TABLE_SQL = "SELECT to_regclass('public.rag_config_versions')"

READ_ACTIVE_RAG_CONFIG_SQL = """
    SELECT version_no, CAST(config_snapshot AS text) AS config_snapshot
    FROM public.rag_config_versions
    WHERE is_active = true
    LIMIT 1
"""


def _dumps(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


async def lock_session_row_by_id(conn: asyncpg.Connection, *, session_id: int) -> int | None:
    row = await conn.fetchrow(LOCK_SESSION_BY_ID_SQL, session_id)
    return int(row["id"]) if row else None


async def find_by_client_request(
    conn: asyncpg.Connection, *, session_id: int, client_request_id: str
) -> asyncpg.Record | None:
    return await conn.fetchrow(FIND_BY_CLIENT_REQUEST_SQL, session_id, client_request_id)


async def find_streaming_message(
    conn: asyncpg.Connection, *, session_id: int
) -> asyncpg.Record | None:
    return await conn.fetchrow(FIND_STREAMING_SQL, session_id)


async def reap_stale_message(conn: asyncpg.Connection, *, message_id: int) -> bool:
    row = await conn.fetchrow(REAP_STALE_ONE_SQL, message_id)
    return row is not None


async def is_valid_clarify_target(
    conn: asyncpg.Connection, *, session_id: int, target_id: int
) -> bool:
    val = await conn.fetchval(VALIDATE_CLARIFY_SQL, target_id, session_id)
    return val is not None


async def get_enabled_topic(conn: asyncpg.Connection, *, topic_id: int) -> asyncpg.Record | None:
    return await conn.fetchrow(GET_TOPIC_BY_ID_SQL, topic_id)


async def get_topic_id_by_name(conn: asyncpg.Connection, *, name: str) -> int | None:
    val = await conn.fetchval(GET_TOPIC_BY_NAME_SQL, name)
    return int(val) if val is not None else None


async def get_max_seq_no(conn: asyncpg.Connection, *, session_id: int) -> int:
    val = await conn.fetchval(MAX_SEQ_SQL, session_id)
    return int(val or 0)


async def insert_user_message(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    seq_no: int,
    client_request_id: str,
    content: str,
    topic_id: int | None,
    as_of: Any,
    clarifies_message_id: int | None,
    frame: dict[str, Any],
) -> asyncpg.Record:
    try:
        normalized_key = normalize_question_key(content)
    except ValueError:
        normalized_key = None
    row = await conn.fetchrow(
        INSERT_USER_SQL,
        session_id,
        seq_no,
        client_request_id,
        content,
        topic_id,
        as_of,
        clarifies_message_id,
        _dumps(frame),
        normalized_key,
    )
    assert row is not None
    return row


async def insert_assistant_placeholder(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    seq_no: int,
    reply_to: int,
) -> asyncpg.Record:
    row = await conn.fetchrow(INSERT_ASSISTANT_SQL, session_id, seq_no, reply_to)
    assert row is not None
    return row


async def load_base_frame_row(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    current_assistant_id: int,
    clarifies_message_id: int | None,
) -> asyncpg.Record | None:
    if clarifies_message_id is not None:
        return await conn.fetchrow(BASE_FRAME_BY_TARGET_SQL, clarifies_message_id, session_id)
    return await conn.fetchrow(BASE_FRAME_LATEST_SQL, session_id, current_assistant_id)


async def load_recent_context_rows(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    current_assistant_id: int,
    limit: int,
) -> list[asyncpg.Record]:
    if limit <= 0:
        return []
    return list(await conn.fetch(RECENT_CONTEXT_SQL, session_id, current_assistant_id, limit))


async def load_user_identity(conn: asyncpg.Connection, *, user_id: int) -> str | None:
    val = await conn.fetchval(USER_IDENTITY_SQL, user_id)
    return str(val) if val is not None else None


async def touch_streaming_latency(
    conn: asyncpg.Connection, *, message_id: int, latency_ms: int
) -> None:
    await conn.execute(TOUCH_STREAMING_SQL, message_id, max(0, latency_ms))


async def finalize_done(
    conn: asyncpg.Connection,
    *,
    message_id: int,
    session_id: int,
    content: str,
    outcome: str,
    latency_ms: int,
    first_token_ms: int | None,
    trace: dict[str, Any],
    frame_effective: dict[str, Any],
    faq_id: int | None = None,
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        FINALIZE_DONE_SQL,
        message_id,
        content,
        outcome,
        max(0, latency_ms),
        first_token_ms,
        _dumps(trace),
        _dumps(frame_effective),
        session_id,
        faq_id,
    )


async def increment_faq_hit_count(
    conn: asyncpg.Connection,
    *,
    faq_id: int,
    session_id: int,
    current_message_id: int,
) -> int | None:
    row = await conn.fetchrow(
        INCREMENT_FAQ_HIT_COUNT_SQL, faq_id, session_id, current_message_id
    )
    return int(row["hit_count"]) if row is not None else None


async def finalize_error(
    conn: asyncpg.Connection,
    *,
    message_id: int,
    session_id: int,
    content: str,
    error_code: str,
    latency_ms: int,
    first_token_ms: int | None,
    trace: dict[str, Any],
) -> bool:
    row = await conn.fetchrow(
        FINALIZE_ERROR_SQL,
        message_id,
        content,
        error_code,
        max(0, latency_ms),
        first_token_ms,
        _dumps(trace),
        session_id,
    )
    return row is not None


async def finalize_cancelled(
    conn: asyncpg.Connection,
    *,
    message_id: int,
    session_id: int,
    content: str,
    latency_ms: int,
    first_token_ms: int | None,
    trace: dict[str, Any],
) -> bool:
    row = await conn.fetchrow(
        FINALIZE_CANCELLED_SQL,
        message_id,
        content,
        max(0, latency_ms),
        first_token_ms,
        _dumps(trace),
        session_id,
    )
    return row is not None


async def get_message_status(
    conn: asyncpg.Connection, *, message_id: int, session_id: int
) -> str | None:
    val = await conn.fetchval(GET_MESSAGE_STATUS_SQL, message_id, session_id)
    return str(val) if val is not None else None


async def insert_citation(
    conn: asyncpg.Connection,
    *,
    message_id: int,
    chunk_id: int | None,
    document_id: int,
    version_no: int,
    doc_title: str,
    section_title: str | None,
    page_no: int | None,
    page_end: int | None,
    excerpt: str,
    rank: int,
    score: float | None,
    doc_kind: str = "policy",
    issuer: str | None = None,
) -> asyncpg.Record:
    clean_section = section_title if section_title and section_title.strip() else None
    clean_doc_kind = doc_kind if doc_kind in {"policy", "guide", "reference"} else "policy"
    row = await conn.fetchrow(
        INSERT_CITATION_SQL,
        message_id,
        chunk_id,
        document_id,
        version_no,
        doc_title.strip()[:255] or "未命名文档",
        clean_section[:255] if clean_section else None,
        page_no,
        page_end if page_no is not None and page_end is not None and page_end >= page_no else None,
        excerpt or doc_title or "原文摘录",
        rank,
        score,
        clean_doc_kind,
        issuer,
    )
    assert row is not None
    return row


async def reap_stale_streaming(
    conn: asyncpg.Connection, *, older_than_seconds: int = 120, limit: int = 100
) -> int:
    result = await conn.execute(REAP_STALE_BATCH_SQL, max(0, older_than_seconds), max(1, limit))
    return int(result.split()[-1]) if result else 0


async def load_rag_config_snapshot(
    conn: asyncpg.Connection,
) -> RagConfigSnapshot:
    reg = await conn.fetchval(CHECK_RAG_CONFIG_TABLE_SQL)
    if reg is None:
        return RagConfigSnapshot(config=RagConfig(), version_no=None, source="code_default")
    row = await conn.fetchrow(READ_ACTIVE_RAG_CONFIG_SQL)
    if row is None:
        return RagConfigSnapshot(
            config=RagConfig(), version_no=None, source="code_default_no_active"
        )
    raw_cfg = row["config_snapshot"]
    cfg_obj = json.loads(raw_cfg) if isinstance(raw_cfg, str) else raw_cfg
    config = RagConfig.model_validate(cfg_obj)
    return RagConfigSnapshot(config=config, version_no=int(row["version_no"]), source="db_active")


LOAD_ACTIVE_EMBEDDING_MODEL_SQL = (
    "SELECT CASE WHEN to_regclass('public.embedding_space_state') IS NULL THEN 'local-hash-v1' "
    "ELSE COALESCE((SELECT active_model_id FROM public.embedding_space_state WHERE id = 1), "
    "'local-hash-v1') END"
)


async def load_active_embedding_model_id(conn: asyncpg.Connection) -> str:
    """读取当前激活向量空间模型标识；未迁移到 0013 的库回退 local-hash-v1。"""

    value = await conn.fetchval(LOAD_ACTIVE_EMBEDDING_MODEL_SQL)
    return str(value) if value else "local-hash-v1"
