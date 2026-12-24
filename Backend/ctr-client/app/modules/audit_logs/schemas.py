"""脱敏审计日志分页响应（不返回密钥、令牌、完整凭证或大段问答原文）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import Page, Schema


class AuditLogItem(Schema):
    id: str
    actor_id: str | None = Field(default=None, alias="actorId")
    action: str
    target_type: str = Field(alias="targetType")
    target_id: str | None = Field(default=None, alias="targetId")
    detail: dict[str, Any]
    created_at: datetime = Field(alias="createdAt")


class AuditLogPage(Page[AuditLogItem]):
    pass
