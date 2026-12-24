"""FR-U06 反馈接口：POST /messages/{id}/feedback。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.modules.feedback.idempotency import parse_idempotency_key, run_idempotent
from app.modules.feedback.schemas import FeedbackRequest, FeedbackResponse
from app.modules.feedback.service import submit_feedback

FEEDBACK_ENDPOINT_IDS = frozenset({"API-014"})

router = APIRouter(tags=["反馈"])


@router.post(
    "/messages/{id}/feedback",
    response_model=FeedbackResponse,
    operation_id="api_api_014_feedback",
    summary="POST /messages/{id}/feedback",
)
async def feedback(
    id: str,
    body: FeedbackRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise AppError(400, "BAD_REQUEST", "Idempotency-Key 请求头只能提供一次")
    key = parse_idempotency_key(idempotency_key)
    actor_id = int(principal.subject)

    async def operation() -> tuple[int, FeedbackResponse]:
        return 200, await submit_feedback(
            raw_message_id=id,
            value=body.type,
            actor_id=actor_id,
            request=request,
        )

    status_code, result = await run_idempotent(
        actor_id=actor_id,
        path=request.url.path,
        key=key,
        payload={"messageId": id, "type": body.type},
        operation=operation,
    )
    return JSONResponse(status_code=status_code, content=result)
