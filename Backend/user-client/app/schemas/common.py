"该服务 API 模式共用的基础模型。"

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Page[T](Schema):
    items: list[T]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100, alias="pageSize")
    total: int = Field(ge=0)


class ErrorResponse(Schema):
    code: str
    message: str
    request_id: str = Field(alias="requestId")
    details: Any | None = None
