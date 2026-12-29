"""FR-U05（热榜/推荐 AC-U05-01～04）隔离真库验收测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url

from app.modules.questions.repository import PostgresQuestionsRepository
from app.modules.questions.service import QuestionsService


async def _insert_turn(
    owner: asyncpg.Connection,
    *,
    session_id: int,
    seq_no: int,
    standard_question_id: int | None,
    topic_id: int | None,
    content: str,
    outcome: str = "answered",
) -> None:
    async with owner.transaction():
        user_message_id = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages(session_id,role,seq_no,client_request_id,"
                "content,status,standard_question_id,topic_id) "
                "VALUES($1,'user',$2,$3,$4,'done',$5,$6) RETURNING id",
                session_id,
                seq_no,
                f"fr-u05-{uuid4().hex}",
                content,
                standard_question_id,
                topic_id,
            )
        )
        assistant_message_id = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages(session_id,role,seq_no,reply_to,content,"
                "status,outcome,finished_at) "
                "VALUES($1,'assistant',$2,$3,'合成回答','done',$4,now()) RETURNING id",
                session_id,
                seq_no + 1,
                user_message_id,
                outcome,
            )
        )
        if outcome in {"answered", "partial"}:
            await owner.execute(
                "INSERT INTO public.message_citations(message_id,document_id,version_no,"
                "doc_title,excerpt,rank) VALUES($1,1,1,'FR-U05合成文档','合成摘录',1)",
                assistant_message_id,
            )


@pytest.fixture
async def questions_fr_env(
    migrated_user_database: TestDatabaseSuite,
) -> AsyncIterator[dict[str, Any]]:
    owner = await asyncpg.connect(
        normalize_database_url(migrated_user_database.migration_url), timeout=10
    )
    runtime = await asyncpg.connect(
        normalize_database_url(migrated_user_database.runtime_url), timeout=10
    )
    assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
    suffix = uuid4().hex[:8]
    ctx: dict[str, Any] = {"owner": owner, "runtime": runtime, "user_ids": []}
    try:
        async with owner.transaction():
            admin_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','admin','推荐验收管理员') RETURNING id",
                    f"fr_u05_admin_{suffix}",
                )
            )
            user_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','user','推荐验收用户') RETURNING id",
                    f"fr_u05_user_{suffix}",
                )
            )
            cold_user_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','user','推荐冷启动用户') RETURNING id",
                    f"fr_u05_cold_{suffix}",
                )
            )
            ctx["user_ids"] = [admin_id, user_id, cold_user_id]
            topic_a = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,991,true) RETURNING id",
                    f"FR推荐主题甲_{suffix}",
                )
            )
            topic_b = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,992,true) RETURNING id",
                    f"FR推荐主题乙_{suffix}",
                )
            )
            topic_off = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,993,false) RETURNING id",
                    f"FR停用推荐主题_{suffix}",
                )
            )
            ctx["topic_ids"] = [topic_a, topic_b, topic_off]

            async def add_question(
                topic_id: int, question: str, *, enabled: bool, sort_order: int
            ) -> int:
                return int(
                    await owner.fetchval(
                        "INSERT INTO public.standard_questions(topic_id,question,normalized_key,"
                        "enabled,sort_order,reviewed_by) VALUES($1,$2,$3,$4,$5,$6) RETURNING id",
                        topic_id,
                        question,
                        f"fr-u05-key-{uuid4().hex}",
                        enabled,
                        sort_order,
                        admin_id if enabled else None,
                    )
                )

            q_award = await add_question(
                topic_a, "国家励志奖学金如何申请？", enabled=True, sort_order=1
            )
            q_library = await add_question(
                topic_a, "图书馆开放时间是什么时候？", enabled=True, sort_order=2
            )
            q_repair = await add_question(
                topic_b, "宿舍报修流程是什么？", enabled=True, sort_order=0
            )
            q_disabled = await add_question(
                topic_a, "未审核不应展示的问题", enabled=False, sort_order=0
            )
            q_topic_off = await add_question(
                topic_off, "停用主题下不应展示的问题", enabled=True, sort_order=0
            )
            ctx["question_ids"] = [
                q_award,
                q_library,
                q_repair,
                q_disabled,
                q_topic_off,
            ]
            ctx.update(
                user_id=user_id,
                cold_user_id=cold_user_id,
                topic_a=topic_a,
                topic_b=topic_b,
                q_award=q_award,
                q_library=q_library,
                q_repair=q_repair,
                q_disabled=q_disabled,
                q_topic_off=q_topic_off,
            )
            repo = PostgresQuestionsRepository(migrated_user_database.runtime_url)
            ctx["repo"] = repo
            ctx["service"] = QuestionsService(repo)
        yield ctx
    finally:
        try:
            async with owner.transaction():
                user_ids = ctx.get("user_ids", [])
                question_ids = ctx.get("question_ids", [])
                topic_ids = ctx.get("topic_ids", [])
                if user_ids:
                    await owner.execute(
                        "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                if question_ids:
                    await owner.execute(
                        "DELETE FROM public.standard_questions WHERE id = ANY($1::bigint[])",
                        question_ids,
                    )
                if topic_ids:
                    await owner.execute(
                        "DELETE FROM public.topics WHERE id = ANY($1::bigint[])",
                        topic_ids,
                    )
                if user_ids:
                    await owner.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                        user_ids,
                    )
        finally:
            await runtime.close()
            await owner.close()


async def test_fr_u05_ac01_cold_start_and_ac02_private_text_not_exposed(
    questions_fr_env: dict[str, Any],
) -> None:
    service: QuestionsService = questions_fr_env["service"]
    repo: PostgresQuestionsRepository = questions_fr_env["repo"]
    owner: asyncpg.Connection = questions_fr_env["owner"]
    target_ids = {
        str(questions_fr_env[key])
        for key in ("q_award", "q_library", "q_repair")
    }

    cold = await service.recommended(
        user_id=questions_fr_env["cold_user_id"], topic_id=None
    )
    cold_items = [item for item in cold.items if item.id in target_ids]
    assert [item.id for item in cold_items] == [
        str(questions_fr_env["q_repair"]),
        str(questions_fr_env["q_award"]),
        str(questions_fr_env["q_library"]),
    ]
    assert [item.source for item in cold_items] == ["preset", "preset", "preset"]
    assert all(item.question for item in cold_items)
    assert str(questions_fr_env["q_disabled"]) not in {item.id for item in cold.items}
    assert str(questions_fr_env["q_topic_off"]) not in {item.id for item in cold.items}

    phone_session = int(
        await owner.fetchval(
            "INSERT INTO public.chat_sessions(user_id,title) "
            "VALUES($1,'手机号隐私探针') RETURNING id",
            questions_fr_env["user_id"],
        )
    )
    questions_fr_env.setdefault("session_ids", []).append(phone_session)
    await _insert_turn(
        owner,
        session_id=phone_session,
        seq_no=1,
        standard_question_id=None,
        topic_id=None,
        content="我的手机号13800138000，请帮我查个人成绩",
        outcome="refused",
    )
    hot = await service.hot()
    recommended = await service.recommended(
        user_id=questions_fr_env["user_id"], topic_id=None
    )
    all_items = [*hot.items, *recommended.items]
    assert all("13800138000" not in item.question for item in all_items)
    hot_rows = await repo.list_hot_candidates(limit=10)
    by_id = {row.id: row for row in hot_rows}
    for key in ("q_award", "q_library", "q_repair"):
        assert by_id[questions_fr_env[key]].match_count == 0


async def test_fr_u05_ac03_merge_counts_and_ac04_delete_only_its_contribution(
    questions_fr_env: dict[str, Any],
) -> None:
    service: QuestionsService = questions_fr_env["service"]
    repo: PostgresQuestionsRepository = questions_fr_env["repo"]
    owner: asyncpg.Connection = questions_fr_env["owner"]
    runtime: asyncpg.Connection = questions_fr_env["runtime"]
    user_id = questions_fr_env["user_id"]
    q_award = questions_fr_env["q_award"]
    q_library = questions_fr_env["q_library"]
    q_repair = questions_fr_env["q_repair"]
    session_valid = int(
        await owner.fetchval(
            "INSERT INTO public.chat_sessions(user_id,title) "
            "VALUES($1,'保留会话') RETURNING id",
            user_id,
        )
    )
    session_deleted = int(
        await owner.fetchval(
            "INSERT INTO public.chat_sessions(user_id,title) "
            "VALUES($1,'待软删会话') RETURNING id",
            user_id,
        )
    )
    questions_fr_env.setdefault("session_ids", []).extend(
        [session_valid, session_deleted]
    )
    await _insert_turn(
        owner,
        session_id=session_valid,
        seq_no=1,
        standard_question_id=q_award,
        topic_id=questions_fr_env["topic_a"],
        content="国家励志奖学金如何申请？",
        outcome="answered",
    )
    await _insert_turn(
        owner,
        session_id=session_valid,
        seq_no=3,
        standard_question_id=q_award,
        topic_id=questions_fr_env["topic_a"],
        content="国家励志奖学金如何申请？",
        outcome="partial",
    )
    await _insert_turn(
        owner,
        session_id=session_valid,
        seq_no=5,
        standard_question_id=q_library,
        topic_id=questions_fr_env["topic_a"],
        content="图书馆开放时间是什么时候？",
        outcome="answered",
    )
    await _insert_turn(
        owner,
        session_id=session_deleted,
        seq_no=1,
        standard_question_id=q_award,
        topic_id=questions_fr_env["topic_a"],
        content="国家励志奖学金如何申请？",
        outcome="answered",
    )
    await _insert_turn(
        owner,
        session_id=session_deleted,
        seq_no=3,
        standard_question_id=q_award,
        topic_id=questions_fr_env["topic_a"],
        content="国家励志奖学金如何申请？",
        outcome="answered",
    )
    before_rows = await repo.list_hot_candidates(limit=10)
    before = {row.id: row.match_count for row in before_rows}
    assert before[q_award] == 4
    assert before[q_library] == 1
    assert before[q_repair] == 0
    hot = await service.hot()
    hot_ours = [
        (item.id, item.source)
        for item in hot.items
        if item.id in {str(q_award), str(q_library), str(q_repair)}
    ]
    assert hot_ours == [
        (str(q_award), "hot"),
        (str(q_library), "hot"),
        (str(q_repair), "preset"),
    ]
    recommended = await service.recommended(user_id=user_id, topic_id=None)
    rec_ours = [
        (item.id, item.source)
        for item in recommended.items
        if item.id in {str(q_award), str(q_library), str(q_repair)}
    ]
    assert rec_ours == [
        (str(q_award), "topic"),
        (str(q_library), "topic"),
        (str(q_repair), "preset"),
    ]

    deleted = await runtime.fetchrow(
        "UPDATE public.chat_sessions SET is_deleted=true, deleted_at=now(), "
        "revision=revision+1 WHERE id=$1 RETURNING is_deleted, deleted_at",
        session_deleted,
    )
    assert deleted is not None and deleted["is_deleted"] is True
    assert deleted["deleted_at"] is not None
    after_rows = await repo.list_hot_candidates(limit=10)
    after = {row.id: row.match_count for row in after_rows}
    assert after[q_award] == 2
    assert after[q_library] == 1
    assert after[q_repair] == 0
    recommended_after = await service.recommended(user_id=user_id, topic_id=None)
    rec_after = [
        (item.id, item.source)
        for item in recommended_after.items
        if item.id in {str(q_award), str(q_library), str(q_repair)}
    ]
    assert rec_after == [
        (str(q_award), "topic"),
        (str(q_library), "topic"),
        (str(q_repair), "preset"),
    ]
