"""G3-D FR-U09 真实 PostgreSQL 回归：迁移权限、幂等、两账号隔离、失效占位。

本地未配置 A08_USER_* 测试库环境变量时由 migrated_user_database 自动 skip（不虚报通过）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app

_SECRET = "favorites-test-signing-key-" + "a" * 32
_OWNER_DSN = ""
_TODAY = date(2026, 12, 24)


async def _next_doc_id(connection: asyncpg.Connection) -> int:
    seq_name = await connection.fetchval("SELECT pg_get_serial_sequence('public.documents', 'id')")
    return int(await connection.fetchval("SELECT nextval($1::regclass)", seq_name))


async def _seed_doc(
    connection: asyncpg.Connection,
    *,
    doc_id: int,
    title: str,
    publish_status: str,
    dept_id: int,
    topic_id: int,
    uploaded_by: int,
) -> None:
    await connection.execute(
        """
        INSERT INTO public.documents (
            id, title, dept_id, topic_id, uploaded_by, current_version,
            candidate_version, status, publish_status, deleted_at
        ) OVERRIDING SYSTEM VALUE VALUES (
            $1, $2, $3, $4, $5, 1, NULL, 'ready', $6,
            CASE WHEN $6 = 'deleted' THEN now() ELSE NULL END
        )
        """,
        doc_id,
        title,
        dept_id,
        topic_id,
        uploaded_by,
        publish_status,
    )
    await connection.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, status, stage,
            progress, chunk_count, issued_on, published_at
        ) VALUES (
            $1, 1, 'upload', $2, $3, $4, $5, 'policy.pdf', 'pdf', 100, $6,
            $7, 'ready', 'ready', 100, 2, $8::date, now()
        )
        """,
        doc_id,
        uploaded_by,
        title,
        dept_id,
        topic_id,
        "b" * 64,
        f"synthetic/fav-{doc_id}.pdf",
        _TODAY - timedelta(days=30),
    )
    await connection.execute(
        "UPDATE public.documents SET current_version = 1 WHERE id = $1",
        doc_id,
    )


async def _seed(owner_dsn: str) -> dict[str, Any]:
    connection = await asyncpg.connect(owner_dsn, timeout=10)
    suffix = uuid4().hex[:8]
    try:
        async with connection.transaction():
            uid_a = await connection.fetchval(
                "INSERT INTO public.users (username, password_hash, nickname) "
                "VALUES ($1, 'synthetic-hash', '甲') RETURNING id",
                f"fav-test-{suffix}-a",
            )
            uid_b = await connection.fetchval(
                "INSERT INTO public.users (username, password_hash, nickname) "
                "VALUES ($1, 'synthetic-hash', '乙') RETURNING id",
                f"fav-test-{suffix}-b",
            )
            dept_id = await connection.fetchval(
                "INSERT INTO public.departments (name, sort_order, enabled) "
                "VALUES ($1, 99, true) RETURNING id",
                f"收藏测试部门-{suffix}",
            )
            topic_id = await connection.fetchval(
                "INSERT INTO public.topics (name, sort_order, enabled) "
                "VALUES ($1, 99, true) RETURNING id",
                f"收藏测试主题-{suffix}",
            )

            async def make_session(user_id: int, title: str) -> int:
                return int(
                    await connection.fetchval(
                        "INSERT INTO public.chat_sessions (user_id, title) "
                        "VALUES ($1, $2) RETURNING id",
                        user_id,
                        title,
                    )
                )

            async def make_msg(
                session_id: int,
                role: str,
                seq_no: int,
                content: str | None,
                status: str,
                reply_to: int | None = None,
                explicit_id: int | None = None,
            ) -> int:
                is_user = role == "user"
                columns = [
                    "session_id",
                    "role",
                    "seq_no",
                    "reply_to",
                    "client_request_id",
                    "content",
                    "status",
                    "outcome",
                ]
                values: list[Any] = [
                    session_id,
                    role,
                    seq_no,
                    None if is_user else reply_to,
                    str(uuid4()) if is_user else None,
                    "" if (content is None and status == "streaming") else (content or "助手回复"),
                    status,
                    None if (is_user or status != "done") else "refused",
                ]
                finished_expr = "now()" if (not is_user and status != "streaming") else "NULL"
                base_ph = ", ".join(f"${i}" for i in range(1, len(values) + 1))
                columns.append("finished_at")
                value_exprs = f"{base_ph}, {finished_expr}"
                overriding = ""
                if explicit_id is not None:
                    columns.insert(0, "id")
                    values.append(explicit_id)
                    value_exprs = f"${len(values)}, {value_exprs}"
                    overriding = "OVERRIDING SYSTEM VALUE "
                cols_sql = ", ".join(columns)
                query = (
                    f"INSERT INTO public.chat_messages ({cols_sql}) "
                    f"{overriding}VALUES ({value_exprs}) RETURNING id"
                )
                return int(await connection.fetchval(query, *values))

            session_a = await make_session(uid_a, "甲的收藏测试会话")
            q1 = await make_msg(session_a, "user", 1, "甲专属问题标记ABC", "done")
            a1 = await make_msg(session_a, "assistant", 2, "甲专属回答正文XYZ", "done", q1)
            streaming_q = await make_msg(session_a, "user", 3, "流式问题", "done")
            streaming_a = await make_msg(session_a, "assistant", 4, None, "streaming", streaming_q)

            session_b = await make_session(uid_b, "乙的会话")
            qb = await make_msg(session_b, "user", 1, "乙的问题", "done")
            b_answer = await make_msg(session_b, "assistant", 2, "乙的私密答案", "done", qb)

            flow_session = await make_session(uid_a, "稍后会软删的会话")
            q_flow = await make_msg(flow_session, "user", 1, "流程删除问题FLOWQ", "done")
            flow_answer = await make_msg(
                flow_session, "assistant", 2, "流程删除答案FLOWA", "done", q_flow
            )

            q_shared = await make_msg(session_a, "user", 5, "与文档同号问题", "done")

            doc_visible = await _next_doc_id(connection)
            doc_draft = await _next_doc_id(connection)
            doc_disabled = await _next_doc_id(connection)
            shared_target_id = await _next_doc_id(connection)
            while await connection.fetchval(
                "SELECT EXISTS (SELECT 1 FROM public.chat_messages WHERE id=$1)", shared_target_id
            ):
                shared_target_id = await _next_doc_id(connection)
            await _seed_doc(
                connection,
                doc_id=doc_visible,
                title="收藏测试可见制度文档",
                publish_status="published",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=uid_b,
            )
            await _seed_doc(
                connection,
                doc_id=doc_draft,
                title="收藏测试未发布草稿文档",
                publish_status="draft",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=uid_b,
            )
            await _seed_doc(
                connection,
                doc_id=doc_disabled,
                title="收藏测试停用文档",
                publish_status="disabled",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=uid_b,
            )
            # 与文档 ID 完全相同的数值造一条助手消息，验证 AC-U09-02 跨类型并存
            shared_msg = await make_msg(
                session_a,
                "assistant",
                6,
                "与文档同号的回答内容",
                "done",
                q_shared,
                explicit_id=shared_target_id,
            )
            await _seed_doc(
                connection,
                doc_id=shared_target_id,
                title="与消息ID同号的文档",
                publish_status="published",
                dept_id=dept_id,
                topic_id=topic_id,
                uploaded_by=uid_b,
            )
            assert shared_msg == shared_target_id
            await connection.execute(
                "SELECT setval(pg_get_serial_sequence('public.chat_messages', 'id'), "
                "GREATEST($1, (SELECT COALESCE(MAX(id), 1) FROM public.chat_messages)))",
                shared_target_id,
            )

            return {
                "uid_a": int(uid_a),
                "uid_b": int(uid_b),
                "dept_id": int(dept_id),
                "topic_id": int(topic_id),
                "session_a": int(session_a),
                "session_b": int(session_b),
                "flow_session": int(flow_session),
                "a1": int(a1),
                "streaming_a": int(streaming_a),
                "b_answer": int(b_answer),
                "doc_visible": int(doc_visible),
                "doc_draft": int(doc_draft),
                "doc_disabled": int(doc_disabled),
                "shared_target": int(shared_target_id),
                "flow_answer": int(flow_answer),
            }
    finally:
        await connection.close()


def _headers(user: User) -> dict[str, str]:
    issued = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=issued,
        expires_at=issued + timedelta(hours=1),
        secret=_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


def _post_fav(
    client: TestClient,
    headers: dict[str, str],
    target_type: str,
    target_id: int,
    key: str | None = None,
):
    return client.post(
        "/api/v1/favorites",
        json={"targetType": target_type, "targetId": str(target_id)},
        headers={**headers, "Idempotency-Key": key or str(uuid4())},
    )


@pytest.fixture
def fav_pg_env(
    migrated_user_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, dict[str, Any], dict[str, str], dict[str, str]]]:
    global _OWNER_DSN
    _OWNER_DSN = normalize_database_url(migrated_user_database.migration_url)
    ids = asyncio.run(_seed(_OWNER_DSN))
    uid_a, uid_b = int(ids["uid_a"]), int(ids["uid_b"])

    monkeypatch.setenv("DATABASE_URL", migrated_user_database.runtime_url)
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    accounts = {
        uid_a: User(id=uid_a, username="fav_a", role="user", nickname="甲"),
        uid_b: User(id=uid_b, username="fav_b", role="user", nickname="乙"),
    }

    async def resolve(user_id: int, jti):
        return accounts.get(user_id)

    store.resolve.side_effect = resolve
    app.state.auth_store = store

    try:
        with TestClient(app) as client:
            yield client, ids, _headers(accounts[uid_a]), _headers(accounts[uid_b])
    finally:
        get_settings.cache_clear()

        async def cleanup() -> None:
            conn = await asyncpg.connect(_OWNER_DSN, timeout=10)
            try:
                async with conn.transaction():
                    users = [uid_a, uid_b]
                    await conn.execute(
                        "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])", users
                    )
                    await conn.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        users,
                    )
                    await conn.execute(
                        "DELETE FROM public.favorites WHERE user_id = ANY($1::bigint[])", users
                    )
                    doc_ids = [
                        ids["doc_visible"],
                        ids["doc_draft"],
                        ids["doc_disabled"],
                        ids["shared_target"],
                    ]
                    await conn.execute(
                        "UPDATE public.documents SET current_version = NULL "
                        "WHERE id = ANY($1::bigint[])",
                        doc_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.document_versions "
                        "WHERE document_id = ANY($1::bigint[])",
                        doc_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
                    )
                    session_ids = [
                        ids["session_a"],
                        ids["session_b"],
                        ids["flow_session"],
                    ]
                    await conn.execute(
                        "DELETE FROM public.chat_messages WHERE session_id = ANY($1::bigint[])",
                        session_ids,
                    )
                    await conn.execute(
                        "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])", session_ids
                    )
                    await conn.execute("DELETE FROM public.topics WHERE id = $1", ids["topic_id"])
                    await conn.execute(
                        "DELETE FROM public.departments WHERE id = $1", ids["dept_id"]
                    )
                    await conn.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])", users
                    )
            finally:
                await conn.close()

        asyncio.run(cleanup())


def test_migration_version_and_runtime_role_privileges(
    migrated_user_database: TestDatabaseSuite,
) -> None:
    async def _check() -> None:
        dsn = normalize_database_url(migrated_user_database.migration_url)
        runtime_dsn = normalize_database_url(migrated_user_database.runtime_url)
        owner = await asyncpg.connect(dsn, timeout=10)
        try:
            version = await owner.fetchval("SELECT version_num FROM public.alembic_version")
            assert version == "0007_favorites"
        finally:
            await owner.close()

        rt = await asyncpg.connect(runtime_dsn, timeout=10)
        try:
            assert (
                await rt.fetchval(
                    "SELECT has_table_privilege('campusqa_app', 'public.favorites', 'SELECT')"
                )
                is True
            )
            assert (
                await rt.fetchval(
                    "SELECT has_table_privilege('campusqa_app', 'public.favorites', 'DELETE')"
                )
                is True
            )
            assert (
                await rt.fetchval(
                    "SELECT has_table_privilege('campusqa_app', 'public.favorites', 'TRUNCATE')"
                )
                is False
            )
            assert (
                await rt.fetchval(
                    "SELECT has_column_privilege('campusqa_app', 'public.favorites', "
                    "'invalidated_at', 'UPDATE')"
                )
                is True
            )
            assert (
                await rt.fetchval(
                    "SELECT has_column_privilege('campusqa_app', 'public.favorites', "
                    "'user_id', 'UPDATE')"
                )
                is False
            )
            # 回归 D-25：除 favorites 外其余业务表仍无 DELETE
            for other in ("chat_messages", "chat_sessions", "documents", "audit_logs"):
                assert (
                    await rt.fetchval(
                        f"SELECT has_table_privilege('campusqa_app', 'public.{other}', 'DELETE')"
                    )
                    is False
                )
        finally:
            await rt.close()

    asyncio.run(_check())


def test_favorites_real_pg_isolation_idempotency_and_invalidation(
    fav_pg_env: tuple[TestClient, dict[str, Any], dict[str, str], dict[str, str]],
) -> None:
    client, ids, ha, hb = fav_pg_env

    # 1. 首次 201、同键回放 201、不同键同目标 200、同键异体 409
    key1 = str(uuid4())
    first = _post_fav(client, ha, "message", ids["a1"], key1)
    assert first.status_code == 201, first.text
    fav_a1 = first.json()
    assert fav_a1["available"] is True and fav_a1["sessionId"] == str(ids["session_a"])
    assert fav_a1["targetType"] == "message" and fav_a1["targetId"] == str(ids["a1"])

    replay = _post_fav(client, ha, "message", ids["a1"], key1)
    assert replay.status_code == 201 and replay.json() == fav_a1

    repeat_diff_key = _post_fav(client, ha, "message", ids["a1"])
    assert repeat_diff_key.status_code == 200 and repeat_diff_key.json()["id"] == fav_a1["id"]

    conflict = _post_fav(client, ha, "document", ids["doc_visible"], key1)
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    # 2. AC-U09-02 同 targetId 异类型并存
    same_id_doc = _post_fav(client, ha, "document", ids["shared_target"])
    assert same_id_doc.status_code == 201
    shared_msg_fav = _post_fav(client, ha, "message", ids["shared_target"])
    assert shared_msg_fav.status_code == 201
    assert same_id_doc.json()["targetId"] == str(ids["shared_target"])
    assert same_id_doc.json()["targetId"] == shared_msg_fav.json()["targetId"]
    assert same_id_doc.json()["id"] != shared_msg_fav.json()["id"]

    # 3. ISO-15 越权/未发布/停用/未完成消息边界
    other_msg = _post_fav(client, ha, "message", ids["b_answer"])
    assert other_msg.status_code == 404 and other_msg.json()["code"] == "NOT_FOUND"
    for invisible_doc in (ids["doc_draft"], ids["doc_disabled"]):
        r = _post_fav(client, ha, "document", invisible_doc)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    not_ready = _post_fav(client, ha, "message", ids["streaming_a"])
    assert not_ready.status_code == 409 and not_ready.json()["code"] == "MESSAGE_NOT_READY"

    # 4. ISO-09 列表隔离与筛选（甲当前有 4 条收藏）
    fav_b_doc = _post_fav(client, hb, "document", ids["doc_visible"])
    assert fav_b_doc.status_code == 201, fav_b_doc.text
    fav_a_doc = _post_fav(client, ha, "document", ids["doc_visible"])
    assert fav_a_doc.status_code == 201

    list_a = client.get("/api/v1/favorites", headers=ha).json()
    assert list_a["total"] == 4
    assert all(row["id"] != fav_b_doc.json()["id"] for row in list_a["items"])
    filtered_docs = client.get(
        "/api/v1/favorites", params={"targetType": "document"}, headers=ha
    ).json()
    assert filtered_docs["total"] == 2
    assert all(row["targetType"] == "document" for row in filtered_docs["items"])

    # 5. ISO-10 乙删甲的收藏 -> 404 且甲不受影响
    cross_del = client.delete(f"/api/v1/favorites/{fav_a_doc.json()['id']}", headers=hb)
    assert cross_del.status_code == 404 and cross_del.json()["code"] == "NOT_FOUND"
    assert client.get("/api/v1/favorites", headers=ha).json()["total"] == 4

    # 6. ISO-16 会话软删 + 文档停用后：占位不泄露正文，并持久化 invalidated_at
    before_count = int(client.get("/api/v1/favorites", headers=ha).json()["total"])
    flow_fav = _post_fav(client, ha, "message", ids["flow_answer"])
    assert flow_fav.status_code == 201
    # 将原先的那条 doc_visible 收藏排除干扰：乙的保持不变，甲的 doc_visible 收藏一并验证失效

    async def _soft_delete_and_disable() -> None:
        conn = await asyncpg.connect(_OWNER_DSN, timeout=10)
        try:
            await conn.execute(
                "UPDATE public.chat_sessions SET is_deleted=true, deleted_at=now() WHERE id=$1",
                ids["flow_session"],
            )
            await conn.execute(
                "UPDATE public.documents SET publish_status='disabled' WHERE id=$1",
                ids["doc_visible"],
            )
        finally:
            await conn.close()

    asyncio.run(_soft_delete_and_disable())

    after_body = client.get("/api/v1/favorites", headers=ha).json()
    assert after_body["total"] == before_count + 1
    items = {row["id"]: row for row in after_body["items"]}
    flow_item = items[flow_fav.json()["id"]]
    assert flow_item["available"] is False and flow_item["invalidatedAt"] is not None
    assert flow_item["summary"] is None and flow_item["sessionId"] is None
    doc_item = items[fav_a_doc.json()["id"]]
    assert doc_item["available"] is False and doc_item["invalidatedAt"] is not None
    raw = json.dumps(after_body, ensure_ascii=False)
    assert "流程删除问题FLOWQ" not in raw and "流程删除答案FLOWA" not in raw
    assert "收藏测试可见制度文档" not in raw

    async def _assert_persisted_invalid_at() -> None:
        conn = await asyncpg.connect(_OWNER_DSN, timeout=10)
        try:
            stored = await conn.fetchval(
                "SELECT invalidated_at FROM public.favorites WHERE id=$1",
                int(flow_fav.json()["id"]),
            )
            assert stored is not None
        finally:
            await conn.close()

    asyncio.run(_assert_persisted_invalid_at())

    # 7. AC-U09-04 取消收藏仅删关系，原文档/消息不删；已失效项也可取消
    cancel_ok = client.delete(f"/api/v1/favorites/{flow_fav.json()['id']}", headers=ha)
    assert cancel_ok.status_code == 204 and cancel_ok.content == b""
    assert client.get("/api/v1/favorites", headers=ha).json()["total"] == before_count
    assert (
        client.delete(f"/api/v1/favorites/{flow_fav.json()['id']}", headers=ha).status_code == 404
    )

    async def _assert_origin_rows_exist() -> None:
        conn = await asyncpg.connect(_OWNER_DSN, timeout=10)
        try:
            assert await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM public.chat_messages WHERE id=$1)",
                ids["flow_answer"],
            )
            assert await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM public.documents WHERE id=$1)",
                ids["doc_visible"],
            )
        finally:
            await conn.close()

    asyncio.run(_assert_origin_rows_exist())
