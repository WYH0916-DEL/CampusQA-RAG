"""个人资料与站内通知的请求/响应模型（FR-U10，含 AC-U10-01～11）。

对应契约：
- GET /profile、PATCH /profile、POST /profile/avatar
- GET /notifications、PATCH /notifications/{id}

约定：本文件只做字段与校验，不访问数据库、不处理权限。
"""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.types import CamelModel, IdStr, ResponseModel, Timestamp

# 咨询身份：本科生 / 研究生 / 教职工 / 未设置；只辅助政策适用性判断，不改变 role
Identity = Literal["undergraduate", "graduate", "staff", "unset"]

# 站内通知类别：本期仅纠错处理结果（notifications.category / kind 一致）
NotificationKind = Literal["correction_result"]

# 头像限制：JPG / PNG / WebP，≤ 2 MB，按文件实际内容（魔数）判断而非只看扩展名或 Content-Type
AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_ALLOWED_TYPES: tuple[str, ...] = ("image/jpeg", "image/png", "image/webp")


def detect_avatar_type(data: bytes) -> str | None:
    """按文件头魔数识别头像真实类型；不在白名单内返回 None。"""
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# ---------------------------------------------------------------------------
# 个人资料
# ---------------------------------------------------------------------------

class ProfileOut(ResponseModel):
    """本人资料；不包含 role 修改入口、密码哈希或任何他人信息。"""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "21",
                "nickname": "青禾",
                "avatarUrl": None,
                "identity": "undergraduate",
                "notifyEnabled": True,
            }
        }
    )

    id: IdStr
    nickname: str = Field(description="昵称，2～20 字")
    avatarUrl: str | None = Field(default=None, description="头像地址，未设置为 null")
    identity: Identity
    notifyEnabled: bool = Field(description="是否接收站内纠错处理提醒，不承诺邮件或短信")


class ProfileUpdate(CamelModel):
    """PATCH /profile 请求体：至少提交一项，且已提交字段不得为 null。

    - nickname：去首尾空白后 2～20 字（按 Unicode 码点计数）；
    - identity：只能取四个枚举值之一，修改不会改变 role；
    - notifyEnabled：严格布尔值，不接受 "true" / 1 之类的字符串或数字。

    长度校验写在自定义校验器里而不是 Field(min_length/max_length)，是为了保证
    错误消息始终为中文且按“去掉首尾空白后”的口径判断。
    """

    model_config = ConfigDict(
        json_schema_extra={"example": {"nickname": "青禾", "identity": "graduate", "notifyEnabled": False}}
    )

    nickname: str | None = Field(default=None, description="昵称，去首尾空白后 2～20 字")
    identity: Identity | None = Field(default=None, description="咨询身份")
    notifyEnabled: StrictBool | None = Field(default=None, description="站内提醒开关")

    @field_validator("identity", mode="before")
    @classmethod
    def _check_identity(cls, value: object) -> object:
        if value is None:
            return None
        if value not in ("undergraduate", "graduate", "staff", "unset"):
            raise PydanticCustomError(
                "invalid_identity", "咨询身份只能取 undergraduate、graduate、staff、unset"
            )
        return value

    @field_validator("nickname")
    @classmethod
    def _normalize_nickname(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not (2 <= len(value) <= 20):
            raise PydanticCustomError("nickname_length", "昵称长度需为 2～20 字（去掉首尾空白后）")
        return value

    @field_validator("notifyEnabled", mode="before")
    @classmethod
    def _check_notify_enabled(cls, value: object) -> object:
        if value is None or isinstance(value, bool):
            return value
        raise PydanticCustomError("invalid_notify_enabled", "notifyEnabled 必须是布尔值 true 或 false")

    @model_validator(mode="after")
    def _at_least_one_present(self) -> "ProfileUpdate":
        submitted = self.model_fields_set
        if not submitted:
            raise PydanticCustomError("empty_update", "至少提交 nickname、identity、notifyEnabled 中的一项")
        for name in ("nickname", "identity", "notifyEnabled"):
            if name in submitted and getattr(self, name) is None:
                raise PydanticCustomError("null_field", "字段不能为 null，如无需修改请省略该字段")
        return self


class AvatarOut(ResponseModel):
    """POST /profile/avatar 响应；上传成功返回新头像地址，失败时保留旧图。"""

    model_config = ConfigDict(json_schema_extra={"example": {"avatarUrl": "/api/v1/media/avatars/21.webp"}})

    avatarUrl: str = Field(description="头像地址")


# ---------------------------------------------------------------------------
# 站内通知
# ---------------------------------------------------------------------------

class NotificationItem(ResponseModel):
    """站内通知项；summary 为脱敏摘要，不含原问题或个人信息。"""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "301",
                "kind": "correction_result",
                "correctionId": "76",
                "summary": "你对回答的纠错已处理：已采纳并修订相关政策说明",
                "createdAt": "2026-09-01T10:01:00+08:00",
                "readAt": None,
            }
        }
    )

    id: IdStr
    kind: NotificationKind
    correctionId: IdStr | None = Field(
        default=None, description="对应纠错记录 ID；纠错记录到期清理后为 null，摘要保留"
    )
    summary: str = Field(description="脱敏摘要，最多 300 字")
    createdAt: Timestamp
    readAt: Timestamp | None = Field(default=None, description="首次已读时间；未读为 null")


class NotificationPatch(CamelModel):
    """PATCH /notifications/{id} 请求体：仅支持标记已读。

    契约只定义 read=true；重复标记保留首次 readAt。用 StrictBool + 校验器而不是
    Literal[True]，是为了让 read=false 时也返回中文错误消息。
    """

    model_config = ConfigDict(json_schema_extra={"example": {"read": True}})

    read: StrictBool = Field(description="固定传 true，将通知标记为已读")

    @field_validator("read")
    @classmethod
    def _must_be_true(cls, value: bool) -> bool:
        if value is not True:
            raise PydanticCustomError("read_must_be_true", "read 仅支持 true，不能将通知标记为未读")
        return value


__all__ = [
    "Identity",
    "NotificationKind",
    "AVATAR_MAX_BYTES",
    "AVATAR_ALLOWED_TYPES",
    "detect_avatar_type",
    "ProfileOut",
    "ProfileUpdate",
    "AvatarOut",
    "NotificationItem",
    "NotificationPatch",
]
