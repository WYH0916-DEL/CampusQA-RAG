"""FR-A11 自动缺口事件：管理员接受纠错后真实 PostgreSQL 归并回归。"""

from __future__ import annotations

import asyncio
import secrets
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

SECRET = secrets.token_hex(32)


def _headers(user: User) -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    return {
        "Authorization": "Bearer "
        + encode_access_token(
            user=user,
            jti=uuid4(),
            issued_at=now,
            expires_at=now + timedelta(hours=1),
            secret=SECRET,
        )
    }


async def _seed(owner_dsn: str) -> dict[str, int]:
    connection = await asyncpg.connect(owner_dsn, timeout=10)
    suffix = uuid4().hex[:10]
    dept_id = 900000 + int(suffix[:4], 16) % 40000
    topic_id = 950000 + int(suffix[4:8], 16) % 40000
    try:
        async with connection.transaction():
            admin = int(
                await connection.fetchval(
                    "INSERT INTO public.users(username,password_hash,nickname,role) "
                    "VALUES($1,'x','纠错自动缺口管理员','admin') RETURNING id",
                    f"cga_admin_{suffix}",
                )
            )
            user = int(
                await connection.fetchval(
                    "INSERT INTO public.users(username,password_hash,nickname,role) "
                    "VALUES($1,'x','纠错自动缺口用户','user') RETURNING id",
                    f"cga_user_{suffix}",
                )
            )
            await connection.execute(
                "INSERT INTO public.departments(id,name,sort_order) OVERRIDING SYSTEM VALUE "
                "VALUES($1,$2,0)",
                dept_id,
                f"cga_dept_{suffix}",
            )
            await connection.execute(
                "INSERT INTO public.topics(id,name,sort_order) OVERRIDING SYSTEM VALUE "
                "VALUES($1,$2,0)",
                topic_id,
                f"cga_topic_{suffix}",
            )
            session_id = int(
                await connection.fetchval(
                    "INSERT INTO public.chat_sessions(user_id,title) VALUES($1,'纠错自动缺口') "
                    "RETURNING id",
                    user,
                )
            )
            answers: list[int] = []
            corrections: list[int] = []
            for index, (question_text, outcome) in enumerate(
                (
                    ("奖学金申请条件是什么", "refused"),
                    ("宿舍报修电话是多少", "refused"),
                    ("请问你是哪位老师", "clarify"),
                ),
                start=1,
            ):
                question = int(
                    await connection.fetchval(
                        "INSERT INTO public.chat_messages(session_id,role,seq_no,"
                        "client_request_id,content,status,topic_id) "
                        "VALUES($1,'user',$2,$3,$4,'done',$5) RETURNING id",
                        session_id,
                        index * 2 - 1,
                        str(uuid4()),
                        question_text,
                        topic_id,
                    )
                )
                answer = int(
                    await connection.fetchval(
                        "INSERT INTO public.chat_messages(session_id,role,seq_no,reply_to,"
                        "status,outcome,content,finished_at) "
                        "VALUES($1,'assistant',$2,$3,'done',$4,'原回答内容',now()) RETURNING id",
                        session_id,
                        index * 2,
                        question,
                        outcome,
                    )
                )
                correction = int(
                    await connection.fetchval(
                        "INSERT INTO public.corrections(message_id,user_id,kind,content) "
                        "VALUES($1,$2,'correction',$3) RETURNING id",
                        answer,
                        user,
                        f"纠错说明-{index}",
                    )
                )
                answers.append(answer)
                corrections.append(correction)
            return {
                "admin": admin,
                "user": user,
                "dept": dept_id,
                "topic": topic_id,
                "session": session_id,
                "answers": answers,
                "corrections": corrections,
            }
    finally:
        await connection.close()


async def _cleanup(owner_dsn: str, ids: dict[str, int], answers: list[int]) -> None:
    connection = await asyncpg.connect(owner_dsn, timeout=10)
    try:
        async with connection.transaction():
            await connection.execute(
                "DELETE FROM public.audit_logs WHERE actor_id=$1", ids["admin"]
            )
            await connection.execute(
                "DELETE FROM public.notifications WHERE correction_id = ANY($1::bigint[])",
                ids["corrections"],
            )
            await connection.execute(
                "DELETE FROM public.knowledge_gaps WHERE topic_id=$1", ids["topic"]
            )
            await connection.execute(
                "DELETE FROM public.corrections WHERE id = ANY($1::bigint[])",
                ids["corrections"],
            )
            await connection.execute(
                "DELETE FROM public.chat_messages WHERE id = ANY($1::bigint[])", answers
            )
            await connection.execute("DELETE FROM public.chat_sessions WHERE id=$1", ids["session"])
            await connection.execute(
                "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                [ids["admin"], ids["user"]],
            )
            await connection.execute("DELETE FROM public.topics WHERE id=$1", ids["topic"])
            await connection.execute("DELETE FROM public.departments WHERE id=$1", ids["dept"])
    finally:
        await connection.close()


def test_accepted_correction_auto_aggregates_gap_and_rejected_or_clarify_does_not(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_dsn = normalize_database_url(migrated_database.migration_url)
    ids: dict[str, Any] = asyncio.run(_seed(owner_dsn))
    answers: list[int] = ids["answers"]
    corrections: list[int] = ids["corrections"]
    monkeypatch.setenv("DATABASE_URL", migrated_database.runtime_url)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    get_settings.cache_clear()
    admin = User(id=ids["admin"], username="cga_admin", role="admin", nickname="治理管理员")
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    store.resolve.side_effect = lambda user_id, jti: admin if user_id == admin.id else None
    app.state.auth_store = store
    headers = _headers(admin)
    try:
        with TestClient(app) as client:
            accepted = client.patch(
                f"/api/v1/admin/corrections/{corrections[0]}",
                json={"status": "accepted", "reply": "已采纳，将修订政策说明"},
                headers={**headers, "If-Match": "1"},
            )
            assert accepted.status_code == 200, accepted.text
            rejected = client.patch(
                f"/api/v1/admin/corrections/{corrections[1]}",
                json={"status": "rejected", "reply": "经核实原回答正确"},
                headers={**headers, "If-Match": "1"},
            )
            assert rejected.status_code == 200, rejected.text
            clarified = client.patch(
                f"/api/v1/admin/corrections/{corrections[2]}",
                json={"status": "accepted", "reply": "澄清不属于知识缺口"},
                headers={**headers, "If-Match": "1"},
            )
            assert clarified.status_code == 200, clarified.text

        async def check() -> None:
            connection = await asyncpg.connect(owner_dsn, timeout=10)
            try:
                rows = await connection.fetch(
                    "SELECT g.id, g.summary, g.topic_id, o.message_id, o.reason "
                    "FROM public.gap_occurrences o JOIN public.knowledge_gaps g ON g.id=o.gap_id "
                    "WHERE o.message_id = ANY($1::bigint[]) ORDER BY o.message_id",
                    answers,
                )
                assert len(rows) == 1
                row = rows[0]
                assert int(row["message_id"]) == answers[0]
                assert row["reason"] == "correction" and row["summary"] == "奖学金申请条件是什么"
                assert int(row["topic_id"]) == ids["topic"]
                audits = await connection.fetch(
                    "SELECT action, detail FROM public.audit_logs "
                    "WHERE actor_id=$1 AND target_type='gap' ORDER BY id",
                    ids["admin"],
                )
                assert len(audits) == 1 and audits[0]["action"] == "gap.create"
                detail = audits[0]["detail"]
                if isinstance(detail, str):
                    import json

                    detail = json.loads(detail)
                assert detail["source"] == "auto" and detail["reason"] == "correction"
            finally:
                await connection.close()

        asyncio.run(check())
    finally:
        get_settings.cache_clear()
        asyncio.run(_cleanup(owner_dsn, ids, answers))
