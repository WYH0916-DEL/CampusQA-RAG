"""G4-D 站内通知切片真实 PostgreSQL 16 集成测试（API-023 / API-024）。

运行角色：HTTP 应用侧全部走 ``suite.runtime_url``（``campusqa_app`` 最小权限角色），
种子与清理仅测试代码用管理连接执行。
覆盖：本人分页/排序/unreadOnly、AC-U10-08 跨账号 404 不改对方数据、ISO-17 重复已读
保留首次 readAt、AC-U10-07 关闭 notify_enabled 仍可查已有通知、correction_id 外键
ON DELETE SET NULL 保留脱敏摘要、列级权限与 (user_id,event_key) 唯一去重底座，以及
测试数据与通知清理后零残留。
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import asyncpg
import pytest
from asyncpg.exceptions import InsufficientPrivilegeError, UniqueViolationError
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app

API = "/api/v1"
_PREFIX = "ntf_g4d_test_"


@dataclass(frozen=True)
class NotificationSeeds:
    jia_id: int
    yi_id: int
    jia_username: str
    yi_username: str
    jia_password: str
    yi_password: str
    session_id: int
    msg_ids: tuple[int, ...]
    corr_keep_id: int
    corr_delete_id: int
    corr_yi_id: int
    n_first_id: int
    n_orphan_id: int
    n_read_id: int
    n_del_id: int
    n_yi_id: int


@dataclass
class NotificationContext:
    client: TestClient
    admin_conn: asyncpg.Connection
    suite: TestDatabaseSuite
    seeds: NotificationSeeds

    def login(self, who: str) -> dict[str, str]:
        username = self.seeds.jia_username if who == "jia" else self.seeds.yi_username
        password = self.seeds.jia_password if who == "jia" else self.seeds.yi_password
        resp = self.client.post(
            f"{API}/auth/login", json={"username": username, "password": password}
        )
        assert resp.status_code == 200, f"{who} login failed: {resp.text}"
        return {"Authorization": f"Bearer {resp.json()['accessToken']}"}


async def _insert_assistant_message(
    conn: asyncpg.Connection, *, session_id: int, seq_no: int, reply_to: int
) -> int:
    return int(
        await conn.fetchval(
            """
            INSERT INTO public.chat_messages
                (session_id, role, seq_no, reply_to, content, status, outcome, finished_at)
            VALUES ($1, 'assistant', $2, $3, '通知关联的助手回答', 'done', 'refused', now())
            RETURNING id
            """,
            session_id,
            seq_no,
            reply_to,
        )
    )


async def _insert_correction(
    conn: asyncpg.Connection, *, user_id: int, message_id: int, content: str
) -> int:
    return int(
        await conn.fetchval(
            """
            INSERT INTO public.corrections (kind, message_id, user_id, content)
            VALUES ('correction', $1, $2, $3)
            RETURNING id
            """,
            message_id,
            user_id,
            content,
        )
    )


@pytest.fixture
async def pg_notify(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[NotificationContext]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    get_settings.cache_clear()

    conn = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    suffix = uuid4().hex[:8]
    jia_username = f"{_PREFIX}jia_{suffix}"
    yi_username = f"{_PREFIX}yi_{suffix}"
    jia_pw = f"pw-{uuid4().hex}"
    yi_pw = f"pw-{uuid4().hex}"
    try:
        async with conn.transaction():
            jia_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'undergraduate', '通知甲', true) RETURNING id",
                    jia_username,
                    hash_password(jia_pw),
                )
            )
            # 乙账号刻意关闭站内通知开关，验证 AC-U10-07 已有通知仍可查询。
            yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'graduate', '通知乙', false) RETURNING id",
                    yi_username,
                    hash_password(yi_pw),
                )
            )
            session_id = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, '通知测试会话') RETURNING id",
                    jia_id,
                )
            )
            m1 = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id, role, seq_no, content, status, client_request_id) "
                    "VALUES ($1, 'user', 1, '原始提问', 'done', $2) RETURNING id",
                    session_id,
                    str(uuid4()),
                )
            )
            m2 = await _insert_assistant_message(conn, session_id=session_id, seq_no=2, reply_to=m1)
            m1b = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id, role, seq_no, content, status, client_request_id) "
                    "VALUES ($1, 'user', 3, '第二条提问', 'done', $2) RETURNING id",
                    session_id,
                    str(uuid4()),
                )
            )
            m3 = await _insert_assistant_message(
                conn, session_id=session_id, seq_no=4, reply_to=m1b
            )
            # 乙的纠错挂在乙自己的会话与消息下，避免跨账号触发器限制：
            s_yi = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, '乙通知会话') RETURNING id",
                    yi_id,
                )
            )
            m5 = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id, role, seq_no, content, status, client_request_id) "
                    "VALUES ($1, 'user', 1, '乙提问', 'done', $2) RETURNING id",
                    s_yi,
                    str(uuid4()),
                )
            )
            m6 = await _insert_assistant_message(conn, session_id=s_yi, seq_no=2, reply_to=m5)

            corr_keep_id = await _insert_correction(
                conn, user_id=jia_id, message_id=m2, content="甲保留纠错内容"
            )
            corr_delete_id = await _insert_correction(
                conn, user_id=jia_id, message_id=m3, content="甲待清理纠错内容"
            )
            corr_yi_id = await _insert_correction(
                conn, user_id=yi_id, message_id=m6, content="乙纠错内容"
            )

            n_first_id = int(
                await conn.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind, correction_id, created_at) "
                    "VALUES ($1, 'evt-jia-1', 'correction_result', '你的纠错已采纳并修订说明', "
                    "'correction_result', $2, '2026-09-01T02:01:00Z'::timestamptz) RETURNING id",
                    jia_id,
                    corr_keep_id,
                )
            )
            n_orphan_id = int(
                await conn.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind, correction_id, created_at) "
                    "VALUES ($1, 'evt-jia-2', 'correction_result', '未采纳摘要：详见原处理说明', "
                    "'correction_result', NULL, '2026-08-30T01:15:00Z'::timestamptz) RETURNING id",
                    jia_id,
                )
            )
            n_read_id = int(
                await conn.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind, correction_id, "
                    "read_at, created_at) "
                    "VALUES ($1, 'evt-jia-3', 'correction_result', '历史已读通知摘要', "
                    "'correction_result', $2, '2026-08-30T04:00:00Z'::timestamptz, "
                    "'2026-08-28T01:00:00Z'::timestamptz) RETURNING id",
                    jia_id,
                    corr_keep_id,
                )
            )
            n_del_id = int(
                await conn.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind, correction_id, created_at) "
                    "VALUES ($1, 'evt-jia-del', 'correction_result', "
                    "'关联纠错到期清理后的保留摘要', "
                    "'correction_result', $2, '2026-08-27T01:00:00Z'::timestamptz) RETURNING id",
                    jia_id,
                    corr_delete_id,
                )
            )
            n_yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind, correction_id, created_at) "
                    "VALUES ($1, 'evt-yi-1', 'correction_result', '乙的私密纠错处理摘要', "
                    "'correction_result', $2, '2026-09-02T01:00:00Z'::timestamptz) RETURNING id",
                    yi_id,
                    corr_yi_id,
                )
            )

        seeds = NotificationSeeds(
            jia_id=jia_id,
            yi_id=yi_id,
            jia_username=jia_username,
            yi_username=yi_username,
            jia_password=jia_pw,
            yi_password=yi_pw,
            session_id=session_id,
            msg_ids=(m1, m2, m3),
            corr_keep_id=corr_keep_id,
            corr_delete_id=corr_delete_id,
            corr_yi_id=corr_yi_id,
            n_first_id=n_first_id,
            n_orphan_id=n_orphan_id,
            n_read_id=n_read_id,
            n_del_id=n_del_id,
            n_yi_id=n_yi_id,
        )
        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            ctx = NotificationContext(client=client, admin_conn=conn, suite=suite, seeds=seeds)
            try:
                yield ctx
            finally:
                user_ids = [jia_id, yi_id]
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM public.notifications WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.corrections WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_messages WHERE session_id IN ($1, $2)",
                        session_id,
                        s_yi,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_sessions WHERE id IN ($1, $2)",
                        session_id,
                        s_yi,
                    )
                    await conn.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids
                    )
                residual = {
                    "notifications": await conn.fetchval(
                        "SELECT count(*) FROM public.notifications WHERE id = ANY($1::bigint[])",
                        [
                            n_first_id,
                            n_orphan_id,
                            n_read_id,
                            n_del_id,
                            n_yi_id,
                        ],
                    ),
                    "users": await conn.fetchval(
                        "SELECT count(*) FROM public.users WHERE username LIKE $1",
                        f"{_PREFIX}%",
                    ),
                    "corrections": await conn.fetchval(
                        "SELECT count(*) FROM public.corrections WHERE id = ANY($1::bigint[])",
                        [corr_keep_id, corr_delete_id, corr_yi_id],
                    ),
                }
                assert all(v == 0 for v in residual.values()), residual
    finally:
        await conn.close()
        get_settings.cache_clear()


async def test_list_notifications_order_pagination_and_unread(
    pg_notify: NotificationContext,
) -> None:
    s = pg_notify.seeds
    assert s.yi_id != s.jia_id
    headers = pg_notify.login("jia")
    resp = pg_notify.client.get(f"{API}/notifications", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    # 乙的通知不在内；4 条本人通知按 created_at DESC 排：n_first > n_orphan > n_read > n_del。
    assert body["total"] == 4 and body["page"] == 1 and body["pageSize"] == 20
    ids = [item["id"] for item in body["items"]]
    assert ids == [str(s.n_first_id), str(s.n_orphan_id), str(s.n_read_id), str(s.n_del_id)]
    assert body["items"][0] == {
        "id": str(s.n_first_id),
        "kind": "correction_result",
        "correctionId": str(s.corr_keep_id),
        "summary": "你的纠错已采纳并修订说明",
        "createdAt": "2026-09-01T10:01:00+08:00",
        "readAt": None,
    }
    assert str(s.n_yi_id) not in ids
    assert "乙的私密纠错处理摘要" not in resp.text

    unread = pg_notify.client.get(f"{API}/notifications?unreadOnly=true", headers=headers).json()
    assert unread["total"] == 3
    assert all(item["readAt"] is None for item in unread["items"])

    page2 = pg_notify.client.get(f"{API}/notifications?page=2&pageSize=3", headers=headers).json()
    assert page2["total"] == 4 and len(page2["items"]) == 1
    assert page2["items"][0]["id"] == str(s.n_del_id)

    out_of_range = pg_notify.client.get(
        f"{API}/notifications?page=9&pageSize=2", headers=headers
    ).json()
    assert out_of_range["items"] == [] and out_of_range["total"] == 4


async def test_notify_disabled_user_can_still_query_own_notifications(
    pg_notify: NotificationContext,
) -> None:
    s = pg_notify.seeds
    notify_enabled = await pg_notify.admin_conn.fetchval(
        "SELECT notify_enabled FROM public.users WHERE id = $1", s.yi_id
    )
    assert notify_enabled is False
    headers = pg_notify.login("yi")
    resp = pg_notify.client.get(f"{API}/notifications?unreadOnly=true", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["summary"] == "乙的私密纠错处理摘要"
    assert body["items"][0]["correctionId"] == str(s.corr_yi_id)


async def test_cross_account_mark_read_404_and_leaves_row_untouched(
    pg_notify: NotificationContext,
) -> None:
    s = pg_notify.seeds
    jia_h = pg_notify.login("jia")
    # AC-U10-08 / ISO-13：甲标记乙的通知 -> 404，乙的 read_at 仍为 NULL。
    resp = pg_notify.client.patch(
        f"{API}/notifications/{s.n_yi_id}", json={"read": True}, headers=jia_h
    )
    assert resp.status_code == 404 and resp.json()["code"] == "NOT_FOUND"
    assert resp.headers["cache-control"] == "no-store"
    yi_read_at = await pg_notify.admin_conn.fetchval(
        "SELECT read_at FROM public.notifications WHERE id = $1", s.n_yi_id
    )
    assert yi_read_at is None

    # 反向同样隔离。
    yi_h = pg_notify.login("yi")
    back = pg_notify.client.patch(
        f"{API}/notifications/{s.n_first_id}", json={"read": True}, headers=yi_h
    )
    assert back.status_code == 404
    jia_read_at = await pg_notify.admin_conn.fetchval(
        "SELECT read_at FROM public.notifications WHERE id = $1", s.n_first_id
    )
    assert jia_read_at is None

    for bad_id in ("999999999", "abc", "0"):
        r = pg_notify.client.patch(
            f"{API}/notifications/{bad_id}", json={"read": True}, headers=jia_h
        )
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


async def test_mark_read_idempotent_preserves_first_read_at(pg_notify: NotificationContext) -> None:
    s = pg_notify.seeds
    headers = pg_notify.login("jia")
    first = pg_notify.client.patch(
        f"{API}/notifications/{s.n_first_id}", json={"read": True}, headers=headers
    )
    assert first.status_code == 200, first.text
    ts1 = await pg_notify.admin_conn.fetchval(
        "SELECT read_at FROM public.notifications WHERE id = $1", s.n_first_id
    )
    assert ts1 is not None and first.json()["readAt"] is not None
    assert first.json()["readAt"].endswith("+08:00")

    # 强制推进数据库时间基准 2 秒后再标一次，验证 COALESCE 保留首次时间。
    await pg_notify.admin_conn.execute("SELECT pg_sleep(0.02)")
    second = pg_notify.client.patch(
        f"{API}/notifications/{s.n_first_id}", json={"read": True}, headers=headers
    )
    assert second.status_code == 200
    assert second.json()["readAt"] == first.json()["readAt"]
    ts2 = await pg_notify.admin_conn.fetchval(
        "SELECT read_at FROM public.notifications WHERE id = $1", s.n_first_id
    )
    assert ts2 == ts1

    # 已读后未读筛选减少一项。
    unread = pg_notify.client.get(f"{API}/notifications?unreadOnly=true", headers=headers).json()
    assert unread["total"] == 2
    assert str(s.n_first_id) not in {item["id"] for item in unread["items"]}

    # 重复标已读后非法 read=false 仍 422。
    bad = pg_notify.client.patch(
        f"{API}/notifications/{s.n_first_id}", json={"read": False}, headers=headers
    )
    assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"


async def test_correction_cleanup_sets_null_and_keeps_summary(
    pg_notify: NotificationContext,
) -> None:
    s = pg_notify.seeds
    await pg_notify.admin_conn.execute(
        "DELETE FROM public.corrections WHERE id = $1", s.corr_delete_id
    )
    headers = pg_notify.login("jia")
    body = pg_notify.client.get(f"{API}/notifications", headers=headers).json()
    target = next(item for item in body["items"] if item["id"] == str(s.n_del_id))
    assert target["correctionId"] is None
    assert target["summary"] == "关联纠错到期清理后的保留摘要"


class _RollbackProbe(Exception):
    pass


async def test_runtime_role_least_privilege_and_unique_event_key(
    pg_notify: NotificationContext,
) -> None:
    s = pg_notify.seeds
    rt = await asyncpg.connect(normalize_database_url(pg_notify.suite.runtime_url), timeout=10)
    try:
        assert await rt.fetchval("SELECT current_user") == "campusqa_app"
        assert isinstance(await rt.fetchval("SELECT count(*) FROM public.notifications"), int)

        # 列级 UPDATE(read_at) 可用，但改归属、正文、去重键以及 DELETE 一律权限拒绝。
        assert await rt.fetchval(
            "SELECT has_table_privilege(current_user, 'public.notifications', 'SELECT')"
        )
        assert not await rt.fetchval(
            "SELECT has_table_privilege(current_user, 'public.notifications', 'DELETE')"
        )
        assert not await rt.fetchval(
            "SELECT has_table_privilege(current_user, 'public.notifications', 'TRUNCATE')"
        )
        assert (
            await rt.fetchval(
                "SELECT has_column_privilege(current_user, "
                "'public.notifications', 'read_at', 'UPDATE')"
            )
            is True
        )
        assert (
            await rt.fetchval(
                "SELECT has_column_privilege(current_user, "
                "'public.notifications', 'content', 'UPDATE')"
            )
            is False
        )

        with pytest.raises(InsufficientPrivilegeError):
            await rt.execute(
                "UPDATE public.notifications SET content = '篡改摘要' WHERE id = $1", s.n_orphan_id
            )
        with pytest.raises(InsufficientPrivilegeError):
            await rt.execute(
                "UPDATE public.notifications SET user_id = $1 WHERE id = $2", s.yi_id, s.n_orphan_id
            )
        with pytest.raises(InsufficientPrivilegeError):
            await rt.execute(
                "UPDATE public.notifications SET event_key = 'hack' WHERE id = $1", s.n_orphan_id
            )
        with pytest.raises(InsufficientPrivilegeError):
            await rt.execute("DELETE FROM public.notifications WHERE id = $1", s.n_orphan_id)
        # INSERT 不允许指定 read_at（防止伪造已读时间）或 id。
        with pytest.raises(InsufficientPrivilegeError):
            await rt.execute(
                "INSERT INTO public.notifications "
                "(user_id, event_key, category, content, kind, read_at) "
                "VALUES ($1, 'rt-bad', 'correction_result', '测试', 'correction_result', now())",
                s.yi_id,
            )

        # 允许的最小列 INSERT 可在事务内成功（供后续 API-056 触发源复用），并验证 event_key 唯一。
        try:
            async with rt.transaction():
                new_id = await rt.fetchval(
                    "INSERT INTO public.notifications "
                    "(user_id, event_key, category, content, kind) "
                    "VALUES ($1, 'rt-ok-key', 'correction_result', "
                    "'运行角色插入测试摘要', 'correction_result') "
                    "RETURNING id",
                    s.yi_id,
                )
                assert new_id is not None
                with pytest.raises(UniqueViolationError):
                    async with rt.transaction():
                        await rt.execute(
                            "INSERT INTO public.notifications "
                            "(user_id, event_key, content) "
                            "VALUES ($1, 'rt-ok-key', '重复事件键')",
                            s.yi_id,
                        )
                # read_at 仍为 NULL（未被伪造），API 侧可以标已读。
                assert (
                    await rt.fetchval(
                        "SELECT read_at FROM public.notifications WHERE id = $1", new_id
                    )
                    is None
                )
                marked = await rt.fetchval(
                    "UPDATE public.notifications SET read_at = GREATEST(now(), created_at) "
                    "WHERE id = $1 AND user_id = $2 RETURNING read_at",
                    new_id,
                    s.yi_id,
                )
                assert marked is not None
                raise _RollbackProbe()
        except _RollbackProbe:
            pass

        assert (
            await rt.fetchval(
                "SELECT count(*) FROM public.notifications WHERE event_key = 'rt-ok-key'"
            )
            == 0
        )
    finally:
        await rt.close()
