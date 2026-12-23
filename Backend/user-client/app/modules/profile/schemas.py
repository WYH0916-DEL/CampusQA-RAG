"""G1-D 个人中心与站内通知的请求/响应模型（FR-U10，AC-U10-01～11）。

对应契约（04 册）：
- GET   /profile             读取本人资料
- PATCH /profile             修改昵称、咨询身份、站内提醒开关
- POST  /profile/avatar      上传头像（JPG/PNG/WebP，≤2 MB，按内容魔数判定）
- GET   /notifications       本人通知分页列表（unreadOnly 可选）
- PATCH /notifications/{id}  标记本人通知已读（read=true）

冻结口径：
- 字段一律按契约 camelCase 传输；请求体拒绝未知字段（不能提交 userId、role）；
- 昵称去首尾空白后按 Unicode 码点计 2～20 字；identity 只辅助政策适用性判断，
  修改它绝不改变账号 role；
- notifyEnabled / read 为严格布尔值，不接受 "true"、1 之类宽松转换；
- 时间按北京时间 RFC 3339 输出（+08:00）；
- 站内通知 summary 对应库表 notifications.content，为脱敏摘要（≤300 字）；
  correctionId 对应 notifications.correction_id，纠错记录到期清理后为 null。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.schemas.common import IdStr, Page, Schema, Timestamp

Identity = Literal["undergraduate", "graduate", "staff", "unset"]
NotificationKind = Literal["correction_result"]

# 头像：JPG / PNG / WebP，≤2 MB；只认文件头魔数，不信任文件名或 Content-Type。
AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_ALLOWED_TYPES: tuple[str, ...] = ("image/jpeg", "image/png", "image/webp")

_NULL_FIELD_MESSAGE = "字段不能为 null，如无需修改请省略该字段"


def detect_avatar_type(data: bytes) -> str | None:
    """按文件头魔数初筛头像类型；不在白名单内返回 None。

    仅做模型层初筛：伪造文件头或截断文件仍可能通过，且不校验图片能否解码。
    G4-D 落盘前必须再完整解码校验为有效图片，失败时保留旧头像（AC-U10-01）。
    """

    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class ProfileOut(Schema):
    """本人资料响应：不包含 role、密码哈希或任何他人信息。"""

    id: IdStr
    nickname: str = Field(description="昵称，去首尾空白后 2～20 字")
    avatar_url: str | None = Field(
        default=None, alias="avatarUrl", description="头像地址，未设置为 null"
    )
    identity: Identity = Field(description="咨询身份：本科生/研究生/教职工/未设置")
    notify_enabled: bool = Field(alias="notifyEnabled", description="是否接收站内纠错处理提醒")


class ProfileUpdate(Schema):
    """PATCH /profile 请求体：至少提交一项，且已提交字段不得为 null。

    三个字段的 OpenAPI 类型均为非可空（默认省略时由运行时校验器拦截显式 null，
    避免前端按 OpenAPI 生成类型时误以为可以提交 null）。
    """

    nickname: str = Field(
        default=None, description="昵称，可省略、不可为 null；去首尾空白后 2～20 字"
    )
    identity: Identity = Field(
        default=None, description="咨询身份，可省略、不可为 null；修改不改变 role"
    )
    notify_enabled: StrictBool = Field(
        default=None,
        alias="notifyEnabled",
        description="站内提醒开关，可省略、不可为 null；严格布尔值",
    )

    @field_validator("nickname", mode="before")
    @classmethod
    def _reject_null_nickname(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_field", _NULL_FIELD_MESSAGE)
        return value

    @field_validator("nickname")
    @classmethod
    def _normalize_nickname(cls, value: str) -> str:
        normalized = value.strip()
        if not 2 <= len(normalized) <= 20:
            raise PydanticCustomError("nickname_length", "昵称长度需为 2～20 字（去掉首尾空白后）")
        return normalized

    @field_validator("identity", mode="before")
    @classmethod
    def _check_identity(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_field", _NULL_FIELD_MESSAGE)
        if value not in ("undergraduate", "graduate", "staff", "unset"):
            raise PydanticCustomError(
                "invalid_identity", "咨询身份只能取 undergraduate、graduate、staff、unset"
            )
        return value

    @field_validator("notify_enabled", mode="before")
    @classmethod
    def _check_notify_enabled(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_field", _NULL_FIELD_MESSAGE)
        if not isinstance(value, bool):
            raise PydanticCustomError(
                "invalid_notify_enabled", "notifyEnabled 必须是布尔值 true 或 false"
            )
        return value

    @model_validator(mode="after")
    def _require_at_least_one_field(self) -> ProfileUpdate:
        if not self.model_fields_set:
            raise PydanticCustomError(
                "empty_update", "至少提交 nickname、identity、notifyEnabled 中的一项"
            )
        return self


class AvatarOut(Schema):
    """POST /profile/avatar 响应：上传成功返回新头像地址；失败时保留旧图。"""

    avatar_url: str = Field(alias="avatarUrl", min_length=1, description="新头像地址")


class NotificationItem(Schema):
    """本人站内通知项；summary 为脱敏摘要，不含原问题或个人信息。"""

    id: IdStr
    kind: NotificationKind = Field(description="本期仅 correction_result")
    correction_id: IdStr | None = Field(
        default=None,
        alias="correctionId",
        description="对应纠错记录 ID；到期清理后为 null，摘要保留",
    )
    summary: str = Field(min_length=1, max_length=300, description="脱敏摘要，最多 300 字")
    created_at: Timestamp = Field(alias="createdAt")
    read_at: Timestamp | None = Field(
        default=None, alias="readAt", description="首次已读时间；未读为 null"
    )


class NotificationPage(Page[NotificationItem]):
    pass


class NotificationPatch(Schema):
    """PATCH /notifications/{id} 请求体：仅支持 read=true，重复标记保留首次 readAt。"""

    read: StrictBool = Field(description="固定传 true，将本人通知标记为已读")

    @field_validator("read", mode="before")
    @classmethod
    def _must_be_true(cls, value: object) -> object:
        if value is not True:
            raise PydanticCustomError(
                "read_must_be_true", "read 仅支持 true，不能将通知标记为未读"
            )
        return value


__all__ = [
    "AVATAR_ALLOWED_TYPES",
    "AVATAR_MAX_BYTES",
    "AvatarOut",
    "Identity",
    "NotificationItem",
    "NotificationKind",
    "NotificationPage",
    "NotificationPatch",
    "ProfileOut",
    "ProfileUpdate",
    "detect_avatar_type",
]
