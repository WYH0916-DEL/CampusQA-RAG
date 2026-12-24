"""API-070/071 检索参数配置 DTO：严格七键整组校验与必填变更原因。"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.schemas.common import Schema
from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig

_FLOAT_KEYS = (
    "similarityThreshold",
    "rerankThreshold",
    "faqHitThreshold",
    "temperature",
)


class RagConfigUpdate(Schema):
    """API-071 PUT 请求体：values 必须完整含七键，changeReason 必填。"""

    values: RagConfig
    change_reason: str = Field(alias="changeReason")

    @field_validator("values", mode="before")
    @classmethod
    def _check_exact_keys_and_finite(cls, raw: Any) -> Any:
        if not isinstance(raw, dict) or set(raw) != set(RAG_CONFIG_KEYS):
            raise ValueError("RAG 配置必须且只能包含七个白名单键")
        for key in _FLOAT_KEYS:
            num = raw.get(key)
            if (
                isinstance(num, (int, float))
                and not isinstance(num, bool)
                and not math.isfinite(num)
            ):
                raise ValueError(f"{key} 必须为有限数值")
        return raw

    @field_validator("change_reason", mode="before")
    @classmethod
    def _clean_reason(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("changeReason 必须为字符串")
        if "\x00" in value or any("\ud800" <= ch <= "\udfff" for ch in value):
            raise ValueError("changeReason 含不可保存的控制字符")
        cleaned = value.strip()
        if not 1 <= len(cleaned) <= 300:
            raise ValueError("changeReason 去除首尾空白后长度须为 1～300 字符")
        return cleaned


class RagConfigOut(Schema):
    """API-070/071 统一响应：集合级版本号 + 七键当前值 + 快照元数据。"""

    version_no: int = Field(alias="versionNo", ge=1)
    values: RagConfig
    change_reason: str = Field(alias="changeReason")
    created_by: str | None = Field(default=None, alias="createdBy")
    created_at: datetime = Field(alias="createdAt")
