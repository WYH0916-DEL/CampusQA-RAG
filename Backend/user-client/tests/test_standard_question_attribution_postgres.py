"""FR-U05：API-010 标准问归因写入与 API-012 热榜链路隔离真库验收。"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import asyncpg
from campusqa_platform.questions import normalize_question_key
from test_chat_ask_postgres import (
    API,
    AskPgEnv,
    _default_steps,
    _override_ask,
    _parse_sse_bytes,
)
from test_chat_ask_postgres import ask_env as ask_env

from app.modules.questions.repository import PostgresQuestionsRepository


async def _add_standard_question(
    env: AskPgEnv,
    *,
    question: str,
    topic_id: int,
    enabled: bool = True,
    sort_order: int = 0,
) -> int:
    question_id = int(
        await env.owner.fetchval(
            "INSERT INTO public.standard_questions"
            "(topic_id,question,normalized_key,enabled,sort_order,reviewed_by) "
            "VALUES($1,$2,$3,$4,$5,$6) RETURNING id",
            topic_id,
            question,
            normalize_question_key(question),
            enabled,
            sort_order,
            env.accounts["admin"].id if enabled else None,
        )
    )
    env.owned_question_ids.append(question_id)
    return question_id


def _ask_done(
    env: AskPgEnv,
    session_id: str,
    content: str,
    *,
    who: str = "jia",
    client_request_id: str | None = None,
    extra_body: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    request_id = client_request_id or str(uuid4())
    response = env.ask(
        session_id,
        content,
        who=who,
        client_request_id=request_id,
        extra_body=extra_body,
    )
    assert response.status_code == 200, response.text
    events, _ = _parse_sse_bytes(response.content)
    assert not any(name == "error" for name, _ in events)
    done_events = [data for name, data in events if name == "done"]
    assert len(done_events) == 1
    return request_id, done_events[0]


async def _user_row(
    env: AskPgEnv, session_id: str, request_id: str
) -> asyncpg.Record:
    row = await env.owner.fetchrow(
        "SELECT content, standard_question_id, topic_id FROM public.chat_messages "
        "WHERE session_id=$1 AND role='user' AND client_request_id=$2",
        int(session_id),
        request_id,
    )
    assert row is not None
    return row


async def test_api010_attribution_feeds_api012_and_soft_delete_real_pg(
    ask_env: AskPgEnv,
) -> None:
    reviewed_question = "国家励志奖学金申请条件是什么？"
    topic_id = ask_env.topic_ids["学工"]
    question_id = await _add_standard_question(
        ask_env, question=reviewed_question, topic_id=topic_id
    )
    await ask_env.add_policy_chunk(
        title="国家励志奖学金办法",
        content="国家励志奖学金申请条件为绩点不低于 3.0。",
        topic_name="学工",
    )

    answered_session = ask_env.create_session()
    answered_request_id = str(uuid4())
    _override_ask(
        ask_env.app,
        ask_env.make_service(
            script=_default_steps("国家励志奖学金申请条件为绩点不低于 3.0。[1]"),
            similarity_threshold=0.0,
        ),
    )
    answered_request_id, answered_done = _ask_done(
        ask_env,
        answered_session["id"],
        "国家励志奖学金申请条件是什么？",
        client_request_id=answered_request_id,
    )
    assert answered_done["outcome"] == "answered"

    partial_session = ask_env.create_session()
    _override_ask(
        ask_env.app,
        ask_env.make_service(
            script=_default_steps(
                "国家励志奖学金申请条件为绩点不低于 3.0。[1]"
                "另外条件是不高于 3.0 才行。[1]"
            ),
            similarity_threshold=0.0,
        ),
    )
    partial_request_id, partial_done = _ask_done(
        ask_env,
        partial_session["id"],
        "国家励志奖学金申请条件是什么！",
    )
    assert partial_done["outcome"] == "partial"

    answered_user = await _user_row(
        ask_env, answered_session["id"], answered_request_id
    )
    partial_user = await _user_row(ask_env, partial_session["id"], partial_request_id)
    assert answered_user["content"] == "国家励志奖学金申请条件是什么？"
    assert partial_user["content"] == "国家励志奖学金申请条件是什么！"
    assert answered_user["standard_question_id"] == question_id
    assert partial_user["standard_question_id"] == question_id

    hot_response = ask_env.client.get(
        f"{API}/questions/hot", headers=ask_env.headers("jia")
    )
    assert hot_response.status_code == 200, hot_response.text
    hot_items = hot_response.json()["items"]
    ours = [item for item in hot_items if item["id"] == str(question_id)]
    assert ours == [
        {
            "id": str(question_id),
            "question": reviewed_question,
            "topicId": str(topic_id),
            "source": "hot",
        }
    ]
    assert "国家励志奖学金申请条件是什么！" not in {
        item["question"] for item in hot_items
    }

    repository = PostgresQuestionsRepository(ask_env.suite.runtime_url)
    rows = await repository.list_hot_candidates(limit=10000)
    by_id = {row.id: row for row in rows}
    assert by_id[question_id].match_count == 2

    duplicate = ask_env.ask(
        answered_session["id"],
        "国家励志奖学金申请条件是什么？",
        client_request_id=answered_request_id,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "DUPLICATE_REQUEST"
    rows_after_duplicate = await repository.list_hot_candidates(limit=10000)
    assert {
        row.id: row.match_count for row in rows_after_duplicate
    }[question_id] == 2
    assert (
        await ask_env.owner.fetchval(
            "SELECT count(*) FROM public.chat_messages "
            "WHERE session_id=$1 AND role='user' AND client_request_id=$2",
            int(answered_session["id"]),
            answered_request_id,
        )
    ) == 1

    current_revision = await ask_env.owner.fetchval(
        "SELECT revision FROM public.chat_sessions WHERE id=$1",
        int(partial_session["id"]),
    )
    deleted = ask_env.client.delete(
        f"{API}/chat/sessions/{partial_session['id']}",
        headers=ask_env.headers(
            "jia", **{"If-Match": str(current_revision)}
        ),
    )
    assert deleted.status_code == 204, deleted.text
    rows_after_delete = await repository.list_hot_candidates(limit=10000)
    assert {
        row.id: row.match_count for row in rows_after_delete
    }[question_id] == 1


async def test_attribution_nulls_for_missing_disabled_and_punctuation_real_pg(
    ask_env: AskPgEnv,
) -> None:
    disabled_topic = int(
        await ask_env.owner.fetchval(
            "INSERT INTO public.topics(name,sort_order,enabled) "
            "VALUES($1,995,false) RETURNING id",
            f"停用归因主题_{uuid4().hex[:8]}",
        )
    )
    ask_env.owned_topic_ids.append(disabled_topic)
    await _add_standard_question(
        ask_env,
        question="停用主题下的唯一标准问题是什么？",
        topic_id=disabled_topic,
    )
    await _add_standard_question(
        ask_env,
        question="停用标准问唯一测试问题是什么？",
        topic_id=ask_env.topic_ids["学工"],
        enabled=False,
    )
    _override_ask(ask_env.app, ask_env.make_service())

    for content in (
        "未命中标准问的唯一学籍异动问题",
        "停用标准问唯一测试问题是什么？",
        "停用主题下的唯一标准问题是什么？",
        "！？。",
    ):
        session = ask_env.create_session()
        request_id, _ = _ask_done(ask_env, session["id"], content)
        user = await _user_row(ask_env, session["id"], request_id)
        assert user["content"] == content
        assert user["standard_question_id"] is None


async def test_clarify_attribution_not_counted_and_followup_not_inherited_real_pg(
    ask_env: AskPgEnv,
) -> None:
    await ask_env.add_policy_chunk(
        title="甲规奖学金",
        content="本科生申请蓝桥奖门槛为绩点 3.0。",
        audiences=("undergraduate",),
        topic_name="学工",
    )
    await ask_env.add_policy_chunk(
        title="乙规奖学金",
        content="研究生申请蓝桥奖门槛为绩点 3.5。",
        audiences=("graduate",),
        topic_name="学工",
    )
    question_id = await _add_standard_question(
        ask_env,
        question="蓝桥奖申请条件是什么？",
        topic_id=ask_env.topic_ids["学工"],
    )
    _override_ask(ask_env.app, ask_env.make_service())
    session = ask_env.create_session(who="unset_user")
    clarify_request_id, clarify_done = _ask_done(
        ask_env,
        session["id"],
        "蓝桥奖申请条件是什么",
        who="unset_user",
    )
    assert clarify_done["outcome"] == "clarify"
    clarify_user = await _user_row(
        ask_env, session["id"], clarify_request_id
    )
    assert clarify_user["standard_question_id"] == question_id

    repository = PostgresQuestionsRepository(ask_env.suite.runtime_url)
    rows = await repository.list_hot_candidates(limit=10000)
    assert {row.id: row.match_count for row in rows}[question_id] == 0

    _override_ask(
        ask_env.app,
        ask_env.make_service(
            script=_default_steps("本科生申请蓝桥奖门槛为绩点 3.0。[1]"),
            similarity_threshold=0.0,
        ),
    )
    followup_request_id, followup_done = _ask_done(
        ask_env,
        session["id"],
        "本科生",
        who="unset_user",
        extra_body={"clarifiesMessageId": str(clarify_done["messageId"])},
    )
    assert followup_done["outcome"] in {"answered", "partial"}
    followup_user = await _user_row(
        ask_env, session["id"], followup_request_id
    )
    assert followup_user["standard_question_id"] is None
    rows_after = await repository.list_hot_candidates(limit=10000)
    assert {row.id: row.match_count for row in rows_after}[question_id] == 0


async def test_faq_direct_does_not_borrow_faq_standard_question_real_pg(
    ask_env: AskPgEnv,
) -> None:
    faq_question = "蓝桥奖申请条件是什么"
    topic_id = ask_env.topic_ids["学工"]
    question_id = await _add_standard_question(
        ask_env,
        question="国家励志奖学金如何申请？",
        topic_id=topic_id,
    )
    doc_id, _, chunk_id = await ask_env.add_policy_chunk(
        title="蓝桥奖办法",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
        topic_name="学工",
    )
    admin_id = ask_env.accounts["admin"].id
    faq_id = int(
        await ask_env.owner.fetchval(
            "INSERT INTO public.faqs (question,answer,topic_id,standard_question_id,"
            "document_id,version_no,chunk_ids,normalized_key,created_by) "
            "VALUES ($1,$2,$3,$4,$5,1,$6,$7,$8) RETURNING id",
            faq_question,
            "蓝桥奖申请条件为绩点不低于 3.0。[1]",
            topic_id,
            question_id,
            doc_id,
            [chunk_id],
            normalize_question_key(faq_question),
            admin_id,
        )
    )
    await ask_env.owner.execute(
        "UPDATE public.faqs SET status='published',enabled=true,reviewed_by=$2,"
        "reviewed_at=now(),revision=revision+1 WHERE id=$1",
        faq_id,
        admin_id,
    )
    _override_ask(ask_env.app, ask_env.make_service())
    session = ask_env.create_session()
    request_id, done = _ask_done(
        ask_env,
        session["id"],
        faq_question,
        extra_body={"topicId": str(topic_id)},
    )
    assert done["outcome"] == "answered"
    user = await _user_row(ask_env, session["id"], request_id)
    assert user["standard_question_id"] is None
    assistant = await ask_env.owner.fetchrow(
        "SELECT faq_id, trace FROM public.chat_messages "
        "WHERE session_id=$1 AND role='assistant'",
        int(session["id"]),
    )
    assert assistant is not None and assistant["faq_id"] == faq_id
    assert await ask_env.owner.fetchval(
        "SELECT hit_count FROM public.faqs WHERE id=$1", faq_id
    ) == 1
    repository = PostgresQuestionsRepository(ask_env.suite.runtime_url)
    rows = await repository.list_hot_candidates(limit=10000)
    assert {row.id: row.match_count for row in rows}[question_id] == 0
