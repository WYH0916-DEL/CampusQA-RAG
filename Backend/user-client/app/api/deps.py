"用户端路由使用的鉴权依赖。"

from __future__ import annotations

from typing import Annotated

from campusqa_platform.auth import AuthStore
from campusqa_platform.tokens import AuthenticatedSession
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.security import Principal, authenticate_token

bearer = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


def get_auth_store(request: Request) -> AuthStore:
    return request.app.state.auth_store


AuthStoreDep = Annotated[AuthStore, Depends(get_auth_store)]


async def get_current_session(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    store: AuthStoreDep,
) -> AuthenticatedSession:
    if credentials is None or len(request.headers.getlist("authorization")) != 1:
        raise AppError(401, "AUTH_EXPIRED", "请先登录")
    return await authenticate_token(credentials.credentials, store)


CurrentSession = Annotated[AuthenticatedSession, Depends(get_current_session)]


def get_current_principal(session: CurrentSession) -> Principal:
    return session.principal


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]
