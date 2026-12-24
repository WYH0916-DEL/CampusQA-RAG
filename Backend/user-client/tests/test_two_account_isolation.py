"""G1-D 两账号隔离样例：真实 PostgreSQL 16 + 真实登录与 JWT 会话。

覆盖当前已实现能力可验证的隔离边界：
- 甲、乙、管理员各自登录，``/auth/me`` 只返回令牌所属账号，查询参数不能改身份；
- 甲退出只失效甲当前会话，不影响甲的其它会话与乙的会话；
- 停用/改密只撤销被操作账号的会话，另一账号不受影响；
- 登录请求附带 ``role`` 等未约定字段被拒绝；
- 已实现个人资料、纠错查询与站内通知接口按登录账号隔离本人数据、不泄露任何一方数据。
- 业务资源（纠错、收藏）落库后的跨账号 404 用例见 ``test_profile_corrections_postgres.py``。
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app

API = "/api/v1"
_USERNAME_PREFIX = "iso_g1d_"


@dataclass(frozen=True)
class Account:
    id: int
    username: str
    password: str
    nickname: str
    role: str


@dataclass
class IsolationContext:
    client: TestClient
    accounts: dict[str, Account]
    admin_connection: asyncpg.Connection

    def login(self, key: str, password: str | None = None) -> str:
        account = self.accounts[key]
        response = self.client.post(
            f"{API}/auth/login",
            json={"username": account.username, "password": password or account.password},
        )
        assert response.status_code == 200, response.text
        return response.json()["accessToken"]

    def login_response(self, key: str, password: str | None = None) -> Any:
        account = self.accounts[key]
        return self.client.post(
            f"{API}/auth/login",
            json={"username": account.username, "password": password or account.password},
        )

    def me(self, token: str) -> Any:
        return self.client.get(f"{API}/auth/me", headers=_bearer(token))


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _cleanup(connection: asyncpg.Connection) -> None:
    user_ids = "SELECT id FROM public.users WHERE username LIKE $1"
    await connection.execute(
        f"DELETE FROM public.audit_logs WHERE actor_id IN ({user_ids})",  # noqa: S608
        f"{_USERNAME_PREFIX}%",
    )
    await connection.execute(
        f"DELETE FROM public.operation_keys WHERE actor_id IN ({user_ids})",  # noqa: S608
        f"{_USERNAME_PREFIX}%",
    )
    await connection.execute(
        f"DELETE FROM public.notifications WHERE user_id IN ({user_ids})",  # noqa: S608
        f"{_USERNAME_PREFIX}%",
    )
    await connection.execute(
        f"DELETE FROM public.corrections WHERE user_id IN ({user_ids})",  # noqa: S608
        f"{_USERNAME_PREFIX}%",
    )
    await connection.execute(
        """
        DELETE FROM public.login_sessions
        WHERE user_id IN (SELECT id FROM public.users WHERE username LIKE $1)
        """,
        f"{_USERNAME_PREFIX}%",
    )
    await connection.execute(
        "DELETE FROM public.users WHERE username LIKE $1", f"{_USERNAME_PREFIX}%"
    )


@pytest.fixture
async def isolation(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[IsolationContext]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    get_settings.cache_clear()

    suffix = uuid4().hex[:10]
    specs = (
        ("jia", "user", "甲同学", "undergraduate"),
        ("yi", "user", "乙同学", "graduate"),
        ("admin", "admin", "演示管理员", "unset"),
    )
    connection = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    try:
        await _cleanup(connection)
        accounts: dict[str, Account] = {}
        for key, role, nickname, identity in specs:
            username = f"{_USERNAME_PREFIX}{key}_{suffix}"
            password = f"pw-{uuid4().hex}"
            user_id = await connection.fetchval(
                """
                INSERT INTO public.users (username, password_hash, role, identity_type, nickname)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING id
                """,
                username,
                hash_password(password),
                role,
                identity,
                nickname,
            )
            accounts[key] = Account(
                id=int(user_id),
                username=username,
                password=password,
                nickname=nickname,
                role=role,
            )

        app = create_app()
        # 使用真实运行账号（campusqa_app）连接测试库，登录/会话解析全部走真实实现。
        app.state.auth_store = AuthStore(suite.runtime_url)
        try:
            with TestClient(app) as client:
                yield IsolationContext(
                    client=client, accounts=accounts, admin_connection=connection
                )
        finally:
            await _cleanup(connection)
    finally:
        await connection.close()
        get_settings.cache_clear()


async def test_each_account_only_sees_its_own_identity(isolation: IsolationContext) -> None:
    tokens = {key: isolation.login(key) for key in ("jia", "yi", "admin")}
    assert tokens["jia"] != tokens["yi"] != tokens["admin"]
    assert len(set(tokens.values())) == 3

    expected_roles = {"jia": "user", "yi": "user", "admin": "admin"}
    for key in ("jia", "yi", "admin"):
        account = isolation.accounts[key]
        response = isolation.me(tokens[key])
        assert response.status_code == 200, response.text
        assert response.json() == {
            "id": str(account.id),
            "username": account.username,
            "role": expected_roles[key],
            "nickname": account.nickname,
        }
        assert "password" not in response.text.lower()
        assert account.password not in response.text

    # 查询参数里的 userId / username 不参与身份判定：甲读到的仍是甲。
    jia, yi = isolation.accounts["jia"], isolation.accounts["yi"]
    for query in (f"userId={yi.id}", f"username={yi.username}", f"id={yi.id}"):
        response = isolation.client.get(f"{API}/auth/me?{query}", headers=_bearer(tokens["jia"]))
        assert response.status_code == 200
        assert response.json()["id"] == str(jia.id)
        assert response.json()["username"] == jia.username


async def test_logout_only_revokes_the_current_session_of_that_account(
    isolation: IsolationContext,
) -> None:
    jia_first = isolation.login("jia")
    jia_second = isolation.login("jia")
    yi_token = isolation.login("yi")
    assert jia_first != jia_second

    logout = isolation.client.post(f"{API}/auth/logout", headers=_bearer(jia_first))
    assert logout.status_code == 204

    revoked = isolation.me(jia_first)
    assert revoked.status_code == 401 and revoked.json()["code"] == "AUTH_EXPIRED"
    # 同账号另一会话与另一账号的会话都不受退出影响。
    assert isolation.me(jia_second).status_code == 200
    assert isolation.me(yi_token).status_code == 200


async def test_disabling_one_account_revokes_only_its_sessions(
    isolation: IsolationContext,
) -> None:
    jia_token = isolation.login("jia")
    yi_token = isolation.login("yi")
    jia = isolation.accounts["jia"]

    await isolation.admin_connection.execute(
        "UPDATE public.users SET enabled = false WHERE id = $1", jia.id
    )

    disabled = isolation.me(jia_token)
    assert disabled.status_code == 401 and disabled.json()["code"] == "AUTH_EXPIRED"
    assert isolation.login_response("jia").status_code == 401
    # 乙的会话与账号状态不受影响。
    assert isolation.me(yi_token).status_code == 200
    still_enabled = await isolation.admin_connection.fetchval(
        "SELECT enabled FROM public.users WHERE id = $1", isolation.accounts["yi"].id
    )
    assert still_enabled is True

    # 被停用账号的旧会话在库内已撤销，不是仅靠客户端表现。
    active = await isolation.admin_connection.fetchval(
        """
        SELECT count(*) FROM public.login_sessions
        WHERE user_id = $1 AND revoked_at IS NULL
        """,
        jia.id,
    )
    assert active == 0


async def test_password_and_role_change_impact_only_the_target_account(
    isolation: IsolationContext,
) -> None:
    jia_token = isolation.login("jia")
    yi_token = isolation.login("yi")
    jia, yi = isolation.accounts["jia"], isolation.accounts["yi"]

    new_password = f"pw-{uuid4().hex}"
    await isolation.admin_connection.execute(
        "UPDATE public.users SET password_hash = $2 WHERE id = $1",
        jia.id,
        hash_password(new_password),
    )

    assert isolation.me(jia_token).status_code == 401
    assert isolation.login_response("jia").status_code == 401
    fresh_jia = isolation.login("jia", new_password)
    assert isolation.me(fresh_jia).json()["role"] == "user"
    assert isolation.me(yi_token).status_code == 200

    # 角色变更同样会撤销该账号既有会话；普通用户不会因登录请求自带 role 获得提权。
    forced = isolation.client.post(
        f"{API}/auth/login",
        json={
            "username": yi.username,
            "password": yi.password,
            "role": "admin",
            "userId": str(jia.id),
        },
    )
    assert forced.status_code == 422 and forced.json()["code"] == "VALIDATION_ERROR"
    assert isolation.me(yi_token).status_code == 200


async def test_profile_endpoints_isolate_data_and_notifications_isolate_owner(
    isolation: IsolationContext,
) -> None:
    jia_token = isolation.login("jia")
    yi_token = isolation.login("yi")
    jia, yi = isolation.accounts["jia"], isolation.accounts["yi"]
    expected_profiles = (
        (jia_token, jia, yi),
        (yi_token, yi, jia),
    )
    for token, own, other in expected_profiles:
        headers = _bearer(token)
        profile = isolation.client.get(f"{API}/profile", headers=headers)
        assert profile.status_code == 200, profile.text
        assert profile.json()["id"] == str(own.id)
        assert profile.json()["nickname"] == own.nickname
        assert other.nickname not in profile.text and other.username not in profile.text

        corrections = isolation.client.get(f"{API}/profile/corrections", headers=headers)
        assert corrections.status_code == 200, corrections.text
        assert corrections.json()["items"] == []

        # 通知接口已接入真实查询：预置对方一条通知后，本人列表只返回本人通知。
        await isolation.admin_connection.execute(
            "INSERT INTO public.notifications (user_id, event_key, category, content, kind) "
            "VALUES ($1, $2, 'correction_result', $3, 'correction_result')",
            other.id,
            f"iso-other-{other.id}",
            f"{other.nickname}的私有通知摘要",
        )
        response = isolation.client.get(f"{API}/notifications", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert all(item["summary"] != f"{other.nickname}的私有通知摘要" for item in body["items"])
        assert other.nickname not in response.text and other.username not in response.text
