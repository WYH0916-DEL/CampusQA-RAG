"用户端登录态校验与错误映射。"

from __future__ import annotations

from campusqa_platform.auth import AuthStore
from campusqa_platform.tokens import AuthenticatedSession, InvalidAccessToken, verify_access_session
from campusqa_platform.tokens import Principal as Principal

from app.core.config import get_settings
from app.core.errors import AppError


async def authenticate_token(token: str, store: AuthStore) -> AuthenticatedSession:
    try:
        return await verify_access_session(
            token, secret=get_settings().jwt_secret.get_secret_value(), store=store
        )
    except InvalidAccessToken:
        raise AppError(401, "AUTH_EXPIRED", "登录状态无效或已过期") from None
