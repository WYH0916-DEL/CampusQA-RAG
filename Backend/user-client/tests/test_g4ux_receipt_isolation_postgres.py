"""G4-UX 跨账号隔离与纠错回执全链路真实 PostgreSQL 回归测试（API-015/020/022/023/024）。

边界与口径：
- 本文件只放用户侧测试，不改动业务代码、不改 api-todo.csv，也不重复覆盖 Issue #45
  负责的 ``ctr-client`` 治理接口 PG 测试与前端视图修复。
- 学生侧提交（API-015）、资料开关（API-020）、本人纠错（API-022）、通知查询/已读
  （API-023/024）与登录全部走真实 HTTP ``TestClient``，应用连接串为
  ``suite.runtime_url``（``campusqa_app`` 最小权限角色）。
- 后台裁决触发源（API-056）与学生通知消费分属 ctr-client / user-client 两个独立
  Python 包（顶层包名均为 ``app``，不能在同一 pytest 进程内混 import），因此用
  **与 ctr-client ``governance/service.py::patch_correction`` 完全相同的事务 SQL**
  在 ``campusqa_app`` 最小权限连接上落库（``FOR UPDATE`` 锁行 → UPDATE ``corrections``
  状态/revision/resolution → 按 ``notify_enabled`` 插入 ``notifications``，
  ``ON CONFLICT (user_id, event_key) DO NOTHING``），既真实检验 #42 落库语句在数据库
  列级权限下可执行，又检验学生消费端读取与脱敏契约。摘要文案断言只校验非空与不泄露
  原文，不绑定 #45 后续拟调整的固定措辞。
- 每个用例结束用管理连接删除本用例种子并在同一管理连接中断言测试数据零残留。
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
_PREFIX = "g4ux_iso_test_"

# 与 ctr-client/app/modules/governance/service.py 保持一致的事务 SQL 与摘要常量。
_UPDATE_CORRECTION_SQL = (
    "UPDATE public.corrections SET status = $2, handled_by = $3, "
    "handled_at = now(), resolution = $4, revision = revision + 1 "
    "WHERE id = $1 RETURNING id, status, resolution, revision, user_id, message_id"
)
_INSERT_NOTIFICATION_SQL = (
    "INSERT INTO public.notifications "
    "(user_id, event_key, category, content, correction_id, kind) "
    "VALUES ($1, $2, 'correction_result', $3, $4, 'correction_result') "
    "ON CONFLICT (user_id, event_key) DO NOTHING"
)


@dataclass(frozen=True)
class Ids:
    jia_id: int
    yi_id: int
    admin_id: int
    jia_username: str
    yi_username: str
    jia_password: str
    yi_password: str
    q_jia: int
    a_jia_1: int
    a_jia_2: int
    a_jia_stream: int
    a_jia_deleted: int
    a_yi: int


@dataclass
class G4UxContext:
    client: TestClient
    admin_conn: asyncpg.Connection
    suite: TestDatabaseSuite
    ids: Ids

    def login(self, who: str) -> dict[str, str]:
        username = self.ids.jia_username if who == "jia" else self.ids.yi_username
        password = self.ids.jia_password if who == "jia" else self.ids.yi_password
        resp = self.client.post(
            f"{API}/auth/login", json={"username": username, "password": password}
        )
        assert resp.status_code == 200, f"{who} login failed: {resp.text}"
        return {"Authorization": f"Bearer {resp.json()['accessToken']}"}

    def submit(
        self,
        headers: dict[str, str],
        message_id: int,
        *,
        key: str | None = None,
        content: str = "  示例条款已修订，请复核引用版本。  ",
    ) -> Any:
        req_headers = {**headers, "Idempotency-Key": key or str(uuid4())}
        return self.client.post(
            f"{API}/messages/{message_id}/correction",
            json={"kind": "correction", "content": content},
            headers=req_headers,
        )

    def my_corrections(self, headers: dict[str, str]) -> dict[str, Any]:
        resp = self.client.get(
            f"{API}/profile/corrections?page=1&pageSize=50", headers=headers
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def my_notifications(
        self, headers: dict[str, str], *, unread_only: bool = False
    ) -> dict[str, Any]:
        resp = self.client.get(
            f"{API}/notifications",
            params={"unreadOnly": "true" if unread_only else "false", "page": 1, "pageSize": 50},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def adjudicate_as_api056(
        self, correction_id: int, *, status: str, reply: str
    ) -> dict[str, Any]:
        """以 ``campusqa_app`` 运行角色执行与 API-056 相同的事务落库并返回通知写入结果。"""
        conn = await asyncpg.connect(
            normalize_database_url(self.suite.runtime_url), timeout=10
        )
        try:
            current_user = await conn.fetchval("SELECT current_user")
            assert current_user == "campusqa_app"
            async with conn.transaction():
                locked = await conn.fetchrow(
                    "SELECT status, revision, user_id FROM public.corrections "
                    "WHERE id = $1 FOR UPDATE",
                    correction_id,
                )
                assert locked is not None and locked["status"] == "pending"
                expected_revision = int(locked["revision"])
                updated = await conn.fetchrow(
                    _UPDATE_CORRECTION_SQL,
                    correction_id,
                    status,
                    self.ids.admin_id,
                    reply,
                )
                assert updated is not None
                assert int(updated["revision"]) == expected_revision + 1

                user_id = int(updated["user_id"])
                notified = False
                if status == "accepted" or status == "rejected":
                    summary = (
                        "你对回答的纠错已处理：已采纳并修订相关政策说明"
                        if status == "accepted"
                        else "你对回答的纠错已处理：未采纳，请查看处理说明"
                    )
                    notify_enabled = await conn.fetchval(
                        "SELECT notify_enabled FROM public.users WHERE id = $1", user_id
                    )
                    if bool(notify_enabled):
                        result = await conn.execute(
                            _INSERT_NOTIFICATION_SQL,
                            user_id,
                            f"correction_result:{correction_id}",
                            summary,
                            correction_id,
                        )
                        notified = str(result).endswith(" 1")
            return {
                "id": int(updated["id"]),
                "revision": int(updated["revision"]),
                "user_id": user_id,
                "message_id": int(updated["message_id"]),
                "notified": notified,
            }
        finally:
            await conn.close()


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
    finished_expr = "NULL" if (is_user or status == "streaming") else "now()"
    return int(
        await conn.fetchval(
            f"""
            INSERT INTO public.chat_messages
                (session_id, role, seq_no, reply_to, client_request_id,
                 content, status, outcome, finished_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, {finished_expr})
            RETURNING id
            """,
            session_id,
            role,
            seq_no,
            None if is_user else reply_to,
            str(uuid4()) if is_user else None,
            content,
            status,
            None if (is_user or status != "done") else "refused",
        )
    )


@pytest.fixture
async def g4ux_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[G4UxContext]:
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
    user_ids: list[int] = []
    session_ids: list[int] = []
    message_ids: list[int] = []
    try:
        async with conn.transaction():
            jia_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'undergraduate', 'G4UX甲', true) RETURNING id",
                    jia_username,
                    hash_password(jia_pw),
                )
            )
            yi_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname, notify_enabled) "
                    "VALUES ($1, $2, 'user', 'graduate', 'G4UX乙', true) RETURNING id",
                    yi_username,
                    hash_password(yi_pw),
                )
            )
            admin_id = int(
                await conn.fetchval(
                    "INSERT INTO public.users (username, password_hash, role, nickname) "
                    "VALUES ($1, 'synthetic-hash', 'admin', 'G4UX管理员') RETURNING id",
                    f"{_PREFIX}admin_{suffix}",
                )
            )
            user_ids = [jia_id, yi_id, admin_id]

            s_jia = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, 'G4UX甲会话') RETURNING id",
                    jia_id,
                )
            )
            s_jia_del = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title, is_deleted, deleted_at) "
                    "VALUES ($1, 'G4UX甲已删会话', true, now()) RETURNING id",
                    jia_id,
                )
            )
            s_yi = int(
                await conn.fetchval(
                    "INSERT INTO public.chat_sessions (user_id, title) "
                    "VALUES ($1, 'G4UX乙会话') RETURNING id",
                    yi_id,
                )
            )
            session_ids = [s_jia, s_jia_del, s_yi]

            q_jia = await _make_message(
                conn, session_id=s_jia, role="user", seq_no=1, content="甲的原始问题", status="done"
            )
            a_jia_1 = await _make_message(
                conn, session_id=s_jia, role="assistant", seq_no=2,
                content="甲的第一条原始回答", status="done", reply_to=q_jia,
            )
            q_jia_2 = await _make_message(
                conn, session_id=s_jia, role="user", seq_no=3,
                content="甲的第二个问题", status="done",
            )
            a_jia_2 = await _make_message(
                conn, session_id=s_jia, role="assistant", seq_no=4,
                content="甲的第二条原始回答", status="done", reply_to=q_jia_2,
            )
            q_jia_stream = await _make_message(
                conn, session_id=s_jia, role="user", seq_no=5,
                content="甲的流式问题", status="done",
            )
            a_jia_stream = await _make_message(
                conn, session_id=s_jia, role="assistant", seq_no=6,
                content="", status="streaming", reply_to=q_jia_stream,
            )
            q_del = await _make_message(
                conn, session_id=s_jia_del, role="user", seq_no=1,
                content="已删会话问题", status="done",
            )
            a_jia_deleted = await _make_message(
                conn, session_id=s_jia_del, role="assistant", seq_no=2,
                content="已删会话回答", status="done", reply_to=q_del,
            )
            q_yi = await _make_message(
                conn, session_id=s_yi, role="user", seq_no=1,
                content="乙的私密问题", status="done",
            )
            a_yi = await _make_message(
                conn, session_id=s_yi, role="assistant", seq_no=2,
                content="乙的私密回答", status="done", reply_to=q_yi,
            )
            message_ids = [
                q_jia, a_jia_1, q_jia_2, a_jia_2, q_jia_stream, a_jia_stream,
                q_del, a_jia_deleted, q_yi, a_yi,
            ]

        ids = Ids(
            jia_id=jia_id,
            yi_id=yi_id,
            admin_id=admin_id,
            jia_username=jia_username,
            yi_username=yi_username,
            jia_password=jia_pw,
            yi_password=yi_pw,
            q_jia=q_jia,
            a_jia_1=a_jia_1,
            a_jia_2=a_jia_2,
            a_jia_stream=a_jia_stream,
            a_jia_deleted=a_jia_deleted,
            a_yi=a_yi,
        )
        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            ctx = G4UxContext(client=client, admin_conn=conn, suite=suite, ids=ids)
            try:
                yield ctx
            finally:
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM public.notifications WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.corrections WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_messages WHERE session_id = ANY($1::bigint[])",
                        session_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])",
                        session_ids,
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
                    "notifications": await conn.fetchval(
                        "SELECT count(*) FROM public.notifications "
                        "WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                    "corrections": await conn.fetchval(
                        "SELECT count(*) FROM public.corrections WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    ),
                    "chat_messages": await conn.fetchval(
                        "SELECT count(*) FROM public.chat_messages WHERE id = ANY($1::bigint[])",
                        message_ids,
                    ),
                    "login_sessions": await conn.fetchval(
                        "SELECT count(*) FROM public.login_sessions "
                        "WHERE user_id = ANY($1::bigint[])",
                        user_ids,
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


async def test_api056_adjudication_to_student_receipt_and_notification_chain(
    g4ux_env: G4UxContext,
) -> None:
    """学生提交→后台 accepted 落库→本人回执与通知消费→跨账号已读拦截→本人首次已读幂等。"""
    ids = g4ux_env.ids
    jia_h = g4ux_env.login("jia")
    yi_h = g4ux_env.login("yi")

    marker = f"G4UX独有纠错原文-{uuid4().hex[:8]}"
    created = g4ux_env.submit(jia_h, ids.a_jia_1, content=marker)
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    assert created.json() == {"id": cid, "status": "pending"}
    cid_int = int(cid)

    # 学生乙不能对甲的消息提交纠错（404 且不泄露存在性）。
    cross_submit = g4ux_env.submit(yi_h, ids.a_jia_1, content="乙试图纠错甲的回答")
    assert cross_submit.status_code == 404 and cross_submit.json()["code"] == "NOT_FOUND"

    # 待审阶段：本人可见 pending/reply=null，对方列表不可见。
    jia_before = g4ux_env.my_corrections(jia_h)
    assert jia_before["total"] == 1 and jia_before["items"][0]["id"] == cid
    assert jia_before["items"][0]["status"] == "pending"
    assert jia_before["items"][0]["reply"] is None
    yi_before = g4ux_env.my_corrections(yi_h)
    assert yi_before["total"] == 0 and yi_before["items"] == []

    # 后台 API-056 同形事务在 campusqa_app 最小权限角色下执行成功并触发通知。
    decision = await g4ux_env.adjudicate_as_api056(
        cid_int, status="accepted", reply="已核对政策原文并采纳，感谢反馈。"
    )
    assert decision["notified"] is True

    # API-022：本人回执变为 accepted + reply，且原回答正文未被改写（AC-U07-02）。
    jia_after = g4ux_env.my_corrections(jia_h)
    item = jia_after["items"][0]
    assert item["status"] == "accepted"
    assert item["reply"] == "已核对政策原文并采纳，感谢反馈。"
    assert item["messageId"] == str(ids.a_jia_1)
    assert "乙" not in str(jia_after["items"])
    original_text = await g4ux_env.admin_conn.fetchval(
        "SELECT content FROM public.chat_messages WHERE id=$1", ids.a_jia_1
    )
    assert original_text == "甲的第一条原始回答"

    # API-023：学生能查到 kind='correction_result' 的通知，脱敏摘要不含纠错原文。
    notices = g4ux_env.my_notifications(jia_h)
    matched = [n for n in notices["items"] if n["correctionId"] == cid]
    assert len(matched) == 1, notices
    notice = matched[0]
    assert notice["kind"] == "correction_result"
    assert 1 <= len(notice["summary"]) <= 300
    assert marker not in notice["summary"]
    assert "已核对政策原文并采纳" not in notice["summary"]
    assert notice["readAt"] is None
    nid = notice["id"]

    unread = g4ux_env.my_notifications(jia_h, unread_only=True)
    assert nid in {n["id"] for n in unread["items"]}

    # API-024：学生乙对他人通知标已读统一 404 且不写入 read_at。
    cross_read = g4ux_env.client.patch(
        f"{API}/notifications/{nid}", json={"read": True}, headers=yi_h
    )
    assert cross_read.status_code == 404 and cross_read.json()["code"] == "NOT_FOUND"
    assert cross_read.headers["cache-control"] == "no-store"
    db_read_at = await g4ux_env.admin_conn.fetchval(
        "SELECT read_at FROM public.notifications WHERE id=$1", int(nid)
    )
    assert db_read_at is None

    # 学生乙通知列表也不包含甲的通知。
    yi_notices = g4ux_env.my_notifications(yi_h)
    assert nid not in {n["id"] for n in yi_notices["items"]}

    # 本人标已读成功，重复标记保留首次 readAt（ISO-17），unreadOnly 过滤掉已读。
    first = g4ux_env.client.patch(
        f"{API}/notifications/{nid}", json={"read": True}, headers=jia_h
    )
    assert first.status_code == 200, first.text
    first_read_at = first.json()["readAt"]
    assert first_read_at is not None

    again = g4ux_env.client.patch(
        f"{API}/notifications/{nid}", json={"read": True}, headers=jia_h
    )
    assert again.status_code == 200 and again.json()["readAt"] == first_read_at
    unread_after = g4ux_env.my_notifications(jia_h, unread_only=True)
    assert nid not in {n["id"] for n in unread_after["items"]}


async def test_cross_account_isolation_and_target_guard_matrix(g4ux_env: G4UxContext) -> None:
    """甲乙各自纠错互不可见；他人消息/非助手/流式中/已删会话/不存在目标全部安全拦截且零脏写。"""
    ids = g4ux_env.ids
    jia_h = g4ux_env.login("jia")
    yi_h = g4ux_env.login("yi")

    c_jia = g4ux_env.submit(jia_h, ids.a_jia_2)
    assert c_jia.status_code == 201
    jia_cid = c_jia.json()["id"]
    c_yi = g4ux_env.submit(yi_h, ids.a_yi, content="乙自己的补充依据")
    assert c_yi.status_code == 201
    yi_cid = c_yi.json()["id"]

    jia_list = g4ux_env.my_corrections(jia_h)
    yi_list = g4ux_env.my_corrections(yi_h)
    assert [i["id"] for i in jia_list["items"]] == [jia_cid] and jia_list["total"] == 1
    assert [i["id"] for i in yi_list["items"]] == [yi_cid] and yi_list["total"] == 1

    # 甲对各类非法目标提交纠错：状态码与错误码符合契约，失败响应不回显乙的私密内容。
    guard_cases = [
        (ids.a_yi, 404, "NOT_FOUND"),
        (ids.q_jia, 404, "NOT_FOUND"),
        (ids.a_jia_stream, 409, "MESSAGE_NOT_READY"),
        (ids.a_jia_deleted, 404, "NOT_FOUND"),
        (999_999_991, 404, "NOT_FOUND"),
    ]
    for target_id, expected_status, expected_code in guard_cases:
        resp = g4ux_env.submit(jia_h, target_id, content="不应落库的非法提交")
        assert resp.status_code == expected_status, resp.text
        assert resp.json()["code"] == expected_code
        assert "乙的私密回答" not in resp.text

    # 幂等键非法/缺失均 400；未登录访问 API-022 返回 401。
    no_key = g4ux_env.client.post(
        f"{API}/messages/{ids.a_jia_2}/correction",
        json={"kind": "correction", "content": "缺少幂等键"},
        headers=jia_h,
    )
    assert no_key.status_code == 400 and no_key.json()["code"] == "BAD_REQUEST"
    bad_key = g4ux_env.submit(jia_h, ids.a_jia_2, key="not-a-uuid")
    assert bad_key.status_code == 400 and bad_key.json()["code"] == "BAD_REQUEST"
    unauth = g4ux_env.client.get(f"{API}/profile/corrections")
    assert unauth.status_code == 401

    # 失败事务不留下 processing 幂等键或多余纠错行。
    leaked_keys = await g4ux_env.admin_conn.fetchval(
        "SELECT count(*) FROM public.operation_keys WHERE actor_id=$1 AND status <> 'done'",
        ids.jia_id,
    )
    assert leaked_keys == 0
    assert g4ux_env.my_corrections(jia_h)["total"] == 1
    assert g4ux_env.my_corrections(yi_h)["total"] == 1


async def test_notify_switch_off_via_profile_api_suppresses_new_notice_only(
    g4ux_env: G4UxContext,
) -> None:
    """API-020 关闭 notifyEnabled：抑制新裁决通知（AC-U10-07）但旧通知与 API-022 回执照常可查。"""
    ids = g4ux_env.ids
    jia_h = g4ux_env.login("jia")

    r1 = g4ux_env.submit(jia_h, ids.a_jia_1)
    assert r1.status_code == 201
    cid1 = int(r1.json()["id"])
    d1 = await g4ux_env.adjudicate_as_api056(
        cid1, status="accepted", reply="第一条已采纳处理。"
    )
    assert d1["notified"] is True

    before_notices = g4ux_env.my_notifications(jia_h)
    assert any(n["correctionId"] == str(cid1) for n in before_notices["items"])

    # 学生本人通过真实接口关闭通知开关。
    patch = g4ux_env.client.patch(
        f"{API}/profile", json={"notifyEnabled": False}, headers=jia_h
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["notifyEnabled"] is False

    # 关闭后提交第二条纠错并触发 rejected 裁决：纠错状态正常办结，但不产生新通知。
    r2 = g4ux_env.submit(jia_h, ids.a_jia_2, content="第二条纠错内容")
    assert r2.status_code == 201
    cid2 = int(r2.json()["id"])
    d2 = await g4ux_env.adjudicate_as_api056(
        cid2, status="rejected", reply="经核实原回答无误，不采纳。"
    )
    assert d2["notified"] is False

    after_notices = g4ux_env.my_notifications(jia_h)
    cid_in_notices = {n["correctionId"] for n in after_notices["items"]}
    assert str(cid1) in cid_in_notices  # 已有通知不因关闭开关而消失
    assert str(cid2) not in cid_in_notices  # 新通知被抑制

    # 纠错回执不受通知开关影响（AC-U10-04）。
    corrections = g4ux_env.my_corrections(jia_h)
    by_id = {i["id"]: i for i in corrections["items"]}
    assert by_id[str(cid1)]["status"] == "accepted"
    assert by_id[str(cid2)]["status"] == "rejected"
    assert by_id[str(cid2)]["reply"] == "经核实原回答无误，不采纳。"


async def test_idempotent_submit_and_notification_event_key_dedup(g4ux_env: G4UxContext) -> None:
    """同一幂等键重放不重复建纠错；同一 event_key 重复触发不产生重复通知（唯一约束兜底）。"""
    ids = g4ux_env.ids
    jia_h = g4ux_env.login("jia")
    key = str(uuid4())
    content = "同键重放测试：条文表述需要更正"

    ids_seen = set()
    for _ in range(3):
        resp = g4ux_env.submit(jia_h, ids.a_jia_1, key=key, content=content)
        assert resp.status_code == 201, resp.text
        ids_seen.add(resp.json()["id"])
    assert len(ids_seen) == 1
    cid_str = next(iter(ids_seen))
    assert g4ux_env.my_corrections(jia_h)["total"] == 1

    conflict = g4ux_env.submit(jia_h, ids.a_jia_1, key=key, content="同键但不同正文")
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert g4ux_env.my_corrections(jia_h)["total"] == 1

    cid_int = int(cid_str)
    d1 = await g4ux_env.adjudicate_as_api056(cid_int, status="rejected", reply="驳回说明")
    assert d1["notified"] is True

    # 模拟后台重试重复 INSERT 同一 (user_id, event_key)：ON CONFLICT 保证不重复推送。
    conn = await asyncpg.connect(
        normalize_database_url(g4ux_env.suite.runtime_url), timeout=10
    )
    try:
        result = await conn.execute(
            _INSERT_NOTIFICATION_SQL,
            ids.jia_id,
            f"correction_result:{cid_int}",
            "重复触发摘要",
            cid_int,
        )
        assert str(result).endswith(" 0")
    finally:
        await conn.close()

    notices = g4ux_env.my_notifications(jia_h)
    matching = [n for n in notices["items"] if n["correctionId"] == cid_str]
    assert len(matching) == 1
