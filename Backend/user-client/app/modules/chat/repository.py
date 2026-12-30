"""会话与历史消息的数据访问：连接事务上下文、参数化 SQL 与工具纯函数。"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import asyncpg
from campusqa_platform.db import get_shared_pool, normalize_database_url, pool_config_from_settings

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.chat.schemas import DEFAULT_SESSION_TITLE, CitationOut

logger = logging.getLogger(__name__)

SESSION_RETURNING_COLUMNS = "id, title, is_pinned, revision, created_at, updated_at"
SESSION_LIST_COLUMNS = "s.id, s.title, s.is_pinned, s.revision, s.created_at, s.updated_at"

INSERT_SESSION_SQL = f"""
    INSERT INTO public.chat_sessions (user_id, title, is_pinned, is_deleted, deleted_at, revision)
    VALUES ($1, $2, false, false, NULL, 1)
    RETURNING {SESSION_RETURNING_COLUMNS}
"""

LOCK_OWNED_SESSION_SQL = """
    SELECT s.id, s.title, s.is_pinned, s.revision, s.created_at, s.updated_at,
           u.frame->>'autoTitle' AS auto_title, u.frame->>'autoRevision' AS auto_revision,
           (SELECT content FROM public.chat_messages WHERE session_id=s.id AND seq_no=1) AS opening,
           u.id AS last_user_id, prior.intent AS last_intent,
           CASE WHEN prior.intent IS NOT NULL THEN u.content END AS social_question,
           CASE WHEN prior.intent IS NOT NULL THEN prior.content END AS social_answer
    FROM public.chat_sessions s
    LEFT JOIN LATERAL (
        SELECT id, frame, content FROM public.chat_messages WHERE session_id=s.id AND role='user'
        ORDER BY seq_no DESC LIMIT 1
    ) u ON true
    LEFT JOIN LATERAL (
        SELECT content, trace->>'conversationIntent' AS intent FROM public.chat_messages
        WHERE session_id=s.id AND reply_to=u.id AND role='assistant' AND status='done'
          AND trace->>'path'='conversation_prompt'
    ) prior ON true
    WHERE s.id = $1 AND s.user_id = $2 AND s.is_deleted = false
    FOR UPDATE OF s
"""

GET_OWNED_SESSION_SQL = """
    SELECT id, title, is_pinned, revision, created_at, updated_at
    FROM public.chat_sessions
    WHERE id = $1 AND user_id = $2 AND is_deleted = false
"""

UPDATE_SESSION_SQL = f"""
    UPDATE public.chat_sessions
    SET title = CASE WHEN $2 THEN $3 ELSE title END,
        is_pinned = CASE WHEN $4 THEN $5 ELSE is_pinned END,
        revision = revision + 1
    WHERE id = $1
    RETURNING {SESSION_RETURNING_COLUMNS}
"""

TOUCH_SESSION_FOR_TURN_SQL = f"""
    UPDATE public.chat_sessions
    SET title = CASE
            WHEN $2::varchar IS NOT NULL AND title = $3 THEN $2
            ELSE title
        END,
        revision = revision + 1
    WHERE id = $1
    RETURNING {SESSION_RETURNING_COLUMNS}
"""

HAS_STREAMING_SQL = """
    SELECT 1
    FROM public.chat_messages
    WHERE session_id = $1 AND status = 'streaming'
    LIMIT 1
"""

SOFT_DELETE_SESSION_SQL = """
    UPDATE public.chat_sessions
    SET is_deleted = true, deleted_at = statement_timestamp(), revision = revision + 1
    WHERE id = $1
"""

SESSION_WHERE_BASE = "s.user_id = $1 AND s.is_deleted = false"
SESSION_WHERE_KEYWORD = (
    "s.user_id = $1 AND s.is_deleted = false "
    "AND (s.title ILIKE $2 ESCAPE '\\' "
    "OR EXISTS (SELECT 1 FROM public.chat_messages AS m "
    "WHERE m.session_id = s.id AND m.content ILIKE $2 ESCAPE '\\'))"
)

MESSAGE_SELECT_COLUMNS = """
    m.id, m.session_id,
    COALESCE(m.client_request_id, q.client_request_id) AS client_request_id,
    m.role, m.content, m.status, m.created_at,
    CASE WHEN m.role = 'user' THEN m.topic_id ELSE q.topic_id END AS topic_id,
    m.outcome, m.error_code,
    m.trace->>'cancelReason' = 'client_disconnect' AS interrupted,
    m.trace->>'truncated' = 'true' AS truncated,
    m.trace->>'path' = 'conversation_prompt' AS conversational,
    CASE WHEN m.outcome = 'clarify' AND jsonb_typeof(m.trace->'clarifyChoices') = 'array'
         THEN ARRAY(SELECT jsonb_array_elements_text(m.trace->'clarifyChoices')) END AS choices
"""

MESSAGE_FROM_JOIN = """
    FROM public.chat_messages AS m
    LEFT JOIN public.chat_messages AS q
      ON q.id = m.reply_to AND q.session_id = m.session_id
"""

MESSAGE_ORDER = "ORDER BY m.seq_no ASC, m.id ASC"

CITATIONS_SQL = """
    SELECT id, message_id, chunk_id, document_id, version_no, doc_title,
           section_title, page_no, page_end, excerpt, rank, score, doc_kind, issuer
    FROM public.message_citations
    WHERE message_id = ANY($1::bigint[])
    ORDER BY rank ASC, id ASC
"""

_DB_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError)

_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD_PATTERN = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_CONTROL_WITHOUT_WS_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_WHITESPACE_PATTERN = re.compile(r"\s+")


def escape_like(value: str) -> str:
    """转义 ILIKE 模式中的反斜杠、百分号与下划线，配合 ESCAPE '\\' 使用。"""

    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def make_auto_title(raw_content: str) -> str:
    """由首问正文生成默认标题：清洗控制字符、折叠空白、脱敏与 20 码点截断。"""

    cleaned = _CONTROL_WITHOUT_WS_PATTERN.sub("", raw_content)
    collapsed = _WHITESPACE_PATTERN.sub(" ", cleaned).strip()
    masked = _ID_CARD_PATTERN.sub("[证件号]", collapsed)
    masked = _PHONE_PATTERN.sub("[手机号]", masked)
    if not masked:
        return DEFAULT_SESSION_TITLE
    if len(masked) > 20:
        return masked[:20] + "…"
    return masked


@asynccontextmanager
async def _chat_db(
    settings: Settings,
    *,
    isolation: str = "read committed",
    readonly: bool = False,
) -> AsyncIterator[asyncpg.Connection]:
    """chat 模块共享连接池与事务上下文：业务 AppError 原样穿透，存储故障统一 503。"""

    raw_dsn = settings.database_url.get_secret_value().strip()
    dsn = normalize_database_url(raw_dsn) if raw_dsn else ""
    parsed = None
    if dsn.startswith(("postgresql://", "postgres://")):
        try:
            parsed = urlsplit(dsn)
        except ValueError:
            parsed = None
    if parsed is None or not parsed.hostname or parsed.path in {"", "/"}:
        raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")

    cfg = pool_config_from_settings(settings)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + cfg.connect_timeout + cfg.acquire_timeout
    remaining = deadline - loop.time()
    if remaining <= 0:
        raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")
    try:
        pool = await get_shared_pool(
            dsn,
            config=cfg,
            wait_timeout=min(cfg.connect_timeout, remaining),
        )
    except (*_DB_ERRORS, ValueError, TimeoutError):
        logger.warning("chat db connect failure")
        raise AppError(503, "UNAVAILABLE", "会话服务暂不可用") from None

    remaining = deadline - loop.time()
    if remaining <= 0:
        raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")
    try:
        async with pool.acquire(timeout=min(cfg.acquire_timeout, remaining)) as conn:
            async with conn.transaction(isolation=isolation.replace(" ", "_"), readonly=readonly):
                yield conn
    except AppError:
        raise
    except _DB_ERRORS as exc:
        logger.warning(
            "chat db failure pgcode=%s type=%s",
            getattr(exc, "sqlstate", None),
            type(exc).__name__,
        )
        raise AppError(503, "UNAVAILABLE", "会话服务暂不可用") from None


async def insert_session(
    conn: asyncpg.Connection, *, user_id: int, title: str
) -> asyncpg.Record:
    """插入本人会话（仅写列级授权列，revision 初值为 1）。"""

    row = await conn.fetchrow(INSERT_SESSION_SQL, user_id, title)
    assert row is not None
    return row


async def lock_owned_session(
    conn: asyncpg.Connection, *, session_id: int, user_id: int
) -> asyncpg.Record | None:
    """先锁会话行（FOR UPDATE）并限定本人未软删，供所有写路径统一锁顺序。"""

    return await conn.fetchrow(LOCK_OWNED_SESSION_SQL, session_id, user_id)


async def get_owned_session(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    user_id: int,
    for_update: bool = False,
) -> asyncpg.Record | None:
    """读取本人未软删会话；for_update=True 时加排他行锁（供 API-011 等复用）。"""

    sql = GET_OWNED_SESSION_SQL + (" FOR UPDATE" if for_update else "")
    return await conn.fetchrow(sql, session_id, user_id)


async def update_session(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    has_title: bool,
    title: str,
    has_is_pinned: bool,
    is_pinned: bool,
) -> asyncpg.Record:
    """锁内局部更新 title/is_pinned 并递增 revision；updated_at 由触发器维护。"""

    row = await conn.fetchrow(
        UPDATE_SESSION_SQL,
        session_id,
        has_title,
        title,
        has_is_pinned,
        is_pinned,
    )
    assert row is not None
    return row


async def touch_session_for_turn(
    conn: asyncpg.Connection, *, session_id: int, auto_title: str | None,
    expected_title: str = "新会话",
) -> asyncpg.Record:
    """锁内核对标题后更新会话活跃时间和版本。"""

    row = await conn.fetchrow(TOUCH_SESSION_FOR_TURN_SQL, session_id, auto_title, expected_title)
    assert row is not None
    return row


async def has_streaming_message(conn: asyncpg.Connection, *, session_id: int) -> bool:
    """会话锁内检查是否存在 status='streaming' 的生成中消息。"""

    found = await conn.fetchval(HAS_STREAMING_SQL, session_id)
    return found is not None


async def soft_delete_session(conn: asyncpg.Connection, *, session_id: int) -> None:
    """锁内软删会话：同时写 is_deleted/deleted_at，不触碰 updated_at 或 user_id。"""

    await conn.execute(SOFT_DELETE_SESSION_SQL, session_id)


async def list_sessions_page(
    conn: asyncpg.Connection,
    *,
    user_id: int,
    keyword: str | None,
    limit: int,
    offset: int,
) -> tuple[list[asyncpg.Record], int]:
    """只读快照内执行 count 与分页 select；keyword 同时匹配标题与消息正文。"""

    where = SESSION_WHERE_BASE if keyword is None else SESSION_WHERE_KEYWORD
    params: list[object] = [user_id]
    if keyword is not None:
        params.append(f"%{escape_like(keyword)}%")
    count_sql = f"SELECT count(*) FROM public.chat_sessions AS s WHERE {where}"
    total = int(await conn.fetchval(count_sql, *params))
    limit_param = len(params) + 1
    offset_param = len(params) + 2
    page_sql = (
        f"SELECT {SESSION_LIST_COLUMNS} FROM public.chat_sessions AS s "
        f"WHERE {where} "
        "ORDER BY s.is_pinned DESC, s.updated_at DESC, s.id DESC "
        f"LIMIT ${limit_param} OFFSET ${offset_param}"
    )
    rows = await conn.fetch(page_sql, *params, limit, offset)
    return list(rows), total


async def list_messages(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    client_request_id: str | None,
    limit: int,
    offset: int,
) -> tuple[list[asyncpg.Record], int]:
    """按 seq_no 升序分页读取消息，或按 clientRequestId 精确读取整轮消息。"""

    if client_request_id is not None:
        rows = await conn.fetch(
            f"SELECT {MESSAGE_SELECT_COLUMNS} {MESSAGE_FROM_JOIN} "
            "WHERE m.session_id = $1 "
            "AND (m.client_request_id = $2 OR q.client_request_id = $2) "
            f"{MESSAGE_ORDER}",
            session_id,
            client_request_id,
        )
        return list(rows), len(rows)
    total = int(
        await conn.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE session_id = $1",
            session_id,
        )
    )
    rows = await conn.fetch(
        f"SELECT {MESSAGE_SELECT_COLUMNS} {MESSAGE_FROM_JOIN} "
        f"WHERE m.session_id = $1 {MESSAGE_ORDER} LIMIT $2 OFFSET $3",
        session_id,
        limit,
        offset,
    )
    return list(rows), total


def citation_from_row(row: asyncpg.Record) -> CitationOut:
    """引用快照行映射：citationId 取引用 id，section 空白回退文档标题。"""

    section_title = row["section_title"]
    section = (
        str(section_title)
        if section_title is not None and str(section_title).strip()
        else str(row["doc_title"])
    )
    return CitationOut(
        rank=int(row["rank"]),
        citation_id=str(row["id"]),
        document_id=str(row["document_id"]),
        chunk_id=str(row["chunk_id"]) if row["chunk_id"] is not None else None,
        version_no=int(row["version_no"]),
        doc_title=str(row["doc_title"]),
        section=section,
        page=int(row["page_no"]) if row["page_no"] is not None else None,
        page_end=int(row["page_end"]) if row["page_end"] is not None else None,
        score=float(row["score"]) if row["score"] is not None else None,
        excerpt=str(row["excerpt"]),
        doc_kind=(row.get("doc_kind") or "policy"),
        issuer=(str(row["issuer"]) if row.get("issuer") is not None else None),
    )


async def list_citations_by_message_ids(
    conn: asyncpg.Connection, *, message_ids: list[int]
) -> dict[int, list[CitationOut]]:
    """批量一次 SQL 查询引用快照并按 message_id 分组，避免 N+1。"""

    if not message_ids:
        return {}
    rows = await conn.fetch(CITATIONS_SQL, message_ids)
    grouped: dict[int, list[CitationOut]] = {}
    for row in rows:
        grouped.setdefault(int(row["message_id"]), []).append(citation_from_row(row))
    return grouped
