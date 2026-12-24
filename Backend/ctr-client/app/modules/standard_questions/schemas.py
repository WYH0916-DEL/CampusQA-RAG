"""标准问题管理接口请求/响应模型（camelCase、extra=forbid）。"""

from __future__ import annotations

import re
from typing import Annotated

from campusqa_platform.questions import normalize_question_key
from pydantic import AfterValidator, Field, StrictBool, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.schemas.common import Page, Schema

MAX_QUESTION_LENGTH = 500
MAX_BIGINT = 9223372036854775807
_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,18}$")
_PERSONAL_PATTERNS = (
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)


def _validate_id(value: str) -> str:
    if not _ID_PATTERN.fullmatch(value) or int(value) > MAX_BIGINT:
        raise PydanticCustomError(
            "id_format",
            "ID 必须是 1～{max} 的十进制正整数字符串",
            {"max": MAX_BIGINT},
        )
    return value


IdStr = Annotated[str, AfterValidator(_validate_id)]


def _validate_question(value: str) -> str:
    normalized = value.strip()
    if not 1 <= len(normalized) <= MAX_QUESTION_LENGTH:
        raise PydanticCustomError("question_length", "问题长度需为 1～500 字")
    if any(pattern.search(normalized) for pattern in _PERSONAL_PATTERNS):
        raise PydanticCustomError("personal_info", "问题不能包含手机号或身份证号等个人信息")
    try:
        normalize_question_key(normalized)
    except ValueError:
        raise PydanticCustomError(
            "question_not_meaningful", "问题必须包含可识别的文字或数字"
        ) from None
    return normalized


QuestionText = Annotated[str, AfterValidator(_validate_question)]
_NULL_FIELD_MESSAGE = "字段不能为 null，如无需修改请省略该字段"


class StandardQuestionCreate(Schema):
    question: QuestionText = Field(description="人工审核的公开标准问法，1～500 字")
    topic_id: IdStr = Field(alias="topicId", description="所属主题 ID")
    enabled: StrictBool = Field(default=False, description="是否启用；启用时记录当前管理员为审核人")


class StandardQuestionPatch(Schema):
    question: QuestionText = Field(default=None, description="标准问法；可省略、不可为 null")
    topic_id: IdStr = Field(
        default=None, alias="topicId", description="主题 ID；可省略、不可为 null"
    )
    enabled: StrictBool = Field(default=None, description="启用状态；可省略、不可为 null")

    @field_validator("question", "topic_id", "enabled", mode="before")
    @classmethod
    def _reject_null(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_field", _NULL_FIELD_MESSAGE)
        return value

    @model_validator(mode="after")
    def _require_at_least_one(self) -> StandardQuestionPatch:
        if not self.model_fields_set:
            raise PydanticCustomError(
                "empty_update", "至少提交 question、topicId、enabled 中的一项"
            )
        return self


class StandardQuestionOut(Schema):
    id: IdStr
    question: str
    topic_id: IdStr = Field(alias="topicId")
    enabled: bool
    revision: int = Field(ge=1)


class StandardQuestionPage(Page[StandardQuestionOut]):
    pass


__all__ = [
    "IdStr",
    "QuestionText",
    "StandardQuestionCreate",
    "StandardQuestionOut",
    "StandardQuestionPage",
    "StandardQuestionPatch",
]
