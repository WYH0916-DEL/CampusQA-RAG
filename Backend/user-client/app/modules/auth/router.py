"""FR-C01、FR-C02 的用户端认证路由。"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from campusqa_platform.auth import (
    ACCESS_TOKEN_TTL_SECONDS,
    AccountLocked,
    InvalidCredentials,
    LoginAttemptExpired,
    User,
)
from campusqa_platform.passwords import PasswordCheckUnavailable
from campusqa_platform.tokens import encode_access_token
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import UUID4, Field, SecretStr, StringConstraints

from app.api.deps import AuthStoreDep, CurrentSession
from app.core.config import get_settings
from app.core.errors import AppError
from app.schemas.common import ErrorResponse, Schema

AUTH_ENDPOINT_IDS = frozenset({"API-002", "API-003", "API-004"})
router = APIRouter(prefix="/auth", tags=["认证与权限"])

_SESSION_ERRORS = {
    401: {"model": ErrorResponse, "description": "缺少有效登录态。"},
    503: {"model": ErrorResponse, "description": "认证服务暂不可用。"},
}


class LoginRequest(Schema):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    password: SecretStr = Field(min_length=1)


class AuthUser(Schema):
    id: str
    username: str
    role: Literal["user", "admin"]
    nickname: str

    @classmethod
    def from_account(cls, user: User) -> AuthUser:
        return cls(id=str(user.id), username=user.username, role=user.role, nickname=user.nickname)


class LoginResponse(Schema):
    access_token: str = Field(alias="accessToken")
    expires_in: int = Field(default=ACCESS_TOKEN_TTL_SECONDS, alias="expiresIn")
    token_type: Literal["Bearer"] = Field(default="Bearer", alias="tokenType")
    user: AuthUser


def _require_json_media_type(request: Request) -> None:
    value = request.headers.get("Content-Type")
    if value is None:
        return
    media_type = value.split(";", 1)[0].strip().lower()
    if media_type != "application/json" and not (
        media_type.startswith("application/") and media_type.endswith("+json")
    ):
        raise AppError(415, "UNSUPPORTED_TYPE", "登录请求正文需使用 JSON")


@router.post(
    "/login",
    operation_id="api_api_002_login",
    dependencies=[Depends(_require_json_media_type)],
    responses={
        401: {"model": ErrorResponse, "description": "账号或密码有误，或重试的登录态已失效。"},
        415: {"model": ErrorResponse, "description": "请求正文不是 JSON。"},
        429: {
            "model": ErrorResponse,
            "description": "账号暂时锁定。",
            "headers": {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}},
        },
        503: _SESSION_ERRORS[503],
    },
)
async def login(
    payload: LoginRequest,
    response: Response,
    store: AuthStoreDep,
    attempt_id: Annotated[
        UUID4 | None,
        Header(alias="X-Login-Attempt-Id", description="同一次登录网络重试复用的 UUID v4。"),
    ] = None,
) -> LoginResponse:
    signing_secret = get_settings().jwt_secret.get_secret_value()
    if not signing_secret:
        raise AppError(503, "UNAVAILABLE", "认证服务暂不可用")
    try:
        session = await store.login(
            payload.username, payload.password.get_secret_value(), attempt_id=attempt_id
        )
    except PasswordCheckUnavailable:
        raise AppError(503, "UNAVAILABLE", "认证服务暂不可用") from None
    except InvalidCredentials:
        raise AppError(401, "INVALID_CREDENTIALS", "账号或密码有误") from None
    except LoginAttemptExpired:
        raise AppError(401, "AUTH_EXPIRED", "此次登录状态已失效，请重新登录") from None
    except AccountLocked as exc:
        raise AppError(
            429,
            "ACCOUNT_LOCKED",
            f"请在 {exc.retry_after} 秒后重试登录",
            {"retryAfterSeconds": exc.retry_after},
            headers={"Retry-After": str(exc.retry_after)},
        ) from None

    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(
        user=AuthUser.from_account(session.user),
        access_token=encode_access_token(
            user=session.user,
            jti=session.jti,
            issued_at=session.issued_at,
            expires_at=session.expires_at,
            secret=signing_secret,
        ),
    )


@router.post(
    "/logout",
    status_code=204,
    response_class=Response,
    operation_id="api_api_003_logout",
    responses={
        **_SESSION_ERRORS,
        400: {"model": ErrorResponse, "description": "退出无需请求正文。"},
    },
)
async def logout(request: Request, session: CurrentSession, store: AuthStoreDep) -> Response:
    async for chunk in request.stream():
        if chunk:
            raise AppError(400, "BAD_REQUEST", "退出请求不接收正文")
    revoked = await store.logout(session.user.id, UUID(session.principal.jti))
    if not revoked:
        raise AppError(401, "AUTH_EXPIRED", "登录状态无效或已过期")
    return Response(status_code=204)


@router.get("/me", operation_id="api_api_004_me", responses=_SESSION_ERRORS)
async def current_user(session: CurrentSession, response: Response) -> AuthUser:
    response.headers["Cache-Control"] = "no-store"
    return AuthUser.from_account(session.user)
