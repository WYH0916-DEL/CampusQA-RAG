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

from app.modules.chat import ask_repository, repository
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
        calls_before = self.env.stream_call_count
        row, trace, events = await self.ask(session, text, **extra)
        assert row["outcome"] == "answered"
        assert row["content"] == ANSWER
        assert row["faq_id"] == self.faq_id
        assert trace["path"] == "faq_direct"
        assert trace["faqMatch"]["status"] == "hit"
        assert trace["faqMatch"]["faqId"] == str(self.faq_id)
        assert trace["llmCalled"] is False
        assert self.env.stream_call_count == calls_before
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
            for column in ("created_by",):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute(
                            f"UPDATE public.faqs SET {column}={column} WHERE id=$1", faq.faq_id
                        )
    finally:
        await conn.close()


async def test_direct_sse_and_session_dedup(faq: PublishedFaq) -> None:
    first = faq.env.create_session()["id"]
    match = await faq.assert_direct(first)
    assert match["matchType"] == "exact"
    assert await faq.hits() == 1
    # 同会话追问保护：原样复问仍走多轮 RAG，不绕过保护去直答或重复计数。
    row, trace, _ = await faq.ask(first)
    assert row["faq_id"] is None and trace["path"] != "faq_direct"
    assert trace["faqMatch"]["status"] == "skipped"
    assert await faq.hits() == 1
    # 新会话独立命中并跨会话累加。
    await faq.assert_direct(faq.env.create_session()["id"])
    assert await faq.hits() == 2
    assert await faq.env.owner.fetchval(
        "SELECT revision FROM public.faqs WHERE id=$1", faq.faq_id
    ) == 2
    # 仓储级：用 first 会话真实落库的 FAQ done 助手消息验证 m.id <> $3 自排除与同会话去重。
    sid = int(first)
    msg_id = int(await faq.env.owner.fetchval(
        "SELECT id FROM public.chat_messages "
        "WHERE session_id=$1 AND role='assistant' AND faq_id=$2",
        sid, faq.faq_id,
    ))
    runtime = await asyncpg.connect(normalize_database_url(faq.env.suite.runtime_url))
    try:
        assert await ask_repository.increment_faq_hit_count(
            runtime, faq_id=faq.faq_id, session_id=sid, current_message_id=msg_id
        ) == 3
        assert await ask_repository.increment_faq_hit_count(
            runtime, faq_id=faq.faq_id, session_id=sid, current_message_id=msg_id + 999999
        ) is None
    finally:
        await runtime.close()
    assert await faq.hits() == 3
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

@pytest.mark.parametrize("state", ["draft", "review", "disabled", "deleted", "expired", "stale"])
async def test_ineligible_faq_never_direct(faq: PublishedFaq, state: str) -> None:
    owner = faq.env.owner
    if state == "expired":
        await owner.execute(
            "UPDATE public.document_versions SET valid_to=current_date-2 WHERE document_id=$1",
            faq.doc_id,
        )
    elif state == "stale":
        await owner.execute("UPDATE public.chunks SET is_deleted=true WHERE id=$1", faq.chunk_id)
    else:
        await owner.execute(
            "UPDATE public.faqs SET status=$2,enabled=false,reviewed_by=NULL,reviewed_at=NULL,"
            "deleted_at=CASE WHEN $3 THEN now() END WHERE id=$1",
            faq.faq_id, "disabled" if state == "deleted" else state, state == "deleted",
        )
    row, trace, events = await faq.ask(faq.env.create_session()["id"])
    assert row["faq_id"] is None and trace["path"] != "faq_direct"
    assert trace["faqMatch"]["status"] in {"miss", "stale", "skipped"}
    assert any(name == "stage" and data["stage"] == "retrieve" for name, data in events)
    assert await faq.hits() == 0


async def test_document_withdrawal_invalidates_direct_answer(faq: PublishedFaq) -> None:
    sid = faq.env.create_session()["id"]
    await faq.assert_direct(sid)
    await faq.env.owner.execute(
        "UPDATE public.documents SET publish_status='disabled',revision=revision+1 WHERE id=$1",
        faq.doc_id,
    )
    assert await faq.env.owner.fetchval(
        "SELECT status FROM public.faqs WHERE id=$1", faq.faq_id
    ) == "review"
    row, trace, _ = await faq.ask(sid)
    assert row["faq_id"] is None and trace["path"] != "faq_direct"
    assert await faq.hits() == 1


async def test_ambiguous_sources_and_followups_fall_back(faq: PublishedFaq) -> None:
    sid = faq.env.create_session()["id"]
    await faq.assert_direct(sid)
    row, trace, _ = await faq.ask(sid, "那需要什么材料")
    assert row["faq_id"] is None and trace["faqMatch"]["status"] == "skipped"
    assert trace["context"]["usedTurnSeqs"]
    doc, _, chunk = await faq.env.add_policy_chunk(title="另一份蓝桥奖办法", content=SOURCE)
    await _publish(faq.env, doc, chunk)
    row, trace, _ = await faq.ask(faq.env.create_session()["id"])
    assert row["faq_id"] is None and trace["faqMatch"]["reason"] == "ambiguous_exact"
    assert await faq.hits() == 1


async def test_guard_rejects_whole_answer_before_any_token(faq: PublishedFaq) -> None:
    invalid = ANSWER + "申请费用为 100 元。[1]"
    await faq.env.owner.execute(
        "UPDATE public.faqs SET answer=$2,revision=revision+1 WHERE id=$1", faq.faq_id, invalid
    )
    row, trace, _ = await faq.ask(faq.env.create_session()["id"])
    assert row["content"] == ANSWER and row["faq_id"] is None
    assert trace["faqMatch"]["guard"] == "unsupported_number"
    assert faq.env.stream_call_count == 1
    assert await faq.hits() == 0


async def test_semantic_threshold_model_isolation_and_degradation(faq: PublishedFaq) -> None:
    class Embedding:
        model_id = MODEL
        unavailable = False
        vector = [1.0] + [0.0] * 1023

        async def embed_query(self, text: str) -> list[float]:
            if self.unavailable:
                raise TimeoutError
            return self.vector

    embedder = Embedding()
    await faq.env.owner.execute(
        "UPDATE public.faqs SET embedding=$2::text::vector,embedding_model=$3 WHERE id=$1",
        faq.faq_id, json.dumps(embedder.vector), MODEL,
    )
    paraphrase = "蓝桥奖的申请门槛"
    # 正交分量为零时余弦恰好等于配置上界 1。
    faq.service = faq.env.make_service(
        script=_default_steps(ANSWER), model_cfg_override={"faqHitThreshold": 1.0}
    )
    faq.service._embedder = embedder
    _override_ask(faq.env.app, faq.service)
    match = await faq.assert_direct(faq.env.create_session()["id"], paraphrase)
    assert match["matchType"] == "semantic" and match["score"] == 1.0
    embedder.vector = [0.0, 1.0] + [0.0] * 1022
    row, trace, _ = await faq.ask(faq.env.create_session()["id"], paraphrase)
    assert row["faq_id"] is None and trace["faqMatch"]["status"] == "miss"
    embedder.vector = [1.0] + [0.0] * 1023
    await faq.env.owner.execute(
        "UPDATE public.faqs SET embedding_model='another-space' WHERE id=$1", faq.faq_id
    )
    row, _, _ = await faq.ask(faq.env.create_session()["id"], paraphrase)
    assert row["faq_id"] is None
    embedder.unavailable = True
    row, trace, _ = await faq.ask(faq.env.create_session()["id"], paraphrase)
    assert row["faq_id"] is None and trace["faqMatch"]["status"] == "skipped"
    assert trace["faqMatch"]["reason"] == "embedding_unavailable"
    assert await faq.hits() == 1


async def test_withdrawal_during_answer_prevents_stale_finalize(
    faq: PublishedFaq, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = faq.service._match_faq_direct

    async def invalidate_before_finalize(*args, **kwargs):
        result = await original(*args, **kwargs)
        if result is not None:
            async with repository._chat_db(faq.service._settings) as conn:
                await conn.execute(
                    "UPDATE public.faqs SET status='disabled',enabled=false,revision=revision+1 "
                    "WHERE id=$1", faq.faq_id,
                )
        return result

    monkeypatch.setattr(faq.service, "_match_faq_direct", invalidate_before_finalize)
    row, trace, events = await faq.ask(faq.env.create_session()["id"])
    assert row["faq_id"] is None and trace["faqMatch"]["status"] == "stale"
    assert trace["path"] != "faq_direct"
    assert any(name == "stage" and data["stage"] == "retrieve" for name, data in events)
    assert await faq.hits() == 0


async def test_tc38_audience_and_version_change_block_faq_direct(faq: PublishedFaq) -> None:
    from datetime import date

    from app.modules.chat import faq_matcher
    from app.rag.turn.contracts import SemanticFrame

    await faq.env.owner.execute(
        "UPDATE public.document_versions SET audiences=$2 WHERE document_id=$1",
        faq.doc_id, ["undergraduate"],
    )
    vec = [1.0] + [0.0] * 1023
    await faq.env.owner.execute(
        "UPDATE public.faqs SET embedding=$2::text::vector,embedding_model=$3 WHERE id=$1",
        faq.faq_id, json.dumps(vec), MODEL,
    )

    class _Emb:
        model_id = MODEL

        async def embed_query(self, text: str) -> list[float]:
            return vec

    settings = faq.service._settings
    db = lambda: repository._chat_db(settings, isolation="repeatable read", readonly=False)  # noqa: E731

    ug_frame = SemanticFrame(topic_id=faq.topic_id, audience="undergraduate")
    grad_frame = SemanticFrame(topic_id=faq.topic_id, audience="graduate")

    grad_exact_trace: dict = {}
    grad_exact = await faq_matcher.find_faq_match(
        db, question=QUESTION, topic_id=faq.topic_id, frame=grad_frame, today=date.today(),
        threshold=0.5, embedder=_Emb(), trace=grad_exact_trace, active_model_id=None,
    )
    assert grad_exact is None and grad_exact_trace["exact"] == "policy_filtered"

    ug_trace: dict = {}
    ug_hit = await faq_matcher.find_faq_match(
        db, question=QUESTION, topic_id=faq.topic_id, frame=ug_frame, today=date.today(),
        threshold=0.5, embedder=_Emb(), trace=ug_trace, active_model_id=None,
    )
    assert ug_hit is not None and ug_hit.faq_id == faq.faq_id

    grad_sem_trace: dict = {}
    grad_sem = await faq_matcher.find_faq_match(
        db, question="研究生换种说法咨询缓考申请", topic_id=faq.topic_id, frame=grad_frame,
        today=date.today(), threshold=0.5, embedder=_Emb(), trace=grad_sem_trace,
        active_model_id=None,
    )
    assert grad_sem is None and grad_sem_trace["semantic"] == "policy_filtered"

    async with repository._chat_db(settings, isolation="repeatable read", readonly=False) as conn:
        assert not await faq_matcher.is_current(conn, ug_hit, grad_frame, date.today())
        assert await faq_matcher.is_current(conn, ug_hit, ug_frame, date.today())

    # 换版（新增 v2 发布版本行并前移 current_version）后旧 FAQ 不再命中
    await faq.env.owner.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, status, stage,
            progress, chunk_count, audiences, grades, campuses, policy_no, published_at
        )
        SELECT document_id, 2, 'upload', created_by, title, dept_id, topic_id,
               file_name, file_type, file_size, file_hash, storage_path, 'ready', 'ready',
               100, chunk_count, audiences, grades, campuses, policy_no, now()
        FROM public.document_versions WHERE document_id=$1 AND version_no=1
        """,
        faq.doc_id,
    )
    await faq.env.owner.execute(
        "UPDATE public.documents SET current_version=$2 WHERE id=$1", faq.doc_id, 2
    )
    after_version_trace: dict = {}
    after_version = await faq_matcher.find_faq_match(
        db, question=QUESTION, topic_id=faq.topic_id, frame=ug_frame, today=date.today(),
        threshold=0.5, embedder=_Emb(), trace=after_version_trace, active_model_id=None,
    )
    assert after_version is None
