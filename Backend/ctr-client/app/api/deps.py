"仅允许管理端访问的鉴权依赖。"

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.security import Principal, decode_access_token

bearer = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


def get_current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError(401, "AUTH_EXPIRED", "请先登录")
    return decode_access_token(credentials.credentials)


def require_admin_principal(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    if principal.role != "admin":
        raise AppError(403, "FORBIDDEN", "需要管理员权限")
    return principal


AdminPrincipal = Annotated[Principal, Depends(require_admin_principal)]
