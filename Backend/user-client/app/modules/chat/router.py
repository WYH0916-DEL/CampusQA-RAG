"""会话管理与历史消息路由（API-005～009）；API-010～011 仍由脚手架占位。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.types import Send

from app.api.deps import CurrentPrincipal, get_current_principal
from app.core.errors import AppError
from app.modules.chat.ask_schemas import AskRequest, CancelTurnRequest, CancelTurnResponse
from app.modules.chat.ask_service import ChatAskService, get_chat_ask_service
from app.modules.chat.idempotency import parse_idempotency_key, single_header_value
from app.modules.chat.schemas import (
    ALLOWED_MESSAGE_QUERY_PARAMS,
    ALLOWED_SESSION_QUERY_PARAMS,
    ChatMessagePage,
    SessionCreate,
    SessionOut,
    SessionPage,
    SessionUpdate,
)
from app.modules.chat.service import (
    ChatService,
    get_chat_service,
    parse_if_match,
    parse_session_id,
)
from app.schemas.common import ErrorResponse

CHAT_SESSION_ENDPOINT_IDS = frozenset({"API-005", "API-006", "API-007", "API-008", "API-009"})
CHAT_STREAM_ENDPOINT_IDS = frozenset({"API-010"})
CHAT_CANCEL_ENDPOINT_IDS = frozenset({"API-011"})

router = APIRouter(prefix="/chat", tags=["会话与流式问答"])

_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {
        "model": ErrorResponse,
        "description": "BAD_REQUEST：Idempotency-Key 或 If-Match 缺失、多值或格式非法。",
    },
    401: {
        "model": ErrorResponse,
        "description": "AUTH_EXPIRED：缺少、无效、过期或已撤销的 Bearer 令牌。",
    },
    404: {
        "model": ErrorResponse,
        "description": "NOT_FOUND：会话不存在、非本人私有会话（含管理员访问他人）或已软删。",
    },
    409: {
        "model": ErrorResponse,
        "description": (
            "REVISION_CONFLICT：If-Match 与当前 revision 不符；"
            "IDEMPOTENCY_CONFLICT：同键异体；SESSION_BUSY：存在生成中消息。"
        ),
    },
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：请求体或查询参数非法、未知或重复。",
    },
    503: {
        "model": ErrorResponse,
        "description": "UNAVAILABLE：会话数据库未配置、连接失败或超时。",
    },
}


def _reject_query_params(request: Request, allowed: frozenset[str]) -> None:
    """白名单之外的查询参数或重复参数统一返回 422 VALIDATION_ERROR。"""

    items = list(request.query_params.multi_items())
    unknown = sorted({key for key, _ in items} - allowed)
    if unknown:
        details: list[dict[str, object]] = []
        for name in unknown:
            details.append(
                {
                    "loc": ["query", name],
                    "msg": "不支持的查询参数",
                    "type": "extra_forbidden",
                }
            )
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)

    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _ in items:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        details = [
            {
                "loc": ["query", name],
                "msg": "查询参数不能重复",
                "type": "duplicate_parameter",
            }
            for name in duplicates
        ]
        raise AppError(422, "VALIDATION_ERROR", "请求参数校验失败", details)


def _validate_session_query(request: Request) -> None:
    _reject_query_params(request, ALLOWED_SESSION_QUERY_PARAMS)


def _validate_message_query(request: Request) -> None:
    _reject_query_params(request, ALLOWED_MESSAGE_QUERY_PARAMS)


def _validate_ask_query(request: Request) -> None:
    _reject_query_params(request, frozenset())


def _if_match_value(request: Request) -> int:
    return parse_if_match(single_header_value(request, "If-Match"))


@router.get(
    "/sessions",
    response_model=SessionPage,
    operation_id="api_api_005_list_sessions",
    summary="GET /chat/sessions",
    description=(
        "API-005：分页/搜索本人未软删会话。keyword 同时模糊匹配标题与会话内消息正文，"
        "支持 \\ % _ 字面转义；排序固定 isPinned DESC, updatedAt DESC, id DESC。"
    ),
    dependencies=[Depends(get_current_principal), Depends(_validate_session_query)],
    responses=_ERROR_RESPONSES,
)
async def list_sessions(
    response: Response,
    principal: CurrentPrincipal,
    service: Annotated[ChatService, Depends(get_chat_service)],
    keyword: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> SessionPage:
    response.headers["Cache-Control"] = "no-store"
    return await service.list_sessions(
        user_id=int(principal.subject),
        keyword=keyword,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/sessions",
    response_model=SessionOut,
    status_code=201,
    operation_id="api_api_006_create_session",
    summary="POST /chat/sessions",
    description=(
        "API-006：创建本人会话。Idempotency-Key（UUID）必填；同键同体回放 201 原会话，"
        "同键异体返回 409 IDEMPOTENCY_CONFLICT。未传标题默认“新会话”。"
    ),
    dependencies=[Depends(get_current_principal)],
    responses=_ERROR_RESPONSES,
)
async def create_session(
    request: Request,
    response: Response,
    data: SessionCreate,
    principal: CurrentPrincipal,
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> SessionOut:
    response.headers["Cache-Control"] = "no-store"
    key = parse_idempotency_key(request)
    return await service.create_session(
        user_id=int(principal.subject), data=data, idempotency_key=key
    )


@router.patch(
    "/sessions/{id}",
    response_model=SessionOut,
    operation_id="api_api_007_update_session",
    summary="PATCH /chat/sessions/{id}",
    description=(
        "API-007：重命名或置顶本人会话。If-Match 必填（裸数字或引号包裹），"
        "会话行 FOR UPDATE 锁内校验 revision，不符返回 409 REVISION_CONFLICT。"
    ),
    dependencies=[Depends(get_current_principal)],
    responses=_ERROR_RESPONSES,
)
async def update_session(
    request: Request,
    response: Response,
    data: SessionUpdate,
    principal: CurrentPrincipal,
    service: Annotated[ChatService, Depends(get_chat_service)],
    id: Annotated[str, Path(description="会话 ID（正整数字符串）")],
) -> SessionOut:
    response.headers["Cache-Control"] = "no-store"
    session_id = parse_session_id(id)
    revision = _if_match_value(request)
    return await service.update_session(
        user_id=int(principal.subject),
        session_id=session_id,
        if_match=revision,
        data=data,
    )


@router.delete(
    "/sessions/{id}",
    status_code=204,
    response_model=None,
    operation_id="api_api_008_delete_session",
    summary="DELETE /chat/sessions/{id}",
    description=(
        "API-008：软删本人会话（204 空正文）。存在 streaming 消息时返回 409 SESSION_BUSY；"
        "已软删或他人会话返回 404；If-Match 版本不符返回 409。"
    ),
    dependencies=[Depends(get_current_principal)],
    responses=_ERROR_RESPONSES,
)
async def delete_session(
    request: Request,
    principal: CurrentPrincipal,
    service: Annotated[ChatService, Depends(get_chat_service)],
    id: Annotated[str, Path(description="会话 ID（正整数字符串）")],
) -> Response:
    session_id = parse_session_id(id)
    revision = _if_match_value(request)
    await service.delete_session(
        user_id=int(principal.subject),
        session_id=session_id,
        if_match=revision,
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get(
    "/sessions/{id}/messages",
    response_model=ChatMessagePage,
    operation_id="api_api_009_list_messages",
    summary="GET /chat/sessions/{id}/messages",
    description=(
        "API-009：按会话内 seq_no 升序返回消息。指定 clientRequestId 时忽略分页返回该轮全部消息；"
        "citations 批量查询且仅 assistant done 行填充，其余为 []。"
    ),
    dependencies=[Depends(get_current_principal), Depends(_validate_message_query)],
    responses=_ERROR_RESPONSES,
)
async def list_messages(
    response: Response,
    principal: CurrentPrincipal,
    service: Annotated[ChatService, Depends(get_chat_service)],
    id: Annotated[str, Path(description="会话 ID（正整数字符串）")],
    client_request_id: Annotated[str | None, Query(alias="clientRequestId")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> ChatMessagePage:
    response.headers["Cache-Control"] = "no-store"
    session_id = parse_session_id(id)
    return await service.list_messages(
        user_id=int(principal.subject),
        session_id=session_id,
        client_request_id=client_request_id,
        page=page,
        page_size=page_size,
    )


_ASK_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {
        "model": ErrorResponse,
        "description": "BAD_REQUEST：请求体 JSON 语法损坏。",
    },
    401: {
        "model": ErrorResponse,
        "description": "AUTH_EXPIRED：缺少、无效、过期或已撤销的 Bearer 令牌。",
    },
    404: {
        "model": ErrorResponse,
        "description": "NOT_FOUND：会话不存在、非本人私有会话（含管理员访问他人）或已软删。",
    },
    409: {
        "model": ErrorResponse,
        "description": (
            "DUPLICATE_REQUEST：同 clientRequestId 同体已受理（details.messageId 查历史）；"
            "IDEMPOTENCY_CONFLICT：同键异体；SESSION_BUSY：同会话已有在途生成。"
        ),
    },
    422: {
        "model": ErrorResponse,
        "description": "VALIDATION_ERROR：字段格式/长度/引用非法、额外字段或未知 query 参数。",
    },
    503: {
        "model": ErrorResponse,
        "description": "UNAVAILABLE / LLM_UNAVAILABLE：数据库或模型路由不可用（开流前）。",
    },
}


class _AskStreamingResponse(StreamingResponse):
    body_iterator: AsyncGenerator[bytes]

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # 发送 SSE 帧时断开也要立即关闭暂停中的生成器。
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()


@router.post(
    "/sessions/{id}/messages",
    operation_id="api_api_010_messages",
    response_model=None,
    status_code=200,
    summary="POST /chat/sessions/{id}/messages",
    description=(
        "API-010：以 POST + SSE 流式发问。开流前错误返回普通 JSON；开流后发送 stage、"
        "已校验整句 token、持久化后的 citation 与终态 done/error（取消或断连直接关流）。"
        "同会话最多一轮生成中；同键同内容 409 DUPLICATE_REQUEST。"
    ),
    dependencies=[Depends(get_current_principal), Depends(_validate_ask_query)],
    responses={
        200: {
            "description": "SSE 事件流（stage/citation/token/done/error）。",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        **_ASK_ERROR_RESPONSES,
    },
)
async def ask_message(
    request: Request,
    id: Annotated[str, Path(description="会话 ID（正整数字符串）")],
    data: AskRequest,
    principal: CurrentPrincipal,
    service: Annotated[ChatAskService, Depends(get_chat_ask_service)],
) -> StreamingResponse:
    session_id = parse_session_id(id)
    reg = await service.register_turn(
        user_id=int(principal.subject), session_id=session_id, data=data
    )
    request_id = str(getattr(request.state, "request_id", ""))
    return _AskStreamingResponse(
        service.stream_turn(reg, request_id=request_id),
        status_code=200,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_CANCEL_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {
        "model": ErrorResponse,
        "description": "BAD_REQUEST：请求体 JSON 语法损坏。",
    },
    401: {
        "model": ErrorResponse,
        "description": "AUTH_EXPIRED：缺少、无效、过期或已撤销的 Bearer 令牌。",
    },
    404: {
        "model": ErrorResponse,
        "description": "NOT_FOUND：会话或 clientRequestId 对应轮次不存在、非本人私有会话或已软删。",
    },
    422: {
        "model": ErrorResponse,
        "description": (
            "VALIDATION_ERROR：clientRequestId 为空/超长/含额外字段，或 query 参数未知/重复。"
        ),
    },
    503: {
        "model": ErrorResponse,
        "description": "UNAVAILABLE：会话数据库未配置、连接失败或超时。",
    },
}


@router.post(
    "/sessions/{id}/cancel",
    response_model=CancelTurnResponse,
    operation_id="api_api_011_cancel",
    status_code=200,
    summary="POST /chat/sessions/{id}/cancel",
    description=(
        "API-011：取消本人会话内仍在生成的轮次（按 clientRequestId）。仍在生成时条件更新为 "
        "cancelled（outcome/error_code=NULL，保留已验证片段，citations=[]）并关闭 SSE 不补发 "
        "done/error（D-15）；已完成/已失败/已取消幂等返回实际终态，绝不返回 streaming。"
    ),
    dependencies=[Depends(get_current_principal), Depends(_validate_ask_query)],
    responses=_CANCEL_ERROR_RESPONSES,
)
async def cancel_session_turn(
    response: Response,
    id: Annotated[str, Path(description="会话 ID（正整数字符串）")],
    data: CancelTurnRequest,
    principal: CurrentPrincipal,
    service: Annotated[ChatAskService, Depends(get_chat_ask_service)],
) -> CancelTurnResponse:
    response.headers["Cache-Control"] = "no-store"
    session_id = parse_session_id(id)
    return await service.cancel_turn(
        user_id=int(principal.subject),
        session_id=session_id,
        client_request_id=data.client_request_id,
    )
