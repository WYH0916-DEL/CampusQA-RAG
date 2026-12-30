"""知识缺口管理 DTO；列表不暴露学生身份或完整提问。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from app.schemas.common import Page, Schema

_ID = r"^[1-9][0-9]{0,18}$"


class GapCreateRequest(Schema):
    message_id: str = Field(alias="messageId", pattern=_ID)
    title: str = Field(min_length=1, max_length=200)
    topic_id: str = Field(alias="topicId", pattern=_ID)

    @field_validator("title")
    @classmethod
    def title_clean(cls, value: str) -> str:
        import re as _re

        cleaned = _re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip().strip("「」“”\"'")
        cleaned = _re.sub(r"\s+", " ", cleaned)
        if not cleaned:
            raise ValueError("title 不得为空")
        return cleaned


class GapPatchRequest(Schema):
    status: Literal["open", "working", "verified", "closed"]
    note: str = Field(min_length=1, max_length=1000)
    owner_id: str | None = Field(default=None, alias="ownerId", pattern=_ID)
    verification_message_id: str | None = Field(
        default=None, alias="verificationMessageId", pattern=_ID
    )

    @field_validator("note")
    @classmethod
    def note_clean(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("note 不得为空")
        return cleaned


class GapItem(Schema):
    id: str
    title: str
    topic_id: str = Field(alias="topicId")
    count: int
    status: str
    owner_id: str | None = Field(alias="ownerId")
    revision: int
    last_seen_at: datetime = Field(alias="lastSeenAt")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class GapHistoryItem(Schema):
    action: str
    actor_id: str | None = Field(default=None, alias="actorId")
    detail: dict[str, Any]
    created_at: datetime = Field(alias="createdAt")


class GapDetail(GapItem):
    message_ids: list[str] = Field(alias="messageIds")
    claimed_at: datetime | None = Field(default=None, alias="claimedAt")
    resolution: str | None
    verification: dict[str, Any] | None
    verified_by: str | None = Field(alias="verifiedBy")
    verified_at: datetime | None = Field(alias="verifiedAt")
    closed_at: datetime | None = Field(alias="closedAt")
    history: list[GapHistoryItem]


class GapOwner(Schema):
    id: str
    name: str


class GapPage(Page[GapItem]):
    owners: list[GapOwner] = Field(default_factory=list)


class GapMutationResponse(Schema):
    created: bool
    gap: GapDetail
