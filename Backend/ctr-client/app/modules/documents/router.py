"""G2-C 文档管理接口（管理员统一 JWT 鉴权、If-Match 与 POST 幂等）。"""

from __future__ import annotations

from hashlib import sha256
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.modules.documents import service
from app.modules.documents.idempotency import run_idempotent
from app.modules.documents.schemas import (
    AddChunkRequest,
    ChunkOperationOut,
    ChunkOut,
    DisableRequest,
    DocumentDetail,
    DocumentPage,
    DocumentPatch,
    EditChunkRequest,
    MergeChunksRequest,
    PublishOut,
    PublishRequest,
    ReprocessRequest,
    RollbackRequest,
    SplitChunkRequest,
    VersionDiffOut,
)

router = APIRouter(tags=["管理端·文档与知识块"], dependencies=[Depends(require_admin_principal)])
MAX_READ = service.MAX_UPLOAD_BYTES + 1


def _actor(principal: AdminPrincipal) -> int:
    return int(principal.subject)


def _rid(request: Request) -> str:
    return str(request.state.request_id)


def _header(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")
    return values[0] if values else None


def _idempotency_key(request: Request, value: str | None) -> str:
    _header(request, "Idempotency-Key")
    return parse_idempotency_key(value)


def _if_match(request: Request, value: str | None) -> str:
    _header(request, "If-Match")
    service.parse_if_match(value)
    return value or ""


@router.post("/documents/upload", status_code=202)
async def upload_documents(
    request: Request,
    principal: AdminPrincipal,
    files: Annotated[list[UploadFile], File()],
    dept_id: Annotated[str, Form(alias="deptId")],
    topic_id: Annotated[str, Form(alias="topicId")],
    doc_kind: Annotated[str, Form(alias="docKind")] = "policy",
    issuer: Annotated[str | None, Form(alias="issuer")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-032：批量上传 1～10 份，逐件校验，部分受理返回 202。"""

    key = _idempotency_key(request, idempotency_key)
    if not 1 <= len(files) <= service.MAX_UPLOAD_FILES:
        raise AppError(422, "VALIDATION_ERROR", "每批必须上传 1～10 份文件")
    normalized_doc_kind = service.normalize_doc_kind(doc_kind)
    normalized_issuer = service.normalize_issuer(issuer)
    payload: list[tuple[str, str, bytes]] = []
    for item in files:
        data = await item.read(MAX_READ)
        payload.append((item.filename or "", item.content_type or "", data))
        await item.close()
    fingerprint = [
        [name, content_type, len(data), sha256(data).hexdigest()]
        for name, content_type, data in payload
    ]

    async def operation() -> tuple[int, Any]:
        return 202, await service.upload_documents(
            files=payload,
            dept_id=dept_id,
            topic_id=topic_id,
            doc_kind=normalized_doc_kind,
            issuer=normalized_issuer,
            actor_id=_actor(principal),
            request_id=_rid(request),
            idempotency_key=key,
        )

    status, body = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload={
            "deptId": dept_id,
            "topicId": topic_id,
            "docKind": normalized_doc_kind,
            "issuer": normalized_issuer,
            "files": fingerprint,
        },
        operation=operation,
    )
    return JSONResponse(status_code=status, content=body)


@router.get("/documents", response_model=DocumentPage)
async def list_documents(
    keyword: str | None = None,
    status: str | None = None,
    publish_status: Annotated[str | None, Query(alias="publishStatus")] = None,
    dept_id: Annotated[str | None, Query(alias="deptId")] = None,
    topic_id: Annotated[str | None, Query(alias="topicId")] = None,
    doc_kind: Annotated[str | None, Query(alias="docKind")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Any:
    """API-033：按关键词、状态、发布状态、部门、主题、内容性质分页筛选文档。"""

    return await service.list_documents(
        keyword=keyword,
        status=status,
        publish_status=publish_status,
        dept_id=dept_id,
        topic_id=topic_id,
        doc_kind=doc_kind,
        page=page,
        page_size=page_size,
    )


@router.get("/documents/{id}", response_model=DocumentDetail)
async def get_document(
    id: str = Path(description="文档 ID"),
    include_extracted_text: Annotated[bool, Query(alias="includeExtractedText")] = False,
) -> DocumentDetail:
    """API-034：读取候选稿进度与线上发布版本。"""

    return await service.get_document(id, include_extracted_text=include_extracted_text)


@router.patch("/documents/{id}", response_model=DocumentDetail)
async def patch_document(
    body: DocumentPatch,
    request: Request,
    principal: AdminPrincipal,
    id: str = Path(description="文档 ID"),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> DocumentDetail:
    """API-035：If-Match 乐观锁局部更新候选稿元数据。"""

    return await service.patch_document(
        document_id=id,
        body=body,
        actor_id=_actor(principal),
        request_id=_rid(request),
        if_match=_if_match(request, if_match),
    )


@router.delete("/documents/{id}", status_code=204)
async def delete_document(
    request: Request,
    principal: AdminPrincipal,
    id: str = Path(description="文档 ID"),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    """API-036：If-Match 软删文档并立即退出检索。"""

    await service.delete_document(
        document_id=id,
        actor_id=_actor(principal),
        request_id=_rid(request),
        if_match=_if_match(request, if_match),
    )
    return Response(status_code=204)


@router.post("/documents/{id}/publish", response_model=PublishOut)
async def publish_document(
    id: str,
    body: PublishRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-037：If-Match + Idempotency-Key 原子发布候选稿。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)

    async def operation() -> tuple[int, Any]:
        return 200, await service.publish_document(
            document_id=id,
            body=body,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.post("/documents/{id}/disable", response_model=DocumentDetail)
async def disable_document(
    id: str,
    body: DisableRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-038：If-Match + Idempotency-Key 即时停用已发布文档。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)

    async def operation() -> tuple[int, Any]:
        return 200, await service.disable_document(
            document_id=id,
            reason=body.reason,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.post("/documents/{id}/reprocess", status_code=202)
async def reprocess_document(
    id: str,
    _body: ReprocessRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-039：If-Match + Idempotency-Key 新建候选修订并返回 202 任务号。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)

    async def operation() -> tuple[int, Any]:
        return 202, await service.reprocess_document(
            document_id=id,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
            idempotency_key=key,
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload={},
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.get("/documents/{id}/chunks")
async def list_chunks(
    id: str,
    version_no: Annotated[int | None, Query(alias="versionNo", ge=1)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Any:
    """API-040：按 chunkIndex 升序分页查看草稿块与修订号。"""

    return await service.list_chunks(
        document_id=id, version_no=version_no, page=page, page_size=page_size
    )


@router.post("/documents/{id}/chunks", response_model=ChunkOut)
async def add_chunk(
    id: str,
    body: AddChunkRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-041：If-Match 草稿修订号 + 幂等新增知识块。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)

    async def operation() -> tuple[int, Any]:
        return 200, await service.add_chunk(
            document_id=id,
            body=body,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.patch("/chunks/{id}", response_model=ChunkOut)
async def edit_chunk(
    id: str,
    body: EditChunkRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Any:
    """API-042：If-Match 知识块修订号必填，编辑草稿块并保留原始片段。"""

    return await service.edit_chunk(
        chunk_id=id,
        body=body,
        actor_id=_actor(principal),
        request_id=_rid(request),
        if_match=_if_match(request, if_match),
    )


@router.delete("/chunks/{id}", status_code=204)
async def delete_chunk(
    id: str,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    """API-043：If-Match 软删草稿知识块并重新编号。"""

    await service.delete_chunk(
        chunk_id=id,
        actor_id=_actor(principal),
        request_id=_rid(request),
        if_match=_if_match(request, if_match),
    )
    return Response(status_code=204)


@router.post("/chunks/merge", response_model=ChunkOut)
async def merge_chunks(
    body: MergeChunksRequest,
    request: Request,
    principal: AdminPrincipal,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-044：按草稿 revision 合并同文同版相邻知识块。"""

    key = _idempotency_key(request, idempotency_key)

    async def operation() -> tuple[int, Any]:
        return 200, await service.merge_chunks(
            body=body, actor_id=_actor(principal), request_id=_rid(request)
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.post("/chunks/{id}/split", response_model=ChunkOperationOut)
async def split_chunk(
    id: str,
    body: SplitChunkRequest,
    request: Request,
    principal: AdminPrincipal,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-045：按草稿 revision + 块内 offset 拆分知识块。"""

    key = _idempotency_key(request, idempotency_key)

    async def operation() -> tuple[int, Any]:
        items = await service.split_chunk(
            chunk_id=id, body=body, actor_id=_actor(principal), request_id=_rid(request)
        )
        return 200, {"items": items}

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload=body.model_dump(mode="json", by_alias=True),
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.get("/documents/{id}/versions")
async def list_versions(
    id: str,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Any:
    """API-046：按版本号降序查看历史修订、来源与状态。"""

    return await service.list_versions(document_id=id, page=page, page_size=page_size)


@router.post("/documents/{id}/versions", status_code=202)
async def upload_alternative_version(
    id: str,
    request: Request,
    principal: AdminPrincipal,
    file: Annotated[UploadFile, File()],
    summary: Annotated[str | None, Form()] = None,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-047：If-Match + Idempotency-Key 上传替代原件，仅生成新候选稿。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)
    data = await file.read(MAX_READ)
    filename = file.filename or ""
    content_type = file.content_type or ""
    await file.close()

    async def operation() -> tuple[int, Any]:
        return 202, await service.create_alternative_version(
            document_id=id,
            filename=filename,
            content_type=content_type,
            data=data,
            summary=summary,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
            idempotency_key=key,
        )

    status, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload={
            "fileName": filename,
            "contentType": content_type,
            "size": len(data),
            "sha256": sha256(data).hexdigest(),
            "summary": summary,
        },
        operation=operation,
    )
    return JSONResponse(status_code=status, content=result)


@router.post("/documents/{id}/versions/{v}/rollback", status_code=202)
async def rollback_document(
    id: str,
    v: Annotated[int, Path(ge=1)],
    body: RollbackRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    """API-048：If-Match + Idempotency-Key，从历史 ready 修订生成更大版本号的新候选稿。"""

    key = _idempotency_key(request, idempotency_key)
    expected = _if_match(request, if_match)

    async def operation() -> tuple[int, Any]:
        return 202, await service.rollback_document(
            document_id=id,
            version_no=v,
            body=body,
            actor_id=_actor(principal),
            request_id=_rid(request),
            if_match=expected,
            idempotency_key=key,
        )

    status_code, result = await run_idempotent(
        actor_id=_actor(principal),
        path=request.url.path,
        key=key,
        payload={"versionNo": v, "reason": body.reason},
        operation=operation,
    )
    return JSONResponse(status_code=status_code, content=result)


@router.get("/documents/{id}/versions/diff", response_model=VersionDiffOut)
async def diff_document_versions(
    request: Request,
    principal: AdminPrincipal,
    id: Annotated[str, Path(description="文档 ID")],
    from_version: Annotated[int, Query(..., ge=1, alias="from")],
    to_version: Annotated[int, Query(..., ge=1, alias="to")],
) -> VersionDiffOut:
    """API-079：比较两版本块与政策差异，并统计基准版本（from）上未归档的关联 FAQ 数。"""

    return VersionDiffOut.model_validate(
        await service.diff_document_versions(
            document_id=id,
            from_version=from_version,
            to_version=to_version,
            actor_id=_actor(principal),
            request_id=_rid(request),
        )
    )
