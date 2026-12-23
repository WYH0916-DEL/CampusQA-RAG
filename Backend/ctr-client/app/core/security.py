"两个服务按约定共享的 JWT 签发与校验基础函数。"

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import get_settings
from app.core.errors import AppError


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str
    jti: str
    exp: int


def create_access_token(subject: str, role: str = "user", expires_in: int | None = None) -> str:
    "签发访问令牌。登录尚未实现；该辅助函数供后续鉴权接入与测试使用。"

    settings = get_settings()
    if role not in {"user", "admin"}:
        raise ValueError("Unsupported role")
    issued_at = datetime.now(UTC)
    lifetime = expires_in if expires_in is not None else settings.access_token_expire_seconds
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "iat": int(issued_at.timestamp()),
        "exp": int((issued_at + timedelta(seconds=lifetime)).timestamp()),
        "jti": secrets.token_hex(16),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> Principal:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub", "role", "jti"]},
        )
    except jwt.InvalidTokenError as exc:
        raise AppError(401, "AUTH_EXPIRED", "登录状态无效或已过期") from exc

    subject = payload.get("sub")
    role = payload.get("role")
    jti = payload.get("jti")
    exp = payload.get("exp")
    if (
        not isinstance(subject, str)
        or not subject
        or role not in {"user", "admin"}
        or not isinstance(jti, str)
        or not isinstance(exp, int)
    ):
        raise AppError(401, "AUTH_EXPIRED", "登录状态无效或已过期")
    # TODO(G1-AUTH): 按 login_sessions 拒绝已撤销或已登出的 jti。
    return Principal(subject=subject, role=role, jti=jti, exp=exp)
