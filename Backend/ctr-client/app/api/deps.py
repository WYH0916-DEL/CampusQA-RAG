"仅允许管理端访问的鉴权依赖。"

from __future__ import annotations

from typing import Annotated

from campusqa_platform.auth import AuthStore
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.security import Principal, authenticate_token

bearer = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


def get_auth_store(request: Request) -> AuthStore:
    return request.app.state.auth_store


async def get_current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    store: Annotated[AuthStore, Depends(get_auth_store)],
) -> Principal:
    if credentials is None or len(request.headers.getlist("authorization")) != 1:
        raise AppError(401, "AUTH_EXPIRED", "请先登录")
    return await authenticate_token(credentials.credentials, store)


def require_admin_principal(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    if principal.role != "admin":
        raise AppError(403, "FORBIDDEN", "需要管理员权限")
    return principal


AdminPrincipal = Annotated[Principal, Depends(require_admin_principal)]
