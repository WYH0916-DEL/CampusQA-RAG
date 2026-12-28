"""G4-D 资料与纠错切片真实 PostgreSQL 16 集成测试（API-015 / 019 / 020 / 022）。

运行角色：应用侧全部走 ``suite.runtime_url``（``campusqa_app`` 最小权限角色），
测试断言连接 ``current_user = 'campusqa_app'``；种子与清理仅测试代码用管理连接执行。
覆盖：字段契约、幂等回放/异体冲突、404/409 目标守卫与失败事务零残留、
AC-U10-02 刷新后生效、AC-U10-03 role 不变、AC-U10-04 关通知仍可查纠错、
AC-U07-02 待审文本不改写原消息与 chunks、跨账号隔离及清理后全表零残留。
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
from campusqa_platform.tokens import decode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app

API = "/api/v1"
_PREFIX = "g4d_test_"


@dataclass(frozen=True)
class SeededIds:
    jia_id: int
    yi_id: int
    admin_id: int
    jia_username: str
    yi_username: str
    jia_password: str
    yi_password: str
    a_jia: int
    q_jia: int
    a_jia_stream: int
    a_jia_deleted: int
    a_yi: int
    pending_corr_id: int
    accepted_corr_id: int
    yi_corr_id: int


@dataclass
class PgContext:
    client: TestClient
    admin_conn: asyncpg.Connection
    suite: TestDatabaseSuite
    ids: SeededIds

    def login(self, key: str) -> str:
        username = self.ids.jia_username if key == "jia" else self.ids.yi_username
        password = self.ids.jia_password if key == "jia" else self.ids.yi_password
        resp = self.client.post(
            f"{API}/auth/login",
            json={"username": username, "password": password},
        )
        assert resp.status_code == 200, f"{key} login failed: {resp.text}"
        return resp.json()["accessToken"]


async def _make_message(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    role: str,
    seq_no: int,
    content: str,
    status: str,
    reply_to: int | None = None,
) -> int:
    is_user = role == "user"
    cols = [
        "session_id",
        "role",
        "seq_no",
        "reply_to",
        "client_request_id",
        "content",
        "status",
        "outcome",
        "finished_at",
    ]
    vals: list[Any] = [
        session_id,
        role,
        seq_no,
        None if is_user else reply_to,
        str(uuid4()) if is_user else None,
        content,
        status,
        None if (is_user or status != "done") else "refused",
    ]
    finished_expr = "now()" if (not is_user and status != "streaming") else "NULL"
    cols_sql = ", ".join(cols)
    ph = ", ".join(f"${i}" for i in range(1, len(vals) + 1))
    sql = (
        f"INSERT INTO public.chat_messages ({cols_sql}) VALUES ({ph}, {finished_expr}) RETURNING id"
    )
    return int(await conn.fetchval(sql, *vals))


@pytest.fixture
async def pg_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[PgContext]:
    suite = migrated_user_database
    secret = secrets.token_hex(32)
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    get_settings.cache_clear()

    conn = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    suffix = uuid4().hex[:8]
    jia_username = f"{_PREFIX}jia_{suffix}"
    yi_username = f"{_PREFIX}yi_{suffix}"
    admin_username = f"{_PREFIX}admin_{suffix}"
    jia_pw = f"pw-{uuid4().hex}"
    yi_pw = f"pw-{uuid4().hex}"
    session_ids: list[int] = []
    try:
        async with conn.transaction():
            jia_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname) "
                    "VALUES ($1, $2, 'user', 'undergraduate', '甲同学原名') RETURNING id",
                    jia_username,
                    hash_password(jia_pw),
                )
            )
            yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname) "
                    "VALUES ($1, $2, 'user', 'graduate', '乙同学原名') RETURNING id",
                    yi_username,
                    hash_password(yi_pw),
                )
            )
            admin_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users (username, password_hash, role, nickname) "
                    "VALUES ($1, 'synthetic-hash', 'admin', '演示管理员') RETURNING id",
                    admin_username,
                )
            )
            s_jia = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, '甲会话') RETURNING id",
                    jia_id,
                )
            )
            s_jia_del = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions "
                    "(user_id, title, is_deleted, deleted_at) "
                    "VALUES ($1, '甲已删会话', true, now()) RETURNING id",
                    jia_id,
                )
            )
            s_yi = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, '乙会话') RETURNING id",
                    yi_id,
                )
            )
            session_ids = [s_jia, s_jia_del, s_yi]

            q_jia = await _make_message(
                conn,
                session_id=s_jia,
                role="user",
                seq_no=1,
                content="甲的问题",
                status="done",
            )
            a_jia = await _make_message(
                conn,
                session_id=s_jia,
                role="assistant",
                seq_no=2,
                content="甲的原始回答正文",
                status="done",
                reply_to=q_jia,
            )
            q_stream = await _make_message(
                conn,
                session_id=s_jia,
                role="user",
                seq_no=3,
                content="流式问题",
                status="done",
            )
            a_jia_stream = await _make_message(
                conn,
                session_id=s_jia,
                role="assistant",
                seq_no=4,
                content="",
                status="streaming",
                reply_to=q_stream,
            )
            q_del = await _make_message(
                conn,
                session_id=s_jia_del,
                role="user",
                seq_no=1,
                content="已删会话问题",
                status="done",
            )
            a_jia_deleted = await _make_message(
                conn,
                session_id=s_jia_del,
                role="assistant",
                seq_no=2,
                content="已删会话回答",
                status="done",
                reply_to=q_del,
            )
            q_yi = await _make_message(
                conn,
                session_id=s_yi,
                role="user",
                seq_no=1,
                content="乙的问题",
                status="done",
            )
            a_yi = await _make_message(
                conn,
                session_id=s_yi,
                role="assistant",
                seq_no=2,
                content="乙的私密回答",
                status="done",
                reply_to=q_yi,
            )

            pending_corr_id = int(
                await conn.fetchval(
                    """
                    INSERT INTO public.corrections
                        (kind, message_id, user_id, content, created_at)
                    VALUES ('supplement', $1, $2, '早期补充说明',
                            '2026-12-01T08:00:00+08:00'::timestamptz)
                    RETURNING id
                    """,
                    a_jia,
                    jia_id,
                )
            )
            accepted_corr_id = int(
                await conn.fetchval(
                    """
                    INSERT INTO public.corrections (
                        kind, message_id, user_id, content, status,
                        handled_by, handled_at, resolution, created_at
                    ) VALUES (
                        'correction', $1, $2, '历史条款纠错', 'accepted', $3,
                        '2026-12-10T10:00:00+08:00'::timestamptz,
                        '已核对原文并修订引用版本，感谢反馈。',
                        '2026-12-05T09:00:00+08:00'::timestamptz
                    ) RETURNING id
                    """,
                    a_jia,
                    jia_id,
                    admin_id,
                )
            )
            yi_corr_id = int(
                await conn.fetchval(
                    """
                    INSERT INTO public.corrections (
                        kind, message_id, user_id, content, status,
                        handled_by, handled_at, resolution
                    ) VALUES (
                        'correction', $1, $2, '乙的纠错内容', 'rejected',
                        $3, now(), '乙的驳回原因'
                    ) RETURNING id
                    """,
                    a_yi,
                    yi_id,
                    admin_id,
                )
            )

        ids = SeededIds(
            jia_id=jia_id,
            yi_id=yi_id,
            admin_id=admin_id,
            jia_username=jia_username,
            yi_username=yi_username,
            jia_password=jia_pw,
            yi_password=yi_pw,
            a_jia=a_jia,
            q_jia=q_jia,
            a_jia_stream=a_jia_stream,
            a_jia_deleted=a_jia_deleted,
            a_yi=a_yi,
            pending_corr_id=pending_corr_id,
            accepted_corr_id=accepted_corr_id,
            yi_corr_id=yi_corr_id,
        )

        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            ctx = PgContext(client=client, admin_conn=conn, suite=suite, ids=ids)
            try:
                yield ctx
            finally:
                user_ids = [jia_id, yi_id, admin_id]
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM public.feedbacks WHERE user_id = ANY($1::bigint[])", user_ids
                    )
                    await conn.execute(
                        "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])", user_ids
                    )
                    await conn.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.corrections WHERE user_id = ANY($1::bigint[])", user_ids
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_messages WHERE session_id = ANY($1::bigint[])",
                        session_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])", session_ids
                    )
                    await conn.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids
                    )

                residual_checks = {
                    "users": await conn.fetchval(
                        "SELECT count(*) FROM public.users WHERE username LIKE $1", f"{_PREFIX}%"
                    ),
                    "corrections": await conn.fetchval(
                        "SELECT count(*) FROM public.corrections WHERE id IN ($1,$2,$3)",
                        pending_corr_id,
                        accepted_corr_id,
                        yi_corr_id,
                    ),
                    "chat_messages": await conn.fetchval(
                        "SELECT count(*) FROM public.chat_messages "
                        "WHERE session_id = ANY($1::bigint[])",
                        session_ids,
                    ),
                    "operation_keys": await conn.fetchval(
                        "SELECT count(*) FROM public.operation_keys "
                        "WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                    "audit_logs": await conn.fetchval(
                        "SELECT count(*) FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                }
                assert all(v == 0 for v in residual_checks.values()), residual_checks
    finally:
        await conn.close()
        get_settings.cache_clear()


def _bearer(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


async def test_real_pg_runtime_role_is_campusqa_app(pg_env: PgContext) -> None:
    runtime = await asyncpg.connect(normalize_database_url(pg_env.suite.runtime_url), timeout=10)
    try:
        current = await runtime.fetchval("SELECT current_user")
        assert current == "campusqa_app", current
    finally:
        await runtime.close()


async def test_profile_persistence_role_boundary_and_isolation(pg_env: PgContext) -> None:
    jia_token = pg_env.login("jia")
    yi_token = pg_env.login("yi")
    ids = pg_env.ids
    secret = get_settings().jwt_secret.get_secret_value()

    r0 = pg_env.client.get(f"{API}/profile", headers=_bearer(jia_token))
    assert r0.status_code == 200 and r0.headers["cache-control"] == "no-store"
    assert r0.json() == {
        "id": str(ids.jia_id),
        "nickname": "甲同学原名",
        "avatarUrl": None,
        "identity": "undergraduate",
        "notifyEnabled": True,
    }

    # AC-U10-02：修改昵称与关闭提醒后重新 GET 持久生效；AC-U10-04：关提醒不影响查纠错。
    patch1 = pg_env.client.patch(
        f"{API}/profile",
        json={"nickname": "  新昵称甲  ", "notifyEnabled": False},
        headers=_bearer(jia_token),
    )
    assert patch1.status_code == 200, patch1.text
    assert patch1.json()["nickname"] == "新昵称甲" and patch1.json()["notifyEnabled"] is False
    r1 = pg_env.client.get(f"{API}/profile", headers=_bearer(jia_token)).json()
    assert r1["nickname"] == "新昵称甲" and r1["notifyEnabled"] is False
    corrs = pg_env.client.get(f"{API}/profile/corrections", headers=_bearer(jia_token))
    assert corrs.status_code == 200 and corrs.json()["total"] == 2

    # AC-U10-03：改 identity=staff 后数据库 role、/auth/me、新令牌 role 全部仍为 user。
    patch2 = pg_env.client.patch(
        f"{API}/profile", json={"identity": "staff"}, headers=_bearer(jia_token)
    )
    assert patch2.status_code == 200 and patch2.json()["identity"] == "staff"
    db_role = await pg_env.admin_conn.fetchval(
        "SELECT role FROM public.users WHERE id = $1", ids.jia_id
    )
    assert db_role == "user"
    fresh_token = pg_env.login("jia")
    assert decode_access_token(fresh_token, secret).role == "user"
    me = pg_env.client.get(f"{API}/auth/me", headers=_bearer(fresh_token)).json()
    assert me["role"] == "user" and me["nickname"] == "新昵称甲"

    forbidden = pg_env.client.patch(
        f"{API}/profile", json={"role": "admin"}, headers=_bearer(jia_token)
    )
    assert forbidden.status_code == 422

    yi_profile = pg_env.client.get(f"{API}/profile", headers=_bearer(yi_token)).json()
    assert yi_profile["nickname"] == "乙同学原名" and yi_profile["id"] == str(ids.yi_id)


async def test_submit_correction_idempotency_guards_and_rollback(pg_env: PgContext) -> None:
    jia_token = pg_env.login("jia")
    ids = pg_env.ids
    path = f"{API}/messages/{ids.a_jia}/correction"
    key = str(uuid4())

    chunks_before = await pg_env.admin_conn.fetchval("SELECT count(*) FROM public.chunks")
    msg_content_before = await pg_env.admin_conn.fetchval(
        "SELECT content FROM public.chat_messages WHERE id = $1", ids.a_jia
    )

    r1 = pg_env.client.post(
        path,
        json={"kind": "correction", "content": "  示例条款已修订，请复核引用版本。  "},
        headers=_bearer(jia_token, key),
    )
    assert r1.status_code == 201 and r1.headers["cache-control"] == "no-store"
    cid = r1.json()["id"]
    assert r1.json() == {"id": cid, "status": "pending"} and cid.isdigit()

    replay = pg_env.client.post(
        path,
        json={"kind": "correction", "content": "示例条款已修订，请复核引用版本。"},
        headers=_bearer(jia_token, key),
    )
    assert replay.status_code == 201 and replay.json()["id"] == cid
    count_for_msg = await pg_env.admin_conn.fetchval(
        "SELECT count(*) FROM public.corrections WHERE message_id = $1 AND user_id = $2",
        ids.a_jia,
        ids.jia_id,
    )
    # 预置 2 条（pending + accepted）+ 本次新建 1 条 = 3。
    assert count_for_msg == 3

    conflict = pg_env.client.post(
        path,
        json={"kind": "correction", "content": "同键但完全不同的内容"},
        headers=_bearer(jia_token, key),
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    another = pg_env.client.post(
        path,
        json={"kind": "supplement", "content": "补充第二条独立依据"},
        headers=_bearer(jia_token, str(uuid4())),
    )
    assert another.status_code == 201 and another.json()["id"] != cid

    guard_cases = [
        (ids.a_yi, 404, "NOT_FOUND"),  # 乙的消息
        (ids.q_jia, 404, "NOT_FOUND"),  # 本人非助手（user 角色）消息
        (ids.a_jia_deleted, 404, "NOT_FOUND"),  # 已软删会话内消息
        (ids.a_jia_stream, 409, "MESSAGE_NOT_READY"),  # 仍在流式生成
        (999_999_999, 404, "NOT_FOUND"),  # 不存在
    ]
    for target_id, expected_status, expected_code in guard_cases:
        fail_resp = pg_env.client.post(
            f"{API}/messages/{target_id}/correction",
            json={"kind": "correction", "content": "不该落库的提交"},
            headers=_bearer(jia_token, str(uuid4())),
        )
        assert fail_resp.status_code == expected_status, fail_resp.text
        assert fail_resp.json()["code"] == expected_code
        assert "乙的私密回答" not in fail_resp.text

    leaked_keys = await pg_env.admin_conn.fetchval(
        "SELECT count(*) FROM public.operation_keys WHERE actor_id = $1 AND status <> 'done'",
        ids.jia_id,
    )
    assert leaked_keys == 0

    yi_list = pg_env.client.get(
        f"{API}/profile/corrections", headers=_bearer(pg_env.login("yi"))
    ).json()
    assert all(item["id"] != cid for item in yi_list["items"])
    assert yi_list["total"] == 1  # 仅乙自己的那条 rejected

    msg_content_after = await pg_env.admin_conn.fetchval(
        "SELECT content FROM public.chat_messages WHERE id=$1", ids.a_jia
    )
    chunks_after = await pg_env.admin_conn.fetchval("SELECT count(*) FROM public.chunks")
    assert msg_content_after == msg_content_before
    assert chunks_after == chunks_before


async def test_corrections_page_reply_timestamps_and_pagination(pg_env: PgContext) -> None:
    jia_token = pg_env.login("jia")
    ids = pg_env.ids
    headers = _bearer(jia_token)

    full = pg_env.client.get(
        f"{API}/profile/corrections?page=1&pageSize=50", headers=headers
    ).json()
    assert full["total"] == 2
    # 按 created_at DESC 排序：accepted(12-05) 在 pending(12-01) 之前。
    assert [item["id"] for item in full["items"]] == [
        str(ids.accepted_corr_id),
        str(ids.pending_corr_id),
    ]
    accepted_item = full["items"][0]
    assert accepted_item["status"] == "accepted"
    assert accepted_item["reply"] == "已核对原文并修订引用版本，感谢反馈。"
    assert accepted_item["updatedAt"] == "2026-12-10T10:00:00+08:00"
    pending_item = full["items"][1]
    assert pending_item["status"] == "pending" and pending_item["reply"] is None
    assert pending_item["updatedAt"] == "2026-12-01T08:00:00+08:00"
    assert str(ids.yi_corr_id) not in {item["id"] for item in full["items"]}

    # 越界页仍返回准确 total。
    far = pg_env.client.get(f"{API}/profile/corrections?page=99&pageSize=1", headers=headers).json()
    assert far["items"] == [] and far["total"] == 2

    page2 = pg_env.client.get(
        f"{API}/profile/corrections?page=2&pageSize=1", headers=headers
    ).json()
    assert page2["total"] == 2 and len(page2["items"]) == 1
    assert page2["items"][0]["id"] == str(ids.pending_corr_id)


@pytest.mark.asyncio
async def test_ac_u07_01_u07_02_invalid_length_and_pending_not_searchable_on_real_pg(
    pg_env,
) -> None:
    """AC-U07-01 501 字等非法长度真库 422 零落库；AC-U07-02 待审纠错不被检索搜索命中。"""
    token = pg_env.login("jia")
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{API}/messages/{pg_env.ids.a_jia}/correction"

    before = int(
        await pg_env.admin_conn.fetchval(
            "SELECT count(*) FROM public.corrections WHERE user_id=$1", pg_env.ids.jia_id
        )
    )
    for bad in ("", "   \n", "字" * 501):
        resp = pg_env.client.post(
            url,
            json={"kind": "correction", "content": bad},
            headers={**headers, "Idempotency-Key": str(uuid4())},
        )
        assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"
    after_bad = int(
        await pg_env.admin_conn.fetchval(
            "SELECT count(*) FROM public.corrections WHERE user_id=$1", pg_env.ids.jia_id
        )
    )
    assert after_bad == before

    marker = f"待审专属暗号{uuid4().hex[:10]}"
    created = pg_env.client.post(
        url,
        json={"kind": "supplement", "content": marker + " 补充依据说明"},
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert created.status_code == 201 and created.json()["status"] == "pending", created.text

    in_chunks = int(
        await pg_env.admin_conn.fetchval(
            "SELECT count(*) FROM public.chunks WHERE content ILIKE $1", f"%{marker}%"
        )
    )
    assert in_chunks == 0
    orig_msg = await pg_env.admin_conn.fetchval(
        "SELECT content FROM public.chat_messages WHERE id=$1", pg_env.ids.a_jia
    )
    assert orig_msg == "甲的原始回答正文"
    status = await pg_env.admin_conn.fetchval(
        "SELECT status FROM public.corrections WHERE id=$1", int(created.json()["id"])
    )
    assert status == "pending"

    search = pg_env.client.get("/api/v1/kb/search", params={"q": marker}, headers=headers)
    assert search.status_code == 200, search.text
    body = search.json()
    assert body.get("total", len(body.get("items", []))) == 0
