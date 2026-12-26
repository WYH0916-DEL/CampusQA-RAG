"""知识库只读路由：部门/主题选项、文档列表/详情（G2-D）与知识块原文（API-030）。"""

from __future__ import annotations

import asyncio
import base64
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import CurrentPrincipal, get_current_principal
from app.core.errors import AppError
from app.modules.knowledge.preview import (
    RangeNotSatisfiableError,
    iter_preview_chunks,
    parse_range_header,
)
from app.modules.knowledge.repository import KnowledgeRepository, get_knowledge_repository
from app.modules.knowledge.schemas import (
    ChunkDetail,
    DepartmentItem,
    IdStr,
    KbDocumentDetail,
    KbDocumentPage,
    KbSearchPage,
    TopicItem,
)
from app.modules.knowledge.service import KnowledgeService
from app.schemas.common import ErrorResponse

# 已用真实实现替换 501 占位的用户端接口；登记表 api-todo.csv 不因此改写状态。
IMPLEMENTED_USER_ENDPOINT_IDS = frozenset(
    {"API-025", "API-026", "API-027", "API-028", "API-029", "API-030", "API-031"}
)
ALLOWED_DEPARTMENT_QUERY_PARAMS: frozenset[str] = frozenset()
ALLOWED_TOPIC_QUERY_PARAMS: frozenset[str] = frozenset()
ALLOWED_DOCUMENT_QUERY_PARAMS = frozenset({"deptId", "topicId", "page", "pageSize"})
ALLOWED_SEARCH_QUERY_PARAMS = frozenset({"q", "deptId", "topicId", "page", "pageSize"})
ALLOWED_PREVIEW_QUERY_PARAMS = frozenset({"versionNo"})
ALLOWED_CHUNK_DETAIL_QUERY_PARAMS = frozenset({"citationId"})

router = APIRouter(tags=["知识库只读"])

_AUTH_ERROR_RESPONSE: dict[int | str, dict[str, object]] = {
    401: {
        "model": ErrorResponse,
        "description": "AUTH_EXPIRED：缺少、无效或过期的 Bearer 令牌。",
    },
    503: {
        "model": ErrorResponse,
        "description": "UNAVAILABLE：知识库存储未就绪或暂时故障，不返回伪造数据。",
    },
}


def get_knowledge_service(
    repository: Annotated[KnowledgeRepository, Depends(get_knowledge_repository)],
) -> KnowledgeService:
    return KnowledgeService(repository)


def _validation_details(name: str, message: str, error_type: str) -> list[dict[str, object]]:
    return [{"loc": ["query", name], "msg": message, "type": error_type}]


_VALIDATION_ERROR_RESPONSE: dict[int | str, dict[str, object]] = {
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：查询参数非法、重复或属于未约定参数。",
    },
}


def _reject_query_params(request: Request, allowed: frozenset[str]) -> None:
    """拒绝未约定的查询参数与重复参数，避免前端筛选静默失效。"""

    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - allowed)
    if unknown:
        details: list[dict[str, object]] = []
        for name in unknown:
            details.extend(_validation_details(name, "不支持的查询参数", "extra_forbidden"))
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)

    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _ in items:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        details = []
        for name in duplicates:
            details.extend(_validation_details(name, "查询参数不能重复", "duplicate_parameter"))
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


def validate_department_query(request: Request) -> None:
    """部门选项接口不接受任何查询参数。"""

    _reject_query_params(request, ALLOWED_DEPARTMENT_QUERY_PARAMS)


def validate_topic_query(request: Request) -> None:
    """主题选项接口不接受任何查询参数。"""

    _reject_query_params(request, ALLOWED_TOPIC_QUERY_PARAMS)


def validate_document_query(request: Request) -> None:
    """文档列表接口只接受 deptId/topicId/page/pageSize。"""

    _reject_query_params(request, ALLOWED_DOCUMENT_QUERY_PARAMS)


def validate_document_detail_query(request: Request) -> None:
    """文档详情接口不接受任何查询参数。"""

    _reject_query_params(request, ALLOWED_DEPARTMENT_QUERY_PARAMS)


def validate_search_query(request: Request) -> None:
    """全文检索只接受 q/deptId/topicId/page/pageSize。"""

    _reject_query_params(request, ALLOWED_SEARCH_QUERY_PARAMS)


def validate_preview_query(request: Request) -> None:
    """文档预览只接受可选 versionNo 查询参数。"""

    _reject_query_params(request, ALLOWED_PREVIEW_QUERY_PARAMS)


@router.get(
    "/kb/departments",
    response_model=list[DepartmentItem],
    operation_id="api_api_025_departments",
    summary="GET /kb/departments",
    description=(
        "部门选项：按 04 契约返回裸数组，每项含 id、name、sortOrder；"
        "仅返回启用部门，按 sortOrder、id 升序；不接受任何查询参数，"
        "未知或重复参数返回 422 VALIDATION_ERROR。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_department_query)],
    responses={**_AUTH_ERROR_RESPONSE, **_VALIDATION_ERROR_RESPONSE},
)
async def list_departments(
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> list[DepartmentItem]:
    return await service.list_departments()


@router.get(
    "/kb/topics",
    response_model=list[TopicItem],
    operation_id="api_api_026_topics",
    summary="GET /kb/topics",
    description=(
        "主题选项：按 04 契约返回裸数组，每项含 id、name、sortOrder；"
        "仅返回启用主题，按 sortOrder、id 升序；不接受任何查询参数，"
        "未知或重复参数返回 422 VALIDATION_ERROR。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_topic_query)],
    responses={**_AUTH_ERROR_RESPONSE, **_VALIDATION_ERROR_RESPONSE},
)
async def list_topics(
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> list[TopicItem]:
    return await service.list_topics()


@router.get(
    "/kb/documents",
    response_model=KbDocumentPage,
    operation_id="api_api_027_documents",
    summary="GET /kb/documents",
    description=(
        "按部门/主题分页浏览当前可见文档（publish_status=published、current_version 指向的"
        "修订 ready、chunk_count>0 且政策有效期覆盖今天）。"
        "deptId 与 topicId 同时传入时取交集；不接受 q、status、department 等未约定参数。"
        "排序固定为发文日期倒序、文档 ID 倒序。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_document_query)],
    responses={**_AUTH_ERROR_RESPONSE, **_VALIDATION_ERROR_RESPONSE},
)
async def list_documents(
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    dept_id: Annotated[
        IdStr | None,
        Query(alias="deptId", description="部门 ID（十进制正整数字符串）"),
    ] = None,
    topic_id: Annotated[
        IdStr | None,
        Query(alias="topicId", description="主题 ID（十进制正整数字符串）"),
    ] = None,
    page: Annotated[int, Query(ge=1, description="页码，从 1 起")] = 1,
    page_size: Annotated[
        int,
        Query(alias="pageSize", ge=1, le=100, description="每页条数，默认 20，范围 1～100"),
    ] = 20,
) -> KbDocumentPage:
    return await service.list_documents(
        dept_id=dept_id,
        topic_id=topic_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/kb/search",
    response_model=KbSearchPage,
    operation_id="api_api_031_kb_search",
    summary="GET /kb/search",
    description=(
        "全文检索当前可见的已发布且有效文档知识块。q 去除首尾空白后 2～100 字，"
        "可叠加 deptId/topicId 与分页（pageSize 1～20、结果总数上限 20 条）；"
        "按相关度倒序、chunkId 升序稳定排序，返回纯文本命中片段与片段内从零起"
        "的码点半开高亮区间，不返回或执行任何 HTML。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_search_query)],
    responses={**_AUTH_ERROR_RESPONSE, **_VALIDATION_ERROR_RESPONSE},
)
async def search_documents(
    response: Response,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    q: Annotated[str, Query(min_length=1, max_length=200, description="搜索关键词，至少 2 字")],
    dept_id: Annotated[
        IdStr | None,
        Query(alias="deptId", description="部门 ID（十进制正整数字符串）"),
    ] = None,
    topic_id: Annotated[
        IdStr | None,
        Query(alias="topicId", description="主题 ID（十进制正整数字符串）"),
    ] = None,
    page: Annotated[int, Query(ge=1, description="页码，从 1 起")] = 1,
    page_size: Annotated[
        int,
        Query(alias="pageSize", ge=1, le=20, description="每页条数，默认 20，上限 20"),
    ] = 20,
) -> KbSearchPage:
    response.headers["Cache-Control"] = "no-store"
    return await service.search_documents(
        q=q,
        dept_id=dept_id,
        topic_id=topic_id,
        page=page,
        page_size=page_size,
    )


_NOT_FOUND_RESPONSE: dict[int | str, dict[str, object]] = {
    404: {
        "model": ErrorResponse,
        "description": (
            "NOT_FOUND：文档不存在、未发布、已停用、已删除或不在有效期内（防探测统一 404）。"
        ),
    },
}


@router.get(
    "/kb/documents/{id}",
    response_model=KbDocumentDetail,
    operation_id="api_api_028_document_detail",
    summary="GET /kb/documents/{id}",
    description=(
        "返回当前已发布且可见文档的线上版本详情"
        "（摘要、policy、versionNo、previewAvailable 与章节数组）。"
        "草稿/未发布候选/停用/已删除/已过期/解析未就绪文档统一返回 404 NOT_FOUND，不泄露内容。"
        "原件 PDF 预览流由 API-029 单独提供，本接口不接受任何查询参数。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_document_detail_query)],
    responses={
        **_AUTH_ERROR_RESPONSE,
        **_VALIDATION_ERROR_RESPONSE,
        **_NOT_FOUND_RESPONSE,
    },
)
async def get_document_detail(
    response: Response,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    id: Annotated[IdStr, Path(description="文档 ID（十进制正整数字符串）")],
) -> KbDocumentDetail:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_document_detail(id)


def validate_chunk_detail_query(request: Request) -> None:
    """知识块原文接口只接受可选 citationId，拒绝未知或重复参数。"""

    _reject_query_params(request, ALLOWED_CHUNK_DETAIL_QUERY_PARAMS)


_CHUNK_NOT_FOUND_RESPONSE: dict[int | str, dict[str, object]] = {
    404: {
        "model": ErrorResponse,
        "description": (
            "NOT_FOUND：块不存在/未发布/停用/软删/非线上版/过期，或 citationId 非本人合法有效引用"
            "或原块与路径 ID 不匹配（防探测统一 404）。"
        ),
    },
}


@router.get(
    "/kb/chunks/{id}",
    response_model=ChunkDetail,
    operation_id="api_api_030_chunk_detail",
    summary="GET /kb/chunks/{id}",
    description=(
        "取当前线上可用知识块原文（与线上版本可见性规则一致，不受候选稿状态影响）。"
        "可选传 citationId（引用快照 ID）校验本人未软删会话归属与原块匹配：块被清理/软删、"
        "文档停用或版本更新时降级返回该引用保留片段快照（snapshot=true、stale=true），"
        "保留原 versionNo 绝不改跳新版；超过 365 天保留期或引用越权统一 404。"
        "所有 200 响应带 Cache-Control: no-store。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_chunk_detail_query)],
    responses={
        **_AUTH_ERROR_RESPONSE,
        **_VALIDATION_ERROR_RESPONSE,
        **_CHUNK_NOT_FOUND_RESPONSE,
    },
)
async def get_chunk_detail(
    response: Response,
    principal: CurrentPrincipal,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    id: Annotated[IdStr, Path(description="知识块 ID（十进制正整数字符串）")],
    citation_id: Annotated[
        IdStr | None,
        Query(alias="citationId", description="引用快照 ID（十进制正整数字符串）"),
    ] = None,
) -> ChunkDetail:
    response.headers["Cache-Control"] = "no-store"
    return await service.get_chunk_detail(
        chunk_id=id,
        citation_id=citation_id,
        user_id=int(principal.subject),
    )


_PREVIEW_BASE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Accept-Ranges": "bytes",
    "X-Content-Type-Options": "nosniff",
}

_PREVIEW_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {
        "model": ErrorResponse,
        "description": "NOT_FOUND：文档不存在、未发布、已停用、已删除、已过期或当前版本未就绪。",
    },
    409: {
        "model": ErrorResponse,
        "description": (
            "VERSION_CHANGED：versionNo 与线上版本不一致；PREVIEW_UNAVAILABLE：无可用 PDF 预览。"
        ),
    },
    416: {
        "model": ErrorResponse,
        "description": "RANGE_NOT_SATISFIABLE：Range 非单段 bytes、语法非法或超出文件范围。",
    },
}


def _range_not_satisfiable_error(size: int) -> AppError:
    return AppError(
        416,
        "RANGE_NOT_SATISFIABLE",
        "请求的 Range 超出预览文件范围或格式不受支持",
        headers={
            "Content-Range": f"bytes */{size}",
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/kb/documents/{id}/preview",
    operation_id="api_api_029_document_preview",
    summary="GET /kb/documents/{id}/preview",
    description=(
        "鉴权返回当前可见线上版本的 PDF 预览流（application/pdf）。"
        "原生 PDF 在无转换预览件时复用原件；Word/PPT 仅返回已生成的预览 PDF，"
        "缺失时返回 409 PREVIEW_UNAVAILABLE。支持单段 bytes Range（206），"
        "语法非法、多段或越界返回 416；versionNo 与当前线上版本不符返回 409 VERSION_CHANGED。"
        "绝不暴露文件系统路径，每次请求重新校验可见性与有效期。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_preview_query)],
    responses={
        200: {
            "description": "完整 PDF 预览流",
            "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
        },
        206: {
            "description": "单段 Range 部分内容",
            "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
        },
        **_AUTH_ERROR_RESPONSE,
        **_VALIDATION_ERROR_RESPONSE,
        **_PREVIEW_ERROR_RESPONSES,
    },
)
async def get_document_preview(
    request: Request,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    id: Annotated[IdStr, Path(description="文档 ID（十进制正整数字符串）")],
    version_no: Annotated[
        int | None,
        Query(alias="versionNo", ge=1, le=2_147_483_647, description="期望的线上版本号（可选）"),
    ] = None,
) -> Response:
    preview = await service.open_document_preview(id, version_no)
    if request.headers.get("x-campusqa-preview-encoding", "").strip().lower() == "base64":
        try:
            data = await asyncio.to_thread(preview.handle.read)
        finally:
            await asyncio.to_thread(preview.handle.close)
        headers = {
            key: value
            for key, value in _PREVIEW_BASE_HEADERS.items()
            if key != "Accept-Ranges"
        }
        return JSONResponse(
            {
                "contentType": "application/pdf",
                "size": len(data),
                "base64": base64.b64encode(data).decode("ascii"),
            },
            headers=headers,
        )
    try:
        range_values = request.headers.getlist("range")
        if len(range_values) > 1:
            raise RangeNotSatisfiableError("multiple Range headers")
        byte_range = parse_range_header(range_values[0] if range_values else None, preview.size)
    except RangeNotSatisfiableError:
        preview.handle.close()
        raise _range_not_satisfiable_error(preview.size) from None

    headers = dict(_PREVIEW_BASE_HEADERS)
    headers["Content-Disposition"] = f'inline; filename="document-{id}.pdf"'
    headers["Content-Length"] = str(preview.size if byte_range is None else byte_range.length)
    status_code = 200
    if byte_range is not None:
        status_code = 206
        headers["Content-Range"] = f"bytes {byte_range.start}-{byte_range.end}/{preview.size}"
    return StreamingResponse(
        iter_preview_chunks(preview, byte_range),
        status_code=status_code,
        media_type="application/pdf",
        headers=headers,
    )
