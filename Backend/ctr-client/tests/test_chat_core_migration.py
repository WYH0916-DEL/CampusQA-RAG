"""0004_chat_core 在隔离 PostgreSQL 16 测试库上的结构、权限、并发与状态机契约测试。"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from campusqa_shared.db import ChatMessage, ChatSession, MessageCitation
from conftest import run_alembic
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

_MODELS = (ChatSession, ChatMessage, MessageCitation)
_PRUNE_SQL_PATH = (
    Path(__file__).resolve().parents[2] / "platform" / "deploy" / "prune-chat-messages.sql"
)

_INSERT_USER_MSG = (
    "INSERT INTO public.chat_messages "
    "(session_id, role, seq_no, client_request_id, content, status) "
    "VALUES ($1, 'user', $2, $3, $4, 'done') RETURNING id"
)
_INSERT_STREAM_MSG = (
    "INSERT INTO public.chat_messages "
    "(session_id, role, seq_no, reply_to, status) "
    "VALUES ($1, 'assistant', $2, $3, 'streaming') RETURNING id"
)
_INSERT_CITATION = (
    "INSERT INTO public.message_citations "
    "(message_id, chunk_id, document_id, version_no, doc_title, section_title, "
    "page_no, page_end, excerpt, rank, score) "
    "VALUES ($1, $2, $3, 1, '借阅管理办法', '第三条', 1, 1, $4, $5, $6) RETURNING id"
)


async def _expect_pg_error(
    conn: asyncpg.Connection,
    exc_type: type[asyncpg.PostgresError],
    sql: str,
    *args: object,
) -> None:
    with pytest.raises(exc_type):
        async with conn.transaction():
            await conn.execute(sql, *args)


@pytest.fixture
async def chat_db() -> AsyncIterator[tuple[asyncpg.Connection, asyncpg.Connection, int, int]]:
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    suite = load_test_database_suite("migration")
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")

    owner, _ = await connect_test_database("migration", role="migration")
    runtime, _ = await connect_test_database("migration", role="runtime")
    user_ids: list[int] = []
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        for suffix in ("a", "b"):
            uid = await owner.fetchval(
                "INSERT INTO public.users (username, password_hash, nickname) "
                "VALUES ($1, 'chat-fixture-hash', '夹具用户') RETURNING id",
                f"chat-test-{uuid4().hex[:12]}-{suffix}",
            )
            user_ids.append(uid)
        yield owner, runtime, user_ids[0], user_ids[1]
    finally:
        for uid in user_ids:
            await owner.execute("DELETE FROM public.chat_sessions WHERE user_id = $1", uid)
            await owner.execute("DELETE FROM public.users WHERE id = $1", uid)
        await runtime.close()
        await owner.close()


async def _new_session(runtime: asyncpg.Connection, user_id: int, title: str = "新会话") -> int:
    return await runtime.fetchval(
        "INSERT INTO public.chat_sessions (user_id, title) VALUES ($1, $2) RETURNING id",
        user_id,
        title,
    )


async def _done_assistant(
    runtime: asyncpg.Connection,
    session_id: int,
    seq_no: int,
    reply_to: int,
    outcome: str,
    content: str,
) -> int:
    return await runtime.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, reply_to, status, outcome, content, finished_at) "
        "VALUES ($1, 'assistant', $2, $3, 'done', $4, $5, now()) RETURNING id",
        session_id,
        seq_no,
        reply_to,
        outcome,
        content,
    )


async def test_schema_indexes_triggers_and_orm_alignment(chat_db) -> None:
    owner, _, _, _ = chat_db
    version = await owner.fetchval("SELECT version_num FROM public.alembic_version")
    # 单链依次为 0005_documents、0006_feedbacks_quality、0007_favorites、
    # 0008_knowledge_gaps、0009_standard_questions、0010_notifications、
    # 0011_rag_configs、0012_experiment_tables、0013_embedding_space_switch、0014_faqs、
    # 0015_kb_domain_admission、0016_faq_hit_count_grant、0017_faq_embedding_model、
    # 0018_doc_page_report、0019_doc_page_confirm。
    assert version == "0020_experiment_custom_arms"

    for model in _MODELS:
        table = model.__table__
        expected_constraints = {
            c.name
            for c in table.constraints
            if isinstance(c, (CheckConstraint, UniqueConstraint, ForeignKeyConstraint))
            and c.name is not None
        }
        if table.name == "message_citations":
            # PR #11 交接的跨模块外键由后续 0005_documents 在 chunks 建表后补建。
            expected_constraints.add("fk_message_citations_chunk_id")
        if table.name == "chat_messages":
            # 标准问表由 0009_standard_questions 建立后补建跨模块外键。
            expected_constraints.add("fk_chat_messages_standard_question_id")
        db_constraints = {
            r["conname"]
            for r in await owner.fetch(
                "SELECT conname FROM pg_catalog.pg_constraint "
                "WHERE conrelid = $1::regclass AND contype IN ('c', 'f', 'u')",
                f"public.{table.name}",
            )
        }
        assert db_constraints == expected_constraints, table.name

        expected_indexes = (
            {i.name for i in table.indexes}
            | {c.name for c in table.constraints if isinstance(c, UniqueConstraint)}
            | {f"{table.name}_pkey"}
        )
        db_indexes = {
            r["indexname"]
            for r in await owner.fetch(
                "SELECT indexname FROM pg_catalog.pg_indexes "
                "WHERE schemaname = 'public' AND tablename = $1",
                table.name,
            )
        }
        assert db_indexes == expected_indexes, table.name

    indexes = {
        r["indexname"]: r["indexdef"]
        for r in await owner.fetch(
            "SELECT indexname, indexdef FROM pg_catalog.pg_indexes "
            "WHERE schemaname = 'public' AND tablename = 'chat_messages'"
        )
    }
    idx1 = indexes["uq_chat_messages_user_client_request"]
    assert "WHERE" in idx1 and "role = 'user'" in idx1
    idx2 = indexes["uq_chat_messages_session_streaming"]
    assert "WHERE" in idx2 and "status = 'streaming'" in idx2

    triggers = await owner.fetch(
        "SELECT tgname, tgdeferrable, tginitdeferred FROM pg_catalog.pg_trigger "
        "WHERE tgrelid = 'public.chat_messages'::regclass AND NOT tgisinternal"
    )
    trigger_map = {r["tgname"]: r for r in triggers}
    assert trigger_map["trg_chat_messages_validate_links"]["tgdeferrable"]
    assert trigger_map["trg_chat_messages_validate_links"]["tginitdeferred"]
    assert trigger_map["trg_chat_messages_citation_consistency"]["tginitdeferred"]

    deferred_fk = await owner.fetchrow(
        "SELECT condeferrable, condeferred, confdeltype FROM pg_catalog.pg_constraint "
        "WHERE conname = 'fk_chat_messages_reply_to_same_session'"
    )
    assert deferred_fk["condeferrable"] and deferred_fk["condeferred"]
    assert deferred_fk["confdeltype"] in ("c", b"c")


async def test_runtime_role_least_privilege_matrix(chat_db) -> None:
    _, runtime, uid_a, uid_b = chat_db
    sid = await _new_session(runtime, uid_a)
    assert await runtime.fetchval(_INSERT_USER_MSG, sid, 1, str(uuid4()), "借书流程？") > 0

    for sql in (
        "DELETE FROM public.chat_sessions",
        "DELETE FROM public.chat_messages WHERE false",
        "DELETE FROM public.message_citations WHERE false",
        "TRUNCATE public.chat_sessions",
        f"UPDATE public.chat_sessions SET user_id = {uid_b}",
        "UPDATE public.chat_messages SET client_request_id = 'spoof'",
        "UPDATE public.chat_messages SET clarifies_message_id = NULL",
        "UPDATE public.chat_messages SET as_of = CURRENT_DATE",
        "UPDATE public.message_citations SET excerpt = '篡改'",
        "UPDATE public.chat_sessions SET created_at = now()",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute(sql)


async def test_uniqueness_pairing_state_machine_and_clarify_rules(chat_db) -> None:
    owner, runtime, uid_a, uid_b = chat_db
    sid_a = await _new_session(runtime, uid_a)
    sid_b = await _new_session(runtime, uid_b)

    key_a = "key-session-a-1"
    user1 = await runtime.fetchval(_INSERT_USER_MSG, sid_a, 1, key_a, "问题一")
    await runtime.execute(_INSERT_STREAM_MSG, sid_a, 2, user1)
    # 同会话同键拒绝；不同会话同键允许（唯一范围是 session_id + client_request_id）
    await _expect_pg_error(
        runtime,
        asyncpg.UniqueViolationError,
        _INSERT_USER_MSG,
        sid_a,
        3,
        key_a,
        "同键重发",
    )
    same_key_other_session = await runtime.fetchval(
        _INSERT_USER_MSG, sid_b, 1, key_a, "另一会话同键"
    )
    assert same_key_other_session > 0

    # 不同 client_request_id 但同会话已有 streaming：第二个 streaming 唯一索引拒绝
    await runtime.execute(_INSERT_STREAM_MSG, sid_b, 2, same_key_other_session)
    user_b_second = await runtime.fetchval(_INSERT_USER_MSG, sid_b, 3, str(uuid4()), "另一轮")
    await _expect_pg_error(
        runtime, asyncpg.UniqueViolationError, _INSERT_STREAM_MSG, sid_b, 4, user_b_second
    )

    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status) "
        "VALUES ($1, 'user', 9, $2, 'x', 'streaming')",
        sid_b,
        str(uuid4()),
    )
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, reply_to, content, status) "
        "VALUES ($1, 'assistant', 9, $2, $3, 'x', 'streaming')",
        sid_b,
        str(uuid4()),
        user_b_second,
    )

    # 跨会话 reply_to 拒绝；reply_to 指向助手行拒绝
    user_b_third = await runtime.fetchval(_INSERT_USER_MSG, sid_b, 5, str(uuid4()), "B的新提问")
    await _expect_pg_error(
        runtime,
        asyncpg.IntegrityConstraintViolationError,
        "INSERT INTO public.chat_messages (session_id, role, seq_no, reply_to, status) "
        "VALUES ($1, 'assistant', 6, $2, 'streaming')",
        sid_a,
        user_b_third,
    )
    assistant_b = await _done_assistant(runtime, sid_b, 6, user_b_third, "clarify", "请问哪一类？")
    await _expect_pg_error(
        runtime,
        asyncpg.IntegrityConstraintViolationError,
        "INSERT INTO public.chat_messages (session_id, role, seq_no, reply_to, status) "
        "VALUES ($1, 'assistant', 7, $2, 'streaming')",
        sid_b,
        assistant_b,
    )

    # clarifies_message_id 归属与目标校验、未来 as_of 拒绝
    valid_follow = await runtime.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, clarifies_message_id) "
        "VALUES ($1, 'user', 8, $2, '校级奖学金', 'done', $3) RETURNING id",
        sid_b,
        str(uuid4()),
        assistant_b,
    )
    assert valid_follow > 0
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, clarifies_message_id) "
        "VALUES ($1, 'user', 9, $2, '跨会话澄清', 'done', $3)",
        sid_a,
        str(uuid4()),
        assistant_b,
    )
    user_q = await runtime.fetchval(_INSERT_USER_MSG, sid_b, 10, str(uuid4()), "普通问")
    assistant_refused = await _done_assistant(runtime, sid_b, 11, user_q, "refused", "暂无依据")
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, clarifies_message_id) "
        "VALUES ($1, 'user', 12, $2, '指向非澄清', 'done', $3)",
        sid_b,
        str(uuid4()),
        assistant_refused,
    )
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, as_of) "
        "VALUES ($1, 'user', 13, $2, '未来日期', 'done', CURRENT_DATE + 1)",
        sid_b,
        str(uuid4()),
    )

    # 会话属主不可变（所有者亦受触发器约束）、软删不可逆
    await _expect_pg_error(
        owner,
        asyncpg.CheckViolationError,
        "UPDATE public.chat_sessions SET user_id = $1 WHERE id = $2",
        uid_b,
        sid_a,
    )
    await runtime.execute(
        "UPDATE public.chat_sessions SET is_deleted = true, deleted_at = now() WHERE id = $1", sid_b
    )
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "UPDATE public.chat_sessions SET is_deleted = false, deleted_at = NULL WHERE id = $1",
        sid_b,
    )


async def test_terminal_immutability_and_deferred_citation_consistency(chat_db) -> None:
    owner, runtime, uid_a, _ = chat_db
    sid = await _new_session(runtime, uid_a)

    # answered 缺引用在 COMMIT 失败并回滚，助手行仍为 streaming
    user1 = await runtime.fetchval(_INSERT_USER_MSG, sid, 1, str(uuid4()), "需要哪些材料？")
    stream1 = await runtime.fetchval(_INSERT_STREAM_MSG, sid, 2, user1)
    with pytest.raises(asyncpg.CheckViolationError):
        async with runtime.transaction():
            await runtime.execute(
                "UPDATE public.chat_messages SET status = 'done', outcome = 'answered', "
                "content = '凭证件办理[1]', finished_at = now() WHERE id = $1",
                stream1,
            )
    status1 = await owner.fetchval("SELECT status FROM public.chat_messages WHERE id = $1", stream1)
    assert status1 == "streaming"

    # 同事务先插引用再切 done：提交成功；之后迟到内容/二次终态覆盖一律拒绝（含所有者）
    async with runtime.transaction():
        await runtime.fetchval(_INSERT_CITATION, stream1, None, 12, "携带本人身份证", 1, 0.91)
        await runtime.execute(
            "UPDATE public.chat_messages SET status = 'done', outcome = 'answered', "
            "content = '凭证件办理[1]', latency_ms = 800, first_token_ms = 300, "
            "finished_at = now() WHERE id = $1",
            stream1,
        )
    for bad_update in (
        "UPDATE public.chat_messages SET content = content || '迟到内容'",
        "UPDATE public.chat_messages SET status = 'cancelled', outcome = NULL, error_code = NULL",
        "UPDATE public.chat_messages SET status = 'error', "
        "outcome = NULL, error_code = 'UNAVAILABLE'",
    ):
        await _expect_pg_error(
            owner, asyncpg.CheckViolationError, f"{bad_update} WHERE id = {stream1}"
        )

    # cancelled 带引用在 COMMIT 失败；无引用 cancelled 保留已验证片段且 error_code=NULL
    user2 = await runtime.fetchval(_INSERT_USER_MSG, sid, 3, str(uuid4()), "另一个问题")
    stream2 = await runtime.fetchval(_INSERT_STREAM_MSG, sid, 4, user2)
    with pytest.raises(asyncpg.CheckViolationError):
        async with runtime.transaction():
            await runtime.execute(
                "UPDATE public.chat_messages SET status = 'cancelled', content = '已验证片段', "
                "finished_at = now() WHERE id = $1",
                stream2,
            )
            await runtime.fetchval(_INSERT_CITATION, stream2, None, 12, "不应有引用", 1, None)
    await runtime.execute(
        "UPDATE public.chat_messages SET status = 'cancelled', content = '已验证片段', "
        "finished_at = now() WHERE id = $1",
        stream2,
    )
    err2 = await owner.fetchval(
        "SELECT error_code FROM public.chat_messages WHERE id = $1", stream2
    )
    assert err2 is None

    # error 必须有 error_code；done/error/cancelled 其余状态互斥
    user3 = await runtime.fetchval(_INSERT_USER_MSG, sid, 5, str(uuid4()), "第三个问题")
    stream3 = await runtime.fetchval(_INSERT_STREAM_MSG, sid, 6, user3)
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        f"UPDATE public.chat_messages SET status = 'error', "
        f"error_code = NULL, finished_at = now() WHERE id = {stream3}",
    )
    await runtime.execute(
        f"UPDATE public.chat_messages SET status = 'error', error_code = 'LLM_UNAVAILABLE', "
        f"finished_at = now() WHERE id = {stream3}"
    )

    # clarify 零引用可提交，提交后补引用失败；score 非有限值与页码区间拒绝
    user4 = await runtime.fetchval(_INSERT_USER_MSG, sid, 7, str(uuid4()), "奖学金")
    clarify_msg = await _done_assistant(runtime, sid, 8, user4, "clarify", "请问哪一类奖学金？")
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        _INSERT_CITATION,
        clarify_msg,
        None,
        12,
        "无依据摘录",
        1,
        None,
    )
    user5 = await runtime.fetchval(_INSERT_USER_MSG, sid, 9, str(uuid4()), "借阅规则")
    stream5 = await runtime.fetchval(_INSERT_STREAM_MSG, sid, 10, user5)
    for bad_score in (math.nan, math.inf, -math.inf):
        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            _INSERT_CITATION,
            stream5,
            None,
            12,
            "分数",
            1,
            bad_score,
        )
    await _expect_pg_error(
        runtime,
        asyncpg.CheckViolationError,
        "INSERT INTO public.message_citations "
        "(message_id, document_id, version_no, doc_title, page_no, page_end, excerpt, rank) "
        "VALUES ($1, 12, 1, '借阅管理办法', 3, 2, '页码倒置', 1)",
        stream5,
    )

    # 快照不可变：所有者仅可改 chunk_id（模拟 FK SET NULL），其余列禁改；应用角色无 UPDATE
    async with runtime.transaction():
        c5 = await runtime.fetchval(_INSERT_CITATION, stream5, None, 12, "借阅需凭校园卡", 1, None)
        await runtime.execute(
            "UPDATE public.chat_messages SET status = 'done', outcome = 'answered', "
            "content = '借阅需凭校园卡[1]', finished_at = now() WHERE id = $1",
            stream5,
        )
    await _expect_pg_error(
        runtime,
        asyncpg.InsufficientPrivilegeError,
        f"UPDATE public.message_citations SET chunk_id = NULL WHERE id = {c5}",
    )
    await owner.execute(f"UPDATE public.message_citations SET chunk_id = NULL WHERE id = {c5}")
    c5_chunk = await owner.fetchval(
        f"SELECT chunk_id FROM public.message_citations WHERE id = {c5}"
    )
    assert c5_chunk is None
    await _expect_pg_error(
        owner,
        asyncpg.CheckViolationError,
        f"UPDATE public.message_citations SET excerpt = '改' WHERE id = {c5}",
    )


async def test_concurrent_streaming_blocking_serialization(chat_db) -> None:
    _, runtime, uid_a, _ = chat_db
    sid1 = await _new_session(runtime, uid_a)
    sid2 = await _new_session(runtime, uid_a)
    u1 = await runtime.fetchval(_INSERT_USER_MSG, sid1, 1, str(uuid4()), "会话1提问")
    u2 = await runtime.fetchval(_INSERT_USER_MSG, sid2, 1, str(uuid4()), "会话2提问")
    u3 = await runtime.fetchval(_INSERT_USER_MSG, sid1, 3, str(uuid4()), "会话1第二问")
    u4 = await runtime.fetchval(_INSERT_USER_MSG, sid1, 5, str(uuid4()), "会话1第三问")

    r1, _ = await connect_test_database("migration", role="runtime")
    r2, _ = await connect_test_database("migration", role="runtime")
    try:
        # 不同会话：r1 未提交 streaming 时，r2 在另一会话插入不被阻塞
        tx1 = r1.transaction()
        await tx1.start()
        await r1.execute(_INSERT_STREAM_MSG, sid1, 2, u1)
        await asyncio.wait_for(r2.execute(_INSERT_STREAM_MSG, sid2, 2, u2), timeout=3)
        await tx1.commit()
        await r2.execute(
            "UPDATE public.chat_messages SET status = 'cancelled', finished_at = now() "
            "WHERE session_id = $1 AND status = 'streaming'",
            sid2,
        )
        await r1.execute(
            "UPDATE public.chat_messages SET status = 'cancelled', finished_at = now() "
            "WHERE session_id = $1 AND status = 'streaming'",
            sid1,
        )

        # 同一会话、不同 reply_to：r1 未提交 streaming 时 r2 在唯一索引上阻塞，r1 提交后冲突
        tx2 = r1.transaction()
        await tx2.start()
        await r1.execute(_INSERT_STREAM_MSG, sid1, 4, u3)
        pending = asyncio.create_task(r2.execute(_INSERT_STREAM_MSG, sid1, 6, u4))
        await asyncio.sleep(0.2)
        assert not pending.done(), "同会话第二条 streaming 应在唯一索引上阻塞而非立即落库"
        await tx2.commit()
        with pytest.raises(asyncpg.UniqueViolationError) as exc_info:
            await asyncio.wait_for(pending, timeout=5)
        assert "uq_chat_messages_session_streaming" in str(exc_info.value)
        assert (
            await r2.fetchval(
                "SELECT count(*) FROM public.chat_messages "
                "WHERE session_id = $1 AND status = 'streaming'",
                sid1,
            )
            == 1
        )
    finally:
        await r1.close()
        await r2.close()


async def test_prune_script_cascades_and_clears_clarify_pointer(chat_db) -> None:
    owner, runtime, uid_a, _ = chat_db
    sid = await _new_session(runtime, uid_a)

    # 366 天前的 clarify 问答对（不含引用）与新续问指针
    old_user = await owner.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, created_at, updated_at) "
        "VALUES ($1, 'user', 1, $2, '旧奖学金问题', 'done', now() - interval '366 days', "
        "now() - interval '366 days') RETURNING id",
        sid,
        str(uuid4()),
    )
    old_clarify = await owner.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, reply_to, status, outcome, content, "
        "finished_at, created_at, updated_at) "
        "VALUES ($1, 'assistant', 2, $2, 'done', 'clarify', '请问哪一类？', now(), "
        "now() - interval '366 days', now() - interval '366 days') RETURNING id",
        sid,
        old_user,
    )
    # 另一过期会话中带引用的 answered 问答，验证引用行级联清理
    sid_old = await _new_session(runtime, uid_a, "过期会话")
    old_u2 = await owner.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, created_at, updated_at) "
        "VALUES ($1, 'user', 1, $2, '旧借阅问题', 'done', now() - interval '366 days', "
        "now() - interval '366 days') RETURNING id",
        sid_old,
        str(uuid4()),
    )
    async with owner.transaction():
        old_ans = await owner.fetchval(
            "INSERT INTO public.chat_messages "
            "(session_id, role, seq_no, reply_to, status, outcome, content, "
            "finished_at, created_at, updated_at) "
            "VALUES ($1, 'assistant', 2, $2, 'done', 'answered', '旧回答[1]', now(), "
            "now() - interval '366 days', now() - interval '366 days') RETURNING id",
            sid_old,
            old_u2,
        )
        cit = await owner.fetchval(
            "INSERT INTO public.message_citations "
            "(message_id, document_id, version_no, doc_title, excerpt, rank) "
            "VALUES ($1, 99, 1, '旧政策', '旧摘录', 1) RETURNING id",
            old_ans,
        )
    follow_new = await runtime.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, clarifies_message_id) "
        "VALUES ($1, 'user', 3, $2, '校级奖学金', 'done', $3) RETURNING id",
        sid,
        str(uuid4()),
        old_clarify,
    )

    sql_text = "\n".join(
        line
        for line in _PRUNE_SQL_PATH.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("\\")
    )
    await owner.execute(sql_text)

    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE id IN ($1, $2)", old_user, old_clarify
        )
        == 0
    )
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE id IN ($1, $2)", old_u2, old_ans
        )
        == 0
    )
    cit_left = await owner.fetchval(
        "SELECT count(*) FROM public.message_citations WHERE id = $1", cit
    )
    assert cit_left == 0
    row = await owner.fetchrow(
        "SELECT id, clarifies_message_id FROM public.chat_messages WHERE id = $1", follow_new
    )
    assert row is not None and row["clarifies_message_id"] is None

    # 跨 365 天临界点：用户提问刚超期、助手回复尚未满 365 天时，两条都不得提前删除
    sid_boundary = await _new_session(runtime, uid_a, "跨边界未到期回复")
    boundary_user = await owner.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, client_request_id, content, status, created_at, updated_at) "
        "VALUES ($1, 'user', 1, $2, '临界提问', 'done', "
        "now() - interval '365 days' - interval '10 seconds', "
        "now() - interval '365 days' - interval '10 seconds') RETURNING id",
        sid_boundary,
        str(uuid4()),
    )
    boundary_answer = await owner.fetchval(
        "INSERT INTO public.chat_messages "
        "(session_id, role, seq_no, reply_to, status, outcome, content, "
        "finished_at, created_at, updated_at) "
        "VALUES ($1, 'assistant', 2, $2, 'done', 'refused', '未到期回答', "
        "now() - interval '365 days' + interval '5 seconds', "
        "now() - interval '365 days' + interval '5 seconds', "
        "now() - interval '365 days' + interval '5 seconds') RETURNING id",
        sid_boundary,
        boundary_user,
    )
    await owner.execute(sql_text)
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE id IN ($1, $2)",
            boundary_user,
            boundary_answer,
        )
        == 2
    )
