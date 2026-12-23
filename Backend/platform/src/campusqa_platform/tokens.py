"""两个 API 服务使用相同的令牌格式和登录态校验。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import jwt

from campusqa_platform.auth import AuthStore, User

JWT_ALGORITHM = "HS256"
_MAX_ID = 9_223_372_036_854_775_807


class InvalidAccessToken(ValueError):
    """令牌无效，或登记的登录态已经失效。"""


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    role: str
    jti: str
    exp: int


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    user: User
    principal: Principal


def encode_access_token(
    *, user: User, jti: UUID, issued_at: datetime, expires_at: datetime, secret: str
) -> str:
    return jwt.encode(
        {
            "sub": str(user.id),
            "role": user.role,
            "iat": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": str(jti),
        },
        secret,
        algorithm=JWT_ALGORITHM,
    )


def decode_access_token(token: str, secret: str) -> Principal:
    if not secret:
        raise InvalidAccessToken
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "role", "iat", "exp", "jti"]},
        )
        subject = claims["sub"]
        role = claims["role"]
        jti = claims["jti"]
        issued = claims["iat"]
        expires = claims["exp"]
        if (
            not isinstance(subject, str)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", subject)
            or int(subject) > _MAX_ID
            or role not in ("user", "admin")
            or not isinstance(jti, str)
            or type(issued) is not int
            or type(expires) is not int
            or issued >= expires
        ):
            raise InvalidAccessToken
        session_id = UUID(jti)
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
        raise InvalidAccessToken from None
    return Principal(subject, role, str(session_id), expires)


async def verify_access_session(
    token: str, *, secret: str, store: AuthStore
) -> AuthenticatedSession:
    principal = decode_access_token(token, secret)
    user = await store.resolve(int(principal.subject), UUID(principal.jti))
    if user is None or user.role != principal.role:
        raise InvalidAccessToken
    return AuthenticatedSession(user, principal)
