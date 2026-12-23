"""FR-U06 反馈接口：POST /messages/{id}/feedback。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_current_principal
from app.core.security import Principal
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
) -> FeedbackResponse:
    return await submit_feedback(
        raw_message_id=id,
        value=body.type,
        actor_id=int(principal.subject),
        request=request,
    )
