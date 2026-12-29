"""FR-A06：D-24 隔离库、真实 API-010 SSE、审核触发器和 campusqa_app 权限。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import normalize_database_url
from campusqa_platform.questions import normalize_question_key
from test_chat_ask_postgres import (
    AskPgEnv,
    _default_steps,
    _override_ask,
    _parse_sse_bytes,
)
from test_chat_ask_postgres import ask_env as ask_env

from app.modules.chat import ask_repository
from app.modules.chat.ask_schemas import AskRequest
from app.modules.chat.ask_service import ChatAskService

QUESTION = "蓝桥奖申请条件是什么"
SOURCE = "蓝桥奖申请条件为绩点不低于 3.0。"
ANSWER = SOURCE + "[1]"
MODEL = "BAAI/bge-m3"


@dataclass
class PublishedFaq:
    env: AskPgEnv
    service: ChatAskService
    faq_id: int
    doc_id: int
    chunk_id: int
    topic_id: int

    async def hits(self) -> int:
        return await self.env.owner.fetchval(
            "SELECT hit_count FROM public.faqs WHERE id=$1", self.faq_id
        )

    async def ask(self, session: str, text: str = QUESTION, **extra):
        response = self.env.ask(
            session, text, extra_body={"topicId": str(self.topic_id), **extra}
        )
        assert response.status_code == 200
        events, _ = _parse_sse_bytes(response.content)
        assert events[-1][0] == "done"
        assert not any(name == "error" for name, _ in events)
        row = await self.env.owner.fetchrow(
            "SELECT id, status, outcome, content, faq_id, trace FROM public.chat_messages "
            "WHERE id=$1 AND session_id=$2",
            int(events[-1][1]["messageId"]),
            int(session),
        )
        assert row["status"] == "done"
        assert row["outcome"] == events[-1][1]["outcome"]
        assert row["content"] == "".join(data["delta"] for name, data in events if name == "token")
        return row, json.loads(row["trace"]), events

    async def assert_direct(self, session: str, text: str = QUESTION, **extra):
        row, trace, events = await self.ask(session, text, **extra)
        assert row["outcome"] == "answered"
        assert row["content"] == ANSWER
        assert row["faq_id"] == self.faq_id
        assert trace["path"] == "faq_direct"
        assert trace["faqMatch"]["status"] == "hit"
        assert trace["faqMatch"]["faqId"] == str(self.faq_id)
        assert trace["llmCalled"] is False
        assert self.env.stream_call_count == 0
        citations = [data for name, data in events if name == "citation"]
        assert len(citations) == 1
        assert citations[0]["chunkId"] == str(self.chunk_id)
        assert citations[0]["documentId"] == str(self.doc_id)
        stored = await self.env.owner.fetchrow(
            "SELECT rank, chunk_id, document_id, version_no, excerpt "
            "FROM public.message_citations WHERE message_id=$1", row["id"]
        )
        assert tuple(stored) == (1, self.chunk_id, self.doc_id, 1, citations[0]["excerpt"])
        return trace["faqMatch"]


async def _publish(env: AskPgEnv, doc_id: int, chunk_id: int) -> int:
    admin = env.accounts["admin"].id
    faq_id = await env.owner.fetchval(
        "INSERT INTO public.faqs (question,answer,topic_id,document_id,version_no,"
        "chunk_ids,normalized_key,created_by) VALUES ($1,$2,$3,$4,1,$5,$6,$7) RETURNING id",
        QUESTION, ANSWER, env.topic_ids["学工"], doc_id, [chunk_id],
        normalize_question_key(QUESTION), admin,
    )
    await env.owner.execute(
        "UPDATE public.faqs SET status='published',enabled=true,reviewed_by=$2,"
        "reviewed_at=now(),revision=revision+1 WHERE id=$1", faq_id, admin
    )
    return faq_id


@pytest.fixture
async def faq(ask_env: AskPgEnv) -> PublishedFaq:
    doc, _, chunk = await ask_env.add_policy_chunk(title="蓝桥奖办法", content=SOURCE)
    faq_id = await _publish(ask_env, doc, chunk)
    service = ask_env.make_service(script=_default_steps(ANSWER))
    _override_ask(ask_env.app, service)
    return PublishedFaq(ask_env, service, faq_id, doc, chunk, ask_env.topic_ids["学工"])


async def test_runtime_column_privileges(faq: PublishedFaq) -> None:
    conn = await asyncpg.connect(normalize_database_url(faq.env.suite.runtime_url))
    try:
        assert await conn.fetchval("SELECT current_user") == "campusqa_app"
        assert not await conn.fetchval(
            "SELECT has_table_privilege(current_user, 'public.faqs', 'UPDATE')"
        )
        for name in ("question", "answer", "hit_count"):
            assert await conn.fetchval(
                "SELECT has_column_privilege(current_user, 'public.faqs', $1, 'UPDATE')", name
            )
        async with conn.transaction():
            assert await conn.fetchval(
                "UPDATE public.faqs SET hit_count=hit_count+1 WHERE id=$1 RETURNING hit_count",
                faq.faq_id,
            ) == 1
            for column in ("id", "created_by"):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute(
                            f"UPDATE public.faqs SET {column}={column} WHERE id=$1", faq.faq_id
                        )
    finally:
        await conn.close()


async def test_direct_sse_and_session_dedup(faq: PublishedFaq) -> None:
    first = faq.env.create_session()["id"]
    for session, count in ((first, 1), (first, 1), (faq.env.create_session()["id"], 2)):
        match = await faq.assert_direct(session)
        assert match["matchType"] == "exact"
        assert await faq.hits() == count
    assert await faq.env.owner.fetchval(
        "SELECT revision FROM public.faqs WHERE id=$1", faq.faq_id
    ) == 2


async def test_heat_savepoint_rollback_preserves_done_and_citation(
    faq: PublishedFaq, monkeypatch: pytest.MonkeyPatch
) -> None:
    increment = ask_repository.increment_faq_hit_count
    called = []

    async def fail_after_update(conn, **kwargs):
        called.append(await increment(conn, **kwargs))
        # 真实 PG 错误令子事务进入 aborted，单纯捕获异常不能恢复外层事务。
        await conn.execute("SELECT 1 / 0")

    monkeypatch.setattr(ask_repository, "increment_faq_hit_count", fail_after_update)
    await faq.assert_direct(faq.env.create_session()["id"])
    assert called == [1]
    assert await faq.hits() == 0


async def test_citation_failure_rolls_back_heat_and_done(
    faq: PublishedFaq, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail_citation(conn, **kwargs):
        await conn.execute("SELECT 1 / 0")

    monkeypatch.setattr(ask_repository, "insert_citation", fail_citation)
    sid = faq.env.create_session()["id"]
    resp = faq.env.ask(sid, QUESTION, extra_body={"topicId": str(faq.topic_id)})
    events, _ = _parse_sse_bytes(resp.content)
    assert events[-1][0] == "error"
    assert not any(name in ("done", "citation") for name, _ in events)
    row = await faq.env.owner.fetchrow(
        "SELECT status, faq_id FROM public.chat_messages WHERE session_id=$1 AND role='assistant'",
        int(sid),
    )
    assert tuple(row) == ("error", None)
    assert await faq.hits() == 0


@pytest.mark.parametrize("disconnect", [True, False])
async def test_cancel_before_finalize(faq: PublishedFaq, disconnect: bool) -> None:
    reg = await faq.service.register_turn(
        session_id=int(faq.env.create_session()["id"]),
        user_id=faq.env.accounts["jia"].id,
        data=AskRequest.model_validate({
            "clientRequestId": str(uuid4()), "content": QUESTION, "topicId": str(faq.topic_id)
        }),
    )
    stream = faq.service.stream_turn(reg, request_id="faq-cancel")
    assert b"event: stage" in await anext(stream)
    if disconnect:
        await stream.aclose()
    else:
        assert faq.service.request_cancel_turn(reg.assistant_id)
        assert not [part async for part in stream]
    row = await faq.env.owner.fetchrow(
        "SELECT status, faq_id FROM public.chat_messages WHERE id=$1", reg.assistant_id
    )
    assert tuple(row) == ("cancelled", None)
    assert await faq.hits() == 0
