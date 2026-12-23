"""G2-C 文档管理接口（管理员统一 JWT 鉴权）。"""

from __future__ import annotations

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
from app.modules.documents import service
from app.modules.documents.schemas import (
    AddChunkRequest,
    ChunkOperationOut,
    ChunkOut,
    DisableRequest,
    DocumentDetail,
    DocumentPatch,
    EditChunkRequest,
    MergeChunksRequest,
    PublishOut,
    PublishRequest,
    ReprocessRequest,
    SplitChunkRequest,
)

router = APIRouter(tags=["管理端·文档与知识块"], dependencies=[Depends(require_admin_principal)])
MAX_READ = service.MAX_UPLOAD_BYTES + 1


def _actor(principal: AdminPrincipal) -> int:
    return int(principal.subject)


def _rid(request: Request) -> str:
    return str(request.state.request_id)


@router.post("/documents/upload", status_code=202)
async def upload_documents(
    request: Request,
    principal: AdminPrincipal,
    files: Annotated[list[UploadFile], File()],
    dept_id: Annotated[str, Form(alias="deptId")],
    topic_id: Annotated[str, Form(alias="topicId")],
) -> Any:
    """API-032：批量上传 1～10 份，逐件校验，部分受理返回 202。"""

    if not 1 <= len(files) <= service.MAX_UPLOAD_FILES:
        from app.core.errors import AppError

        raise AppError(422, "VALIDATION_ERROR", "每批必须上传 1～10 份文件")
    payload: list[tuple[str, str, bytes]] = []
    for item in files:
        data = await item.read(MAX_READ)
        payload.append((item.filename or "", item.content_type or "", data))
        await item.close()
    result = await service.upload_documents(
        files=payload,
        dept_id=dept_id,
        topic_id=topic_id,
        actor_id=_actor(principal),
        request_id=_rid(request),
    )
    return JSONResponse(status_code=202, content=result)


@router.get("/documents")
async def list_documents(
    keyword: str | None = None,
    status: str | None = None,
    publish_status: Annotated[str | None, Query(alias="publishStatus")] = None,
    dept_id: Annotated[str | None, Query(alias="deptId")] = None,
    topic_id: Annotated[str | None, Query(alias="topicId")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Any:
    """API-033：按关键词、状态、发布状态、部门、主题分页筛选文档。"""

    return await service.list_documents(
        keyword=keyword,
        status=status,
        publish_status=publish_status,
        dept_id=dept_id,
        topic_id=topic_id,
        page=page,
        page_size=page_size,
    )


@router.get("/documents/{id}", response_model=DocumentDetail)
async def get_document(id: str = Path(description="文档 ID")) -> DocumentDetail:
    """API-034：读取处理稿/候选稿进度与线上发布版本；pending 时触发一次安全处理尝试。"""

    return await service.get_document(id)


@router.patch("/documents/{id}", response_model=DocumentDetail)
async def patch_document(
    body: DocumentPatch,
    request: Request,
    principal: AdminPrincipal,
    id: str = Path(description="文档 ID"),
) -> DocumentDetail:
    """API-035：局部更新候选稿标题、分类与政策元数据。"""

    return await service.patch_document(
        document_id=id,
        body=body,
        actor_id=_actor(principal),
        request_id=_rid(request),
    )


@router.delete("/documents/{id}", status_code=204)
async def delete_document(
    request: Request,
    principal: AdminPrincipal,
    id: str = Path(description="文档 ID"),
) -> Response:
    """API-036：软删文档，立即退出检索与浏览，保留 30 天清理窗口。"""

    await service.delete_document(
        document_id=id, actor_id=_actor(principal), request_id=_rid(request)
    )
    return Response(status_code=204)


@router.post("/documents/{id}/publish", response_model=PublishOut)
async def publish_document(
    id: str,
    body: PublishRequest,
    request: Request,
    principal: AdminPrincipal,
) -> PublishOut:
    """API-037：校验版本、ready、证据元数据与向量齐备后原子切换发布指针。"""

    return await service.publish_document(
        document_id=id,
        body=body,
        actor_id=_actor(principal),
        request_id=_rid(request),
    )


@router.post("/documents/{id}/disable", response_model=DocumentDetail)
async def disable_document(
    id: str,
    body: DisableRequest,
    request: Request,
    principal: AdminPrincipal,
) -> DocumentDetail:
    """API-038：填写原因即时停用已发布文档。"""

    return await service.disable_document(
        document_id=id,
        reason=body.reason,
        actor_id=_actor(principal),
        request_id=_rid(request),
    )


@router.post("/documents/{id}/reprocess", status_code=202)
async def reprocess_document(
    id: str,
    _body: ReprocessRequest,
    request: Request,
    principal: AdminPrincipal,
) -> JSONResponse:
    """API-039：以原件新建候选修订并返回 202 任务号，不覆盖已发布版本。"""

    result = await service.reprocess_document(
        document_id=id, actor_id=_actor(principal), request_id=_rid(request)
    )
    return JSONResponse(status_code=202, content=result)


@router.get("/documents/{id}/chunks")
async def list_chunks(
    id: str,
    version_no: Annotated[int | None, Query(alias="versionNo", ge=1)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> Any:
    """API-040：按 chunkIndex 升序分页查看草稿块与修订号。"""

    result = await service.list_chunks(
        document_id=id, version_no=version_no, page=page, page_size=page_size
    )
    # 响应保留分页元数据；契约模型仅约束 items 字段。
    return result


@router.post("/documents/{id}/chunks", response_model=ChunkOut)
async def add_chunk(
    id: str,
    body: AddChunkRequest,
    request: Request,
    principal: AdminPrincipal,
) -> Any:
    """API-041：按 versionNo 与原文码点范围新增草稿知识块并重算向量。"""

    return await service.add_chunk(
        document_id=id, body=body, actor_id=_actor(principal), request_id=_rid(request)
    )


@router.patch("/chunks/{id}", response_model=ChunkOut)
async def edit_chunk(
    id: str,
    body: EditChunkRequest,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Any:
    """API-042：编辑草稿知识块，保留原始片段，reason 必填，更新后重算向量。"""

    if if_match is not None:
        body = body.model_copy(update={"if_match": if_match})
    return await service.edit_chunk(
        chunk_id=id, body=body, actor_id=_actor(principal), request_id=_rid(request)
    )


@router.delete("/chunks/{id}", status_code=204)
async def delete_chunk(
    id: str,
    request: Request,
    principal: AdminPrincipal,
) -> Response:
    """API-043：软删草稿知识块，重新编号并同步块数/向量状态。"""

    await service.delete_chunk(chunk_id=id, actor_id=_actor(principal), request_id=_rid(request))
    return Response(status_code=204)


@router.post("/chunks/merge", response_model=ChunkOut)
async def merge_chunks(
    body: MergeChunksRequest,
    request: Request,
    principal: AdminPrincipal,
) -> Any:
    """API-044：合并同文同版相邻知识块并消除重叠文字。"""

    return await service.merge_chunks(
        body=body, actor_id=_actor(principal), request_id=_rid(request)
    )


@router.post("/chunks/{id}/split", response_model=ChunkOperationOut)
async def split_chunk(
    id: str,
    body: SplitChunkRequest,
    request: Request,
    principal: AdminPrincipal,
) -> Any:
    """API-045：按块内码点 offset 拆分为两个知识块并重算坐标/向量。"""

    items = await service.split_chunk(
        chunk_id=id, body=body, actor_id=_actor(principal), request_id=_rid(request)
    )
    return {"items": items}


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
) -> JSONResponse:
    """API-047：上传替代原件只创建新候选稿，不覆盖线上版本。"""

    data = await file.read(MAX_READ)
    filename = file.filename or ""
    content_type = file.content_type or ""
    await file.close()
    result = await service.create_alternative_version(
        document_id=id,
        filename=filename,
        content_type=content_type,
        data=data,
        summary=summary,
        actor_id=_actor(principal),
        request_id=_rid(request),
    )
    return JSONResponse(status_code=202, content=result)
