"""路由公共依赖：当前用户、写入头校验。

现状说明（G1-D）：
- ``get_current_user`` 只完成“缺令牌 → 401 AUTH_EXPIRED”和 Bearer 格式检查，
  真正的 JWT 校验、登录失败锁定、角色判断属于 M-03 认证模块（梁展榕）。
  在认证接口接入前，携带令牌的请求会得到 503 UNAVAILABLE，避免出现
  “随便一个字符串都能当登录态”的不安全占位实现；
- 单元测试可通过 ``app.dependency_overrides[get_current_user]`` 注入测试用户；
- ``idempotency_key`` 按契约对 POST 校验 ``Idempotency-Key``（UUID），并向 /docs
  暴露该请求头。是否豁免（登录/登出/提问/取消）由对应模块自行决定，本组的
  收藏、纠错、头像上传都不豁免。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import ApiError, auth_expired, require_idempotency_key

# auto_error=False：缺少 Authorization 时由 get_current_user 统一转为 401 AUTH_EXPIRED
bearer_scheme = HTTPBearer(auto_error=False, description="Authorization: Bearer <accessToken>")


@dataclass(frozen=True)
class UserCtx:
    """当前登录用户的只读上下文；role 只取 user / admin，由认证模块提供。"""

    id: str
    role: str = "user"
    username: str = ""
    nickname: str = ""


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> UserCtx:
    """解析当前登录用户。

    - 无 Authorization 头、非 Bearer 或空令牌 → 401 AUTH_EXPIRED；
    - 有令牌但认证模块尚未接入 → 503 UNAVAILABLE（等待 M-03 实现后替换本段）。
    """
    if credentials is None or not (credentials.credentials or "").strip():
        raise auth_expired("请先登录")
    # TODO(M-03 认证模块·梁展榕): 校验 JWT 签名、过期时间与撤销状态，返回真实 UserCtx。
    #   接入后删除下面这行，改为 model_validate(token_payload)。
    raise ApiError("UNAVAILABLE", "认证模块尚未接入，暂时无法校验令牌")


def idempotency_key(
    value: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            description="客户端新建的 UUID；24 小时内同账号、同方法、同路径、同键、同内容重放返回原资源",
        ),
    ] = None,
) -> str:
    """FastAPI 依赖：校验 POST 必须携带合法 UUID 的 Idempotency-Key，缺失或非法报 400。"""
    return require_idempotency_key(value)


__all__ = [
    "bearer_scheme",
    "UserCtx",
    "get_current_user",
    "idempotency_key",
]
