"""标准问题管理只读/写路由（API-062～064）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import JSONResponse

from app.api.deps import AdminPrincipal, require_admin_principal
from app.core.errors import AppError
from app.db.operations import parse_idempotency_key
from app.modules.standard_questions import service
from app.modules.standard_questions.schemas import (
    IdStr,
    StandardQuestionCreate,
    StandardQuestionOut,
    StandardQuestionPage,
    StandardQuestionPatch,
)

STANDARD_QUESTION_ENDPOINT_IDS = frozenset({"API-062", "API-063", "API-064"})
ALLOWED_LIST_QUERY_PARAMS = frozenset({"topicId", "enabled", "page", "pageSize"})

router = APIRouter(
    tags=["管理端·标准问与 FAQ"],
    dependencies=[Depends(require_admin_principal)],
)


def _single_header(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise AppError(400, "BAD_REQUEST", f"{name} 请求头只能提供一次")
    return values[0] if values else None


def _reject_query_params(request: Request) -> None:
    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - ALLOWED_LIST_QUERY_PARAMS)
    if unknown:
        details = [
            {"loc": ["query", name], "msg": "不支持的查询参数", "type": "extra_forbidden"}
            for name in unknown
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)
    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _ in items:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        details = [
            {"loc": ["query", name], "msg": "查询参数不能重复", "type": "duplicate_parameter"}
            for name in duplicates
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


def validate_list_query(request: Request) -> None:
    _reject_query_params(request)


@router.get(
    "/standard-questions",
    response_model=StandardQuestionPage,
    operation_id="api_api_062_standard_questions",
    summary="GET /admin/standard-questions",
    dependencies=[Depends(validate_list_query)],
)
async def list_standard_questions(
    topic_id: Annotated[
        IdStr | None, Query(alias="topicId", description="主题 ID（十进制正整数字符串）")
    ] = None,
    enabled: Annotated[bool | None, Query(description="按启用状态筛选")] = None,
    page: Annotated[int, Query(ge=1, description="页码，从 1 起")] = 1,
    page_size: Annotated[
        int, Query(alias="pageSize", ge=1, le=100, description="每页条数，1～100")
    ] = 20,
) -> StandardQuestionPage:
    """API-062：按主题/启用状态分页查看标准问题。"""

    return await service.list_standard_questions(
        topic_id=topic_id,
        enabled=enabled,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/standard-questions",
    status_code=201,
    response_model=StandardQuestionOut,
    operation_id="api_api_063_create_standard_question",
)
async def create_standard_question(
    body: StandardQuestionCreate,
    request: Request,
    principal: AdminPrincipal,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """API-063：新建标准问题；请求须携带 UUID Idempotency-Key，24h 同键同内容回放。"""

    key = parse_idempotency_key(_single_header(request, "Idempotency-Key") or idempotency_key)
    status_code, payload = await service.create_standard_question(
        body=body,
        actor_id=int(principal.subject),
        path=request.url.path,
        idempotency_key=key,
    )
    return JSONResponse(status_code=status_code, content=payload)


@router.patch(
    "/standard-questions/{id}",
    response_model=StandardQuestionOut,
    operation_id="api_api_064_patch_standard_question",
)
async def patch_standard_question(
    id: str = Path(description="十进制字符串标准问题 ID"),
    *,
    body: StandardQuestionPatch,
    request: Request,
    principal: AdminPrincipal,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> StandardQuestionOut:
    """API-064：If-Match 乐观锁修改问题/主题/启用状态，禁止写入个人提问原文。"""

    _single_header(request, "If-Match")
    return await service.patch_standard_question(
        raw_id=id,
        body=body,
        if_match=if_match,
        actor_id=int(principal.subject),
    )
