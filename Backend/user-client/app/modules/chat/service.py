"""会话管理与历史消息业务编排：事务、锁顺序、乐观锁与幂等回放。"""

from __future__ import annotations

import re
from typing import Annotated, Any

import asyncpg
from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.modules.chat import idempotency, repository
from app.modules.chat.schemas import (
    DEFAULT_SESSION_TITLE,
    MAX_CLIENT_REQUEST_ID_LENGTH,
    MAX_KEYWORD_LENGTH,
    ChatMessageOut,
    ChatMessagePage,
    SessionCreate,
    SessionOut,
    SessionPage,
    SessionUpdate,
)
from app.schemas.common import MAX_BIGINT

_SESSION_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,18}$")
_REVISION_PATTERN = re.compile(r"^[1-9][0-9]*$")
MAX_REVISION = 2_147_483_647


def parse_session_id(raw_id: str) -> int:
    """解析路径会话 ID：非规范正整数或超出 bigint 范围统一 404，不泄露存在性。"""

    text = str(raw_id)
    if not _SESSION_ID_PATTERN.fullmatch(text):
        raise AppError(404, "NOT_FOUND", "会话不存在")
    value = int(text)
    if value > MAX_BIGINT:
        raise AppError(404, "NOT_FOUND", "会话不存在")
    return value


def parse_if_match(value: str | None) -> int:
    """解析必填 If-Match（支持裸数字或一层双引号包裹），非法统一 400。"""

    if value is None or not value.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 If-Match 请求头")
    token = value.strip()
    if len(token) >= 2 and token[0] == token[-1] == '"':
        token = token[1:-1]
    if not _REVISION_PATTERN.fullmatch(token):
        raise AppError(400, "BAD_REQUEST", "If-Match 必须为正整数修订号")
    revision = int(token)
    if revision > MAX_REVISION:
        raise AppError(400, "BAD_REQUEST", "If-Match 修订号超出范围")
    return revision


def session_out_from_row(row: asyncpg.Record) -> SessionOut:
    """会话行映射为对外 DTO。"""

    return SessionOut(
        id=str(row["id"]),
        title=str(row["title"]),
        is_pinned=bool(row["is_pinned"]),
        revision=int(row["revision"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def message_out_from_row(
    row: asyncpg.Record,
    citations: list[Any],
) -> ChatMessageOut:
    """消息行映射：outcome/errorCode/citations 严格按状态收敛。"""

    role = str(row["role"])
    status = str(row["status"])
    is_done_assistant = role == "assistant" and status == "done"
    return ChatMessageOut(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        client_request_id=str(row["client_request_id"] or ""),
        role=role,  # type: ignore[arg-type]
        content=str(row["content"]),
        status=status,  # type: ignore[arg-type]
        created_at=row["created_at"],
        topic_id=str(row["topic_id"]) if row["topic_id"] is not None else None,
        outcome=(
            str(row["outcome"])
            if is_done_assistant and row["outcome"] is not None
            else None
        ),
        error_code=(
            str(row["error_code"])
            if status == "error" and row["error_code"] is not None
            else None
        ),
        interrupted=role == "assistant" and status == "cancelled" and bool(row.get("interrupted")),
        truncated=is_done_assistant and bool(row.get("truncated")),
        conversational=is_done_assistant and bool(row.get("conversational")),
        choices=list(row.get("choices") or []) if is_done_assistant else [],
        citations=list(citations) if is_done_assistant else [],
    )


class ChatService:
    """会话 CRUD、幂等创建与历史消息查询的业务服务。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def list_sessions(
        self,
        *,
        user_id: int,
        keyword: str | None,
        page: int,
        page_size: int,
    ) -> SessionPage:
        """API-005：REPEATABLE READ 只读快照内计数与分页，关键词模糊匹配标题或正文。"""

        normalized_keyword: str | None = None
        if keyword is not None:
            normalized_keyword = keyword.strip()
            if not 1 <= len(normalized_keyword) <= MAX_KEYWORD_LENGTH:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "请求参数校验失败",
                    [
                        {
                            "loc": ["query", "keyword"],
                            "msg": "keyword 去空白后长度须为 1～80 个字符",
                            "type": "value_error",
                        }
                    ],
                )
        async with repository._chat_db(
            self._settings, isolation="repeatable read", readonly=True
        ) as conn:
            rows, total = await repository.list_sessions_page(
                conn,
                user_id=user_id,
                keyword=normalized_keyword,
                limit=page_size,
                offset=(page - 1) * page_size,
            )
        return SessionPage(
            items=[session_out_from_row(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def create_session(
        self,
        *,
        user_id: int,
        data: SessionCreate,
        idempotency_key: str,
    ) -> SessionOut:
        """API-006：operation_keys 预留、业务插入与 done 标记在同一事务提交。"""

        effective_title = data.title if data.title is not None else DEFAULT_SESSION_TITLE
        digest = idempotency.compute_request_hash(effective_title)
        async with repository._chat_db(self._settings) as conn:
            reserved = await idempotency.reserve_operation(
                conn,
                actor_id=user_id,
                key=idempotency_key,
                request_hash=digest,
            )
            if reserved is not None:
                created = await repository.insert_session(
                    conn, user_id=user_id, title=effective_title
                )
                session_id = int(created["id"])
                await idempotency.complete_operation(
                    conn, operation_id=int(reserved["id"]), session_id=session_id
                )
                return session_out_from_row(created)

            existing = await idempotency.read_operation(
                conn, actor_id=user_id, key=idempotency_key
            )
            if existing is None:
                raise AppError(503, "UNAVAILABLE", "会话服务暂不可用")
            if str(existing["request_hash"]) != digest:
                raise AppError(
                    409, "IDEMPOTENCY_CONFLICT", "该 Idempotency-Key 已用于不同请求内容"
                )
            if str(existing["status"]) != "done" or existing["result_ref"] is None:
                raise AppError(409, "IN_PROGRESS", "该请求正在处理中，请稍后重试")
            replay_row = await repository.get_owned_session(
                conn,
                session_id=int(str(existing["result_ref"])),
                user_id=user_id,
            )
            if replay_row is None:
                raise AppError(404, "NOT_FOUND", "会话不存在")
            return session_out_from_row(replay_row)

    async def update_session(
        self,
        *,
        user_id: int,
        session_id: int,
        if_match: int,
        data: SessionUpdate,
    ) -> SessionOut:
        """API-007：先锁会话行再校验 revision，基于锁后最新行做乐观锁判断。"""

        async with repository._chat_db(self._settings) as conn:
            locked = await repository.lock_owned_session(
                conn, session_id=session_id, user_id=user_id
            )
            if locked is None:
                raise AppError(404, "NOT_FOUND", "会话不存在")
            current_revision = int(locked["revision"])
            if current_revision != if_match:
                raise AppError(
                    409,
                    "REVISION_CONFLICT",
                    "资源版本已变化，请刷新后重试",
                    {"currentRevision": current_revision},
                )
            fields = data.model_fields_set
            has_title = "title" in fields and data.title is not None
            has_pin = "is_pinned" in fields and data.is_pinned is not None
            updated = await repository.update_session(
                conn,
                session_id=session_id,
                has_title=has_title,
                title=data.title if has_title and data.title is not None else str(locked["title"]),
                has_is_pinned=has_pin,
                is_pinned=bool(data.is_pinned) if has_pin else bool(locked["is_pinned"]),
            )
            return session_out_from_row(updated)

    async def delete_session(
        self,
        *,
        user_id: int,
        session_id: int,
        if_match: int,
    ) -> None:
        """API-008：锁内校验 revision 与 streaming 忙碌状态后软删会话。"""

        async with repository._chat_db(self._settings) as conn:
            locked = await repository.lock_owned_session(
                conn, session_id=session_id, user_id=user_id
            )
            if locked is None:
                raise AppError(404, "NOT_FOUND", "会话不存在")
            current_revision = int(locked["revision"])
            if current_revision != if_match:
                raise AppError(
                    409,
                    "REVISION_CONFLICT",
                    "资源版本已变化，请刷新后重试",
                    {"currentRevision": current_revision},
                )
            if await repository.has_streaming_message(conn, session_id=session_id):
                raise AppError(
                    409, "SESSION_BUSY", "会话存在正在生成的回答，请等待原轮结束后再删除"
                )
            await repository.soft_delete_session(conn, session_id=session_id)

    async def list_messages(
        self,
        *,
        user_id: int,
        session_id: int,
        client_request_id: str | None,
        page: int,
        page_size: int,
    ) -> ChatMessagePage:
        """API-009：只读快照内校验归属并升序取消息；精确轮查询返回整轮不分页截断。"""

        normalized_crid: str | None = None
        if client_request_id is not None:
            normalized_crid = client_request_id.strip()
            if not 1 <= len(normalized_crid) <= MAX_CLIENT_REQUEST_ID_LENGTH:
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "请求参数校验失败",
                    [
                        {
                            "loc": ["query", "clientRequestId"],
                            "msg": "clientRequestId 去空白后长度须为 1～128 个字符",
                            "type": "value_error",
                        }
                    ],
                )
        async with repository._chat_db(
            self._settings, isolation="repeatable read", readonly=True
        ) as conn:
            owned = await repository.get_owned_session(
                conn, session_id=session_id, user_id=user_id
            )
            if owned is None:
                raise AppError(404, "NOT_FOUND", "会话不存在")
            rows, total = await repository.list_messages(
                conn,
                session_id=session_id,
                client_request_id=normalized_crid,
                limit=page_size,
                offset=(page - 1) * page_size,
            )
            citation_ids = [
                int(row["id"])
                for row in rows
                if row["role"] == "assistant" and row["status"] == "done"
            ]
            citations_map = await repository.list_citations_by_message_ids(
                conn, message_ids=citation_ids
            )
        items = [
            message_out_from_row(
                row,
                citations_map.get(int(row["id"]), [])
                if row["role"] == "assistant" and row["status"] == "done"
                else [],
            )
            for row in rows
        ]
        effective_page = 1 if normalized_crid is not None else page
        effective_page_size = (
            max(1, len(items)) if normalized_crid is not None else page_size
        )
        return ChatMessagePage(
            title=owned.get("title"),
            is_pinned=bool(owned.get("is_pinned")),
            items=items,
            page=effective_page,
            page_size=effective_page_size,
            total=total,
        )


def get_chat_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ChatService:
    """FastAPI 依赖：提供会话服务实例，测试可用 dependency_overrides 替换。"""

    return ChatService(settings)
