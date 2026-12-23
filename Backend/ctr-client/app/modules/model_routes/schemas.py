"FR-A08 管理接口请求/响应模型（camelCase 输出，extra=forbid）。"

from typing import Self

from campusqa_shared.model_route_rules import MAX_ROUTE_PRIORITY
from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator

from app.schemas.common import Schema


def _strip_text(value: object) -> object:
    if not isinstance(value, str):
        return value
    value = value.strip()
    if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("字段须为可保存的 UTF-8 文本")
    return value


class ModelRouteCreate(Schema):
    name: str = Field(min_length=1, max_length=80)
    provider: str = Field(min_length=1, max_length=60)
    model_name: str = Field(min_length=1, max_length=120, alias="modelName")
    base_url: str = Field(min_length=1, alias="baseUrl")
    api_key_ref: str = Field(min_length=1, max_length=128, alias="apiKeyRef")
    priority: StrictInt = Field(ge=1, le=MAX_ROUTE_PRIORITY)
    enabled: StrictBool = False

    @field_validator("name", "model_name", "base_url", "api_key_ref", mode="before")
    @classmethod
    def strip_text_fields(cls, value: object) -> object:
        return _strip_text(value)


class ModelRoutePatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider: str | None = Field(default=None, min_length=1, max_length=60)
    model_name: str | None = Field(default=None, min_length=1, max_length=120, alias="modelName")
    base_url: str | None = Field(default=None, min_length=1, alias="baseUrl")
    api_key_ref: str | None = Field(default=None, min_length=1, max_length=128, alias="apiKeyRef")
    priority: StrictInt | None = Field(default=None, ge=1, le=MAX_ROUTE_PRIORITY)
    enabled: StrictBool | None = None

    @field_validator("name", "model_name", "base_url", "api_key_ref", mode="before")
    @classmethod
    def strip_text_fields(cls, value: object) -> object:
        return _strip_text(value)

    @model_validator(mode="after")
    def check_non_empty_patch(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("PATCH 至少需要提交一个可修改字段")
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"字段 {field_name} 不允许为 null")
        return self


class RouteTestRequest(Schema):
    pass


class ModelRouteOut(Schema):
    id: str
    name: str
    provider: str
    model_name: str = Field(alias="modelName")
    enabled: bool
    priority: int
    health_status: str = Field(alias="healthStatus")
    revision: int
    base_url: str = Field(alias="baseUrl")
    api_key_ref: str = Field(alias="apiKeyRef")


class ModelRouteListOut(Schema):
    items: list[ModelRouteOut]


class ModelRouteTestOut(Schema):
    healthy: bool
    latency_ms: int = Field(ge=0, alias="latencyMs")
    checked_at: str = Field(alias="checkedAt")
    error_code: str | None = Field(alias="errorCode")
