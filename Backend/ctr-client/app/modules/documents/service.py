"""G2-C 文档入库、处理任务、知识块编辑与原子发布服务。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
from campusqa_platform.db import DatabaseUnavailable, normalize_database_url

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents import preview as document_preview
from app.modules.documents.parsing import (
    DocumentParseError,
    chunk_document,
    embed_texts_async,
    embedding_model_name,
    parse_document,
    search_index_fields,
    vector_literal,
)
from app.modules.documents.schemas import (
    AddChunkRequest,
    ChunkOut,
    DocumentDetail,
    DocumentPatch,
    DocumentSummary,
    EditChunkRequest,
    MergeChunksRequest,
    PageReportOut,
    Policy,
    PublishOut,
    PublishRequest,
    RollbackRequest,
    SplitChunkRequest,
    VersionOut,
)

logger = logging.getLogger(__name__)


class _DocumentIngestOwnershipLostError(RuntimeError):
    """当前 Worker 已失去修订租约所有权：立即中止，不写 failed 或覆盖他人状态。"""
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UPLOAD_FILES = 10
_ALLOWED_TYPES = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".pptx": "pptx",
}
_MIME_TYPES = {
    "pdf": {"application/pdf", "application/octet-stream"},
    "docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/octet-stream",
    },
    "pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/zip",
        "application/octet-stream",
    },
}


@asynccontextmanager
async def _db(*, timeout: float = 15.0) -> AsyncIterator[asyncpg.Connection]:
    database_url = get_settings().database_url.get_secret_value().strip()
    if not database_url:
        raise DatabaseUnavailable("Document database unavailable")
    try:
        connection = await asyncpg.connect(
            normalize_database_url(database_url),
            timeout=5.0,
            command_timeout=timeout,
            server_settings={"search_path": "public, pg_temp"},
        )
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError, TypeError):
        raise DatabaseUnavailable("Document database unavailable") from None
    try:
        yield connection
    except asyncpg.exceptions.UniqueViolationError:
        raise AppError(409, "CONFLICT", "资源状态冲突，请刷新后重试") from None
    except (
        asyncpg.exceptions.ForeignKeyViolationError,
        asyncpg.exceptions.CheckViolationError,
        asyncpg.exceptions.NotNullViolationError,
        asyncpg.exceptions.StringDataRightTruncationError,
    ):
        raise AppError(422, "VALIDATION_ERROR", "提交的数据不满足约束") from None
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
        raise DatabaseUnavailable("Document database unavailable") from None
    finally:
        await connection.close()


def _bigint(value: str | int, name: str = "id") -> int:
    text = str(value).strip()
    if not text.isdigit() or text.startswith("0") or len(text) > 19:
        raise AppError(404, "NOT_FOUND", "资源不存在")
    parsed = int(text)
    if parsed > 2**63 - 1:
        raise AppError(404, "NOT_FOUND", "资源不存在")
    return parsed


def _now() -> datetime:
    return datetime.now(UTC)


def parse_if_match(value: str | None) -> int:
    """解析必填 If-Match 修订号；缺失或非法返回 400。"""

    if value is None or not value.strip():
        raise AppError(400, "BAD_REQUEST", "缺少 If-Match 请求头")
    token = value.strip()
    if len(token) >= 2 and token[0] == token[-1] == '"':
        token = token[1:-1].strip()
    if not token.isdigit() or token.startswith("0"):
        raise AppError(400, "BAD_REQUEST", "If-Match 必须为正整数修订号")
    revision = int(token)
    if revision > 2**31 - 1:
        raise AppError(400, "BAD_REQUEST", "If-Match 修订号超出范围")
    return revision


def _require_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise AppError(409, "REVISION_CONFLICT", "资源版本已变化，请刷新后重试")


async def _audit(
    conn: asyncpg.Connection,
    *,
    actor_id: int,
    action: str,
    target_type: str,
    target_id: int,
    request_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    await conn.execute(
        "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
        "VALUES ($1, $2, $3, $4, $5::jsonb)",
        actor_id,
        action,
        target_type,
        target_id,
        json.dumps({"requestId": request_id, **(detail or {})}, ensure_ascii=False),
    )


async def _require_dictionary(
    conn: asyncpg.Connection, *, dept_id: int | None = None, topic_id: int | None = None
) -> None:
    if dept_id is not None:
        exists = await conn.fetchval(
            "SELECT 1 FROM public.departments WHERE id = $1 AND enabled = true", dept_id
        )
        if exists is None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "部门不存在或已停用",
                [{"field": "deptId", "message": "必须引用启用的部门"}],
            )
    if topic_id is not None:
        exists = await conn.fetchval(
            "SELECT 1 FROM public.topics WHERE id = $1 AND enabled = true", topic_id
        )
        if exists is None:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "主题不存在或已停用",
                [{"field": "topicId", "message": "必须引用启用的主题"}],
            )


_DOC_KINDS = frozenset({"policy", "guide", "reference", "form"})


def normalize_issuer(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 200:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "issuer 须为 1～200 字的非空文本",
            [{"field": "issuer", "message": "去首尾空白后长度须为 1～200 字"}],
        )
    return cleaned


def normalize_doc_kind(value: str) -> str:
    if value not in _DOC_KINDS:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "docKind 取值非法",
            [{"field": "docKind", "message": "必须是 policy、guide、reference 或 form 之一"}],
        )
    return value


def _valid_source_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or len(text) > 2048:
        return False
    try:
        parsed = urlsplit(text)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def validate_publish_metadata(
    *,
    doc_kind: str,
    source_url: Any,
    issued_on: date | None,
    valid_from: date | None,
    valid_to: date | None,
    long_term_valid_confirmed: bool,
    scope_verified: bool,
) -> None:
    """按 D-28 §4.3 死表校验加锁后读取的版本行元数据（无跳过开关）。"""

    details: list[dict[str, str]] = []
    if not _valid_source_url(source_url):
        details.append({"field": "sourceUrl", "message": "必须提供合法 http(s) 来源地址"})
    if doc_kind != "form":
        if issued_on is None:
            details.append({"field": "issuedOn", "message": "印发日期必填"})
        if valid_from is not None and valid_to is not None and valid_from > valid_to:
            details.append({"field": "validTo", "message": "失效日期不得早于生效日期"})
        elif valid_to is None and not long_term_valid_confirmed:
            details.append(
                {"field": "validTo", "message": "须填写失效日期或显式确认长期有效"}
            )
    if not scope_verified:
        details.append(
            {"field": "scopeVerified", "message": "须确认已核对适用范围或非名单表单"}
        )
    if details:
        raise AppError(422, "VALIDATION_ERROR", "发布元数据门禁校验未通过", details)


def _validate_file(name: str, content_type: str, data: bytes) -> str:
    filename = Path(name or "").name.strip()
    if not filename:
        raise ValueError("缺少文件名")
    file_type = _ALLOWED_TYPES.get(Path(filename).suffix.lower())
    if file_type is None:
        raise ValueError("UNSUPPORTED_TYPE")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("TOO_LARGE")
    if not data:
        raise ValueError("NO_TEXT")
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime and mime not in _MIME_TYPES[file_type]:
        raise ValueError("UNSUPPORTED_TYPE")
    if file_type == "pdf" and not data.startswith(b"%PDF-"):
        raise ValueError("UNSUPPORTED_TYPE")
    if file_type in {"docx", "pptx"}:
        if not data.startswith(b"PK"):
            raise ValueError(
                "ENCRYPTED_FILE" if data.startswith(b"\xd0\xcf\x11\xe0") else "UNSUPPORTED_TYPE"
            )
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile as exc:
            raise ValueError("UNSUPPORTED_TYPE") from exc
        expected = "word/document.xml" if file_type == "docx" else "ppt/slides/slide1.xml"
        if "ppt/slides/slide1.xml" not in names and file_type == "pptx":
            raise ValueError("NO_TEXT")
        if file_type == "docx" and "word/document.xml" not in names:
            raise ValueError("UNSUPPORTED_TYPE")
        if file_type == "pptx" and expected not in names:
            raise ValueError("UNSUPPORTED_TYPE")
    return file_type


def _storage_root() -> Path:
    return Path(get_settings().file_root).resolve()


def _safe_filename(name: str) -> str:
    base = Path(name).stem[:80] or "document"
    suffix = Path(name).suffix.lower()
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", base).strip("._") or "document"
    return f"{cleaned}{suffix}"


def _write_original(rel_path: str, data: bytes) -> None:
    target = (_storage_root() / rel_path).resolve()
    root = _storage_root().resolve()
    if root not in target.parents:
        raise AppError(400, "BAD_REQUEST", "文件名或存储路径非法")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _write_preview(rel_path: str, data: bytes) -> Path:
    target = (_storage_root() / rel_path).resolve()
    root = _storage_root().resolve()
    if root not in target.parents:
        raise DocumentParseError("PREVIEW_CONVERSION_FAILED", "预览文件路径非法")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_target = target.with_name(f"{target.name}.tmp-{uuid4().hex}")
    try:
        temp_target.write_bytes(data)
        os.replace(temp_target, target)
    finally:
        temp_target.unlink(missing_ok=True)
    return target


def _preview_file_exists(rel_path: str | None) -> bool:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return False
    target = (_storage_root() / rel_path.strip()).resolve()
    root = _storage_root().resolve()
    return root in target.parents and target.is_file() and not target.is_symlink()


def _extract_no_text_pages(page_report: Any) -> list[int]:
    report = _load_jsonb(page_report)
    if not isinstance(report, dict):
        return []
    raw_pages = report.get("noTextPages")
    if not isinstance(raw_pages, list) or not raw_pages:
        return []
    return [int(page) for page in raw_pages]


def compute_page_gate(page_report: Any, confirmed_at: datetime | None) -> str | None:
    report = _load_jsonb(page_report)
    if not isinstance(report, dict):
        return None
    if not _extract_no_text_pages(report):
        return "clear"
    return "confirmed" if confirmed_at is not None else "blocked_no_text_pages"


def _row_detail(row: asyncpg.Record, *, include_extracted_text: bool = False) -> DocumentDetail:
    policy_raw = row["audiences"] or []
    policy = Policy(
        validFrom=row["valid_from"],
        validTo=row["valid_to"],
        audiences=list(policy_raw),
        grades=list(row["grades"] or []),
        campuses=list(row["campuses"] or []),
        supersedesId=str(row["supersedes_id"]) if row["supersedes_id"] is not None else None,
    )
    raw_page_report = _load_jsonb(row.get("page_report"))
    page_report = (
        PageReportOut.model_validate(raw_page_report)
        if raw_page_report is not None
        else None
    )
    extracted_text: str | None = None
    if (
        include_extracted_text
        and row["publish_status"] != "deleted"
        and row["version_no"] is not None
        and row["version_no"] == row["candidate_version"]
        and row["published_at"] is None
    ):
        extracted_text = row["extracted_text"]
    return DocumentDetail(
        id=str(row["id"]),
        title=row["version_title"] or row["title"],
        deptId=str(row["version_dept_id"] or row["dept_id"]),
        topicId=str(row["version_topic_id"] or row["topic_id"]),
        uploadedBy=str(row["uploaded_by"]),
        status=row["status"],
        publishStatus=row["publish_status"],
        versionNo=row["version_no"],
        publishedVersionNo=(
            row["current_version"] if row["publish_status"] in {"published", "disabled"} else None
        ),
        revision=row["revision"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
        fileName=row["file_name"],
        fileType=row["file_type"],
        fileSize=row["file_size"],
        progress=row["progress"],
        step=row["stage"],
        errorCode=row["error_code"],
        errorMsg=row["error_msg"],
        policy=policy,
        policyNo=row["policy_no"],
        sourceUrl=row["source_url"],
        issuedOn=row["issued_on"],
        chunkCount=row["chunk_count"],
        issuer=(row["version_issuer"] if row["version_no"] is not None else row["issuer"]),
        docKind=(row["version_doc_kind"] or row["doc_kind"]),
        page_report=page_report,
        pageGate=compute_page_gate(raw_page_report, row.get("page_confirmed_at")),
        extractedText=extracted_text,
    )


_DETAIL_SELECT = """
    SELECT d.*, dp.name AS dept_name, tp.name AS topic_name,
           v.version_no, v.title AS version_title, v.dept_id AS version_dept_id,
           v.topic_id AS version_topic_id, v.embedding_model,
           v.issuer AS version_issuer, v.doc_kind AS version_doc_kind,
           v.file_name, v.file_type, v.file_size, v.file_hash,
           v.storage_path, v.progress, v.stage, v.chunk_count,
           v.error_code, v.error_msg, v.policy_no, v.source_url, v.issued_on,
           v.valid_from, v.valid_to, v.audiences, v.grades, v.campuses,
           v.supersedes_id, v.published_at, v.extracted_text, v.page_report,
           v.page_confirmed_at, v.revision AS version_revision
    FROM public.documents AS d
    JOIN public.departments AS dp ON dp.id = d.dept_id
    JOIN public.topics AS tp ON tp.id = d.topic_id
    LEFT JOIN public.document_versions AS v
      ON v.document_id = d.id AND v.version_no = d.candidate_version
    WHERE d.id = $1
"""


async def _fetch_detail(
    conn: asyncpg.Connection, document_id: int, *, lock: bool = False
) -> asyncpg.Record:
    query = _DETAIL_SELECT + (" FOR UPDATE OF d" if lock else "")
    row = await conn.fetchrow(query, document_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "文档不存在")
    return row


async def _create_version_row(
    conn: asyncpg.Connection,
    *,
    document_id: int,
    dept_id: int,
    topic_id: int,
    actor_id: int,
    title: str,
    file_name: str,
    file_type: str,
    data: bytes | None,
    change_type: str,
    summary: str | None = None,
    source: asyncpg.Record | None = None,
    reuse_storage: bool | None = None,
    task_key: str | None = None,
    issuer: str | None = None,
    doc_kind: str = "policy",
) -> tuple[int, int, str]:
    version_no = int(
        await conn.fetchval(
            "SELECT COALESCE(max(version_no), 0) + 1 FROM public.document_versions "
            "WHERE document_id = $1",
            document_id,
        )
    )
    reuse = source is not None if reuse_storage is None else reuse_storage
    if reuse:
        if source is None:
            raise ValueError("复用原件必须提供源版本")
        rel_path = str(source["storage_path"])
        file_size = source["file_size"]
        file_hash = source["file_hash"]
    else:
        if data is None:
            raise ValueError("非复用原件必须提供文件字节")
        rel_path = f"documents/{document_id}/{version_no}/{uuid4().hex}_{_safe_filename(file_name)}"
        _write_original(rel_path, data)
        file_size = len(data)
        file_hash = hashlib.sha256(data).hexdigest()
    try:
        version_id = await conn.fetchval(
            """
            INSERT INTO public.document_versions (
                document_id, version_no, change_type, summary, created_by, title,
                dept_id, topic_id, file_name, file_type, file_size, file_hash,
                storage_path, preview_path,
                policy_no, source_url, issued_on, valid_from, valid_to, audiences, grades,
                campuses, supersedes_id, issuer, doc_kind, status, stage, progress, task_key
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,
                      $20,$21,$22,$23,$24,$25,'pending','queued',0,$26)
            RETURNING id
            """,
            document_id,
            version_no,
            change_type,
            summary,
            actor_id,
            title,
            dept_id,
            topic_id,
            file_name,
            file_type,
            file_size,
            file_hash,
            rel_path,
            (
                source["preview_path"]
                if source is not None and reuse and change_type == "rollback"
                else None
            ),
            (source["policy_no"] if source is not None else None),
            (source["source_url"] if source is not None else None),
            (source["issued_on"] if source is not None else None),
            (source["valid_from"] if source is not None else None),
            (source["valid_to"] if source is not None else None),
            (list(source["audiences"]) if source is not None else []),
            (list(source["grades"]) if source is not None else []),
            (list(source["campuses"]) if source is not None else []),
            (source["supersedes_id"] if source is not None else None),
            (source["issuer"] if source is not None else issuer),
            (source["doc_kind"] if source is not None else doc_kind),
            task_key or str(uuid4()),
        )
    except Exception:
        if not reuse:
            (_storage_root() / rel_path).unlink(missing_ok=True)
        raise
    return version_id, version_no, rel_path


async def upload_documents(
    *,
    files: list[tuple[str, str, bytes]],
    dept_id: str,
    topic_id: str,
    actor_id: int,
    request_id: str,
    idempotency_key: str = "",
    doc_kind: str = "policy",
    issuer: str | None = None,
) -> dict[str, Any]:
    if not 1 <= len(files) <= MAX_UPLOAD_FILES:
        raise AppError(422, "VALIDATION_ERROR", "每批必须上传 1～10 份文件")
    doc_kind = normalize_doc_kind(doc_kind)
    issuer = normalize_issuer(issuer)
    dept = _bigint(dept_id, "deptId")
    topic = _bigint(topic_id, "topicId")
    items: list[dict[str, Any]] = []
    async with _db() as conn:
        await _require_dictionary(conn, dept_id=dept, topic_id=topic)
        for index, (name, content_type, data) in enumerate(files):
            filename = Path(name or "").name.strip() or f"file-{index}"
            try:
                file_type = _validate_file(filename, content_type, data)
            except ValueError as exc:
                code = str(exc) or "UNSUPPORTED_TYPE"
                items.append({"index": index, "code": code})
                continue
            digest = hashlib.sha256(data).hexdigest()
            existing = await conn.fetchrow(
                """
                SELECT v.document_id FROM public.document_versions AS v
                JOIN public.documents AS d ON d.id = v.document_id
                WHERE v.file_hash = $1 AND v.file_size = $2
                  AND d.publish_status <> 'deleted'
                ORDER BY v.document_id LIMIT 1
                """,
                digest,
                len(data),
            )
            if existing is not None:
                items.append(
                    {
                        "index": index,
                        "code": "DUPLICATE_FILE",
                        "existingId": str(existing["document_id"]),
                    }
                )
                continue
            title = (Path(filename).stem.strip() or filename)[:255]
            try:
                async with conn.transaction():
                    document_id = await conn.fetchval(
                        "INSERT INTO public.documents "
                        "(title, dept_id, topic_id, uploaded_by, status, publish_status, "
                        "issuer, doc_kind) "
                        "VALUES ($1,$2,$3,$4,'pending','draft',$5,$6) RETURNING id",
                        title,
                        dept,
                        topic,
                        actor_id,
                        issuer,
                        doc_kind,
                    )
                    version_id, version_no, _ = await _create_version_row(
                        conn,
                        document_id=document_id,
                        dept_id=dept,
                        topic_id=topic,
                        actor_id=actor_id,
                        title=title,
                        file_name=filename,
                        file_type=file_type,
                        data=data,
                        change_type="upload",
                        task_key=f"{idempotency_key}:{index}" if idempotency_key else None,
                        issuer=issuer,
                        doc_kind=doc_kind,
                    )
                    await conn.execute(
                        "UPDATE public.documents SET candidate_version = $2, updated_at = now() "
                        "WHERE id = $1",
                        document_id,
                        version_no,
                    )
                    await _audit(
                        conn,
                        actor_id=actor_id,
                        action="document.upload",
                        target_type="document",
                        target_id=document_id,
                        request_id=request_id,
                        detail={
                            "versionNo": version_no,
                            "taskId": str(version_id),
                            "issuer": issuer,
                            "docKind": doc_kind,
                        },
                    )
            except (asyncpg.PostgresError, OSError):
                items.append({"index": index, "code": "STORAGE_ERROR"})
                continue
            items.append(
                {
                    "index": index,
                    "documentId": str(document_id),
                    "versionNo": version_no,
                    "status": "pending",
                    "publishStatus": "draft",
                    "issuer": issuer,
                    "docKind": doc_kind,
                }
            )
    if not any("documentId" in item for item in items):
        raise AppError(422, "VALIDATION_ERROR", "本批文件均未通过校验", items)
    return {"items": items}


async def create_alternative_version(
    *,
    document_id: str,
    filename: str,
    content_type: str,
    data: bytes,
    summary: str | None,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    try:
        file_type = _validate_file(filename, content_type, data)
    except ValueError as exc:
        raise AppError(422, str(exc) or "VALIDATION_ERROR", "替代原件校验失败") from None
    async with _db() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                "SELECT * FROM public.documents WHERE id = $1 "
                "AND publish_status <> 'deleted' FOR UPDATE",
                doc_id,
            )
            if doc is None:
                raise AppError(404, "NOT_FOUND", "文档不存在")
            _require_revision(int(doc["revision"]), expected_revision)
            if doc["status"] in {"pending", "processing"}:
                raise AppError(409, "PROCESSING", "文档当前任务尚未结束")
            source = await conn.fetchrow(
                "SELECT * FROM public.document_versions WHERE document_id = $1 AND version_no = $2",
                doc_id,
                doc["candidate_version"] or doc["current_version"],
            )
            version_id, version_no, _ = await _create_version_row(
                conn,
                document_id=doc_id,
                dept_id=int(source["dept_id"] if source is not None else doc["dept_id"]),
                topic_id=int(source["topic_id"] if source is not None else doc["topic_id"]),
                actor_id=actor_id,
                title=source["title"] if source is not None else doc["title"],
                file_name=Path(filename).name[:255],
                file_type=file_type,
                data=data,
                change_type="upload",
                summary=summary,
                source=source,
                reuse_storage=False,
                task_key=f"{idempotency_key}:version" if idempotency_key else None,
            )
            await conn.execute(
                "UPDATE public.documents SET candidate_version = $2, status = 'pending', "
                "error_msg = NULL, revision = revision + 1, updated_at = now(), "
                "issuer = CASE WHEN current_version IS NULL THEN (SELECT issuer FROM "
                "public.document_versions WHERE document_id = $1 AND version_no = $2) "
                "ELSE issuer END, "
                "doc_kind = CASE WHEN current_version IS NULL THEN (SELECT doc_kind FROM "
                "public.document_versions WHERE document_id = $1 AND version_no = $2) "
                "ELSE doc_kind END WHERE id = $1",
                doc_id,
                version_no,
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.version_upload",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={"versionNo": version_no, "taskId": str(version_id)},
            )
    return {
        "taskId": str(version_id),
        "documentId": str(doc_id),
        "versionNo": version_no,
        "status": "pending",
    }


async def reprocess_document(
    *,
    document_id: str,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                "SELECT * FROM public.documents WHERE id = $1 "
                "AND publish_status <> 'deleted' FOR UPDATE",
                doc_id,
            )
            if doc is None:
                raise AppError(404, "NOT_FOUND", "文档不存在")
            _require_revision(int(doc["revision"]), expected_revision)
            if doc["status"] in {"pending", "processing"}:
                raise AppError(409, "PROCESSING", "文档当前任务占用中")
            source = await conn.fetchrow(
                "SELECT * FROM public.document_versions WHERE document_id = $1 AND version_no = $2",
                doc_id,
                doc["candidate_version"],
            )
            if source is None:
                raise AppError(409, "PROCESSING", "无可用候选稿")
            storage = (_storage_root() / str(source["storage_path"])).resolve()
            if _storage_root().resolve() not in storage.parents or not storage.is_file():
                raise AppError(503, "UNAVAILABLE", "原件暂不可用")
            version_id, version_no, _ = await _create_version_row(
                conn,
                document_id=doc_id,
                dept_id=int(source["dept_id"]),
                topic_id=int(source["topic_id"]),
                actor_id=actor_id,
                title=str(source["title"]),
                file_name=str(source["file_name"]),
                file_type=str(source["file_type"]),
                data=None,
                change_type="reprocess",
                summary="管理员发起重新解析",
                source=source,
                reuse_storage=True,
                task_key=f"{idempotency_key}:reprocess" if idempotency_key else None,
            )
            await conn.execute(
                "UPDATE public.documents SET candidate_version = $2, status = 'pending', "
                "error_msg = NULL, revision = revision + 1, updated_at = now(), "
                "issuer = CASE WHEN current_version IS NULL THEN (SELECT issuer FROM "
                "public.document_versions WHERE document_id = $1 AND version_no = $2) "
                "ELSE issuer END, "
                "doc_kind = CASE WHEN current_version IS NULL THEN (SELECT doc_kind FROM "
                "public.document_versions WHERE document_id = $1 AND version_no = $2) "
                "ELSE doc_kind END WHERE id = $1",
                doc_id,
                version_no,
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.reprocess",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={"versionNo": version_no, "taskId": str(version_id)},
            )
    return {
        "taskId": str(version_id),
        "documentId": str(doc_id),
        "versionNo": version_no,
        "status": "pending",
    }


def _rollback_chunk_rows_valid(
    rows: list[asyncpg.Record], expected_count: int | None = None
) -> bool:
    """校验回滚块快照完整：数量一致、索引连续、正文/检索词/坐标/向量齐备。"""

    count = len(rows)
    if count <= 0 or (expected_count is not None and int(expected_count) != count):
        return False
    if [int(row["chunk_index"]) for row in rows] != list(range(1, count + 1)):
        return False
    for row in rows:
        if not str(row["content"] or "").strip() or not str(row["search_text"] or "").strip():
            return False
        if row["token_count"] is None or int(row["token_count"]) <= 0:
            return False
        if (
            row["char_start"] is None
            or row["char_end"] is None
            or int(row["char_start"]) < 0
            or int(row["char_end"]) <= int(row["char_start"])
        ):
            return False
        if row["embedding"] is None:
            return False
    return True


def _embedding_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8")
    return str(value)


def _jsonb_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _load_jsonb(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def _finalize_rollback_snapshot(
    *, document_id: int, version_id: int, version_no: int, run_id: Any
) -> bool:
    """回滚候选收尾：非激活空间向量在事务外重算补齐，校验齐备后按激活空间置 ready。"""

    async with _db(timeout=30.0) as ro_conn:
        active_model = await load_active_model_id(ro_conn)
        pre_rows = await ro_conn.fetch(
            "SELECT * FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
            "AND NOT is_deleted ORDER BY chunk_index ASC, id ASC",
            document_id,
            version_no,
        )
    mismatched = [r for r in pre_rows if str(r["embedding_model"] or "") != active_model]
    recomputed: list[tuple[int, str]] = []
    if mismatched:
        vectors = await embed_texts_async(
            [str(r["content"]) for r in mismatched],
            get_settings(),
            model_id=active_model,
        )
        recomputed = [
            (int(r["id"]), vector_literal(v)) for r, v in zip(mismatched, vectors, strict=True)
        ]

    async with _db(timeout=60.0) as conn:
        async with conn.transaction():
            current = await conn.fetchrow(
                "SELECT id, chunk_count, embedding_model FROM public.document_versions "
                "WHERE id=$1 AND run_id=$2 AND status='processing' AND change_type='rollback' "
                "FOR UPDATE",
                version_id,
                run_id,
            )
            if current is None:
                return False
            for cid, literal in recomputed:
                await conn.execute(
                    "UPDATE public.chunks SET embedding = $2::text::vector, embedding_model = $3, "
                    "updated_at = now() WHERE id = $1 AND NOT is_deleted",
                    cid,
                    literal,
                    active_model,
                )
            rows = await conn.fetch(
                "SELECT * FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
                "AND NOT is_deleted ORDER BY chunk_index ASC, id ASC",
                document_id,
                version_no,
            )
            if not _rollback_chunk_rows_valid(rows, int(current["chunk_count"])) or any(
                str(r["embedding_model"] or "") != active_model for r in rows
            ):
                raise DocumentParseError("NOT_READY", "回滚快照块资产不完整，无法完成恢复")
            model_name = active_model
            updated = await conn.fetchval(
                "UPDATE public.document_versions SET status='ready', stage='ready', "
                "progress=100, chunk_count=$2, embedding_model=$3, error_code=NULL, "
                "error_msg=NULL, lease_until=NULL, updated_at=now() "
                "WHERE id=$1 AND run_id=$4 AND status='processing' RETURNING id",
                version_id,
                len(rows),
                model_name,
                run_id,
            )
            if updated is None:
                return False
            await conn.execute(
                "UPDATE public.documents SET status='ready', error_msg=NULL, "
                "updated_at=now() WHERE id=$1 AND candidate_version=$2",
                document_id,
                version_no,
            )
    return True


async def process_pending_document(document_id: int) -> bool:
    """Worker：租约领取待处理修订；回滚快照直接校验收尾，其余事务外解析/嵌入后按 run_id 写回。"""

    run_id = uuid4()
    async with _db(timeout=60.0) as conn:
        claimed = await conn.fetchrow(
            """
            UPDATE public.document_versions
            SET status = 'processing', run_id = $1, stage = 'parsing', progress = 5,
                attempts = attempts + 1, lease_until = now() + interval '5 minutes',
                error_code = NULL, error_msg = NULL, updated_at = now()
            WHERE id = (
                SELECT id FROM public.document_versions
                WHERE document_id = $2
                  AND (
                      status = 'pending'
                      OR (status = 'processing' AND lease_until < now())
                  )
                ORDER BY version_no DESC LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            RETURNING id, document_id, version_no, file_type, storage_path, title, change_type
            """,
            run_id,
            document_id,
        )
        if claimed is None:
            return False
        await conn.execute(
            "UPDATE public.documents SET status = 'processing', updated_at = now() "
            "WHERE id = $1 AND candidate_version = $2",
            document_id,
            claimed["version_no"],
        )
    version_id = int(claimed["id"])
    version_no = int(claimed["version_no"])
    preview_rel_path: str | None = None
    preview_abs_path: Path | None = None
    committed = False
    try:
        if claimed["change_type"] == "rollback":
            return await _finalize_rollback_snapshot(
                document_id=document_id,
                version_id=version_id,
                version_no=version_no,
                run_id=run_id,
            )
        path = (_storage_root() / str(claimed["storage_path"])).resolve()
        if _storage_root().resolve() not in path.parents or not path.is_file():
            raise DocumentParseError("STORAGE_ERROR", "原件文件不存在")
        data = path.read_bytes()
        settings = get_settings()
        parsed = parse_document(
            str(claimed["file_type"]), data, pdf_engine=settings.pdf_parser_engine
        )
        if parsed.page_report and parsed.page_report.get("layoutFallbackPages"):
            logger.warning(
                "pdf layout fallback document_id=%s layoutFallbackPages=%s count=%s",
                document_id,
                parsed.page_report["layoutFallbackPages"],
                len(parsed.page_report["layoutFallbackPages"]),
            )
        drafts = chunk_document(parsed)
        if not drafts:
            raise DocumentParseError("NO_TEXT", "未生成有效知识块")
        if str(claimed["file_type"]) in document_preview.OFFICE_PREVIEW_TYPES:
            preview_bytes = document_preview.convert_office_to_pdf(
                str(claimed["file_type"]), data, settings=get_settings()
            )
            preview_rel_path = (
                f"previews/{document_id}/{version_no}/{uuid4().hex}.pdf"
            )
            preview_abs_path = _write_preview(preview_rel_path, preview_bytes)
        async with _db() as ro_conn:
            active_model = await load_active_model_id(ro_conn)
        async def _renew_lease_after_batch(_completed: int) -> None:
            async with _db() as renew_conn:
                renewed_id = await renew_conn.fetchval(
                    "UPDATE public.document_versions SET updated_at = now(), "
                    "lease_until = now() + interval '5 minutes' "
                    "WHERE id = $1 AND run_id = $2 AND status = 'processing' RETURNING id",
                    version_id,
                    run_id,
                )
            if renewed_id is None:
                raise _DocumentIngestOwnershipLostError

        vectors = await embed_texts_async(
            [item.content for item in drafts],
            get_settings(),
            model_id=active_model,
            on_batch_done=_renew_lease_after_batch,
        )
        embedded = list(zip(drafts, vectors, strict=True))
        async with _db(timeout=60.0) as conn:
            async with conn.transaction():
                current = await conn.fetchrow(
                    "SELECT id FROM public.document_versions WHERE id = $1 AND run_id = $2 "
                    "AND status = 'processing'",
                    version_id,
                    run_id,
                )
                if current is None:
                    return False
                await conn.execute(
                    "UPDATE public.document_versions SET stage = 'indexing', progress = 80, "
                    "lease_until = now() + interval '5 minutes', updated_at = now() WHERE id = $1",
                    version_id,
                )
                for item, vector in embedded:
                    search_text, token_count = search_index_fields(
                        item.content, context=str(claimed["title"])
                    )
                    locator_item: dict[str, Any] = {
                        "pageNo": item.page_start,
                        "charStart": item.char_start,
                        "charEnd": item.char_end,
                    }
                    if item.bbox is not None:
                        locator_item["blockNo"] = item.block_index
                        locator_item["bbox"] = [round(v, 1) for v in item.bbox]
                    source_locator = _jsonb_text([locator_item])
                    await conn.execute(
                        """
                        INSERT INTO public.chunks (
                            document_id, version_no, chunk_index, section_title,
                            page_no, page_end, char_start, char_end, content,
                            source_text, search_text, token_count, embedding, embedding_model,
                            source_locator
                        ) VALUES (
                            $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::text::vector,$14,
                            $15::jsonb
                        )
                        """,
                        document_id,
                        version_no,
                        item.chunk_index,
                        None,
                        item.page_start,
                        item.page_end,
                        item.char_start,
                        item.char_end,
                        item.content,
                        item.content,
                        search_text,
                        token_count,
                        vector_literal(vector),
                        active_model,
                        source_locator,
                    )
                page_report_text = (
                    _jsonb_text(parsed.page_report)
                    if parsed.page_report is not None
                    else None
                )
                await conn.execute(
                    "UPDATE public.document_versions SET status = 'ready', stage = 'ready', "
                    "progress = 100, chunk_count = $2, extracted_text = $3, embedding_model = $4, "
                    "preview_path = $6, page_report = $7::jsonb, "
                    "error_code = NULL, error_msg = NULL, lease_until = NULL, updated_at = now() "
                    "WHERE id = $1 AND run_id = $5",
                    version_id,
                    len(embedded),
                    parsed.text,
                    active_model,
                    run_id,
                    preview_rel_path,
                    page_report_text,
                )
                await conn.execute(
                    "UPDATE public.documents SET status = 'ready', error_msg = NULL, "
                    "updated_at = now() WHERE id = $1 AND candidate_version = $2",
                    document_id,
                    version_no,
                )
        committed = True
        return True
    except _DocumentIngestOwnershipLostError:
        logger.info("document ingest lease lost document_id=%s", document_id)
        return False
    except DocumentParseError as exc:
        await _mark_failed(document_id, version_id, version_no, run_id, exc.code, exc.message)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("document processing failed document_id=%s", document_id)
        await _mark_failed(
            document_id,
            version_id,
            version_no,
            run_id,
            "EMBEDDING_FAILED",
            "处理任务失败，请重试或重新解析",
        )
        return True
    finally:
        if preview_abs_path is not None and not committed:
            preview_abs_path.unlink(missing_ok=True)


async def process_next_pending_document() -> bool:
    """独立 Worker 每轮选取最早待处理/租约过期的文档执行任务。"""

    async with _db() as conn:
        rows = await conn.fetch(
            """
            SELECT DISTINCT document_id
            FROM public.document_versions
            WHERE status = 'pending'
               OR (status = 'processing' AND lease_until < now())
            ORDER BY document_id
            LIMIT 20
            """
        )
    for row in rows:
        if await process_pending_document(int(row["document_id"])):
            return True
    return False


async def _mark_failed(
    document_id: int,
    version_id: int,
    version_no: int,
    run_id: Any,
    code: str,
    message: str,
) -> None:
    async with _db() as conn:
        async with conn.transaction():
            marked = await conn.fetchval(
                "UPDATE public.document_versions SET status = 'failed', stage = 'failed', "
                "error_code = $3, error_msg = $4, lease_until = NULL, updated_at = now() "
                "WHERE id = $1 AND run_id = $2 AND status = 'processing' RETURNING id",
                version_id,
                run_id,
                code,
                message[:500],
            )
            if marked is None:
                return
            await conn.execute(
                "UPDATE public.documents SET status = 'failed', error_msg = $2, updated_at = now() "
                "WHERE id = $1 AND candidate_version = $3",
                document_id,
                message[:500],
                version_no,
            )


async def get_document(
    document_id: str, *, include_extracted_text: bool = False
) -> DocumentDetail:
    doc_id = _bigint(document_id)
    async with _db() as conn:
        row = await _fetch_detail(conn, doc_id)
    if row["publish_status"] == "deleted":
        raise AppError(404, "NOT_FOUND", "文档不存在")
    return _row_detail(row, include_extracted_text=include_extracted_text)


async def list_documents(
    *,
    keyword: str | None,
    status: str | None,
    publish_status: str | None,
    dept_id: str | None,
    topic_id: str | None,
    page: int,
    page_size: int,
    doc_kind: str | None = None,
) -> dict[str, Any]:
    conditions = ["d.publish_status <> 'deleted'"]
    args: list[Any] = []

    def add(sql: str, value: Any) -> None:
        args.append(value)
        conditions.append(sql.format(index=len(args)))

    if keyword and keyword.strip():
        add("d.title ILIKE '%' || ${index} || '%'", keyword.strip())
    if status:
        if status not in {"pending", "processing", "ready", "failed"}:
            raise AppError(422, "VALIDATION_ERROR", "status 非法")
        add("d.status = ${index}", status)
    if publish_status:
        if publish_status not in {"draft", "published", "disabled"}:
            raise AppError(422, "VALIDATION_ERROR", "publishStatus 非法")
        add("d.publish_status = ${index}", publish_status)
    if dept_id:
        add("d.dept_id = ${index}", _bigint(dept_id))
    if topic_id:
        add("d.topic_id = ${index}", _bigint(topic_id))
    if doc_kind is not None:
        normalize_doc_kind(doc_kind)
        add("d.doc_kind = ${index}", doc_kind)
    offset = (page - 1) * page_size
    args.extend([page_size, offset])
    where = " AND ".join(conditions)
    count_sql = f"SELECT count(*) FROM public.documents AS d WHERE {where}"
    list_sql = f"""
        SELECT d.*, count(*) OVER() AS total_count
        FROM public.documents AS d
        LEFT JOIN public.document_versions AS v
          ON v.document_id = d.id
         AND v.version_no = COALESCE(d.current_version, d.candidate_version)
        WHERE {where}
        ORDER BY v.issued_on DESC NULLS LAST, d.id DESC
        LIMIT ${len(args) - 1} OFFSET ${len(args)}
    """
    async with _db() as conn:
        total = int(await conn.fetchval(count_sql, *args[:-2]))
        rows = await conn.fetch(list_sql, *args)
    items = [
        DocumentSummary(
            id=str(row["id"]),
            title=row["title"],
            deptId=str(row["dept_id"]),
            topicId=str(row["topic_id"]),
            status=row["status"],
            publishStatus=row["publish_status"],
            versionNo=row["candidate_version"],
            publishedVersionNo=(
                row["current_version"]
                if row["publish_status"] in {"published", "disabled"}
                else None
            ),
            revision=row["revision"],
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
            issuer=row["issuer"],
            docKind=row["doc_kind"],
        ).model_dump(by_alias=True)
        for row in rows
    ]
    return {"items": items, "page": page, "pageSize": page_size, "total": total}


async def patch_document(
    *,
    document_id: str,
    body: DocumentPatch,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
) -> DocumentDetail:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    fields = body.model_dump(exclude_unset=True)
    async with _db() as conn:
        async with conn.transaction():
            row = await _fetch_detail(conn, doc_id, lock=True)
            _require_revision(int(row["revision"]), expected_revision)
            if row["publish_status"] == "deleted":
                raise AppError(404, "NOT_FOUND", "文档不存在")
            if row["version_no"] is None:
                raise AppError(409, "PROCESSING", "文档尚无候选稿")
            if row["published_at"] is not None:
                raise AppError(409, "NOT_DRAFT", "已发布修订不可原地修改，请上传替代原件生成候选稿")
            dept_id = (
                _bigint(fields["dept_id"])
                if "dept_id" in fields and fields["dept_id"]
                else (row["version_dept_id"] or row["dept_id"])
            )
            topic_id = (
                _bigint(fields["topic_id"])
                if "topic_id" in fields and fields["topic_id"]
                else (row["version_topic_id"] or row["topic_id"])
            )
            await _require_dictionary(conn, dept_id=dept_id, topic_id=topic_id)
            title = fields.get("title", row["version_title"] or row["title"])
            if title is not None:
                title = title.strip()
                if not title:
                    raise AppError(422, "VALIDATION_ERROR", "title 不得为空")
            updates: dict[str, Any] = {}
            if "dept_id" in fields and fields["dept_id"]:
                updates["dept_id"] = dept_id
            if "topic_id" in fields and fields["topic_id"]:
                updates["topic_id"] = topic_id
            if "policy" in fields and body.policy is not None:
                policy = body.policy
                supersedes = None
                if policy.supersedes_id is not None:
                    supersedes = int(policy.supersedes_id)
                    if supersedes == doc_id:
                        raise AppError(422, "VALIDATION_ERROR", "supersedesId 禁止自指")
                    if (
                        await conn.fetchval(
                            "SELECT 1 FROM public.documents WHERE id = $1", supersedes
                        )
                        is None
                    ):
                        raise AppError(422, "VALIDATION_ERROR", "supersedesId 指向不存在文档")
                updates.update(
                    valid_from=policy.valid_from,
                    valid_to=policy.valid_to,
                    audiences=policy.audiences,
                    grades=policy.grades,
                    campuses=policy.campuses,
                    supersedes_id=supersedes,
                )
            if "policy_no" in fields:
                updates["policy_no"] = fields["policy_no"]
            if "source_url" in fields:
                source_url = fields["source_url"]
                if source_url is not None:
                    if len(source_url) > 2048 or urlsplit(source_url).scheme not in {
                        "http",
                        "https",
                    }:
                        raise AppError(422, "VALIDATION_ERROR", "sourceUrl 必须是 http(s) 地址")
                updates["source_url"] = source_url
            if "issued_on" in fields:
                updates["issued_on"] = fields["issued_on"]
            cur_issuer = (
                row["version_issuer"] if row["version_no"] is not None else row["issuer"]
            )
            cur_doc_kind = row["version_doc_kind"] or row["doc_kind"]
            next_issuer = (
                normalize_issuer(fields["issuer"]) if "issuer" in fields else cur_issuer
            )
            if "doc_kind" in fields:
                if fields["doc_kind"] is None:
                    raise AppError(
                        422,
                        "VALIDATION_ERROR",
                        "docKind 不可为 null",
                        [{"field": "docKind", "message": "必须是非空内容性质枚举值"}],
                    )
                next_doc_kind = normalize_doc_kind(fields["doc_kind"])
            else:
                next_doc_kind = cur_doc_kind
            if "issuer" in fields:
                updates["issuer"] = next_issuer
            if "doc_kind" in fields:
                updates["doc_kind"] = next_doc_kind
            if "title" in fields:
                updates["title"] = title
            if updates:
                sets = ", ".join(f"{key} = ${idx + 3}" for idx, key in enumerate(updates))
                await conn.execute(
                    f"UPDATE public.document_versions SET {sets}, revision = revision + 1, "
                    "updated_at = now() WHERE document_id = $1 AND version_no = $2",
                    doc_id,
                    row["version_no"],
                    *updates.values(),
                )
            await conn.execute(
                "UPDATE public.documents SET "
                "title = CASE WHEN current_version IS NULL THEN $2 ELSE title END, "
                "dept_id = CASE WHEN current_version IS NULL THEN $3 ELSE dept_id END, "
                "topic_id = CASE WHEN current_version IS NULL THEN $4 ELSE topic_id END, "
                "issuer = CASE WHEN current_version IS NULL THEN $5 ELSE issuer END, "
                "doc_kind = CASE WHEN current_version IS NULL THEN $6 ELSE doc_kind END, "
                "revision = revision + 1, updated_at = now() WHERE id = $1",
                doc_id,
                title,
                dept_id,
                topic_id,
                next_issuer,
                next_doc_kind,
            )
            audit_detail: dict[str, Any] = {
                "versionNo": row["version_no"],
                "fields": sorted(body.model_fields_set),
            }
            meta_changes: dict[str, Any] = {}
            if "issuer" in fields:
                meta_changes["issuer"] = {"from": cur_issuer, "to": next_issuer}
            if "doc_kind" in fields:
                meta_changes["docKind"] = {"from": cur_doc_kind, "to": next_doc_kind}
            if meta_changes:
                audit_detail["changes"] = meta_changes
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.update",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail=audit_detail,
            )
            fresh = await _fetch_detail(conn, doc_id)
    return _row_detail(fresh)


async def publish_document(
    *,
    document_id: str,
    body: PublishRequest,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
) -> PublishOut:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            row = await _fetch_detail(conn, doc_id, lock=True)
            _require_revision(int(row["revision"]), expected_revision)
            if row["publish_status"] == "deleted":
                raise AppError(404, "NOT_FOUND", "文档不存在")
            if row["version_no"] != body.version_no:
                raise AppError(409, "REVISION_CONFLICT", "候选稿版本已变化，请刷新后重试")
            version_row = await conn.fetchrow(
                "SELECT * FROM public.document_versions "
                "WHERE document_id = $1 AND version_no = $2 FOR UPDATE",
                doc_id,
                body.version_no,
            )
            if version_row is None:
                raise AppError(409, "REVISION_CONFLICT", "候选稿版本已变化，请刷新后重试")
            if version_row["status"] != "ready" or version_row["chunk_count"] <= 0:
                raise AppError(409, "NOT_READY", "仅 ready 且存在有效知识块的修订可发布")
            if version_row["file_type"] in document_preview.OFFICE_PREVIEW_TYPES and not (
                _preview_file_exists(version_row["preview_path"])
            ):
                raise AppError(409, "NOT_READY", "文档预览尚未生成，禁止发布")
            if body.confirm_no_text_pages:
                confirm_reason = (body.confirm_reason or "").strip()
                if not confirm_reason or len(confirm_reason) > 500:
                    raise AppError(
                        422,
                        "VALIDATION_ERROR",
                        "确认无文本页时须填写非空确认原因（不超过 500 字）",
                        [
                            {
                                "field": "confirmReason",
                                "message": "确认原因必填且去空白后 1～500 字",
                            }
                        ],
                    )
            no_text_pages = _extract_no_text_pages(version_row["page_report"])
            if no_text_pages and version_row["page_confirmed_at"] is None:
                if not body.confirm_no_text_pages:
                    pages_label = "、".join(str(page) for page in no_text_pages)
                    raise AppError(
                        409,
                        "NOT_READY",
                        f"存在未提取到正文的页面（第 {pages_label} 页，疑似扫描附表漏页），"
                        "请核对原文后确认或补传文本版",
                        [
                            {
                                "field": "confirmNoTextPages",
                                "message": "需人工确认无文本页无漏后发布",
                            }
                        ],
                    )
                await conn.execute(
                    "UPDATE public.document_versions SET page_confirmed_by = $1, "
                    "page_confirmed_at = now(), page_confirm_reason = $2 WHERE id = $3",
                    actor_id,
                    confirm_reason,
                    version_row["id"],
                )
                await _audit(
                    conn,
                    actor_id=actor_id,
                    action="document.publish.confirm_no_text_pages",
                    target_type="document",
                    target_id=doc_id,
                    request_id=request_id,
                    detail={
                        "versionNo": body.version_no,
                        "noTextPages": no_text_pages,
                        "confirmReason": confirm_reason,
                    },
                )
            validate_publish_metadata(
                doc_kind=str(version_row["doc_kind"]),
                source_url=version_row["source_url"],
                issued_on=version_row["issued_on"],
                valid_from=version_row["valid_from"],
                valid_to=version_row["valid_to"],
                long_term_valid_confirmed=body.long_term_valid_confirmed,
                scope_verified=body.scope_verified,
            )
            if (
                version_row["valid_from"]
                and version_row["valid_to"]
                and version_row["valid_from"] > version_row["valid_to"]
            ):
                raise AppError(
                    422,
                    "VALIDATION_ERROR",
                    "政策日期范围非法",
                    [{"field": "validTo", "message": "失效日期不得早于生效日期"}],
                )
            if row["supersedes_id"] == doc_id:
                raise AppError(422, "VALIDATION_ERROR", "替代关系禁止自指")
            cursor = row["supersedes_id"]
            visited = {doc_id}
            while cursor is not None:
                if cursor in visited:
                    raise AppError(422, "VALIDATION_ERROR", "替代关系禁止成环")
                visited.add(cursor)
                cursor = await conn.fetchval(
                    """
                    SELECT v.supersedes_id
                    FROM public.documents AS d
                    LEFT JOIN public.document_versions AS v
                      ON v.document_id = d.id
                     AND v.version_no = COALESCE(d.candidate_version, d.current_version)
                    WHERE d.id = $1
                    """,
                    cursor,
                )
            active_model = await load_active_model_id(conn)
            stats = await conn.fetchrow(
                """
                SELECT count(*) AS total,
                       count(*) FILTER (
                           WHERE embedding IS NOT NULL AND embedding_model = $3
                       ) AS embedded,
                       count(*) FILTER (WHERE btrim(content) <> '') AS nonempty
                FROM public.chunks
                WHERE document_id = $1 AND version_no = $2 AND NOT is_deleted
                """,
                doc_id,
                body.version_no,
                active_model,
            )
            valid = stats["total"] if stats else None
            if (
                valid is None
                or int(valid) != int(row["chunk_count"])
                or int(stats["embedded"]) != int(valid)
                or int(stats["nonempty"]) != int(valid)
            ):
                raise AppError(409, "NOT_READY", "知识块或向量索引不完整，禁止发布")
            if row["publish_status"] == "published" and row["current_version"] == body.version_no:
                return PublishOut(
                    id=str(doc_id),
                    versionNo=body.version_no,
                    publishStatus="published",
                    revision=row["revision"],
                    issuer=version_row["issuer"],
                    docKind=version_row["doc_kind"],
                )
            await conn.execute(
                "UPDATE public.document_versions SET published_at = COALESCE(published_at, now()), "
                "updated_at = now() WHERE document_id = $1 AND version_no = $2",
                doc_id,
                body.version_no,
            )
            revision = int(
                await conn.fetchval(
                    "UPDATE public.documents SET publish_status = 'published', "
                    "current_version = $2, title = $3, dept_id = $4, topic_id = $5, "
                    "issuer = $6, doc_kind = $7, "
                    "status = 'ready', revision = revision + 1, updated_at = now() "
                    "WHERE id = $1 RETURNING revision",
                    doc_id,
                    body.version_no,
                    version_row["title"],
                    version_row["dept_id"],
                    version_row["topic_id"],
                    version_row["issuer"],
                    version_row["doc_kind"],
                )
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.publish",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={
                    "versionNo": body.version_no,
                    "revision": revision,
                    "issuer": version_row["issuer"],
                    "docKind": version_row["doc_kind"],
                },
            )
    return PublishOut(
        id=str(doc_id),
        versionNo=body.version_no,
        publishStatus="published",
        revision=revision,
        issuer=version_row["issuer"],
        docKind=version_row["doc_kind"],
    )


async def disable_document(
    *,
    document_id: str,
    reason: str,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
) -> DocumentDetail:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            row = await _fetch_detail(conn, doc_id, lock=True)
            _require_revision(int(row["revision"]), expected_revision)
            if row["publish_status"] != "published":
                raise AppError(409, "INVALID_TRANSITION", "仅已发布文档可停用")
            await conn.execute(
                "UPDATE public.documents SET publish_status = 'disabled', revision = revision + 1, "
                "updated_at = now() WHERE id = $1",
                doc_id,
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.disable",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={"reason": reason, "versionNo": row["version_no"]},
            )
            fresh = await _fetch_detail(conn, doc_id)
    return _row_detail(fresh)


async def delete_document(
    *, document_id: str, actor_id: int, request_id: str, if_match: str | None = None
) -> None:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            row = await _fetch_detail(conn, doc_id, lock=True)
            _require_revision(int(row["revision"]), expected_revision)
            if row["publish_status"] == "deleted":
                raise AppError(404, "NOT_FOUND", "文档不存在")
            await conn.execute(
                "UPDATE public.documents SET publish_status = 'deleted', deleted_at = now(), "
                "revision = revision + 1, updated_at = now() WHERE id = $1",
                doc_id,
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.delete",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={"versionNo": row["version_no"]},
            )


async def _draft_version(
    conn: asyncpg.Connection, document_id: int, version_no: int | None = None
) -> tuple[asyncpg.Record, asyncpg.Record]:
    doc = await conn.fetchrow(
        "SELECT * FROM public.documents WHERE id = $1 FOR UPDATE", document_id
    )
    if doc is None or doc["publish_status"] == "deleted":
        raise AppError(404, "NOT_FOUND", "文档不存在")
    version_no = doc["candidate_version"] if version_no is None else version_no
    version = await conn.fetchrow(
        "SELECT * FROM public.document_versions WHERE document_id = $1 AND version_no = $2",
        document_id,
        version_no,
    )
    if version is None:
        raise AppError(404, "NOT_FOUND", "版本不存在")
    if version["published_at"] is not None:
        raise AppError(409, "NOT_DRAFT", "仅草稿修订允许编辑知识块")
    if version_no != doc["candidate_version"]:
        raise AppError(409, "NOT_DRAFT", "仅当前候选稿允许编辑知识块")
    if version["status"] in {"pending", "processing"}:
        raise AppError(409, "PROCESSING", "候选稿仍在处理中")
    return doc, version


def _chunk_out(row: asyncpg.Record) -> dict[str, Any]:
    return ChunkOut(
        id=str(row["id"]),
        documentId=str(row["document_id"]),
        versionNo=row["version_no"],
        chunkIndex=row["chunk_index"],
        sectionTitle=row["section_title"],
        pageStart=row["page_no"],
        pageEnd=row["page_end"],
        charStart=row["char_start"],
        charEnd=row["char_end"],
        content=row["content"],
        revision=row["revision"],
    ).model_dump(by_alias=True)


async def _reindex_chunks(
    conn: asyncpg.Connection, document_id: int, version_no: int
) -> list[asyncpg.Record]:
    rows = await conn.fetch(
        "SELECT * FROM public.chunks WHERE document_id = $1 AND version_no = $2 "
        "AND NOT is_deleted ORDER BY chunk_index ASC, id ASC",
        document_id,
        version_no,
    )
    max_index = int(
        await conn.fetchval(
            "SELECT COALESCE(max(chunk_index), 0) FROM public.chunks "
            "WHERE document_id = $1 AND version_no = $2",
            document_id,
            version_no,
        )
    )
    await conn.execute(
        "UPDATE public.chunks SET chunk_index = chunk_index + $3 "
        "WHERE document_id = $1 AND version_no = $2 AND NOT is_deleted",
        document_id,
        version_no,
        max_index + 1_000_000,
    )
    for index, row in enumerate(rows, start=1):
        await conn.execute(
            "UPDATE public.chunks SET chunk_index = $2 WHERE id = $1", row["id"], index
        )
    return await conn.fetch(
        "SELECT * FROM public.chunks WHERE document_id = $1 AND version_no = $2 "
        "AND NOT is_deleted ORDER BY chunk_index ASC, id ASC",
        document_id,
        version_no,
    )


LOAD_ACTIVE_MODEL_ID_SQL = (
    "SELECT CASE WHEN to_regclass('public.embedding_space_state') IS NULL THEN 'local-hash-v1' "
    "ELSE COALESCE((SELECT active_model_id FROM public.embedding_space_state WHERE id = 1), "
    "'local-hash-v1') END"
)


async def load_active_model_id(conn: asyncpg.Connection) -> str:
    """读取 DB 当前激活向量空间模型标识（未建表库回退 local-hash-v1）。"""

    return str(await conn.fetchval(LOAD_ACTIVE_MODEL_ID_SQL))


async def _after_chunk_change(
    conn: asyncpg.Connection,
    *,
    document_id: int,
    version: asyncpg.Record,
    actor_id: int,
    request_id: str,
    action: str,
    target_id: int,
    extra: dict[str, Any] | None = None,
) -> None:
    # H7：草稿编辑事务内绝不做嵌入 HTTP 推理，仅按 DB 激活空间统计脏块并由 Worker 事务外补齐。
    active_model = await load_active_model_id(conn)
    stats = await conn.fetchrow(
        "SELECT count(*) AS total, count(*) FILTER ("
        "WHERE embedding IS NOT NULL AND embedding_model = $3"
        ") AS matched FROM public.chunks WHERE document_id = $1 "
        "AND version_no = $2 AND NOT is_deleted",
        document_id,
        version["version_no"],
        active_model,
    )
    count = int(stats["total"]) if stats else 0
    dirty = count == 0 or int(stats["matched"]) != count
    if count:
        await conn.execute(
            "UPDATE public.document_versions SET status = 'ready', stage = $3, "
            "chunk_count = $2, error_code = NULL, error_msg = NULL, "
            "embedding_model = CASE WHEN $5 THEN embedding_model ELSE $4 END, "
            "revision = revision + 1, updated_at = now() WHERE id = $1",
            version["id"],
            count,
            "indexing" if dirty else "ready",
            active_model,
            dirty,
        )
    else:
        await conn.execute(
            "UPDATE public.document_versions SET status = 'failed', stage = 'empty', progress = 0, "
            "chunk_count = 0, error_code = 'NO_TEXT', error_msg = '知识块为空，需新增或重新解析', "
            "revision = revision + 1, updated_at = now() "
            "WHERE document_id = $1 AND version_no = $2",
            document_id,
            version["version_no"],
        )
        await conn.execute(
            "UPDATE public.documents SET status = 'failed', "
            "error_msg = '知识块为空，需新增或重新解析', revision = revision + 1, "
            "updated_at = now() WHERE id = $1",
            document_id,
        )
    if count:
        await conn.execute(
            "UPDATE public.documents SET status = 'ready', error_msg = NULL, "
            "revision = revision + 1, updated_at = now() WHERE id = $1",
            document_id,
        )
    await _audit(
        conn,
        actor_id=actor_id,
        action=action,
        target_type="chunk",
        target_id=target_id,
        request_id=request_id,
        detail={"documentId": document_id, "versionNo": version["version_no"], **(extra or {})},
    )


async def list_chunks(
    *, document_id: str, version_no: int | None, page: int, page_size: int
) -> dict[str, Any]:
    doc_id = _bigint(document_id)
    async with _db() as conn:
        doc = await _fetch_detail(conn, doc_id)
        if doc["publish_status"] == "deleted":
            raise AppError(404, "NOT_FOUND", "文档不存在")
        selected = doc["candidate_version"] if version_no is None else version_no
        version = await conn.fetchrow(
            "SELECT * FROM public.document_versions WHERE document_id = $1 AND version_no = $2",
            doc_id,
            selected,
        )
        if version is None:
            raise AppError(404, "NOT_FOUND", "版本不存在")
        total = int(
            await conn.fetchval(
                "SELECT count(*) FROM public.chunks WHERE document_id = $1 AND version_no = $2 "
                "AND NOT is_deleted",
                doc_id,
                selected,
            )
        )
        rows = await conn.fetch(
            "SELECT * FROM public.chunks WHERE document_id = $1 AND version_no = $2 "
            "AND NOT is_deleted ORDER BY chunk_index ASC LIMIT $3 OFFSET $4",
            doc_id,
            selected,
            page_size,
            (page - 1) * page_size,
        )
    return {
        "items": [_chunk_out(row) for row in rows],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "versionNo": selected,
        "revision": version["revision"],
    }


async def add_chunk(
    *,
    document_id: str,
    body: AddChunkRequest,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
) -> ChunkOut:
    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    if body.char_end <= body.char_start:
        raise AppError(422, "INVALID_BOUNDARY", "charEnd 必须大于 charStart")
    async with _db() as conn:
        async with conn.transaction():
            _, version = await _draft_version(conn, doc_id, body.version_no)
            _require_revision(int(version["revision"]), expected_revision)
            text = version["extracted_text"]
            if text is None or body.char_end > len(text):
                raise AppError(422, "INVALID_BOUNDARY", "知识块坐标越界")
            content = text[body.char_start : body.char_end]
            if not content.strip():
                raise AppError(422, "INVALID_BOUNDARY", "知识块内容不得为空")
            next_index = int(
                await conn.fetchval(
                    "SELECT COALESCE(max(chunk_index), 0) + 1 FROM public.chunks "
                    "WHERE document_id = $1 AND version_no = $2 AND NOT is_deleted",
                    doc_id,
                    body.version_no,
                )
            )
            search_text, token_count = search_index_fields(content)
            row = await conn.fetchrow(
                """
                INSERT INTO public.chunks (
                    document_id, version_no, chunk_index, section_title,
                    char_start, char_end, content, source_text, search_text,
                    token_count
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$7,$8,$9)
                RETURNING *
                """,
                doc_id,
                body.version_no,
                next_index,
                body.section_title,
                body.char_start,
                body.char_end,
                content,
                search_text,
                token_count,
            )
            await _after_chunk_change(
                conn,
                document_id=doc_id,
                version=version,
                actor_id=actor_id,
                request_id=request_id,
                action="chunk.create",
                target_id=int(row["id"]),
                extra={"chunkIndex": next_index},
            )
    return _chunk_out(row)


async def _get_draft_chunk(
    conn: asyncpg.Connection, chunk_id: int
) -> tuple[asyncpg.Record, asyncpg.Record, asyncpg.Record]:
    chunk = await conn.fetchrow("SELECT * FROM public.chunks WHERE id = $1", chunk_id)
    if chunk is None or chunk["is_deleted"]:
        raise AppError(404, "NOT_FOUND", "知识块不存在")
    doc, version = await _draft_version(conn, int(chunk["document_id"]), int(chunk["version_no"]))
    return doc, version, chunk


async def edit_chunk(
    *,
    chunk_id: str,
    body: EditChunkRequest,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
) -> ChunkOut:
    cid = _bigint(chunk_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            _, version, chunk = await _get_draft_chunk(conn, cid)
            _require_revision(int(chunk["revision"]), expected_revision)
            new_content = (
                body.content.strip() if body.content is not None else str(chunk["content"])
            )
            new_title = (
                body.section_title
                if "section_title" in body.model_fields_set
                else chunk["section_title"]
            )
            if not new_content:
                raise AppError(422, "INVALID_BOUNDARY", "知识块内容不得为空")
            search_text, token_count = search_index_fields(new_content)
            row = await conn.fetchrow(
                "UPDATE public.chunks SET content = $2, section_title = $3, "
                "search_text = $4, token_count = $5, edit_reason = $6, "
                "embedding = NULL, embedding_model = NULL, "
                "shadow_embedding = NULL, shadow_embedding_model = NULL, "
                "revision = revision + 1, updated_at = now() "
                "WHERE id = $1 RETURNING *",
                cid,
                new_content,
                new_title,
                search_text,
                token_count,
                body.reason.strip(),
            )
            await _after_chunk_change(
                conn,
                document_id=int(chunk["document_id"]),
                version=version,
                actor_id=actor_id,
                request_id=request_id,
                action="chunk.edit",
                target_id=cid,
                extra={"reason": body.reason.strip()},
            )
    return _chunk_out(row)


async def delete_chunk(
    *, chunk_id: str, actor_id: int, request_id: str, if_match: str | None = None
) -> None:
    cid = _bigint(chunk_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            _, version, chunk = await _get_draft_chunk(conn, cid)
            _require_revision(int(chunk["revision"]), expected_revision)
            await conn.execute(
                "UPDATE public.chunks SET is_deleted = true, embedding = NULL, "
                "embedding_model = NULL, shadow_embedding = NULL, "
                "shadow_embedding_model = NULL, revision = revision + 1, "
                "updated_at = now() WHERE id = $1",
                cid,
            )
            await _reindex_chunks(conn, int(chunk["document_id"]), int(chunk["version_no"]))
            await _after_chunk_change(
                conn,
                document_id=int(chunk["document_id"]),
                version=version,
                actor_id=actor_id,
                request_id=request_id,
                action="chunk.delete",
                target_id=cid,
            )


def _merge_texts(left: str, right: str) -> str:
    max_overlap = min(80, len(left), len(right))
    for size in range(max_overlap, 0, -1):
        if left.endswith(right[:size]):
            return left + right[size:]
    return left + "\n" + right


async def merge_chunks(*, body: MergeChunksRequest, actor_id: int, request_id: str) -> ChunkOut:
    ids = [_bigint(value) for value in body.chunk_ids]
    if len(set(ids)) != len(ids):
        raise AppError(422, "INVALID_BOUNDARY", "chunkIds 不得重复")
    async with _db() as conn:
        async with conn.transaction():
            chunks = await conn.fetch(
                "SELECT * FROM public.chunks WHERE id = ANY($1::bigint[]) ORDER BY id", ids
            )
            by_id = {int(row["id"]): row for row in chunks}
            if any(cid not in by_id or by_id[cid]["is_deleted"] for cid in ids):
                raise AppError(404, "NOT_FOUND", "知识块不存在")
            first = by_id[ids[0]]
            _, version = await _draft_version(
                conn, int(first["document_id"]), int(first["version_no"])
            )
            if body.revision != version["revision"]:
                raise AppError(409, "REVISION_CONFLICT", "候选稿版本已变化，请刷新后重试")
            ordered = [by_id[cid] for cid in ids]
            if any(
                row["document_id"] != first["document_id"]
                or row["version_no"] != first["version_no"]
                for row in ordered
            ):
                raise AppError(422, "INVALID_BOUNDARY", "只能合并同文档同版本知识块")
            indexes = [int(row["chunk_index"]) for row in ordered]
            if indexes != list(range(indexes[0], indexes[0] + len(indexes))):
                raise AppError(422, "NOT_ADJACENT", "仅允许按顺序合并相邻知识块")
            merged = str(ordered[0]["content"])
            for row in ordered[1:]:
                merged = _merge_texts(merged, str(row["content"]))
            if not merged.strip():
                raise AppError(422, "INVALID_BOUNDARY", "合并结果为空")
            merged_search, merged_tokens = search_index_fields(merged)
            updated = await conn.fetchrow(
                "UPDATE public.chunks SET content = $2, search_text = $3, token_count = $4, "
                "edit_reason = $5, page_no = $6, page_end = $7, char_start = $8, char_end = $9, "
                "embedding = NULL, embedding_model = NULL, "
                "shadow_embedding = NULL, shadow_embedding_model = NULL, "
                "revision = revision + 1, updated_at = now() WHERE id = $1 RETURNING *",
                ids[0],
                merged,
                merged_search,
                merged_tokens,
                (body.reason or "合并相邻知识块").strip(),
                ordered[0]["page_no"],
                ordered[-1]["page_end"],
                ordered[0]["char_start"],
                ordered[-1]["char_end"],
            )
            await conn.execute(
                "UPDATE public.chunks SET is_deleted = true, embedding = NULL, "
                "embedding_model = NULL, shadow_embedding = NULL, "
                "shadow_embedding_model = NULL, revision = revision + 1, "
                "updated_at = now() WHERE id = ANY($1::bigint[]) AND id <> $2",
                ids[1:],
                ids[0],
            )
            await _reindex_chunks(conn, int(first["document_id"]), int(first["version_no"]))
            updated = await conn.fetchrow(
                "SELECT * FROM public.chunks WHERE id = $1", int(updated["id"])
            )
            await _after_chunk_change(
                conn,
                document_id=int(first["document_id"]),
                version=version,
                actor_id=actor_id,
                request_id=request_id,
                action="chunk.merge",
                target_id=ids[0],
                extra={"mergedIds": ids[1:], "reason": body.reason},
            )
    return _chunk_out(updated)


async def split_chunk(
    *, chunk_id: str, body: SplitChunkRequest, actor_id: int, request_id: str
) -> list[ChunkOut]:
    cid = _bigint(chunk_id)
    async with _db() as conn:
        async with conn.transaction():
            _, version, chunk = await _get_draft_chunk(conn, cid)
            if body.revision != version["revision"]:
                raise AppError(409, "REVISION_CONFLICT", "候选稿版本已变化，请刷新后重试")
            content = str(chunk["content"])
            if body.offset <= 0 or body.offset >= len(content):
                raise AppError(422, "INVALID_BOUNDARY", "offset 必须严格位于正文内部")
            left, right = content[: body.offset], content[body.offset :]
            if not left.strip() or not right.strip():
                raise AppError(422, "INVALID_BOUNDARY", "拆分不得产生空知识块")
            boundary = int(chunk["char_start"]) + body.offset
            if boundary <= chunk["char_start"] or boundary >= chunk["char_end"]:
                raise AppError(422, "INVALID_BOUNDARY", "拆分坐标越界")
            left_search, left_tokens = search_index_fields(left)
            right_search, right_tokens = search_index_fields(right)
            await conn.execute(
                "UPDATE public.chunks SET content = $2, search_text = $3, token_count = $4, "
                "edit_reason = $5, char_end = $6, embedding = NULL, embedding_model = NULL, "
                "shadow_embedding = NULL, shadow_embedding_model = NULL, "
                "revision = revision + 1, updated_at = now() WHERE id = $1",
                cid,
                left,
                left_search,
                left_tokens,
                (body.reason or "拆分知识块").strip(),
                boundary,
            )
            max_index = int(
                await conn.fetchval(
                    "SELECT COALESCE(max(chunk_index), 0) FROM public.chunks "
                    "WHERE document_id = $1 AND version_no = $2",
                    chunk["document_id"],
                    chunk["version_no"],
                )
            )
            await conn.execute(
                "UPDATE public.chunks SET chunk_index = chunk_index + $5 "
                "WHERE document_id = $1 AND version_no = $2 AND NOT is_deleted "
                "AND id <> $3 AND chunk_index > $4",
                chunk["document_id"],
                chunk["version_no"],
                cid,
                chunk["chunk_index"],
                max_index + 1_000_000,
            )
            new_id = await conn.fetchval(
                """
                INSERT INTO public.chunks (
                    document_id, version_no, chunk_index, section_title,
                    page_no, page_end, char_start, char_end, content,
                    source_text, search_text, token_count, edit_reason
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                RETURNING id
                """,
                chunk["document_id"],
                chunk["version_no"],
                int(chunk["chunk_index"]) + 1,
                chunk["section_title"],
                chunk["page_no"],
                chunk["page_end"],
                boundary,
                chunk["char_end"],
                right,
                right,
                right_search,
                right_tokens,
                (body.reason or "拆分知识块").strip(),
            )
            await _reindex_chunks(conn, int(chunk["document_id"]), int(chunk["version_no"]))
            rows = await conn.fetch(
                "SELECT * FROM public.chunks WHERE id = ANY($1::bigint[]) ORDER BY chunk_index",
                [cid, int(new_id)],
            )
            await _after_chunk_change(
                conn,
                document_id=int(chunk["document_id"]),
                version=version,
                actor_id=actor_id,
                request_id=request_id,
                action="chunk.split",
                target_id=cid,
                extra={"offset": body.offset, "reason": body.reason},
            )
    return [_chunk_out(row) for row in rows]


async def list_versions(*, document_id: str, page: int, page_size: int) -> dict[str, Any]:
    doc_id = _bigint(document_id)
    async with _db() as conn:
        doc = await conn.fetchrow("SELECT id FROM public.documents WHERE id = $1", doc_id)
        if doc is None:
            raise AppError(404, "NOT_FOUND", "文档不存在")
        total = int(
            await conn.fetchval(
                "SELECT count(*) FROM public.document_versions WHERE document_id = $1", doc_id
            )
        )
        rows = await conn.fetch(
            "SELECT * FROM public.document_versions WHERE document_id = $1 "
            "ORDER BY version_no DESC LIMIT $2 OFFSET $3",
            doc_id,
            page_size,
            (page - 1) * page_size,
        )
    return {
        "items": [
            VersionOut(
                id=str(row["id"]),
                documentId=str(row["document_id"]),
                versionNo=row["version_no"],
                changeType=row["change_type"],
                summary=row["summary"],
                status=row["status"],
                stage=row["stage"],
                progress=row["progress"],
                chunkCount=row["chunk_count"],
                fileName=row["file_name"],
                fileType=row["file_type"],
                fileSize=row["file_size"],
                createdAt=row["created_at"],
                publishedAt=row["published_at"],
                issuer=row["issuer"],
                docKind=row["doc_kind"],
            ).model_dump(by_alias=True)
            for row in rows
        ],
        "page": page,
        "pageSize": page_size,
        "total": total,
    }


async def rollback_document(
    *,
    document_id: str,
    version_no: int,
    body: RollbackRequest,
    actor_id: int,
    request_id: str,
    if_match: str | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """API-048：复制指定 ready 历史修订的块快照为新候选；不改写旧修订/旧引用，发布仍需另行确认。"""

    doc_id = _bigint(document_id)
    expected_revision = parse_if_match(if_match)
    async with _db() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                "SELECT * FROM public.documents WHERE id=$1 FOR UPDATE", doc_id
            )
            if doc is None or doc["publish_status"] == "deleted":
                raise AppError(404, "NOT_FOUND", "文档不存在")
            _require_revision(int(doc["revision"]), expected_revision)
            if doc["status"] in {"pending", "processing"}:
                raise AppError(409, "PROCESSING", "文档当前任务占用中")
            source = await conn.fetchrow(
                "SELECT * FROM public.document_versions WHERE document_id=$1 AND version_no=$2",
                doc_id,
                version_no,
            )
            if source is None:
                raise AppError(404, "NOT_FOUND", "目标修订版本不存在")
            if source["status"] != "ready" or source["chunk_count"] <= 0:
                raise AppError(409, "NOT_READY", "仅 ready 且已建立索引的历史修订可恢复")
            storage = (_storage_root() / str(source["storage_path"])).resolve()
            if _storage_root().resolve() not in storage.parents or not storage.is_file():
                raise AppError(409, "NOT_READY", "目标修订原件不可用，无法恢复")
            source_chunks = await conn.fetch(
                "SELECT * FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
                "AND NOT is_deleted ORDER BY chunk_index ASC, id ASC",
                doc_id,
                version_no,
            )
            if not _rollback_chunk_rows_valid(source_chunks, int(source["chunk_count"])):
                raise AppError(
                    409,
                    "NOT_READY",
                    "历史版本块资产不完整（块数/正文/定位/向量缺失），禁止回滚",
                )
            model_name = str(source["embedding_model"] or embedding_model_name(get_settings()))
            version_id, new_version_no, _ = await _create_version_row(
                conn,
                document_id=doc_id,
                dept_id=int(source["dept_id"]),
                topic_id=int(source["topic_id"]),
                actor_id=actor_id,
                title=str(source["title"]),
                file_name=str(source["file_name"]),
                file_type=str(source["file_type"]),
                data=None,
                change_type="rollback",
                summary=body.reason,
                source=source,
                reuse_storage=True,
                task_key=(
                    f"{idempotency_key}:rollback:{doc_id}:{version_no}" if idempotency_key else None
                ),
            )
            for row in source_chunks:
                await conn.execute(
                    """
                    INSERT INTO public.chunks (
                        document_id, version_no, chunk_index, section_title,
                        page_no, page_end, char_start, char_end, content,
                        source_text, search_text, token_count, revision, embedding,
                        embedding_model, source_locator, edit_reason
                    ) VALUES (
                        $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,
                        $14::text::vector,$15,$16::jsonb,$17
                    )
                    """,
                    doc_id,
                    new_version_no,
                    int(row["chunk_index"]),
                    row["section_title"],
                    row["page_no"],
                    row["page_end"],
                    int(row["char_start"]),
                    int(row["char_end"]),
                    str(row["content"]),
                    str(row["source_text"]),
                    str(row["search_text"]),
                    int(row["token_count"]),
                    int(row["revision"]),
                    _embedding_text(row["embedding"]),
                    model_name,
                    _jsonb_text(row["source_locator"]),
                    row["edit_reason"],
                )
            await conn.execute(
                "UPDATE public.document_versions SET chunk_count=$2, extracted_text=$3, "
                "embedding_model=$4, stage='queued', progress=0, status='pending', "
                "error_code=NULL, error_msg=NULL WHERE id=$1",
                version_id,
                len(source_chunks),
                source["extracted_text"],
                model_name,
            )
            revision = int(
                await conn.fetchval(
                    "UPDATE public.documents SET candidate_version=$2, status='pending', "
                    "error_msg=NULL, revision=revision+1, updated_at=now(), "
                    "issuer=CASE WHEN current_version IS NULL THEN (SELECT issuer FROM "
                    "public.document_versions WHERE document_id=$1 AND version_no=$2) "
                    "ELSE issuer END, "
                    "doc_kind=CASE WHEN current_version IS NULL THEN (SELECT doc_kind FROM "
                    "public.document_versions WHERE document_id=$1 AND version_no=$2) "
                    "ELSE doc_kind END WHERE id=$1 RETURNING revision",
                    doc_id,
                    new_version_no,
                )
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.rollback",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={
                    "sourceVersionNo": version_no,
                    "versionNo": new_version_no,
                    "taskId": str(version_id),
                    "reason": body.reason,
                    "revision": revision,
                    "copiedChunkCount": len(source_chunks),
                },
            )
    return {
        "taskId": str(version_id),
        "documentId": str(doc_id),
        "versionNo": new_version_no,
        "sourceVersionNo": version_no,
        "status": "pending",
    }


def _chunk_diff_item(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "chunkIndex": row["chunk_index"],
        "sectionTitle": row["section_title"],
        "pageStart": row["page_no"],
        "pageEnd": row["page_end"],
        "charStart": row["char_start"],
        "charEnd": row["char_end"],
        "content": row["content"],
        "revision": row["revision"],
    }


async def diff_document_versions(
    *,
    document_id: str,
    from_version: int,
    to_version: int,
    actor_id: int,
    request_id: str,
) -> dict[str, Any]:
    """API-079：版本块按 chunkIndex 对齐比较正文/章节/页码与字符偏移，另比较政策差异。"""

    doc_id = _bigint(document_id)
    async with _db() as conn:
        async with conn.transaction():
            doc = await conn.fetchrow(
                "SELECT id,title,publish_status FROM public.documents WHERE id=$1", doc_id
            )
            if doc is None or doc["publish_status"] == "deleted":
                raise AppError(404, "NOT_FOUND", "文档不存在")
            versions = await conn.fetch(
                "SELECT * FROM public.document_versions "
                "WHERE document_id=$1 AND version_no = ANY($2::integer[])",
                doc_id,
                [from_version, to_version],
            )
            by_no = {int(row["version_no"]): row for row in versions}
            if from_version not in by_no or to_version not in by_no:
                raise AppError(404, "NOT_FOUND", "待比较的版本不存在")
            source = by_no[from_version]
            target = by_no[to_version]
            source_chunks = {
                int(row["chunk_index"]): row
                for row in await conn.fetch(
                    "SELECT * FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
                    "AND NOT is_deleted ORDER BY chunk_index ASC,id ASC",
                    doc_id,
                    from_version,
                )
            }
            target_chunks = {
                int(row["chunk_index"]): row
                for row in await conn.fetch(
                    "SELECT * FROM public.chunks WHERE document_id=$1 AND version_no=$2 "
                    "AND NOT is_deleted ORDER BY chunk_index ASC,id ASC",
                    doc_id,
                    to_version,
                )
            }
            added = [
                _chunk_diff_item(target_chunks[index])
                for index in sorted(target_chunks.keys() - source_chunks.keys())
            ]
            removed = [
                _chunk_diff_item(source_chunks[index])
                for index in sorted(source_chunks.keys() - target_chunks.keys())
            ]
            changed: list[dict[str, Any]] = []
            compare_fields = (
                ("content", "content"),
                ("section_title", "sectionTitle"),
                ("page_no", "pageStart"),
                ("page_end", "pageEnd"),
                ("char_start", "charStart"),
                ("char_end", "charEnd"),
            )
            for index in sorted(source_chunks.keys() & target_chunks.keys()):
                before, after = source_chunks[index], target_chunks[index]
                changed_fields = [
                    alias for column, alias in compare_fields if before[column] != after[column]
                ]
                if changed_fields:
                    changed.append(
                        {
                            "chunkIndex": index,
                            "from": _chunk_diff_item(before),
                            "to": _chunk_diff_item(after),
                            "changedFields": changed_fields,
                        }
                    )
            fields = (
                ("title", "title"),
                ("deptId", "dept_id"),
                ("topicId", "topic_id"),
                ("policyNo", "policy_no"),
                ("sourceUrl", "source_url"),
                ("issuedOn", "issued_on"),
                ("validFrom", "valid_from"),
                ("validTo", "valid_to"),
                ("audiences", "audiences"),
                ("grades", "grades"),
                ("campuses", "campuses"),
                ("supersedesId", "supersedes_id"),
            )

            def normalized(value: Any, alias: str) -> Any:
                if isinstance(value, date):
                    return value.isoformat()
                if isinstance(value, list):
                    return list(value)
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and alias in {"deptId", "topicId", "supersedesId"}
                ):
                    return str(value)
                return value

            policy_diff: dict[str, dict[str, Any]] = {}
            for alias, column in fields:
                before_value, after_value = source[column], target[column]
                if before_value != after_value:
                    policy_diff[alias] = {
                        "from": normalized(before_value, alias),
                        "to": normalized(after_value, alias),
                    }
            # FAQ 绑定具体 document_id/version_no。从基准版本 from_version 切换/回滚后，
            # 绑定该版本的未归档 FAQ 将偏离 current_version（0014 触发器会把已发布项转 review），
            # 因此 relatedFaqCount 精确统计 from_version 上 deleted_at IS NULL 的 FAQ 数。
            related_faq_count = int(
                await conn.fetchval(
                    """
                    SELECT count(*) FROM public.faqs
                    WHERE document_id = $1 AND version_no = $2 AND deleted_at IS NULL
                    """,
                    doc_id,
                    from_version,
                )
            )
            await _audit(
                conn,
                actor_id=actor_id,
                action="document.version_diff",
                target_type="document",
                target_id=doc_id,
                request_id=request_id,
                detail={"from": from_version, "to": to_version},
            )
    return {
        "documentId": str(doc_id),
        "fromVersionNo": from_version,
        "toVersionNo": to_version,
        "added": added,
        "removed": removed,
        "changed": changed,
        "policyDiff": policy_diff,
        "relatedFaqCount": related_faq_count,
        "faqComparisonAvailable": True,
        "faqUnavailableReason": None,
    }
