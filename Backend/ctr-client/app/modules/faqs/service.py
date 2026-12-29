"""FAQ 审核工作区服务：来源绑定、角标校验、状态流转与文档联动后的重新审核。"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

import asyncpg
from campusqa_platform.db import DatabaseUnavailable, normalize_database_url
from campusqa_platform.questions import normalize_question_key
from campusqa_shared.rag.embeddings import LocalHashEmbedding
from campusqa_shared.rag.model_ports import build_embedding_port

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents.idempotency import run_idempotent
from app.modules.documents.parsing import vector_literal
from app.modules.faqs.schemas import (
    FaqCreate,
    FaqOut,
    FaqPage,
    FaqPatch,
    FaqStatus,
    validate_citation_mapping,
)

logger = logging.getLogger(__name__)

_MAX_INT32 = 2**31 - 1
_BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")
_STATUSES: frozenset[str] = frozenset({"draft", "published", "review", "disabled"})
_CONTENT_FIELDS = frozenset(
    {
        "question",
        "answer",
        "topic_id",
        "standard_question_id",
        "document_id",
        "version_no",
        "chunk_ids",
    }
)
_REQUEST_ID_FIELDS = ("requestId",)
_FAQ_COLUMNS = """
    f.id, f.question, f.answer, f.topic_id, f.standard_question_id,
    f.document_id, f.version_no, f.chunk_ids, f.normalized_key, f.enabled,
    f.created_by, f.reviewed_by, f.hit_count, f.status, f.reviewed_at,
    f.revision, f.created_at, f.updated_at,
    creator.nickname AS created_by_name,
    reviewer.nickname AS reviewed_by_name
"""
_FAQ_FROM = """
    public.faqs AS f
    LEFT JOIN public.users AS creator ON creator.id = f.created_by
    LEFT JOIN public.users AS reviewer ON reviewer.id = f.reviewed_by
"""


@asynccontextmanager
async def _db(*, timeout: float = 15.0) -> AsyncIterator[asyncpg.Connection]:
    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        raise DatabaseUnavailable("FAQ database unavailable")
    try:
        connection = await asyncpg.connect(
            normalize_database_url(database_url),
            timeout=5.0,
            command_timeout=timeout,
            server_settings={"search_path": "public, pg_temp"},
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
        raise DatabaseUnavailable("FAQ database unavailable") from None
    try:
        yield connection
    except asyncpg.exceptions.UniqueViolationError as exc:
        if getattr(exc, "constraint_name", None) == "uq_faqs_published_source_key":
            raise AppError(409, "CONFLICT", "相同来源与问法已存在已发布 FAQ") from None
        raise AppError(409, "CONFLICT", "FAQ 数据冲突，请刷新后重试") from None
    except (
        asyncpg.exceptions.ForeignKeyViolationError,
        asyncpg.exceptions.CheckViolationError,
        asyncpg.exceptions.NotNullViolationError,
        asyncpg.exceptions.StringDataRightTruncationError,
    ):
        raise AppError(422, "VALIDATION_ERROR", "提交的数据不满足约束") from None
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
        raise DatabaseUnavailable("FAQ database unavailable") from None
    finally:
        await connection.close()


def parse_faq_id(value: str) -> int:
    """解析十进制正整数字符串 ID；非法返回 422。"""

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
    """解析必填 If-Match 修订号；缺失、重复或非法返回 400。"""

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


def _to_out(row: asyncpg.Record) -> FaqOut:
    chunk_ids = [str(value) for value in (row["chunk_ids"] or [])]
    return FaqOut(
        id=str(row["id"]),
        question=str(row["question"]),
        answer=str(row["answer"]),
        topic_id=str(row["topic_id"]),
        standard_question_id=(
            str(row["standard_question_id"]) if row["standard_question_id"] is not None else None
        ),
        document_id=str(row["document_id"]),
        version_no=int(row["version_no"]),
        chunk_ids=chunk_ids,
        citation_count=len(chunk_ids),
        status=row["status"],
        enabled=bool(row["enabled"]),
        revision=int(row["revision"]),
        hit_count=int(row["hit_count"]),
        created_by=str(row["created_by"]),
        created_by_name=row["created_by_name"],
        reviewed_by=str(row["reviewed_by"]) if row["reviewed_by"] is not None else None,
        reviewed_by_name=row["reviewed_by_name"],
        reviewed_at=row["reviewed_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _fetch_out(conn: asyncpg.Connection, faq_id: int) -> FaqOut:
    row = await conn.fetchrow(
        f"SELECT {_FAQ_COLUMNS} FROM {_FAQ_FROM} WHERE f.id = $1 AND f.deleted_at IS NULL",
        faq_id,
    )
    if row is None:
        raise AppError(404, "NOT_FOUND", "FAQ 不存在")
    return _to_out(row)


async def _audit(
    conn: asyncpg.Connection,
    *,
    actor_id: int | None,
    action: str,
    target_id: int,
    request_id: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    payload = dict(detail or {})
    if request_id:
        payload[_REQUEST_ID_FIELDS[0]] = request_id
    await conn.execute(
        "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
        "VALUES ($1, $2, 'faq', $3, $4::jsonb)",
        actor_id,
        action,
        target_id,
        json.dumps(payload, ensure_ascii=False),
    )


def _validation_error(message: str, field: str | None = None) -> AppError:
    details = [{"field": field, "message": message}] if field else None
    return AppError(422, "VALIDATION_ERROR", message, details)


async def _require_enabled_topic(conn: asyncpg.Connection, topic_id: int) -> None:
    exists = await conn.fetchval(
        "SELECT 1 FROM public.topics WHERE id = $1 AND enabled = true", topic_id
    )
    if exists is None:
        raise _validation_error("主题不存在或已停用", "topicId")


async def _require_standard_question(
    conn: asyncpg.Connection, standard_question_id: int | None
) -> None:
    if standard_question_id is None:
        return
    exists = await conn.fetchval(
        "SELECT 1 FROM public.standard_questions WHERE id = $1", standard_question_id
    )
    if exists is None:
        raise _validation_error("关联的标准问题不存在", "standardQuestionId")


async def _validate_source(
    conn: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    chunk_ids: list[str],
    require_published: bool,
) -> None:
    row = await conn.fetchrow(
        """
        SELECT d.publish_status, d.current_version, d.status AS document_status,
               v.status AS version_status, v.valid_from, v.valid_to
        FROM public.documents AS d
        JOIN public.document_versions AS v
          ON v.document_id = d.id AND v.version_no = $2
        WHERE d.id = $1
        """,
        document_id,
        version_no,
    )
    missing = row is None or row["publish_status"] == "deleted"
    if missing:
        if require_published:
            raise AppError(409, "SOURCE_STALE", "FAQ 来源已换版、停用或知识块失效，请重新绑定")
        raise _validation_error("来源文档或版本不存在", "documentId")
    if require_published:
        today = datetime.now(_BEIJING).date()
        valid_from = row["valid_from"]
        valid_to = row["valid_to"]
        if (
            row["publish_status"] != "published"
            or row["current_version"] != version_no
            or row["version_status"] != "ready"
            or (valid_from is not None and today < valid_from)
            or (valid_to is not None and today > valid_to)
        ):
            raise AppError(
                409,
                "SOURCE_STALE",
                "FAQ 来源已换版、停用或不在有效期内，请重新绑定",
            )
    elif row["version_status"] != "ready":
        raise _validation_error("来源版本尚未就绪，不能绑定 FAQ", "versionNo")

    chunk_rows = await conn.fetch(
        """
        SELECT id FROM public.chunks
        WHERE id = ANY($1::bigint[])
          AND document_id = $2
          AND version_no = $3
          AND NOT is_deleted
        """,
        [int(value) for value in chunk_ids],
        document_id,
        version_no,
    )
    if len(chunk_rows) != len(chunk_ids):
        if require_published:
            raise AppError(409, "SOURCE_STALE", "FAQ 来源知识块已失效，请重新绑定")
        raise _validation_error("chunkIds 必须全部属于来源文档当前修订", "chunkIds")


def _ensure_citations(answer: str, chunk_ids: list[str]) -> None:
    try:
        validate_citation_mapping(answer, chunk_ids)
    except ValueError as exc:
        raise _validation_error(str(exc), "chunkIds") from None


async def _create_faq(body: FaqCreate, *, actor_id: int, request_id: str) -> FaqOut:
    try:
        normalized_key = normalize_question_key(body.question)
    except ValueError:
        raise _validation_error("问题必须包含可识别的文字或数字", "question") from None
    document_id = int(body.document_id)
    version_no = int(body.version_no)
    topic_id = int(body.topic_id)
    standard_question_id = (
        int(body.standard_question_id) if body.standard_question_id is not None else None
    )
    chunk_ids = list(body.chunk_ids)
    async with _db() as conn, conn.transaction():
        await _require_enabled_topic(conn, topic_id)
        await _require_standard_question(conn, standard_question_id)
        await _validate_source(
            conn,
            document_id=document_id,
            version_no=version_no,
            chunk_ids=chunk_ids,
            require_published=False,
        )
        row = await conn.fetchrow(
            """
            INSERT INTO public.faqs (
                question, answer, topic_id, standard_question_id,
                document_id, version_no, chunk_ids, normalized_key,
                enabled, created_by, status
            ) VALUES ($1, $2, $3, $4, $5, $6, $7::bigint[], $8, false, $9, 'draft')
            RETURNING id
            """,
            body.question,
            body.answer,
            topic_id,
            standard_question_id,
            document_id,
            version_no,
            [int(value) for value in chunk_ids],
            normalized_key,
            actor_id,
        )
        assert row is not None
        faq_id = int(row["id"])
        await _audit(
            conn,
            actor_id=actor_id,
            action="faq.create",
            target_id=faq_id,
            request_id=request_id,
            detail={
                "topicId": str(topic_id),
                "documentId": str(document_id),
                "versionNo": version_no,
                "chunkCount": len(chunk_ids),
                "status": "draft",
            },
        )
        return await _fetch_out(conn, faq_id)


async def create_faq(
    *,
    body: FaqCreate,
    actor_id: int,
    request_id: str,
    path: str,
    idempotency_key: str,
) -> tuple[int, Any]:
    async def operation() -> tuple[int, Any]:
        return 201, await _create_faq(body, actor_id=actor_id, request_id=request_id)

    return await run_idempotent(
        actor_id=actor_id,
        path=path,
        key=idempotency_key,
        payload=body.model_dump(by_alias=True, mode="json"),
        operation=operation,
    )


async def list_faqs(
    *,
    keyword: str | None,
    topic_id: str | None,
    status: str | None,
    page: int,
    page_size: int,
) -> FaqPage:
    cleaned_keyword: str | None = None
    if keyword is not None:
        cleaned_keyword = keyword.strip()
        if not cleaned_keyword or len(cleaned_keyword) > 100:
            raise _validation_error("keyword 去除首尾空白后长度须为 1～100 字", "keyword")
    parsed_topic = parse_faq_id(topic_id) if topic_id is not None else None
    if status is not None and status not in _STATUSES:
        raise _validation_error("status 仅支持 draft/published/review/disabled", "status")
    offset = (page - 1) * page_size
    where = """
        WHERE f.deleted_at IS NULL
          AND (
            $1::text IS NULL
            OR strpos(lower(f.question), lower($1::text)) > 0
            OR strpos(lower(f.answer), lower($1::text)) > 0
        )
          AND ($2::bigint IS NULL OR f.topic_id = $2::bigint)
          AND ($3::text IS NULL OR f.status = $3::text)
    """
    async with _db() as conn:
        rows = await conn.fetch(
            f"""
            SELECT {_FAQ_COLUMNS}, count(*) OVER() AS total_count
            FROM {_FAQ_FROM}
            {where}
            ORDER BY f.updated_at DESC, f.id DESC
            LIMIT $4 OFFSET $5
            """,
            cleaned_keyword,
            parsed_topic,
            status,
            page_size,
            offset,
        )
        if rows:
            total = int(rows[0]["total_count"])
        elif page > 1:
            total = int(
                await conn.fetchval(
                    f"SELECT count(*) FROM {_FAQ_FROM} {where}",
                    cleaned_keyword,
                    parsed_topic,
                    status,
                )
            )
        else:
            total = 0
    return FaqPage(
        items=[_to_out(row) for row in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


async def get_faq(raw_id: str) -> FaqOut:
    faq_id = parse_faq_id(raw_id)
    async with _db() as conn:
        return await _fetch_out(conn, faq_id)


async def _publication_vector(faq_id: int, revision: int) -> tuple[str | None, str | None]:
    """读取待审问题后释放连接。发布事务仍以 If-Match 复核同一修订。"""
    async with _db() as conn:
        question = await conn.fetchval(
            "SELECT question FROM public.faqs WHERE id=$1 AND revision=$2 "
            "AND deleted_at IS NULL AND status IN ('draft','review')",
            faq_id,
            revision,
        )
    if question is not None:
        try:
            embedder = build_embedding_port(get_settings())
            if embedder.model_id != LocalHashEmbedding.model_id:
                return vector_literal(await embedder.embed_query(question)), embedder.model_id
        except Exception as exc:  # noqa: BLE001 - 推理不可用时仍可审核发布并精确匹配
            logger.warning("faq embedding unavailable type=%s", type(exc).__name__)
    return None, None


async def patch_faq(
    *,
    raw_id: str,
    body: FaqPatch,
    if_match: str | None,
    actor_id: int,
    request_id: str,
) -> FaqOut:
    faq_id = parse_faq_id(raw_id)
    expected_revision = parse_if_match(if_match)
    fields = set(body.model_fields_set)
    content_changed = bool(fields & _CONTENT_FIELDS)
    vector, model_id = None, None
    vector_mode = 2 if content_changed else 0
    if vector_mode == 0 and body.status == "published":
        vector, model_id = await _publication_vector(faq_id, expected_revision)
        if vector is not None:
            vector_mode = 1
    async with _db() as conn, conn.transaction():
        row = await conn.fetchrow(
            "SELECT * FROM public.faqs WHERE id = $1 AND deleted_at IS NULL FOR UPDATE",
            faq_id,
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "FAQ 不存在")
        current_revision = int(row["revision"])
        if current_revision != expected_revision:
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "FAQ 版本已变化，请刷新后重试",
                {"revision": current_revision},
            )

        status: FaqStatus = row["status"]
        question = str(row["question"])
        normalized_key = str(row["normalized_key"])
        answer = str(row["answer"])
        topic_id = int(row["topic_id"])
        standard_question_id = (
            int(row["standard_question_id"]) if row["standard_question_id"] is not None else None
        )
        document_id = int(row["document_id"])
        version_no = int(row["version_no"])
        chunk_ids = [str(value) for value in (row["chunk_ids"] or [])]
        enabled = bool(row["enabled"])
        reviewed_by = row["reviewed_by"]
        reviewed_at = row["reviewed_at"]
        requested_status: FaqStatus | None = (
            body.status if "status" in fields else None
        )
        new_status: FaqStatus = status
        action = "faq.update"

        if content_changed:
            if status == "disabled":
                raise AppError(
                    409,
                    "INVALID_TRANSITION",
                    "已停用 FAQ 不可编辑，请新建 FAQ 或重新绑定来源后发布",
                )
            if requested_status is not None and status != "published":
                raise AppError(
                    409,
                    "INVALID_TRANSITION",
                    "修改内容与状态流转请分开提交，修改后先保存待复核",
                )
            if status == "published" and requested_status not in (None, "review"):
                raise AppError(
                    409,
                    "INVALID_TRANSITION",
                    "修改已发布 FAQ 的答案或来源后须进入待复核，不能直接保持已发布",
                )

        if "question" in fields:
            question = str(body.question)
            try:
                normalized_key = normalize_question_key(question)
            except ValueError:
                raise _validation_error("问题必须包含可识别的文字或数字", "question") from None
        if "answer" in fields:
            answer = str(body.answer)
        if "topic_id" in fields:
            topic_id = int(body.topic_id)
            await _require_enabled_topic(conn, topic_id)
        if "standard_question_id" in fields:
            standard_question_id = int(body.standard_question_id)
            await _require_standard_question(conn, standard_question_id)
        if "document_id" in fields:
            document_id = int(body.document_id)
            version_no = int(body.version_no)
        if "chunk_ids" in fields:
            chunk_ids = list(body.chunk_ids)

        if content_changed:
            _ensure_citations(answer, chunk_ids)
            if fields & {"document_id", "version_no", "chunk_ids", "answer"}:
                await _validate_source(
                    conn,
                    document_id=document_id,
                    version_no=version_no,
                    chunk_ids=chunk_ids,
                    require_published=False,
                )
            if status == "published":
                new_status = "review"
                enabled = False
                reviewed_by = None
                reviewed_at = None
                action = "faq.review"

        if not content_changed and requested_status is not None:
            if requested_status == status:
                raise AppError(
                    409,
                    "INVALID_TRANSITION",
                    "FAQ 已处于目标状态",
                )
            if requested_status == "published":
                if status not in {"draft", "review"}:
                    raise AppError(
                        409,
                        "INVALID_TRANSITION",
                        "仅草稿或待复核 FAQ 可发布",
                    )
                _ensure_citations(answer, chunk_ids)
                await _validate_source(
                    conn,
                    document_id=document_id,
                    version_no=version_no,
                    chunk_ids=chunk_ids,
                    require_published=True,
                )
                new_status = "published"
                enabled = True
                reviewed_by = actor_id
                reviewed_at = datetime.now(_BEIJING)
                action = "faq.publish"
            elif requested_status == "disabled":
                if status not in {"draft", "review", "published"}:
                    raise AppError(409, "INVALID_TRANSITION", "当前状态不可停用")
                new_status = "disabled"
                enabled = False
                action = "faq.disable"
            elif requested_status == "review":
                if status != "published":
                    raise AppError(
                        409,
                        "INVALID_TRANSITION",
                        "仅已发布 FAQ 可转入待复核",
                    )
                new_status = "review"
                enabled = False
                reviewed_by = None
                reviewed_at = None
                action = "faq.review"
            else:
                raise AppError(
                    409,
                    "INVALID_TRANSITION",
                    "不支持恢复到草稿状态",
                )

        updated = await conn.fetchrow(
            """
            UPDATE public.faqs
            SET question = $2,
                answer = $3,
                topic_id = $4,
                standard_question_id = $5,
                document_id = $6,
                version_no = $7,
                chunk_ids = $8::bigint[],
                normalized_key = $9,
                enabled = $10,
                reviewed_by = $11,
                reviewed_at = $12,
                status = $13,
                embedding = CASE
                    WHEN $15::int = 1 THEN $16::text::vector
                    WHEN $15::int = 2 THEN NULL
                    ELSE embedding
                END,
                embedding_model = CASE
                    WHEN $15::int = 1 THEN $17
                    WHEN $15::int = 2 THEN NULL
                    ELSE embedding_model
                END,
                revision = revision + 1
            WHERE id = $1 AND revision = $14
            RETURNING id, revision
            """,
            faq_id,
            question,
            answer,
            topic_id,
            standard_question_id,
            document_id,
            version_no,
            [int(value) for value in chunk_ids],
            normalized_key,
            enabled,
            reviewed_by,
            reviewed_at,
            new_status,
            expected_revision,
            vector_mode,
            vector,
            model_id,
        )
        if updated is None:
            latest = await conn.fetchval(
                "SELECT revision FROM public.faqs WHERE id = $1", faq_id
            )
            if latest is None:
                raise AppError(404, "NOT_FOUND", "FAQ 不存在")
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "FAQ 版本已变化，请刷新后重试",
                {"revision": int(latest)},
            )
        await _audit(
            conn,
            actor_id=actor_id,
            action=action,
            target_id=faq_id,
            request_id=request_id,
            detail={
                "changedFields": sorted(fields),
                "status": new_status,
                "revision": int(updated["revision"]),
            },
        )
        return await _fetch_out(conn, faq_id)


async def delete_faq(
    *,
    raw_id: str,
    if_match: str | None,
    actor_id: int,
    request_id: str,
) -> None:
    faq_id = parse_faq_id(raw_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn, conn.transaction():
        row = await conn.fetchrow(
            "SELECT id, status, revision FROM public.faqs "
            "WHERE id = $1 AND deleted_at IS NULL FOR UPDATE",
            faq_id,
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "FAQ 不存在")
        current_revision = int(row["revision"])
        if current_revision != expected_revision:
            raise AppError(
                409,
                "REVISION_CONFLICT",
                "FAQ 版本已变化，请刷新后重试",
                {"revision": current_revision},
            )
        if row["status"] == "published":
            raise AppError(
                409,
                "INVALID_TRANSITION",
                "已发布 FAQ 请先停用再删除",
            )
        await _audit(
            conn,
            actor_id=actor_id,
            action="faq.delete",
            target_id=faq_id,
            request_id=request_id,
            detail={"status": row["status"], "revision": current_revision, "mode": "archive"},
        )
        await conn.execute(
            "UPDATE public.faqs SET status = 'disabled', enabled = false, "
            "deleted_at = now(), revision = revision + 1 "
            "WHERE id = $1 AND revision = $2 AND deleted_at IS NULL",
            faq_id,
            expected_revision,
        )
