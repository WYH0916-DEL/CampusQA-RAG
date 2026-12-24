"""治理复核接口 DTO：质量标记流转、纠错列表与裁决（API-054～056）。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, field_validator

from app.schemas.common import Page, Schema

_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,18}$")
MAX_BIGINT = 9223372036854775807


def _validate_id(value: str) -> str:
    if not _ID_PATTERN.fullmatch(value) or int(value) > MAX_BIGINT:
        raise ValueError("ID 必须是 1～9223372036854775807 的十进制正整数字符串")
    return value


IdStr = Annotated[str, AfterValidator(_validate_id)]


def _clean_text(value: object, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError("必须为字符串")
    if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("含不可保存的控制字符")
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= max_length:
        raise ValueError(f"去除首尾空白后长度须为 1～{max_length} 字符")
    return cleaned


class QualityMarkPatch(Schema):
    """API-054 PATCH /quality-marks/{id}：解决或重开标记并填写处理依据。"""

    status: Literal["open", "resolved"]
    note: str

    @field_validator("note", mode="before")
    @classmethod
    def _clean_note(cls, value: object) -> str:
        return _clean_text(value, max_length=1000)


class CorrectionReviewItem(Schema):
    """API-055/056 纠错记录：resolution 按契约输出为 reply。"""

    id: IdStr
    message_id: IdStr = Field(alias="messageId")
    user_id: IdStr = Field(alias="userId")
    kind: str
    content: str
    status: str
    handled_by: IdStr | None = Field(default=None, alias="handledBy")
    handled_at: datetime | None = Field(default=None, alias="handledAt")
    reply: str | None = None
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    revision: int = Field(ge=1)


class CorrectionReviewPage(Page[CorrectionReviewItem]):
    pass


class CorrectionPatch(Schema):
    """API-056 PATCH /corrections/{id}：接受或驳回纠错并填写回复。"""

    status: Literal["accepted", "rejected"]
    reply: str

    @field_validator("reply", mode="before")
    @classmethod
    def _clean_reply(cls, value: object) -> str:
        return _clean_text(value, max_length=1000)
