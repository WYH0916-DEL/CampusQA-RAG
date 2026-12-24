"""FR-U06 真实 PostgreSQL API 回归：赞/踩/改票/撤票、本人与终态边界。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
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

_SECRET = "feedback-test-signing-key-" + "a" * 32
_OWNER_DSN = ""


async def _seed() -> dict[str, int | str]:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    suffix = uuid4().hex[:10]
    users: list[int] = []
    try:
        for name in ("a", "b"):
            users.append(
                await connection.fetchval(
                    "INSERT INTO public.users (username,password_hash,nickname) "
                    "VALUES ($1,'synthetic-hash','反馈测试用户') RETURNING id",
                    f"feedback-{suffix}-{name}",
                )
            )
        uid_a, uid_b = users

        async def session(user_id: int) -> int:
            return await connection.fetchval(
                "INSERT INTO public.chat_sessions (user_id,title) "
                "VALUES ($1,'反馈测试') RETURNING id",
                user_id,
            )

        async def question(
            session_id: int, seq: int, text: str, *, topic_id: int | None = None
        ) -> int:
            return await connection.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id,role,seq_no,client_request_id,content,topic_id,status) "
                "VALUES ($1,'user',$2,$3,$4,$5,'done') RETURNING id",
                session_id,
                seq,
                str(uuid4()),
                text,
                topic_id,
            )

        async def assistant(session_id: int, seq: int, reply_to: int, status: str) -> int:
            if status == "streaming":
                return await connection.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id,role,seq_no,reply_to,status) "
                    "VALUES ($1,'assistant',$2,$3,'streaming') RETURNING id",
                    session_id,
                    seq,
                    reply_to,
                )
            return await connection.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id,role,seq_no,reply_to,status,outcome,content,finished_at) "
                "VALUES ($1,'assistant',$2,$3,'done','refused',$4,now()) RETURNING id",
                session_id,
                seq,
                reply_to,
                "该问题超出校园政策范围，暂时无法回答。",
            )

        own = await session(uid_a)
        topic_id = await connection.fetchval(
            "INSERT INTO public.topics (name, sort_order) VALUES ($1, 0) RETURNING id",
            f"feedback-auto-gap-{uuid4().hex[:10]}",
        )
        own_question = await question(own, 1, "可以投票的回答", topic_id=topic_id)
        own_answer = await assistant(own, 2, own_question, "done")
        pending_question = await question(own, 3, "处理中的回答")
        pending_answer = await assistant(own, 4, pending_question, "streaming")
        other = await session(uid_b)
        other_question = await question(other, 1, "他人的回答")
        other_answer = await assistant(other, 2, other_question, "done")
        deleted = await session(uid_a)
        deleted_question = await question(deleted, 1, "已删会话回答")
        deleted_answer = await assistant(deleted, 2, deleted_question, "done")
        await connection.execute(
            "UPDATE public.chat_sessions SET is_deleted=true, deleted_at=now() WHERE id=$1",
            deleted,
        )
        return {
            "uid_a": uid_a,
            "uid_b": uid_b,
            "own_answer": own_answer,
            "own_question": own_question,
            "pending_answer": pending_answer,
            "other_answer": other_answer,
            "deleted_answer": deleted_answer,
            "topic_id": topic_id,
        }
    except Exception:
        await connection.execute(
            "DELETE FROM public.knowledge_gaps WHERE topic_id IN "
            "(SELECT id FROM public.topics WHERE name LIKE 'feedback-auto-gap-%')"
        )
        await connection.execute(
            "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])", users
        )
        await connection.execute("DELETE FROM public.topics WHERE name LIKE 'feedback-auto-gap-%'")
        await connection.execute("DELETE FROM public.users WHERE id = ANY($1::bigint[])", users)
        raise
    finally:
        await connection.close()


async def _count_feedback(message_id: int, user_id: int) -> tuple[int, str | None, int]:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        row = await connection.fetchrow(
            "SELECT count(*) AS n, min(type) AS type FROM public.feedbacks "
            "WHERE message_id=$1 AND user_id=$2",
            message_id,
            user_id,
        )
        audit = await connection.fetchval(
            "SELECT count(*) FROM public.audit_logs "
            "WHERE actor_id=$1 AND action='feedback.vote' AND target_id=$2",
            user_id,
            message_id,
        )
        return int(row["n"]), row["type"], int(audit)
    finally:
        await connection.close()


@pytest.fixture
def feedback_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str], dict[str, int], int]]:
    global _OWNER_DSN
    _OWNER_DSN = normalize_database_url(migrated_user_database.migration_url)
    ids = asyncio.run(_seed())
    uid_a = int(ids["uid_a"])
    uid_b = int(ids["uid_b"])
    monkeypatch.setenv("DATABASE_URL", migrated_user_database.runtime_url)
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    accounts = {
        uid_a: User(id=uid_a, username="feedback_a", role="user", nickname="甲"),
        uid_b: User(id=uid_b, username="feedback_b", role="user", nickname="乙"),
    }

    async def resolve(user_id: int, jti):
        return accounts.get(user_id)

    store.resolve.side_effect = resolve
    app.state.auth_store = store

    def headers(user: User) -> dict[str, str]:
        issued = datetime.now(UTC).replace(microsecond=0)
        token = encode_access_token(
            user=user,
            jti=uuid4(),
            issued_at=issued,
            expires_at=issued + timedelta(hours=1),
            secret=_SECRET,
        )
        return {"Authorization": f"Bearer {token}"}

    try:
        with TestClient(app) as client:
            yield client, headers(accounts[uid_a]), ids, uid_a
    finally:
        get_settings.cache_clear()

        async def cleanup() -> None:
            connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
            try:
                await connection.execute(
                    "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                    [uid_a, uid_b],
                )
                await connection.execute(
                    "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                    [uid_a, uid_b],
                )
                await connection.execute(
                    "DELETE FROM public.knowledge_gaps WHERE topic_id = $1", int(ids["topic_id"])
                )
                await connection.execute(
                    "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
                    [uid_a, uid_b],
                )
                await connection.execute(
                    "DELETE FROM public.topics WHERE id = $1", int(ids["topic_id"])
                )
                await connection.execute(
                    "DELETE FROM public.users WHERE id = ANY($1::bigint[])", [uid_a, uid_b]
                )
            finally:
                await connection.close()

        asyncio.run(cleanup())


def _vote(
    client: TestClient,
    url: str,
    value: str | None,
    headers: dict[str, str],
    *,
    key: str | None = None,
) -> Any:
    return client.post(
        url,
        json={"type": value},
        headers={**headers, "Idempotency-Key": key or str(uuid4())},
    )


def test_feedback_vote_change_cancel_idempotency_and_denominator_row(
    feedback_env: tuple[TestClient, dict[str, str], dict[str, int], int],
) -> None:
    client, headers, ids, uid = feedback_env
    url = f"/api/v1/messages/{ids['own_answer']}/feedback"
    assert client.post(url, json={"type": "up"}).status_code == 401
    assert client.post(url, json={"type": "up"}, headers=headers).status_code == 400
    key = str(uuid4())
    up = _vote(client, url, "up", headers, key=key)
    assert up.status_code == 200, up.text
    assert up.json() == {"messageId": str(ids["own_answer"]), "type": "up"}
    assert asyncio.run(_count_feedback(ids["own_answer"], uid)) == (1, "up", 1)
    duplicate = _vote(client, url, "up", headers, key=key)
    assert duplicate.status_code == 200 and duplicate.json()["type"] == "up"
    # 同键同体协议回放 + 同票业务幂等：仍只有一行、不追加无意义审计。
    assert asyncio.run(_count_feedback(ids["own_answer"], uid)) == (1, "up", 1)
    conflict = _vote(client, url, "down", headers, key=key)
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    down = _vote(client, url, "down", headers)
    assert down.status_code == 200 and down.json()["type"] == "down"
    gap = asyncio.run(_down_gap(ids["own_answer"], int(ids["topic_id"])))
    assert gap is not None
    assert gap["reason"] == "down" and gap["source"] == "auto"
    assert gap["summary"] == "可以投票的回答"
    assert gap["occurrences"] == 1
    # 同票重放不重复追加发生记录或递增 revision。
    assert _vote(client, url, "down", headers).status_code == 200
    again_gap = asyncio.run(_down_gap(ids["own_answer"], int(ids["topic_id"])))
    assert again_gap is not None
    assert again_gap["occurrences"] == 1 and again_gap["revision"] == gap["revision"]
    # 赞改踩只更新同一行；撤票物理删除后分母自然减少一。
    assert asyncio.run(_count_feedback(ids["own_answer"], uid)) == (1, "down", 2)
    cancelled = _vote(client, url, None, headers)
    assert cancelled.status_code == 200
    assert cancelled.json() == {"messageId": str(ids["own_answer"]), "type": None}
    assert asyncio.run(_count_feedback(ids["own_answer"], uid)) == (0, None, 3)
    again = _vote(client, url, None, headers)
    assert again.status_code == 200 and asyncio.run(_count_feedback(ids["own_answer"], uid))[0] == 0


def test_feedback_rejects_not_ready_wrong_owner_question_and_invalid_body(
    feedback_env: tuple[TestClient, dict[str, str], dict[str, int], int],
) -> None:
    client, headers, ids, _ = feedback_env
    own_question = _vote(client, f"/api/v1/messages/{ids['own_question']}/feedback", "up", headers)
    assert own_question.status_code == 409
    assert own_question.json()["code"] == "MESSAGE_NOT_READY"
    pending = _vote(client, f"/api/v1/messages/{ids['pending_answer']}/feedback", "up", headers)
    assert pending.status_code == 409 and pending.json()["code"] == "MESSAGE_NOT_READY"
    deleted = _vote(client, f"/api/v1/messages/{ids['deleted_answer']}/feedback", "up", headers)
    assert deleted.status_code == 409 and deleted.json()["code"] == "MESSAGE_NOT_READY"
    other = _vote(client, f"/api/v1/messages/{ids['other_answer']}/feedback", "up", headers)
    assert other.status_code == 404 and other.json()["code"] == "NOT_FOUND"
    assert _vote(client, "/api/v1/messages/999999/feedback", "up", headers).status_code == 404
    for body in ({"type": "ok"}, {}, {"type": 1}):
        bad = client.post(
            f"/api/v1/messages/{ids['own_answer']}/feedback",
            json=body,
            headers={**headers, "Idempotency-Key": str(uuid4())},
        )
        assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"


async def _down_gap(message_id: int, topic_id: int) -> dict[str, Any] | None:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        row = await connection.fetchrow(
            "SELECT g.summary, g.revision, o.reason, "
            "(SELECT count(*) FROM public.gap_occurrences o2 "
            " WHERE o2.gap_id = g.id AND o2.reason = 'down') AS occurrences, "
            "(SELECT (a.detail->>'source') FROM public.audit_logs a "
            " WHERE a.target_type = 'gap' AND a.target_id = g.id "
            "   AND a.detail->>'source' = 'auto' ORDER BY a.id DESC LIMIT 1) AS source "
            "FROM public.knowledge_gaps g "
            "JOIN public.gap_occurrences o ON o.gap_id = g.id "
            "WHERE g.topic_id = $1 AND o.message_id = $2 AND o.reason = 'down'",
            topic_id,
            message_id,
        )
        return dict(row) if row is not None else None
    finally:
        await connection.close()
