"""推荐、反馈与收藏：热榜/推荐问题只读接口（API-012、API-013）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import CurrentPrincipal, get_current_principal
from app.core.errors import AppError
from app.modules.questions.repository import QuestionsRepository, get_questions_repository
from app.modules.questions.schemas import QuestionListOut
from app.modules.questions.service import QuestionsService
from app.schemas.common import ErrorResponse, IdStr

QUESTIONS_ENDPOINT_IDS = frozenset({"API-012", "API-013"})
ALLOWED_HOT_QUERY_PARAMS: frozenset[str] = frozenset()
ALLOWED_RECOMMENDED_QUERY_PARAMS = frozenset({"topicId"})

router = APIRouter(tags=["推荐、反馈与收藏"])

_AUTH_AND_STORE_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {
        "model": ErrorResponse,
        "description": "AUTH_EXPIRED：缺少、无效或过期的 Bearer 令牌。",
    },
    503: {
        "model": ErrorResponse,
        "description": "UNAVAILABLE：推荐问题存储未就绪或暂时不可用，不返回伪造数据。",
    },
}

_VALIDATION_ERROR_RESPONSE: dict[int | str, dict[str, object]] = {
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：查询参数非法、重复或属于未约定参数。",
    },
}


def get_questions_service(
    repository: Annotated[QuestionsRepository, Depends(get_questions_repository)],
) -> QuestionsService:
    return QuestionsService(repository)


def _validation_details(name: str, message: str, error_type: str) -> list[dict[str, object]]:
    return [{"loc": ["query", name], "msg": message, "type": error_type}]


def _reject_query_params(request: Request, allowed: frozenset[str]) -> None:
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


def validate_hot_query(request: Request) -> None:
    """热榜接口不接受任何查询参数。"""

    _reject_query_params(request, ALLOWED_HOT_QUERY_PARAMS)


def validate_recommended_query(request: Request) -> None:
    """推荐接口只接受 topicId 可选查询参数。"""

    _reject_query_params(request, ALLOWED_RECOMMENDED_QUERY_PARAMS)


@router.get(
    "/questions/hot",
    response_model=QuestionListOut,
    operation_id="api_api_012_hot",
    summary="GET /questions/hot",
    description=(
        "近 7 天未删会话中成功轮次的标准问标识聚合 Top10：按匹配次数降序，"
        "再按 sort_order、id 升序；不足 10 条以审核启用的标准问去重补足；"
        "绝不返回用户原话。"
    ),
    dependencies=[Depends(get_current_principal), Depends(validate_hot_query)],
    responses={**_AUTH_AND_STORE_RESPONSES, **_VALIDATION_ERROR_RESPONSE},
)
async def hot_questions(
    service: Annotated[QuestionsService, Depends(get_questions_service)],
) -> QuestionListOut:
    return await service.hot()


@router.get(
    "/questions/recommended",
    response_model=QuestionListOut,
    operation_id="api_api_013_recommended",
    summary="GET /questions/recommended",
    description=(
        "按本人常问主题或指定 topicId 返回推荐问题；冷启动退回热榜，"
        "不足从审核启用标准问补齐；source 取 hot、topic 或 preset，不返回用户原话。"
    ),
    dependencies=[Depends(validate_recommended_query)],
    responses={**_AUTH_AND_STORE_RESPONSES, **_VALIDATION_ERROR_RESPONSE},
)
async def recommended_questions(
    principal: CurrentPrincipal,
    service: Annotated[QuestionsService, Depends(get_questions_service)],
    topic_id: Annotated[
        IdStr | None, Query(alias="topicId", description="主题 ID（十进制正整数字符串）")
    ] = None,
) -> QuestionListOut:
    return await service.recommended(user_id=int(principal.subject), topic_id=topic_id)
