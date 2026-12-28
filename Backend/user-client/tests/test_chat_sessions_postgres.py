"""API-005～009 真实 PostgreSQL 16 集成测试（D-24 user 套件，运行连接必须为 campusqa_app）。"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.modules.chat import repository

API = "/api/v1"
CHAT_SCOPE_PATH = "/api/v1/chat/sessions"


@dataclass
class ChatPgContext:
    suite: TestDatabaseSuite
    app: Any
    client: TestClient
    owner: asyncpg.Connection
    accounts: dict[str, dict[str, Any]]
    tokens: dict[str, str]
    topic_ids: list[int] = field(default_factory=list)
    dept_ids: list[int] = field(default_factory=list)
    doc_ids: list[int] = field(default_factory=list)

    def headers(self, who: str, **extra: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.tokens[who]}",
            **extra,
        }

    async def db_scalar(self, sql: str, *args: Any) -> Any:
        return await self.owner.fetchval(sql, *args)


@dataclass(frozen=True)
class CreatedUser:
    id: int
    username: str
    password: str
    role: str


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _insert_turn(
    owner: asyncpg.Connection,
    *,
    session_id: int,
    seq_user: int,
    client_request_id: str,
    question: str,
    answer: str = "回答正文",
    outcome: str = "refused",
    status: str = "done",
    error_code: str | None = None,
    topic_id: int | None = None,
) -> tuple[int, int]:
    """插入一轮问答（user + assistant），同事务满足引用一致性延迟触发器。

    助手行 topic_id 故意置 NULL，以验证 API-009 从提问行回填 topicId 的 SQL。
    """

    async with owner.transaction():
        user_id = await owner.fetchval(
            """
            INSERT INTO public.chat_messages
                (session_id, role, seq_no, client_request_id, content, topic_id, status)
            VALUES ($1, 'user', $2, $3, $4, $5, 'done')
            RETURNING id
            """,
            session_id,
            seq_user,
            client_request_id,
            question,
            topic_id,
        )
        assistant_id = await owner.fetchval(
            """
            INSERT INTO public.chat_messages (
                session_id, role, seq_no, reply_to, client_request_id, content,
                status, outcome, error_code, finished_at
            ) VALUES (
                $1, 'assistant', $2, $3, NULL, $4,
                $5, $6, $7,
                CASE WHEN $5 = 'streaming' THEN NULL ELSE now() END
            )
            RETURNING id
            """,
            session_id,
            seq_user + 1,
            user_id,
            answer,
            status,
            outcome if status == "done" else None,
            error_code,
        )
        if status == "done" and outcome in {"answered", "partial"}:
            await owner.execute(
                """
                INSERT INTO public.message_citations (
                    message_id, document_id, version_no, doc_title, section_title,
                    page_no, page_end, excerpt, rank, score
                ) VALUES ($1, 880001, 1, '学籍管理规定', '缓考条款', 2, 3, '缓考原文摘录', 1, NULL)
                """,
                assistant_id,
            )
    return int(user_id), int(assistant_id)


@pytest.fixture
async def chat_env(
    migrated_user_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[ChatPgContext]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    get_settings.cache_clear()

    suffix = uuid4().hex[:10]
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    user_ids: list[int] = []
    ctx: ChatPgContext | None = None
    try:
        runtime_conn = await asyncpg.connect(
            normalize_database_url(suite.runtime_url), timeout=10
        )
        try:
            assert await runtime_conn.fetchval("SELECT current_user") == "campusqa_app"
        finally:
            await runtime_conn.close()

        accounts: dict[str, CreatedUser] = {}
        for key, role, identity in (
            ("jia", "user", "undergraduate"),
            ("yi", "user", "graduate"),
            ("admin", "admin", "staff"),
        ):
            username = f"chat_pg_{key}_{suffix}"
            password = f"pw-{uuid4().hex}"
            uid = int(
                await owner.fetchval(
                    """
                    INSERT INTO public.users
                        (username, password_hash, role, identity_type, nickname)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING id
                    """,
                    username,
                    hash_password(password),
                    role,
                    identity,
                    f"会话测试{key}",
                )
            )
            user_ids.append(uid)
            accounts[key] = CreatedUser(uid, username, password, role)

        app = create_app()
        # 登录态解析与业务仓储都走真实 campusqa_app 连接。
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            tokens: dict[str, str] = {}
            for key, account in accounts.items():
                login = client.post(
                    f"{API}/auth/login",
                    json={"username": account.username, "password": account.password},
                )
                assert login.status_code == 200, login.text
                tokens[key] = login.json()["accessToken"]

            ctx = ChatPgContext(
                suite=suite,
                app=app,
                client=client,
                owner=owner,
                accounts={
                    key: {
                        "id": acc.id,
                        "username": acc.username,
                        "role": acc.role,
                    }
                    for key, acc in accounts.items()
                },
                tokens=tokens,
            )
            try:
                yield ctx
            finally:
                user_ids_now = [int(acc["id"]) for acc in ctx.accounts.values()]
                async with owner.transaction():
                    await owner.execute(
                        "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids_now,
                    )
                    if ctx.doc_ids:
                        await owner.execute(
                            "UPDATE public.documents SET current_version = NULL, "
                            "candidate_version = NULL WHERE id = ANY($1::bigint[])",
                            ctx.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])",
                            ctx.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.document_versions "
                            "WHERE document_id = ANY($1::bigint[])",
                            ctx.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.documents WHERE id = ANY($1::bigint[])",
                            ctx.doc_ids,
                        )
                    await owner.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        user_ids_now,
                    )
                    await owner.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids_now,
                    )
                    await owner.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                        user_ids_now,
                    )
                    if ctx.topic_ids:
                        await owner.execute(
                            "DELETE FROM public.topics WHERE id = ANY($1::bigint[])",
                            ctx.topic_ids,
                        )
                    if ctx.dept_ids:
                        await owner.execute(
                            "DELETE FROM public.departments WHERE id = ANY($1::bigint[])",
                            ctx.dept_ids,
                        )
    finally:
        await owner.close()
        get_settings.cache_clear()


async def test_pg01_unauthenticated_and_invalid_token_return_401(
    chat_env: ChatPgContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = [
        ("get", f"{API}/chat/sessions"),
        ("post", f"{API}/chat/sessions"),
        ("patch", f"{API}/chat/sessions/1"),
        ("delete", f"{API}/chat/sessions/1"),
        ("get", f"{API}/chat/sessions/1/messages"),
    ]
    for method, url in cases:
        resp = chat_env.client.request(method, url, json={})
        assert resp.status_code == 401 and resp.json()["code"] == "AUTH_EXPIRED"
        assert resp.json()["requestId"] == resp.headers["X-Request-Id"]

        bad = chat_env.client.request(
            method, url, json={}, headers=_bearer("not-a-valid-jwt")
        )
        assert bad.status_code == 401 and bad.json()["code"] == "AUTH_EXPIRED"

    # 未登录请求优先 401，即使 DATABASE_URL 置空也不退化为 503。
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    with TestClient(chat_env.app) as fresh:
        resp = fresh.get(f"{API}/chat/sessions")
        assert resp.status_code == 401 and resp.json()["code"] == "AUTH_EXPIRED"
    monkeypatch.setenv("DATABASE_URL", chat_env.suite.runtime_url)
    get_settings.cache_clear()


async def test_pg02_create_defaults_titles_and_header_validation(
    chat_env: ChatPgContext,
) -> None:
    before = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1",
            chat_env.accounts["jia"]["id"],
        )
    )
    r1 = chat_env.client.post(
        f"{API}/chat/sessions",
        json={},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    assert r1.status_code == 201, r1.text
    body = r1.json()
    assert body["title"] == "新会话" and body["isPinned"] is False and body["revision"] == 1
    assert body["id"].isdigit() and body["createdAt"].endswith("+08:00")
    assert r1.headers["Cache-Control"] == "no-store"

    r2 = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": "  缓考政策咨询  "},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    assert r2.status_code == 201 and r2.json()["title"] == "缓考政策咨询"

    r3 = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": None},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    assert r3.status_code == 201 and r3.json()["title"] == "新会话"

    missing_key = chat_env.client.post(
        f"{API}/chat/sessions", json={}, headers=chat_env.headers("jia")
    )
    assert missing_key.status_code == 400 and missing_key.json()["code"] == "BAD_REQUEST"
    bad_key = chat_env.client.post(
        f"{API}/chat/sessions",
        json={},
        headers=chat_env.headers("jia", **{"Idempotency-Key": "bad"}),
    )
    assert bad_key.status_code == 400
    dup_key = chat_env.client.post(
        f"{API}/chat/sessions",
        json={},
        headers=[
            ("Authorization", f"Bearer {chat_env.tokens['jia']}"),
            ("Idempotency-Key", str(uuid4())),
            ("Idempotency-Key", str(uuid4())),
        ],
    )
    assert dup_key.status_code == 400

    for bad_body in ({"title": "题" * 81}, {"title": "   "}, {"userId": "1"}):
        resp = chat_env.client.post(
            f"{API}/chat/sessions",
            json=bad_body,
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        )
        assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"

    after = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1",
            chat_env.accounts["jia"]["id"],
        )
    )
    assert after - before == 3


async def test_pg03_idempotency_replay_conflict_and_no_audit_cache(
    chat_env: ChatPgContext,
) -> None:
    uid = chat_env.accounts["jia"]["id"]
    key = str(uuid4())
    h = chat_env.headers("jia", **{"Idempotency-Key": key})
    before = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1", uid
        )
    )
    audits_before = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.audit_logs WHERE actor_id = $1", uid
        )
    )

    first = chat_env.client.post(f"{API}/chat/sessions", json={}, headers=h)
    second = chat_env.client.post(f"{API}/chat/sessions", json={}, headers=h)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    after_two = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1", uid
        )
    )
    assert after_two - before == 1

    op_row = await chat_env.owner.fetchrow(
        "SELECT status, result_ref, request_hash FROM public.operation_keys "
        "WHERE actor_id = $1 AND method = 'POST' AND path = $2 AND request_key = $3",
        uid,
        CHAT_SCOPE_PATH,
        key,
    )
    assert op_row is not None
    assert op_row["status"] == "done"
    assert op_row["result_ref"] == first.json()["id"]
    assert len(str(op_row["request_hash"]).strip()) == 64

    conflict = chat_env.client.post(
        f"{API}/chat/sessions", json={"title": "换一个标题"}, headers=h
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert (
        int(
            await chat_env.db_scalar(
                "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1", uid
            )
        )
        == after_two
    )

    # 回放返回原会话当前对象；软删后同键回放返回 404 且不新建。
    sid = first.json()["id"]
    patched = chat_env.client.patch(
        f"{API}/chat/sessions/{sid}",
        json={"title": "当前新标题"},
        headers=chat_env.headers("jia", **{"If-Match": "1"}),
    )
    assert patched.status_code == 200
    replay = chat_env.client.post(f"{API}/chat/sessions", json={}, headers=h)
    assert replay.status_code == 201 and replay.json()["title"] == "当前新标题"

    deleted = chat_env.client.delete(
        f"{API}/chat/sessions/{sid}",
        headers=chat_env.headers("jia", **{"If-Match": "2"}),
    )
    assert deleted.status_code == 204
    after_delete_replay = chat_env.client.post(f"{API}/chat/sessions", json={}, headers=h)
    assert after_delete_replay.status_code == 404
    assert (
        int(
            await chat_env.db_scalar(
                "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1", uid
            )
        )
        == after_two
    )
    audits_after = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.audit_logs WHERE actor_id = $1", uid
        )
    )
    assert audits_after == audits_before


async def test_pg04_five_way_concurrent_same_key_creates_one_row(
    chat_env: ChatPgContext,
) -> None:
    uid = chat_env.accounts["jia"]["id"]
    key = str(uuid4())
    transport = httpx.ASGITransport(app=chat_env.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=20.0
    ) as ac:

        async def one() -> httpx.Response:
            return await ac.post(
                f"{API}/chat/sessions",
                json={"title": "五路并发幂等"},
                headers=chat_env.headers("jia", **{"Idempotency-Key": key}),
            )

        responses = await asyncio.gather(*(one() for _ in range(5)))

    assert [r.status_code for r in responses] == [201] * 5, [
        r.text for r in responses
    ]
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1
    sid = next(iter(ids))
    assert (
        int(
            await chat_env.db_scalar(
                "SELECT count(*) FROM public.chat_sessions WHERE user_id = $1 AND id = $2",
                uid,
                int(sid),
            )
        )
        == 1
    )
    op_count = int(
        await chat_env.db_scalar(
            "SELECT count(*) FROM public.operation_keys "
            "WHERE actor_id = $1 AND request_key = $2 AND status = 'done'",
            uid,
            key,
        )
    )
    assert op_count == 1


async def test_pg05_cross_user_admin_and_soft_deleted_404(
    chat_env: ChatPgContext,
) -> None:
    created = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": "甲的私有会话"},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    sid = created.json()["id"]
    jia_id = chat_env.accounts["jia"]["id"]

    for who in ("yi", "admin"):
        r_patch = chat_env.client.patch(
            f"{API}/chat/sessions/{sid}",
            json={"title": "越权改名"},
            headers=chat_env.headers(who, **{"If-Match": "1"}),
        )
        r_del = chat_env.client.delete(
            f"{API}/chat/sessions/{sid}",
            headers=chat_env.headers(who, **{"If-Match": "1"}),
        )
        r_msg = chat_env.client.get(
            f"{API}/chat/sessions/{sid}/messages", headers=chat_env.headers(who)
        )
        assert r_patch.status_code == r_del.status_code == r_msg.status_code == 404
        assert r_patch.json()["code"] == "NOT_FOUND"
        assert "甲的私有会话" not in r_patch.text + r_msg.text

    # userId 查询参数不在白名单，一律 422。
    assert (
        chat_env.client.get(
            f"{API}/chat/sessions?userId={jia_id}", headers=chat_env.headers("yi")
        ).status_code
        == 422
    )

    row_before = await chat_env.owner.fetchrow(
        "SELECT title, is_deleted FROM public.chat_sessions WHERE id = $1", int(sid)
    )
    assert row_before["title"] == "甲的私有会话" and row_before["is_deleted"] is False

    deleted = chat_env.client.delete(
        f"{API}/chat/sessions/{sid}",
        headers=chat_env.headers("jia", **{"If-Match": "1"}),
    )
    assert deleted.status_code == 204 and deleted.content == b""

    assert (
        chat_env.client.patch(
            f"{API}/chat/sessions/{sid}",
            json={"title": "复活"},
            headers=chat_env.headers("jia", **{"If-Match": "2"}),
        ).status_code
        == 404
    )
    assert (
        chat_env.client.get(
            f"{API}/chat/sessions/{sid}/messages", headers=chat_env.headers("jia")
        ).status_code
        == 404
    )
    assert (
        chat_env.client.delete(
            f"{API}/chat/sessions/{sid}",
            headers=chat_env.headers("jia", **{"If-Match": "2"}),
        ).status_code
        == 404
    )
    row_after = await chat_env.owner.fetchrow(
        "SELECT is_deleted, deleted_at, created_at FROM public.chat_sessions WHERE id = $1",
        int(sid),
    )
    assert row_after["is_deleted"] is True
    assert row_after["deleted_at"] is not None
    assert row_after["deleted_at"] >= row_after["created_at"]


async def test_pg06_if_match_flow_and_concurrent_patch(
    chat_env: ChatPgContext,
) -> None:
    created = chat_env.client.post(
        f"{API}/chat/sessions",
        json={},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    sid = created.json()["id"]
    url = f"{API}/chat/sessions/{sid}"

    assert chat_env.client.patch(url, json={"title": "x"}).status_code == 401
    assert (
        chat_env.client.patch(url, json={"title": "x"}, headers=chat_env.headers("jia")).status_code
        == 400
    )
    for bad in ("abc", '"0"', "0", "01", "2147483648"):
        resp = chat_env.client.patch(
            url, json={"title": "x"}, headers=chat_env.headers("jia", **{"If-Match": bad})
        )
        assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"

    stale = chat_env.client.patch(
        url,
        json={"title": "旧版本改名"},
        headers=chat_env.headers("jia", **{"If-Match": "2"}),
    )
    assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
    assert stale.json()["details"]["currentRevision"] == 1

    ok = chat_env.client.patch(
        url,
        json={"isPinned": True},
        headers=chat_env.headers("jia", **{"If-Match": '"1"'}),
    )
    assert ok.status_code == 200 and ok.json()["revision"] == 2 and ok.json()["isPinned"] is True

    transport = httpx.ASGITransport(app=chat_env.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=20.0
    ) as ac:
        r_a, r_b = await asyncio.gather(
            ac.patch(
                url,
                json={"title": "并发标题A"},
                headers=chat_env.headers("jia", **{"If-Match": "2"}),
            ),
            ac.patch(
                url,
                json={"title": "并发标题B"},
                headers=chat_env.headers("jia", **{"If-Match": "2"}),
            ),
        )
    assert sorted([r_a.status_code, r_b.status_code]) == [200, 409]
    winner = r_a if r_a.status_code == 200 else r_b
    db_row = await chat_env.owner.fetchrow(
        "SELECT title, revision FROM public.chat_sessions WHERE id = $1", int(sid)
    )
    assert int(db_row["revision"]) == 3 and db_row["title"] == winner.json()["title"]


async def test_pg07_persistence_timestamp_and_field_protection(
    chat_env: ChatPgContext,
) -> None:
    created = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": "原始标题"},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    sid = created.json()["id"]
    first_ts = created.json()["updatedAt"]

    # Timestamp 序列化为秒精度，等待跨秒确保 updatedAt 字符串可断言刷新。
    await asyncio.sleep(1.1)
    patched = chat_env.client.patch(
        f"{API}/chat/sessions/{sid}",
        json={"title": "  手动改名后  ", "isPinned": True},
        headers=chat_env.headers("jia", **{"If-Match": "1"}),
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["title"] == "手动改名后" and body["isPinned"] is True
    assert body["revision"] == 2 and body["updatedAt"].endswith("+08:00")
    assert body["updatedAt"] != first_ts

    for extra in ({"userId": "999"}, {"isDeleted": True}, {"revision": 99}):
        resp = chat_env.client.patch(
            f"{API}/chat/sessions/{sid}",
            json=extra,
            headers=chat_env.headers("jia", **{"If-Match": "2"}),
        )
        assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"

    db_row = await chat_env.owner.fetchrow(
        "SELECT user_id, title, is_pinned, revision FROM public.chat_sessions WHERE id = $1",
        int(sid),
    )
    assert int(db_row["user_id"]) == chat_env.accounts["jia"]["id"]
    assert db_row["title"] == "手动改名后" and db_row["revision"] == 2


async def test_pg08_soft_delete_blocked_by_streaming_until_finished(
    chat_env: ChatPgContext,
) -> None:
    created = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": "生成中会话"},
        headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
    )
    sid = int(created.json()["id"])
    _, assistant_id = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=1,
        client_request_id=str(uuid4()),
        question="长问题",
        answer="",
        status="streaming",
    )

    busy = chat_env.client.delete(
        f"{API}/chat/sessions/{sid}",
        headers=chat_env.headers("jia", **{"If-Match": "1"}),
    )
    assert busy.status_code == 409 and busy.json()["code"] == "SESSION_BUSY"
    assert (
        await chat_env.db_scalar(
            "SELECT is_deleted FROM public.chat_sessions WHERE id = $1", sid
        )
        is False
    )

    # 把 streaming 行终结为 cancelled 后即可软删（满足 AC-U08-03）。
    await chat_env.owner.execute(
        "UPDATE public.chat_messages SET status = 'cancelled', finished_at = now() WHERE id = $1",
        assistant_id,
    )
    deleted = chat_env.client.delete(
        f"{API}/chat/sessions/{sid}",
        headers=chat_env.headers("jia", **{"If-Match": "1"}),
    )
    assert deleted.status_code == 204
    listed = chat_env.client.get(f"{API}/chat/sessions", headers=chat_env.headers("jia"))
    assert sid not in [int(item["id"]) for item in listed.json()["items"]]


async def test_pg09_list_order_pagination_and_query_rules(
    chat_env: ChatPgContext,
) -> None:
    uid = chat_env.accounts["jia"]["id"]
    created_ids: list[str] = []
    for index in range(25):
        resp = chat_env.client.post(
            f"{API}/chat/sessions",
            json={"title": f"分页会话-{index:02d}"},
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        )
        assert resp.status_code == 201
        created_ids.append(resp.json()["id"])

    for index in (0, 3, 5, 11, 19, 24):
        resp = chat_env.client.patch(
            f"{API}/chat/sessions/{created_ids[index]}",
            json={"isPinned": True},
            headers=chat_env.headers("jia", **{"If-Match": "1"}),
        )
        assert resp.status_code == 200

    expected_ids = [
        str(row["id"])
        for row in await chat_env.owner.fetch(
            "SELECT id FROM public.chat_sessions "
            "WHERE user_id = $1 AND is_deleted = false "
            "ORDER BY is_pinned DESC, updated_at DESC, id DESC",
            uid,
        )
    ]
    assert len(expected_ids) == 25

    collected: list[str] = []
    for page_no, expected_len in ((1, 10), (2, 10), (3, 5)):
        resp = chat_env.client.get(
            f"{API}/chat/sessions?page={page_no}&pageSize=10",
            headers=chat_env.headers("jia"),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 25 and data["page"] == page_no and data["pageSize"] == 10
        assert len(data["items"]) == expected_len
        collected.extend(item["id"] for item in data["items"])
    assert collected == expected_ids and len(set(collected)) == 25

    # 排序单调性复核：置顶优先、同组内更新时间非递增。
    items_all = chat_env.client.get(
        f"{API}/chat/sessions?page=1&pageSize=100", headers=chat_env.headers("jia")
    ).json()["items"]
    pin_flags = [item["isPinned"] for item in items_all]
    assert pin_flags == sorted(pin_flags, reverse=True)
    pinned_ts = [item["updatedAt"] for item in items_all if item["isPinned"]]
    unpinned_ts = [item["updatedAt"] for item in items_all if not item["isPinned"]]
    assert pinned_ts == sorted(pinned_ts, reverse=True)
    assert unpinned_ts == sorted(unpinned_ts, reverse=True)

    for bad_qs in (
        "pageSize=101",
        "pageSize=0",
        "page=0",
        "sort=desc",
        "page=1&page=2",
        "keyword=   ",
        f"keyword={'字' * 81}",
    ):
        resp = chat_env.client.get(
            f"{API}/chat/sessions?{bad_qs}", headers=chat_env.headers("jia")
        )
        assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR", bad_qs

    yi_list = chat_env.client.get(
        f"{API}/chat/sessions?pageSize=100", headers=chat_env.headers("yi")
    ).json()
    assert all(item["id"] not in set(created_ids) for item in yi_list["items"])


async def test_pg10_keyword_matches_message_body_and_escapes_like(
    chat_env: ChatPgContext,
) -> None:
    async def make_session(title: str) -> int:
        r = chat_env.client.post(
            f"{API}/chat/sessions",
            json={"title": title},
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        )
        assert r.status_code == 201
        return int(r.json()["id"])

    sid_body = await make_session("日常闲聊记录")
    await _insert_turn(
        chat_env.owner,
        session_id=sid_body,
        seq_user=1,
        client_request_id=str(uuid4()),
        question="关于缓考申请的详细流程",
    )
    sid_100 = await make_session("完成率 100% 达标")
    sid_1000 = await make_session("普通进度 1000 分")
    sid_under = await make_session("版本_v1 说明")
    sid_like = await make_session("版本Xv1 说明")

    def search(keyword: str) -> set[str]:
        resp = chat_env.client.get(
            f"{API}/chat/sessions",
            params={"keyword": keyword, "pageSize": 100},
            headers=chat_env.headers("jia"),
        )
        assert resp.status_code == 200, resp.text
        return {item["id"] for item in resp.json()["items"]}

    assert str(sid_body) in search("缓考")
    assert str(sid_100) not in search("缓考")
    assert search("100%") == {str(sid_100)}
    assert search("_v1") == {str(sid_under)}
    assert search("100%") != set(search("1000"))
    assert str(sid_1000) in search("1000")

    # 他人会话即使正文命中也不出现在甲的搜索结果中。
    yi_resp = chat_env.client.post(
        f"{API}/chat/sessions",
        json={"title": "乙的独有暗号词"},
        headers=chat_env.headers("yi", **{"Idempotency-Key": str(uuid4())}),
    )
    assert yi_resp.status_code == 201
    assert yi_resp.json()["id"] not in search("独有暗号词")
    assert yi_resp.json()["id"] in {
        item["id"]
        for item in chat_env.client.get(
            f"{API}/chat/sessions?keyword=独有暗号词", headers=chat_env.headers("yi")
        ).json()["items"]
    }
    assert search("Xv1") == {str(sid_like)}


async def test_pg11_message_order_and_client_request_id_turn_lookup(
    chat_env: ChatPgContext,
) -> None:
    topic_id = int(
        await chat_env.owner.fetchval(
            "INSERT INTO public.topics (name, sort_order) VALUES ($1, 0) RETURNING id",
            f"会话测试主题-{uuid4().hex[:10]}",
        )
    )
    chat_env.topic_ids.append(topic_id)

    sid = int(
        chat_env.client.post(
            f"{API}/chat/sessions",
            json={"title": "消息顺序会话"},
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        ).json()["id"]
    )
    crid_1 = str(uuid4())
    crid_2 = str(uuid4())
    u1, a1 = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=1,
        client_request_id=crid_1,
        question="第一轮问题",
        answer="第一轮回答",
        outcome="answered",
        topic_id=topic_id,
    )
    u2, a2 = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=3,
        client_request_id=crid_2,
        question="第二轮问题",
        answer="第二轮回答",
        outcome="answered",
        topic_id=topic_id,
    )

    url = f"{API}/chat/sessions/{sid}/messages"
    first_page = chat_env.client.get(
        f"{url}?page=1&pageSize=2", headers=chat_env.headers("jia")
    )
    assert first_page.status_code == 200
    fp = first_page.json()
    assert fp["total"] == 4 and fp["page"] == 1 and fp["pageSize"] == 2
    assert [item["id"] for item in fp["items"]] == [str(u1), str(a1)]
    assert all(item["clientRequestId"] == crid_1 for item in fp["items"])
    assert all(item["topicId"] == str(topic_id) for item in fp["items"])

    turn2 = chat_env.client.get(
        url,
        params={"clientRequestId": crid_2, "page": 9, "pageSize": 1},
        headers=chat_env.headers("jia"),
    )
    assert turn2.status_code == 200
    t2 = turn2.json()
    assert t2["total"] == 2 and t2["page"] == 1 and t2["pageSize"] == 2
    assert [item["id"] for item in t2["items"]] == [str(u2), str(a2)]
    assert all(item["clientRequestId"] == crid_2 for item in t2["items"])
    assert all(item["topicId"] == str(topic_id) for item in t2["items"])
    assert t2["items"][1]["outcome"] == "answered" and t2["items"][1]["citations"]

    # 非 UUID 但非空 ≤128 的存储串同样兼容；空白/超长 422；软删会话 404。
    non_uuid_crid = f"legacy-{uuid4().hex[:8]}"
    await chat_env.owner.execute(
        """
        INSERT INTO public.chat_messages
            (session_id, role, seq_no, client_request_id, content, status)
        VALUES ($1, 'user', 5, $2, '非UUID键问题', 'done')
        """,
        sid,
        non_uuid_crid,
    )
    legacy = chat_env.client.get(
        url, params={"clientRequestId": non_uuid_crid}, headers=chat_env.headers("jia")
    )
    assert legacy.status_code == 200 and len(legacy.json()["items"]) == 1

    assert (
        chat_env.client.get(
            url, params={"clientRequestId": "   "}, headers=chat_env.headers("jia")
        ).status_code
        == 422
    )
    assert (
        chat_env.client.get(
            url, params={"clientRequestId": "k" * 129}, headers=chat_env.headers("jia")
        ).status_code
        == 422
    )
    assert (
        chat_env.client.get(url, headers=chat_env.headers("yi")).status_code == 404
    )


async def test_pg12_citations_snapshot_chunk_cleanup_and_status_rules(
    chat_env: ChatPgContext,
) -> None:
    jia_id = chat_env.accounts["jia"]["id"]
    dept_id = int(
        await chat_env.owner.fetchval(
            "INSERT INTO public.departments (name, sort_order) VALUES ($1, 0) RETURNING id",
            f"会话测试部门-{uuid4().hex[:10]}",
        )
    )
    chat_env.dept_ids.append(dept_id)
    topic_id = int(
        await chat_env.owner.fetchval(
            "INSERT INTO public.topics (name, sort_order) VALUES ($1, 0) RETURNING id",
            f"会话测试引用主题-{uuid4().hex[:10]}",
        )
    )
    chat_env.topic_ids.append(topic_id)
    doc_id = int(
        await chat_env.owner.fetchval(
            """
            INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, status)
            VALUES ('学籍管理规定', $1, $2, $3, 'pending') RETURNING id
            """,
            dept_id,
            topic_id,
            jia_id,
        )
    )
    chat_env.doc_ids.append(doc_id)
    await chat_env.owner.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, status, chunk_count
        ) VALUES ($1, 1, $2, '学籍管理规定', $3, $4, 'x.pdf', 'pdf', 100, $5, 's/x.pdf', 'ready', 1)
        """,
        doc_id,
        jia_id,
        dept_id,
        topic_id,
        "b" * 64,
    )
    chunk_id = int(
        await chat_env.owner.fetchval(
            """
            INSERT INTO public.chunks (
                document_id, version_no, chunk_index, char_start, char_end,
                source_text, content, search_text, token_count
            ) VALUES ($1, 1, 1, 0, 10, '原文片段', '原文片段', '原文片段', 2)
            RETURNING id
            """,
            doc_id,
        )
    )

    sid = int(
        chat_env.client.post(
            f"{API}/chat/sessions",
            json={"title": "引用快照会话"},
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        ).json()["id"]
    )

    async with chat_env.owner.transaction():
        u1 = await chat_env.owner.fetchval(
            "INSERT INTO public.chat_messages "
            "(session_id, role, seq_no, client_request_id, content, status) "
            "VALUES ($1, 'user', 1, $2, '缓考与处分问题', 'done') RETURNING id",
            sid,
            str(uuid4()),
        )
        a1 = await chat_env.owner.fetchval(
            "INSERT INTO public.chat_messages "
            "(session_id, role, seq_no, reply_to, content, status, outcome, finished_at) "
            "VALUES ($1, 'assistant', 2, $2, '详细回答', 'done', 'answered', now()) RETURNING id",
            sid,
            u1,
        )
        # 先插 rank=2 再插 rank=1，验证按 rank 排序而非插入顺序。
        cit_rank2_id = int(
            await chat_env.owner.fetchval(
                """
                INSERT INTO public.message_citations (
                    message_id, chunk_id, document_id, version_no, doc_title,
                    section_title, page_no, page_end, excerpt, rank, score
                ) VALUES ($1, NULL, $2, 1, '学籍管理规定', NULL, NULL, NULL,
                          '特殊情形由教务处审批。', 2, NULL)
                RETURNING id
                """,
                a1,
                doc_id,
            )
        )
        cit_rank1_id = int(
            await chat_env.owner.fetchval(
                """
                INSERT INTO public.message_citations (
                    message_id, chunk_id, document_id, version_no, doc_title,
                    section_title, page_no, page_end, excerpt, rank, score
                ) VALUES ($1, $2, $3, 1, '学籍管理规定', '第四章 缓考', 2, 3,
                          '学生因病可申请缓考。', 1, 0.91)
                RETURNING id
                """,
                a1,
                chunk_id,
                doc_id,
            )
        )

    u_ref, _ = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=3,
        client_request_id=str(uuid4()),
        question="拒绝示例",
        answer="根据政策无法支持该诉求",
        outcome="refused",
    )
    u_err, a_err = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=5,
        client_request_id=str(uuid4()),
        question="失败示例",
        answer="",
        status="error",
        error_code="LLM_UNAVAILABLE",
    )
    u_stream, a_stream = await _insert_turn(
        chat_env.owner,
        session_id=sid,
        seq_user=7,
        client_request_id=str(uuid4()),
        question="生成中示例",
        answer="",
        status="streaming",
    )
    assert u_ref and u_err and u_stream

    url = f"{API}/chat/sessions/{sid}/messages"
    data = chat_env.client.get(url, headers=chat_env.headers("jia")).json()
    by_id = {item["id"]: item for item in data["items"]}
    done_item = by_id[str(a1)]
    assert done_item["outcome"] == "answered" and done_item["errorCode"] is None
    cits = done_item["citations"]
    assert [c["rank"] for c in cits] == [1, 2]
    assert [c["citationId"] for c in cits] == [str(cit_rank1_id), str(cit_rank2_id)]
    # citationId 与 chunkId 来自不同表的独立序列，数值偶然相等是合法数据；
    # 上一条已核对 citationId，本条只核对 chunkId 映射，不能跨表断言两者数值不等。
    assert cits[0]["chunkId"] == str(chunk_id)
    assert cits[0]["section"] == "第四章 缓考" and cits[0]["page"] == 2 and cits[0]["pageEnd"] == 3
    assert abs(cits[0]["score"] - 0.91) < 1e-9 and cits[0]["versionNo"] == 1
    assert cits[0]["docTitle"] == "学籍管理规定"
    assert cits[0]["excerpt"] == "学生因病可申请缓考。"
    assert cits[1]["section"] == "学籍管理规定" and cits[1]["chunkId"] is None
    assert cits[1]["page"] is None and cits[1]["pageEnd"] is None and cits[1]["score"] is None

    # 真实物理清理 chunks 行 → FK ON DELETE SET NULL 触发 chunk_id 置空，excerpt 仍在。
    await chat_env.owner.execute("DELETE FROM public.chunks WHERE id = $1", chunk_id)
    after_clean = chat_env.client.get(url, headers=chat_env.headers("jia")).json()
    after_by_id = {item["id"]: item for item in after_clean["items"]}
    c1 = after_by_id[str(a1)]["citations"][0]
    assert c1["chunkId"] is None and c1["excerpt"] == "学生因病可申请缓考。"
    assert c1["citationId"] == str(cit_rank1_id)

    # 非 done/非证据状态强制 citations=[]，outcome/errorCode 规则严格收敛。
    error_items = [item for item in after_clean["items"] if item["status"] == "error"]
    refused_items = [
        item
        for item in after_clean["items"]
        if item["role"] == "assistant" and item["outcome"] == "refused"
    ]
    streaming_items = [
        item for item in after_clean["items"] if item["status"] == "streaming"
    ]
    assert len(error_items) == 1 and error_items[0]["errorCode"] == "LLM_UNAVAILABLE"
    assert error_items[0]["outcome"] is None and error_items[0]["citations"] == []
    assert len(refused_items) == 1 and refused_items[0]["citations"] == []
    assert refused_items[0]["errorCode"] is None
    assert len(streaming_items) == 1 and streaming_items[0]["citations"] == []
    assert streaming_items[0]["outcome"] is None and streaming_items[0]["errorCode"] is None
    assert all(item["citations"] == [] for item in after_clean["items"] if item["role"] == "user")
    assert a_err and a_stream


async def test_pg13_internal_helpers_for_next_api010_slice(
    chat_env: ChatPgContext,
) -> None:
    uid = chat_env.accounts["jia"]["id"]
    sid = int(
        chat_env.client.post(
            f"{API}/chat/sessions",
            json={},
            headers=chat_env.headers("jia", **{"Idempotency-Key": str(uuid4())}),
        ).json()["id"]
    )

    async with chat_env.owner.transaction():
        # 测试使用迁移账号验证仓储 SQL 与锁协议本身；API 业务连接权限已由上面 12 项实测覆盖。
        locked = await repository.lock_owned_session(
            chat_env.owner, session_id=sid, user_id=uid
        )
        assert locked is not None and locked["title"] == "新会话"
        touched = await repository.touch_session_for_turn(
            chat_env.owner, session_id=sid, auto_title="自动标题摘要"
        )
        assert touched["title"] == "自动标题摘要" and touched["revision"] == 2
        fetched = await repository.get_owned_session(
            chat_env.owner, session_id=sid, user_id=uid, for_update=True
        )
        assert fetched is not None and fetched["title"] == "自动标题摘要"
        not_owner = await repository.lock_owned_session(
            chat_env.owner,
            session_id=sid,
            user_id=chat_env.accounts["yi"]["id"],
        )
        assert not_owner is None

    # 手动改名后首问/后续轮自动标题不覆盖手动标题，但仍 bump revision 刷新活跃排序。
    chat_env.client.patch(
        f"{API}/chat/sessions/{sid}",
        json={"title": "用户手动指定标题"},
        headers=chat_env.headers("jia", **{"If-Match": "2"}),
    )
    async with chat_env.owner.transaction():
        touched_again = await repository.touch_session_for_turn(
            chat_env.owner, session_id=sid, auto_title="另一个自动标题"
        )
        assert touched_again["title"] == "用户手动指定标题"
        assert touched_again["revision"] == 4
