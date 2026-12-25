"""FR-A11 自动缺口事件聚合：从真实终态问答、点踩与管理员质量标记写入缺口发生记录。

自动信号只处理：
- 终态 ``done`` 且 ``outcome`` 为 ``refused`` / ``partial`` 的真实问答；
- 本人对已完成助手回答投出的 ``down``（收票/改票不再新增贡献）；
- 管理员创建的开放 ``quality_marks``（同回答多个原因只计一条质量事件）；
- 管理员裁决为 ``accepted`` 的纠错（仅 ``pending``/``rejected`` 不自动登记）。

``clarify`` / ``unsupported``、系统错误、取消与待审纠错文本不自动归为知识缺口。
缺口按主题 + 脱敏问题的规范化键归并，发生记录以 (gap_id, message_id, reason) 只追加一次；
自动失败不阻断主业务事务（调用方用 savepoint 隔离）。
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

import asyncpg

logger = logging.getLogger(__name__)

AUTO_GAP_REASONS = frozenset({"refused", "partial", "down", "quality", "correction"})
_SIGNAL_OUTCOMES = frozenset({"answered", "refused", "partial"})
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IDCARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+")
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}")
_KEY = re.compile(r"sk-[A-Za-z0-9_-]{12,}")
_WHITESPACE = re.compile(r"\s+")


def _redact_question(raw: str) -> str:
    text = "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in str(raw))
    text = unicodedata.normalize("NFKC", text)
    text = _EMAIL.sub("[REDACTED_EMAIL]", text)
    text = _IDCARD.sub("[REDACTED_ID]", text)
    text = _PHONE.sub("[REDACTED_PHONE]", text)
    text = _JWT.sub("[REDACTED_JWT]", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _KEY.sub("[REDACTED_KEY]", text)
    return _WHITESPACE.sub(" ", text).strip().strip("\"'“”‘’「」")


def sanitize_auto_gap_title(raw: str) -> str:
    """生成可存入 knowledge_gaps.summary 的脱敏问题摘要（≤200 字）。"""

    text = _redact_question(raw)
    if len(text) > 200:
        text = text[:200].rstrip()
    meaningful = re.sub(r"\[REDACTED[^\]]*\]", "", text)
    meaningful = re.sub(r"[^\w]+", "", meaningful)
    if len(meaningful) < 2:
        return ""
    return text


def normalize_auto_gap_key(title: str) -> str:
    """与手工 API-059 相同的规范化键：全半角统一、去掉标点空白并小写。"""

    folded = unicodedata.normalize("NFKC", title).casefold()
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", folded).replace("_", "")
    return normalized[:500]


async def record_auto_gap_event(
    connection: asyncpg.Connection,
    *,
    assistant_message_id: int,
    reason: str,
    actor_id: int | None = None,
    request_id: str | None = None,
) -> int | None:
    """把一条真实事件合并进缺口；不满足自动信号条件时返回 ``None``。

    调用方负责事务边界（可在既有业务事务内调用）。返回合并后的 gap id；重复发生事件
    不递增 revision、不重复写审计。
    """

    if reason not in AUTO_GAP_REASONS:
        return None
    row: Any = await connection.fetchrow(
        """
        SELECT m.outcome,
               m.created_at AS answer_created_at,
               COALESCE(q.topic_id, m.topic_id) AS topic_id,
               q.content AS question_content,
               EXISTS (
                   SELECT 1 FROM public.feedbacks AS f
                   WHERE f.message_id = m.id AND f.type = 'down'
               ) AS has_down,
               EXISTS (
                   SELECT 1 FROM public.quality_marks AS qm
                   WHERE qm.message_id = m.id AND qm.status = 'open'
               ) AS has_quality,
               EXISTS (
                   SELECT 1 FROM public.corrections AS c
                   WHERE c.message_id = m.id AND c.status = 'accepted'
               ) AS has_correction
        FROM public.chat_messages AS m
        JOIN public.chat_sessions AS s
          ON s.id = m.session_id AND s.is_deleted = false AND s.deleted_at IS NULL
        LEFT JOIN public.chat_messages AS q
          ON q.id = m.reply_to AND q.session_id = m.session_id AND q.role = 'user'
        WHERE m.id = $1 AND m.role = 'assistant' AND m.status = 'done'
        """,
        assistant_message_id,
    )
    if row is None:
        return None
    outcome = str(row["outcome"]) if row["outcome"] is not None else ""
    if outcome not in _SIGNAL_OUTCOMES:
        return None
    if reason in {"refused", "partial"}:
        if outcome != reason:
            return None
    elif reason == "down":
        if not bool(row["has_down"]):
            return None
    elif reason == "quality":
        if not bool(row["has_quality"]):
            return None
    elif reason == "correction":
        if not bool(row["has_correction"]):
            return None
    topic_id = row["topic_id"]
    if topic_id is None:
        return None
    if (
        await connection.fetchval(
            "SELECT 1 FROM public.topics WHERE id = $1 AND enabled = true", int(topic_id)
        )
        is None
    ):
        return None
    title = sanitize_auto_gap_title(row["question_content"] or "")
    if not title:
        return None
    normalized_key = normalize_auto_gap_key(title)
    if not normalized_key:
        return None

    merged: Any = await connection.fetchrow(
        """
        INSERT INTO public.knowledge_gaps
            (topic_id, summary, normalized_key, last_seen_at)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (topic_id, normalized_key) DO UPDATE
        SET last_seen_at = GREATEST(
                public.knowledge_gaps.last_seen_at, EXCLUDED.last_seen_at
            )
        RETURNING id, (xmax = 0) AS created
        """,
        int(topic_id),
        title,
        normalized_key,
        row["answer_created_at"],
    )
    gap_id = int(merged["id"])
    created = bool(merged["created"])
    occurrence_id = await connection.fetchval(
        """
        INSERT INTO public.gap_occurrences (gap_id, message_id, reason)
        VALUES ($1, $2, $3)
        ON CONFLICT (gap_id, message_id, reason) DO NOTHING
        RETURNING id
        """,
        gap_id,
        assistant_message_id,
        reason,
    )
    if occurrence_id is None:
        return gap_id
    if not created:
        await connection.execute(
            "UPDATE public.knowledge_gaps SET revision = revision + 1 WHERE id = $1",
            gap_id,
        )
    detail: dict[str, Any] = {
        "messageId": str(assistant_message_id),
        "topicId": str(int(topic_id)),
        "reason": reason,
        "source": "auto",
    }
    if request_id:
        detail["requestId"] = request_id
    await connection.execute(
        "INSERT INTO public.audit_logs "
        "(actor_id, action, target_type, target_id, detail) "
        "VALUES ($1, $2, 'gap', $3, $4::jsonb)",
        actor_id,
        "gap.create" if created else "gap.contribute",
        gap_id,
        json.dumps(detail, ensure_ascii=False),
    )
    return gap_id


async def record_auto_gap_event_safe(
    connection: asyncpg.Connection,
    *,
    assistant_message_id: int,
    reason: str,
    actor_id: int | None = None,
    request_id: str | None = None,
) -> int | None:
    """在嵌套保存点内执行自动聚合；任何自动聚合异常都不影响主问答/标记提交。"""

    try:
        async with connection.transaction():
            return await record_auto_gap_event(
                connection,
                assistant_message_id=assistant_message_id,
                reason=reason,
                actor_id=actor_id,
                request_id=request_id,
            )
    except Exception as exc:  # noqa: BLE001 - 自动治理旁路不得阻断主业务
        logger.warning(
            "automatic gap event skipped message_id=%s reason=%s error=%s",
            assistant_message_id,
            reason,
            type(exc).__name__,
        )
        return None
