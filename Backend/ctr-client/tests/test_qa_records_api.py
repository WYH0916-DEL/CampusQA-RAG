"""FR-A04 API-049/050 真实 PostgreSQL 审计回归：组合筛选、日界、软删标识与访问审计。"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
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

_SECRET = "qa-records-test-signing-key-" + "b" * 32
_OWNER_DSN = ""
_DEPT, _TOPIC_A, _TOPIC_B, _DOC_ID = 9601, 9602, 9603, 9701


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


async def _seed() -> dict[str, int]:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    suffix = uuid4().hex[:10]
    ids: dict[str, int] = {}
    try:
        async with connection.transaction():
            admin = await connection.fetchval(
                "INSERT INTO public.users(username,password_hash,nickname,role) "
                "VALUES ($1,'synthetic-hash','审计测试管理员','admin') RETURNING id",
                f"qa-admin-{suffix}",
            )
            user_a = await connection.fetchval(
                "INSERT INTO public.users(username,password_hash,nickname) "
                "VALUES ($1,'synthetic-hash','审计测试甲') RETURNING id",
                f"qa-user-a-{suffix}",
            )
            user_b = await connection.fetchval(
                "INSERT INTO public.users(username,password_hash,nickname) "
                "VALUES ($1,'synthetic-hash','审计测试乙') RETURNING id",
                f"qa-user-b-{suffix}",
            )
            ids.update(admin=admin, user_a=user_a, user_b=user_b)
            await connection.execute(
                "INSERT INTO public.departments(id,name,sort_order,enabled) "
                "OVERRIDING SYSTEM VALUE VALUES ($1,'审计测试部门',99,true)",
                _DEPT,
            )
            await connection.execute(
                "INSERT INTO public.topics(id,name,sort_order,enabled) OVERRIDING SYSTEM VALUE "
                "VALUES ($1,'审计主题甲',98,true),($2,'审计主题乙',99,true)",
                _TOPIC_A,
                _TOPIC_B,
            )
            await connection.execute(
                "INSERT INTO public.documents "
                "(id,title,dept_id,topic_id,uploaded_by,status,publish_status) "
                "OVERRIDING SYSTEM VALUE VALUES ($1,'引用测试政策',$2,$3,$4,'ready','published')",
                _DOC_ID,
                _DEPT,
                _TOPIC_A,
                admin,
            )
            await connection.execute(
                """
                INSERT INTO public.document_versions (
                    document_id,version_no,change_type,created_by,title,dept_id,topic_id,
                    file_name,file_type,file_size,file_hash,storage_path,status,stage,
                    progress,chunk_count,issued_on,source_url,valid_to,grades,campuses,
                    published_at
                ) VALUES (
                    $1,1,'upload',$2,'引用测试政策',$3,$4,'policy.pdf','pdf',100,
                    repeat('a',64),'synthetic/qa-policy.pdf','ready','ready',100,1,
                    '2026-01-01','https://www.dgut.edu.cn/qa-policy',NULL,'{2026}','{松山湖}',now()
                )
                """,
                _DOC_ID,
                admin,
                _DEPT,
                _TOPIC_A,
            )
            await connection.execute(
                "UPDATE public.documents SET current_version=1,candidate_version=1 WHERE id=$1",
                _DOC_ID,
            )
            chunk_id = await connection.fetchval(
                """
                INSERT INTO public.chunks (
                    document_id,version_no,chunk_index,section_title,page_no,page_end,
                    char_start,char_end,content,source_text,search_text,token_count
                ) VALUES (
                    $1,1,1,'补办流程',1,1,0,18,
                    '校园卡丢失后到一卡通中心补办。',
                    '校园卡丢失后到一卡通中心补办。',
                    '校园 园卡 卡丢 丢失 失后 到一 一卡 卡通 通中 中心 心补 补办',10
                ) RETURNING id
                """,
                _DOC_ID,
            )

            async def session(user_id: int, title: str) -> int:
                return await connection.fetchval(
                    "INSERT INTO public.chat_sessions(user_id,title) VALUES ($1,$2) RETURNING id",
                    user_id,
                    title,
                )

            async def question(
                session_id: int,
                seq: int,
                content: str,
                created_at: str,
                topic_id: int | None,
            ) -> int:
                return await connection.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id,role,seq_no,client_request_id,content,status,topic_id,created_at) "
                    "VALUES ($1,'user',$2,$3,$4,'done',$5,$6) RETURNING id",
                    session_id,
                    seq,
                    str(uuid4()),
                    content,
                    topic_id,
                    datetime.fromisoformat(created_at),
                )

            async def answer(
                session_id: int,
                seq: int,
                reply_to: int,
                status: str,
                outcome: str | None,
                content: str,
            ) -> int:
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
                    "VALUES ($1,'assistant',$2,$3,'done',$4,$5,now()) RETURNING id",
                    session_id,
                    seq,
                    reply_to,
                    outcome,
                    content,
                )

            session_a = await session(user_a, "审计会话甲")
            q1 = await question(
                session_a, 1, "校园卡丢失如何补办？", "2026-12-23 15:59:59+00", _TOPIC_A
            )
            a1 = await answer(session_a, 2, q1, "done", "answered", "请到一卡通中心补办[1]。")
            await connection.execute(
                "INSERT INTO public.message_citations "
                "(message_id,chunk_id,document_id,version_no,doc_title,section_title,"
                "page_no,page_end,excerpt,rank,score) "
                "VALUES ($1,$2,$3,1,'引用测试政策','补办流程',1,1,"
                "'校园卡丢失后到一卡通中心补办。',1,0.91)",
                a1,
                chunk_id,
                _DOC_ID,
            )
            q2 = await question(
                session_a, 3, "可以申请海外交流奖学金吗？", "2026-12-23 16:30:00+00", _TOPIC_B
            )
            a2 = await answer(session_a, 4, q2, "done", "refused", "该事项不在校园政策范围内。")
            q4 = await question(session_a, 5, "正在生成的回答", "2026-12-25 04:00:00+00", _TOPIC_B)
            a4 = await answer(session_a, 6, q4, "streaming", None, "")

            session_b = await session(user_b, "审计会话乙")
            q3 = await question(
                session_b, 1, "请问我属于哪类学生？", "2026-12-22 04:00:00+00", _TOPIC_A
            )
            a3 = await answer(session_b, 2, q3, "done", "clarify", "请问您是本科生还是研究生？")
            await connection.execute(
                "UPDATE public.chat_sessions SET is_deleted=true,deleted_at=now() WHERE id=$1",
                session_b,
            )
            await connection.execute(
                "INSERT INTO public.feedbacks(message_id,user_id,type) "
                "VALUES ($1,$2,'up'),($3,$2,'down')",
                a1,
                user_a,
                a2,
            )
            await connection.execute(
                "INSERT INTO public.quality_marks(message_id,admin_id,reason,note) "
                "VALUES ($1,$2,'inaccurate','请核对办理地点')",
                a1,
                admin,
            )
            await connection.execute(
                "INSERT INTO public.corrections(message_id,user_id,kind,content) "
                "VALUES ($1,$2,'correction','补办地点已调整为学生服务中心。')",
                a1,
                user_a,
            )
            ids.update(a1=a1, a2=a2, a3=a3, a4=a4, q1=q1, chunk=chunk_id)
        return ids
    except Exception:
        await connection.execute(
            "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
            [admin, user_a, user_b] if ids else [],
        )
        raise
    finally:
        await connection.close()


async def _audit_counts(actor_id: int) -> tuple[int, int]:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        row = await connection.fetchrow(
            "SELECT count(*) FILTER (WHERE action='qa_record.list') AS lists, "
            "count(*) FILTER (WHERE action='qa_record.read') AS reads "
            "FROM public.audit_logs WHERE actor_id=$1 "
            "AND target_type IN ('qa_record_query','qa_record')",
            actor_id,
        )
        return int(row["lists"]), int(row["reads"])
    finally:
        await connection.close()


async def _insert_done_message(
    user_id: int,
    *,
    outcome: str,
    topic_id: int,
    question_text: str = "可以申请海外交流奖学金吗？申请条件有哪些？",
) -> int:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        q_ts = datetime.now(UTC)
        ts = q_ts  # 真实提问与回答占位共用同一事务的 now()
        async with connection.transaction():
            sid = await connection.fetchval(
                "INSERT INTO public.chat_sessions(user_id,title) "
                "VALUES ($1,'测试来源会话') RETURNING id",
                user_id,
            )
            qid = await connection.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id,role,seq_no,client_request_id,content,status,topic_id,"
                "created_at,updated_at) "
                "VALUES ($1,'user',1,$2,$3,'done',$4,$5,$5) RETURNING id",
                sid,
                str(uuid4()),
                question_text,
                topic_id,
                q_ts,
            )
            answer_id = await connection.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id,role,seq_no,reply_to,status,outcome,content,finished_at,"
                "created_at,updated_at) VALUES ($1,'assistant',2,$2,'done',$3,$4,$5,$5,$5) "
                "RETURNING id",
                sid,
                qid,
                outcome,
                "根据校园政策办理。" if outcome == "answered" else "请补充具体条件后重试。",
                ts,
            )
            if outcome in ("answered", "partial"):
                await connection.execute(
                    "INSERT INTO public.message_citations "
                    "(message_id,chunk_id,document_id,version_no,doc_title,excerpt,rank) "
                    "VALUES ($1,NULL,$2,1,'测试政策快照','凭校园卡与身份证办理',1)",
                    answer_id,
                    _DOC_ID,
                )
            return int(answer_id)
    finally:
        await connection.close()


async def _seed_audit_logs(ids: dict[str, int]) -> None:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        rows = [
            (
                ids["user_a"],
                "feedback.vote",
                "chat_message",
                ids["a1"],
                '{"type":"up","requestId":"seed-1"}',
                "2026-12-23 15:59:59+00",
            ),
            (
                ids["admin"],
                "qa_record.list",
                "qa_record_query",
                ids["admin"],
                '{"resultCount":4,"total":4}',
                "2026-12-23 16:30:00+00",
            ),
            (
                ids["admin"],
                "quality_mark.create",
                "quality_mark",
                1,
                '{"note":"可查看","password":"never-show","nested":{"token":"never-show"}}',
                "2026-12-23 17:00:00+00",
            ),
            (
                ids["admin"],
                "idempotency.result",
                "operation_key",
                1,
                '{"statusCode":201,"body":{"sensitive":"never-show"}}',
                "2026-12-23 18:00:00+00",
            ),
        ]
        for actor, action, target_type, target_id, detail, created_at in rows:
            await connection.execute(
                "INSERT INTO public.audit_logs "
                "(actor_id,action,target_type,target_id,detail,created_at) "
                "VALUES ($1,$2,$3,$4,$5::jsonb,$6::timestamptz)",
                actor,
                action,
                target_type,
                target_id,
                detail,
                datetime.fromisoformat(created_at),
            )
    finally:
        await connection.close()


@pytest.fixture
def qa_env(
    migrated_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]]]:
    global _OWNER_DSN
    _OWNER_DSN = normalize_database_url(migrated_database.migration_url)
    ids = asyncio.run(_seed())
    admin = User(id=ids["admin"], username="qa_admin", role="admin", nickname="审计管理员")
    regular = User(id=ids["user_a"], username="qa_user", role="user", nickname="普通用户")
    monkeypatch.setenv("DATABASE_URL", migrated_database.runtime_url)
    monkeypatch.setenv("JWT_SECRET", _SECRET)
    monkeypatch.setenv("FILE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("INDEX_WORKER_POLL_SECONDS", "1")
    get_settings.cache_clear()
    app = create_app()
    store = AsyncMock(spec=AuthStore)
    accounts = {admin.id: admin, regular.id: regular}
    store.resolve.side_effect = lambda user_id, jti: accounts.get(user_id)
    app.state.auth_store = store
    try:
        with TestClient(app) as client:
            yield client, _headers(admin), _headers(regular), ids
    finally:
        get_settings.cache_clear()

        async def cleanup() -> None:
            connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
            try:
                await connection.execute(
                    "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                    [ids["admin"], ids["user_a"], ids["user_b"]],
                )
                await connection.execute(
                    "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                    [ids["admin"], ids["user_a"], ids["user_b"]],
                )
                await connection.execute(
                    "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
                    [ids["admin"], ids["user_a"], ids["user_b"]],
                )
                await connection.execute(
                    "UPDATE public.documents "
                    "SET current_version=NULL,candidate_version=NULL WHERE id=$1",
                    _DOC_ID,
                )
                await connection.execute("DELETE FROM public.documents WHERE id=$1", _DOC_ID)
                await connection.execute(
                    "DELETE FROM public.knowledge_gaps WHERE topic_id = ANY($1::int[])",
                    [_TOPIC_A, _TOPIC_B],
                )
                await connection.execute(
                    "DELETE FROM public.topics WHERE id = ANY($1::int[])", [_TOPIC_A, _TOPIC_B]
                )
                await connection.execute("DELETE FROM public.departments WHERE id=$1", _DEPT)
                await connection.execute(
                    "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                    [ids["admin"], ids["user_a"], ids["user_b"]],
                )
            finally:
                await connection.close()

        asyncio.run(cleanup())


def _get_list(client: TestClient, headers: dict[str, str], **params: object) -> tuple[int, dict]:
    response = client.get("/api/v1/admin/qa-records", headers=headers, params=params)
    return response.status_code, response.json()


def test_qa_record_filters_boundaries_pagination_and_audit_access(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
) -> None:
    client, admin, regular, ids = qa_env
    assert client.get("/api/v1/admin/qa-records").status_code == 401
    assert _get_list(client, regular)[0] == 403
    status, page = _get_list(client, admin)
    assert status == 200 and page["total"] == 4 and page["page"] == 1 and page["pageSize"] == 20
    assert [item["messageId"] for item in page["items"]] == [
        str(ids["a4"]),
        str(ids["a2"]),
        str(ids["a1"]),
        str(ids["a3"]),
    ]
    first = page["items"][2]
    assert set(first) == {
        "messageId",
        "questionId",
        "userId",
        "topicId",
        "question",
        "answer",
        "createdAt",
        "status",
        "outcome",
        "satisfaction",
        "sessionDeleted",
    }
    assert first["questionId"] == str(ids["q1"]) and first["question"] == "校园卡丢失如何补办？"
    assert first["satisfaction"] == "up" and first["sessionDeleted"] is False
    assert page["items"][0]["satisfaction"] == "none"
    assert page["items"][-1]["sessionDeleted"] is True

    def message_ids(**params: object) -> list[str]:
        code, payload = _get_list(client, admin, **params)
        assert code == 200, payload
        return [item["messageId"] for item in payload["items"]]

    assert message_ids(satisfaction="up") == [str(ids["a1"])]
    assert message_ids(satisfaction="down") == [str(ids["a2"])]
    assert message_ids(satisfaction="none") == [str(ids["a4"]), str(ids["a3"])]
    assert message_ids(outcome="answered") == [str(ids["a1"])]
    assert message_ids(outcome="refused") == [str(ids["a2"])]
    assert message_ids(outcome="clarify") == [str(ids["a3"])]
    assert message_ids(status="streaming") == [str(ids["a4"])]
    assert message_ids(status="done") == [str(ids["a2"]), str(ids["a1"]), str(ids["a3"])]
    assert message_ids(userId=ids["user_a"]) == [str(ids["a4"]), str(ids["a2"]), str(ids["a1"])]
    assert message_ids(userId=ids["user_b"]) == [str(ids["a3"])]
    assert message_ids(topicId=_TOPIC_A) == [str(ids["a1"]), str(ids["a3"])]
    assert message_ids(topicId=_TOPIC_B) == [str(ids["a4"]), str(ids["a2"])]
    assert message_ids(keyword="补办") == [str(ids["a1"])]
    assert message_ids(keyword="不在校园") == [str(ids["a2"])]
    # 北京时间日界：q1=23日23:59:59，q2=24日00:30；日期筛选按提问发生时刻且不重不漏。
    assert message_ids(**{"from": "2026-12-23", "to": "2026-12-23"}) == [str(ids["a1"])]
    assert message_ids(**{"from": "2026-12-24", "to": "2026-12-24"}) == [str(ids["a2"])]
    assert message_ids(
        userId=ids["user_a"],
        topicId=_TOPIC_A,
        satisfaction="up",
        outcome="answered",
        keyword="补办",
        **{"from": "2026-12-23", "to": "2026-12-23"},
    ) == [str(ids["a1"])]
    code, empty = _get_list(
        client, admin, satisfaction="down", topicId=_TOPIC_A, outcome="answered"
    )
    assert code == 200 and empty["items"] == [] and empty["total"] == 0
    first_page = _get_list(client, admin, page=1, pageSize=2)[1]
    second_page = _get_list(client, admin, page=2, pageSize=2)[1]
    third_page = _get_list(client, admin, page=3, pageSize=2)[1]
    assert first_page["total"] == second_page["total"] == 4
    ids_seen = [item["messageId"] for item in first_page["items"] + second_page["items"]]
    assert ids_seen == [str(ids["a4"]), str(ids["a2"]), str(ids["a1"]), str(ids["a3"])]
    assert third_page["items"] == [] and third_page["total"] == 4
    for params in (
        {"satisfaction": "other"},
        {"outcome": "other"},
        {"status": "other"},
        {"userId": "abc"},
        {"topicId": "0"},
        {"from": "2026-12-23T00:00:00"},
        {"from": "2026-12-25", "to": "2026-12-24"},
    ):
        code, error = _get_list(client, admin, **params)
        assert code == 422 and error["code"] == "VALIDATION_ERROR", params
    lists, _reads = asyncio.run(_audit_counts(ids["admin"]))
    # 初始列表 + 上句每个成功筛选均写审计访问记录；失败校验不写成功访问审计。
    assert lists >= 20


def test_qa_record_detail_citations_marks_corrections_and_read_audit(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
) -> None:
    client, admin, regular, ids = qa_env
    before_lists, before_reads = asyncio.run(_audit_counts(ids["admin"]))
    url = f"/api/v1/admin/qa-records/{ids['a1']}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=regular).status_code == 403
    response = client.get(url, headers=admin)
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["messageId"] == str(ids["a1"]) and detail["questionId"] == str(ids["q1"])
    assert detail["answer"] == "请到一卡通中心补办[1]。" and detail["outcome"] == "answered"
    assert detail["satisfaction"] == "up" and detail["sessionDeleted"] is False
    assert len(detail["citations"]) == 1
    citation = detail["citations"][0]
    assert citation["messageId"] == str(ids["a1"])
    assert citation["chunkId"] == str(ids["chunk"]) and citation["documentId"] == str(_DOC_ID)
    assert citation["versionNo"] == 1 and citation["pageStart"] == 1
    assert citation["docTitle"] == "引用测试政策" and citation["excerpt"]
    assert len(detail["qualityMarks"]) == 1
    mark = detail["qualityMarks"][0]
    assert mark["reason"] == "inaccurate" and mark["status"] == "open"
    assert mark["adminId"] == str(ids["admin"]) and mark["note"] == "请核对办理地点"
    assert len(detail["corrections"]) == 1
    correction = detail["corrections"][0]
    assert correction["kind"] == "correction" and correction["status"] == "pending"
    assert correction["content"].startswith("补办地点")
    after_lists, after_reads = asyncio.run(_audit_counts(ids["admin"]))
    assert after_lists == before_lists and after_reads == before_reads + 1

    deleted = client.get(f"/api/v1/admin/qa-records/{ids['a3']}", headers=admin)
    assert deleted.status_code == 200 and deleted.json()["sessionDeleted"] is True
    refused = client.get(f"/api/v1/admin/qa-records/{ids['a2']}", headers=admin)
    assert refused.status_code == 200
    assert refused.json()["satisfaction"] == "down" and refused.json()["citations"] == []
    assert client.get(f"/api/v1/admin/qa-records/{ids['q1']}", headers=admin).status_code == 404
    assert client.get("/api/v1/admin/qa-records/999999", headers=admin).status_code == 404
    _lists, reads = asyncio.run(_audit_counts(ids["admin"]))
    # a1 + a3 + a2 三次成功详情；q1/999999 不写成功访问审计。
    assert reads == before_reads + 3


def test_quality_mark_create_idempotency_conflict_and_list_filters(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
) -> None:
    client, admin, regular, ids = qa_env
    url = f"/api/v1/admin/qa-records/{ids['a2']}/mark"
    body = {"reason": "incomplete", "note": "缺少申请截止时间"}
    assert client.post(url, json=body, headers=admin).status_code == 400
    assert client.post(url, json=body, headers=regular).status_code in {400, 403}
    key = str(uuid4())
    headers = {**admin, "Idempotency-Key": key}
    created = client.post(url, json=body, headers=headers)
    assert created.status_code == 201, created.text
    mark = created.json()
    assert mark["messageId"] == str(ids["a2"]) and mark["status"] == "open"
    assert mark["revision"] == 1
    replay = client.post(url, json=body, headers=headers)
    assert replay.status_code == 201 and replay.json() == mark
    duplicate = client.post(url, json=body, headers={**admin, "Idempotency-Key": str(uuid4())})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "MARK_EXISTS"
    conflict_body = client.post(
        url,
        json={"reason": "off_topic", "note": "答非所问"},
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    assert conflict_body.status_code == 201 and conflict_body.json()["id"] != mark["id"]
    auto_gap = asyncio.run(_auto_quality_gap(ids["a2"]))
    assert auto_gap is not None
    assert auto_gap["summary"] == "可以申请海外交流奖学金吗?"
    assert auto_gap["topic_id"] == _TOPIC_B and auto_gap["revision"] == 1
    # 同一回答的多个开放质量标记只贡献一次质量事件，不扩张 occurrence 或 revision。
    assert auto_gap["occurrences"] == 1 and auto_gap["source"] == "auto"
    listed_gaps = client.get("/api/v1/admin/gaps", headers=admin).json()
    assert listed_gaps["total"] == 1 and listed_gaps["items"][0]["count"] == 1
    gap_detail = client.get(f"/api/v1/admin/gaps/{auto_gap['id']}", headers=admin).json()
    assert gap_detail["title"] == "可以申请海外交流奖学金吗?"
    assert gap_detail["count"] == 1 and gap_detail["messageIds"] == [str(ids["a2"])]
    auto_history = [
        item for item in gap_detail["history"] if item["detail"].get("source") == "auto"
    ]
    assert len(auto_history) == 1 and auto_history[0]["action"] == "gap.create"
    assert auto_history[0]["detail"]["reason"] == "quality"
    assert (
        client.post(
            f"/api/v1/admin/qa-records/{ids['q1']}/mark",
            json=body,
            headers={**admin, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/admin/qa-records/999999/mark",
            json=body,
            headers={**admin, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 404
    )
    invalid = client.post(
        url,
        json={"reason": "other"},
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    assert invalid.status_code == 422

    listed = client.get("/api/v1/admin/quality-marks", headers=admin)
    assert listed.status_code == 200
    page = listed.json()
    assert page["total"] == 3 and len(page["items"]) == 3
    assert {item["reason"] for item in page["items"]} == {
        "inaccurate",
        "incomplete",
        "off_topic",
    }
    assert all(
        item["status"] == "open" and item["adminId"] == str(ids["admin"]) for item in page["items"]
    )
    filtered = client.get(
        "/api/v1/admin/quality-marks",
        params={"reason": "incomplete", "status": "open"},
        headers=admin,
    ).json()
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == mark["id"]
    assert (
        client.get(
            "/api/v1/admin/quality-marks", params={"status": "resolved"}, headers=admin
        ).json()["total"]
        == 0
    )
    assert (
        client.get(
            "/api/v1/admin/quality-marks", params={"status": "other"}, headers=admin
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/v1/admin/quality-marks", params={"reason": "other"}, headers=admin
        ).status_code
        == 422
    )
    detail = client.get(f"/api/v1/admin/qa-records/{ids['a2']}", headers=admin).json()
    assert {item["reason"] for item in detail["qualityMarks"]} == {"incomplete", "off_topic"}


async def _auto_quality_gap(message_id: int) -> dict[str, Any] | None:
    connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
    try:
        row = await connection.fetchrow(
            "SELECT g.id, g.summary, g.topic_id, g.revision, "
            "(SELECT count(*) FROM public.gap_occurrences o "
            " WHERE o.gap_id = g.id AND o.message_id = $1 "
            "   AND o.reason = 'quality') AS occurrences, "
            "(SELECT (a.detail->>'source') FROM public.audit_logs a "
            " WHERE a.target_type = 'gap' AND a.target_id = g.id "
            "   AND a.detail->>'source' = 'auto' ORDER BY a.id DESC LIMIT 1) AS source "
            "FROM public.knowledge_gaps g "
            "JOIN public.gap_occurrences o ON o.gap_id = g.id "
            "WHERE o.message_id = $1 AND o.reason = 'quality' LIMIT 1",
            message_id,
        )
        return dict(row) if row is not None else None
    finally:
        await connection.close()


def test_audit_log_filters_pagination_and_redaction(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
) -> None:
    client, admin, regular, ids = qa_env
    asyncio.run(_seed_audit_logs(ids))
    path = "/api/v1/admin/audit-logs"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=regular).status_code == 403
    response = client.get(path, headers=admin, params={"actorId": ids["admin"]})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 3 and page["page"] == 1 and page["pageSize"] == 20
    assert [item["action"] for item in page["items"]] == [
        "idempotency.result",
        "quality_mark.create",
        "qa_record.list",
    ]
    cached = page["items"][0]["detail"]
    assert cached["redacted"] is True and cached["statusCode"] == 201 and "body" not in cached
    mark = page["items"][1]["detail"]
    assert mark["note"] == "可查看"
    assert mark["password"] == "[REDACTED]" and mark["nested"]["token"] == "[REDACTED]"
    assert "never-show" not in response.text

    def audit_actions(**params: object) -> list[str]:
        result = client.get(path, headers=admin, params=params)
        assert result.status_code == 200, result.text
        return [item["action"] for item in result.json()["items"]]

    assert audit_actions(actorId=ids["user_a"]) == ["feedback.vote"]
    assert audit_actions(actorId=ids["admin"], action="quality_mark.create") == [
        "quality_mark.create"
    ]
    assert audit_actions(actorId=ids["user_a"], **{"from": "2026-12-23", "to": "2026-12-23"}) == [
        "feedback.vote"
    ]
    assert audit_actions(actorId=ids["admin"], **{"from": "2026-12-24", "to": "2026-12-24"}) == [
        "idempotency.result",
        "quality_mark.create",
        "qa_record.list",
    ]
    assert audit_actions(actorId=ids["admin"], action="qa_record.list") == ["qa_record.list"]
    assert audit_actions(actorId=ids["admin"], action="no.such.action") == []
    paged = client.get(
        path,
        headers=admin,
        params={"actorId": ids["admin"], "page": 2, "pageSize": 2},
    ).json()
    assert paged["total"] == 3 and [i["action"] for i in paged["items"]] == ["qa_record.list"]
    for params in (
        {"actorId": "abc"},
        {"action": "Bad Action"},
        {"from": "2026-12-23T00:00:00"},
        {"from": "2026-12-25", "to": "2026-12-24"},
    ):
        assert client.get(path, headers=admin, params=params).status_code == 422

    # 字符串内容级脱敏（NF04：手机号、学号、JWT/Bearer、sk- 密钥串）
    jwt_token = "eyJ" + "hbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0" + ".signaturePart99"
    api_key = "sk-" + "abcdefghijklmnop"
    phone = "138" + "12345678"
    student_no = "2026" + "012345"

    async def _seed_sensitive_text() -> None:
        connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
        try:
            await connection.execute(
                "INSERT INTO public.audit_logs (actor_id,action,target_type,target_id,detail) "
                "VALUES ($1,'correction.list','correction_query',$1,$2::jsonb)",
                ids["user_a"],
                json.dumps(
                    {
                        "note": (
                            f"学生电话{phone}，学号{student_no}，"
                            f"Authorization: Bearer {jwt_token} 密钥 {api_key}"
                        )
                    },
                    ensure_ascii=False,
                ),
            )
        finally:
            await connection.close()

    asyncio.run(_seed_sensitive_text())
    sensitive_resp = client.get(
        path, headers=admin, params={"actorId": ids["user_a"], "action": "correction.list"}
    )
    assert sensitive_resp.status_code == 200 and sensitive_resp.json()["total"] == 1
    sensitive_text = sensitive_resp.text
    for leaked in (phone, student_no, jwt_token, api_key):
        assert leaked not in sensitive_text, leaked
    assert "[REDACTED_PHONE]" in sensitive_text and "[REDACTED]" in sensitive_text


def test_gap_aggregation_state_machine_verification_and_reopen_history(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
) -> None:
    client, admin, regular, ids = qa_env
    gaps = "/api/v1/admin/gaps"
    body = {
        "messageId": str(ids["a2"]),
        "title": "  海外交流奖学金申请条件！ ",
        "topicId": str(_TOPIC_B),
    }
    assert client.post(gaps, json=body, headers=admin).status_code == 400
    assert client.post(gaps, json=body, headers=regular).status_code == 403
    key = str(uuid4())
    headers = {**admin, "Idempotency-Key": key}
    created = client.post(gaps, json=body, headers=headers)
    assert created.status_code == 201, created.text
    gap = created.json()
    assert gap["status"] == "open" and gap["count"] == 1 and gap["revision"] == 1
    assert gap["messageIds"] == [str(ids["a2"])]
    assert gap["title"] == "海外交流奖学金申请条件！"
    assert all(
        forbidden not in created.text
        for forbidden in ("校园卡丢失", "可以申请海外交流奖学金吗", '"userId"')
    )
    replay = client.post(gaps, json=body, headers=headers)
    assert replay.status_code == 201 and replay.json() == gap
    duplicate = client.post(
        gaps,
        json={**body, "title": "海外交流奖学金申请条件"},
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == gap["id"] and duplicate.json()["count"] == 1
    assert duplicate.json()["revision"] == gap["revision"]
    # 同一缺口由另一条有效回答再次贡献：多一条 occurrence，频次按不同 message 计数。
    contributed = client.post(
        gaps,
        json={
            "messageId": str(ids["a1"]),
            "title": "海外交流奖学金申请条件",
            "topicId": str(_TOPIC_B),
        },
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    assert contributed.status_code == 200, contributed.text
    gap = contributed.json()
    assert gap["count"] == 2 and gap["messageIds"] == sorted(
        [str(ids["a1"]), str(ids["a2"])], key=int
    )
    assert gap["revision"] == 2
    second = client.post(
        gaps,
        json={"messageId": str(ids["a1"]), "title": "缓考申请材料", "topicId": str(_TOPIC_A)},
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    assert second.status_code == 201
    second_gap = second.json()
    assert second_gap["count"] == 1
    for invalid_body, expected in (
        ({"messageId": str(ids["q1"]), "title": "无效来源", "topicId": str(_TOPIC_A)}, 404),
        ({"messageId": str(ids["a4"]), "title": "流式来源", "topicId": str(_TOPIC_A)}, 404),
        ({"messageId": str(ids["a1"]), "title": "未知主题", "topicId": "999999"}, 422),
        ({"messageId": str(ids["a1"]), "title": "   ", "topicId": str(_TOPIC_A)}, 422),
    ):
        assert (
            client.post(
                gaps,
                json=invalid_body,
                headers={**admin, "Idempotency-Key": str(uuid4())},
            ).status_code
            == expected
        )

    # 单纯澄清与 unsupported 明确 422 且不落库；无信号普通回答也拒绝。
    clarify_id = asyncio.run(
        _insert_done_message(ids["user_a"], outcome="clarify", topic_id=_TOPIC_B)
    )
    unsupported_id = asyncio.run(
        _insert_done_message(ids["user_b"], outcome="unsupported", topic_id=_TOPIC_B)
    )
    for source_id in (clarify_id, unsupported_id):
        rejected = client.post(
            gaps,
            json={
                "messageId": str(source_id),
                "title": "澄清与超范围禁止入缺口",
                "topicId": str(_TOPIC_B),
            },
            headers={**admin, "Idempotency-Key": str(uuid4())},
        )
        assert rejected.status_code == 422 and rejected.json()["code"] == "VALIDATION_ERROR"
    after_reject = client.get(gaps, headers=admin).json()
    assert all(item["title"] != "澄清与超范围禁止入缺口" for item in after_reject["items"])

    listed = client.get(gaps, headers=admin)
    assert listed.status_code == 200
    page = listed.json()
    assert page["total"] == 2 and [item["id"] for item in page["items"]] == [
        gap["id"],
        second_gap["id"],
    ]
    assert page["items"][0]["count"] == 2 and page["items"][1]["count"] == 1
    assert set(page["items"][0]) == {
        "id",
        "title",
        "topicId",
        "count",
        "status",
        "ownerId",
        "revision",
        "lastSeenAt",
        "createdAt",
        "updatedAt",
    }
    assert "校园卡丢失" not in listed.text and '"userId"' not in listed.text
    filtered = client.get(
        gaps, params={"status": "open", "topicId": _TOPIC_B}, headers=admin
    ).json()
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == gap["id"]
    assert filtered["owners"][0]["id"] == str(ids["admin"])
    assert client.get(gaps, params={"keyword": "无匹配xyz"}, headers=admin).json()["total"] == 0
    records = "/api/v1/admin/qa-records"
    sources = client.get(records, params={"gapSource": True}, headers=admin).json()["items"]
    assert str(ids["a2"]) in {r["messageId"] for r in sources}
    assert all(r["status"] == "done" and not r["sessionDeleted"] for r in sources)
    today = (datetime.now(UTC) + timedelta(hours=8)).date().isoformat()
    dated = client.get(gaps, params={"from": today, "to": today}, headers=admin).json()
    assert dated["total"] == 2
    assert client.get(gaps, params={"status": "other"}, headers=admin).status_code == 422
    assert client.get(gaps, params={"topicId": "abc"}, headers=admin).status_code == 422
    assert (
        client.get(
            gaps, params={"from": "2026-12-25", "to": "2026-12-24"}, headers=admin
        ).status_code
        == 422
    )
    assert client.get(f"{gaps}/999999", headers=admin).status_code == 404

    url = f"{gaps}/{gap['id']}"
    revision = gap["revision"]
    assert (
        client.patch(url, json={"status": "working", "note": "开始处理"}, headers=admin).status_code
        == 400
    )
    assert (
        client.patch(
            url,
            json={"status": "working", "note": "开始处理"},
            headers={**admin, "If-Match": "1"},
        ).status_code
        == 409
    )
    direct = client.patch(
        url,
        json={"status": "verified", "note": "直接验证", "verificationMessageId": str(ids["a1"])},
        headers={**admin, "If-Match": str(revision)},
    )
    assert direct.status_code == 409 and direct.json()["code"] == "INVALID_TRANSITION"

    def transition(
        status: str, note: str, *, verification: int | None = None, owner: int | None = None
    ) -> dict:
        nonlocal revision
        payload: dict[str, object] = {"status": status, "note": note}
        if verification is not None:
            payload["verificationMessageId"] = str(verification)
        if owner is not None:
            payload["ownerId"] = str(owner)
        result = client.patch(url, json=payload, headers={**admin, "If-Match": str(revision)})
        assert result.status_code == 200, result.text
        data = result.json()
        revision = data["revision"]
        return data

    working = transition("working", "开始处理", owner=ids["admin"])
    assert working["status"] == "working" and working["ownerId"] == str(ids["admin"])
    missing_proof = client.patch(
        url,
        json={"status": "verified", "note": "缺少复测"},
        headers={**admin, "If-Match": str(revision)},
    )
    assert missing_proof.status_code == 422
    old_answer_wrong_topic = ids["a1"]
    wrong_topic_new = asyncio.run(
        _insert_done_message(ids["user_b"], outcome="answered", topic_id=_TOPIC_A)
    )
    partial_new = asyncio.run(
        _insert_done_message(ids["user_b"], outcome="partial", topic_id=_TOPIC_B)
    )
    for bad_proof in (
        ids["a4"],
        ids["q1"],
        ids["a2"],
        old_answer_wrong_topic,
        wrong_topic_new,
        partial_new,
    ):
        bad = client.patch(
            url,
            json={
                "status": "verified",
                "note": "无效复测",
                "verificationMessageId": str(bad_proof),
            },
            headers={**admin, "If-Match": str(revision)},
        )
        assert bad.status_code == 422, bad.text
    verify1 = asyncio.run(
        _insert_done_message(ids["user_b"], outcome="answered", topic_id=_TOPIC_B)
    )
    proofs = client.get(records, params={"verifyGap": gap["id"]}, headers=admin).json()["items"]
    assert [r["messageId"] for r in proofs] == [str(verify1)]
    verified = transition("verified", "补充政策并复测通过", verification=verify1)
    assert verified["status"] == "verified"
    assert verified["resolution"] == "补充政策并复测通过"
    assert verified["verification"]["messageId"] == str(verify1)
    assert verified["verification"]["outcome"] == "answered"
    assert verified["verification"]["citationCount"] == 1
    assert verified["verifiedBy"] == str(ids["admin"]) and verified["verifiedAt"] is not None
    closed = transition("closed", "确认关闭")
    assert closed["status"] == "closed" and closed["closedAt"] is not None
    assert closed["resolution"] == "补充政策并复测通过"
    illegal = client.patch(
        url,
        json={"status": "working", "note": "非法"},
        headers={**admin, "If-Match": str(revision)},
    )
    assert illegal.status_code == 409 and illegal.json()["code"] == "INVALID_TRANSITION"
    reopened = transition("open", "政策更新需要重开")
    assert reopened["status"] == "open" and reopened["ownerId"] is None
    assert reopened["resolution"] is None and reopened["verification"] is None
    assert (
        reopened["verifiedBy"] is None
        and reopened["verifiedAt"] is None
        and reopened["closedAt"] is None
    )
    history = reopened["history"]
    assert [item["action"] for item in history].count("gap.transition") == 4
    closed_history = [
        item
        for item in history
        if item["action"] == "gap.transition" and item["detail"]["to"] == "closed"
    ][0]
    reopen_history = [
        item
        for item in history
        if item["action"] == "gap.transition" and item["detail"]["to"] == "open"
    ][-1]
    assert closed_history["detail"]["before"]["status"] == "verified"
    assert reopen_history["detail"]["before"]["status"] == "closed"
    assert reopen_history["detail"]["before"]["resolution"] == "补充政策并复测通过"
    assert reopen_history["detail"]["before"]["verification"]["messageId"] == str(verify1)
    working_again = transition("working", "重新领取")
    verify2 = asyncio.run(
        _insert_done_message(ids["user_b"], outcome="answered", topic_id=_TOPIC_B)
    )
    verified_again = transition("verified", "再次复测通过", verification=verify2)
    assert working_again["status"] == "working" and verified_again["status"] == "verified"
    retest_failed = transition("working", "复测仍不通过")
    assert retest_failed["status"] == "working"
    assert retest_failed["verification"] is None and retest_failed["resolution"] is None
    assert retest_failed["verifiedBy"] is None
    assert retest_failed["count"] == 2


def test_quality_mark_concurrent_and_soft_deleted_session(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.errors import AppError
    from app.modules.qa_records import service
    from app.modules.qa_records.schemas import QualityMarkCreateRequest

    client, admin, _, ids = qa_env
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    get_settings.cache_clear()
    try:
        body = QualityMarkCreateRequest(reason="bad_citation", note="并发测试")

        async def race() -> list[str]:
            results = await asyncio.gather(
                service.create_quality_mark(
                    raw_message_id=str(ids["a1"]),
                    body=body,
                    actor_id=ids["admin"],
                    request_id=str(uuid4()),
                ),
                service.create_quality_mark(
                    raw_message_id=str(ids["a1"]),
                    body=body,
                    actor_id=ids["admin"],
                    request_id=str(uuid4()),
                ),
                return_exceptions=True,
            )
            return [
                r.status
                if hasattr(r, "status")
                else (r.code if isinstance(r, AppError) else str(r))
                for r in results
            ]

        outcomes = sorted(asyncio.run(race()))
        assert outcomes == ["MARK_EXISTS", "open"], outcomes

        # 已软删会话的回答不允许新建质量标记。
        async def make_deleted_answer() -> int:
            mid = await _insert_done_message(ids["user_a"], outcome="refused", topic_id=_TOPIC_B)
            connection = await asyncpg.connect(_OWNER_DSN, timeout=10)
            try:
                await connection.execute(
                    "UPDATE public.chat_sessions SET is_deleted=true, deleted_at=now() "
                    "WHERE id=(SELECT session_id FROM public.chat_messages WHERE id=$1)",
                    mid,
                )
            finally:
                await connection.close()
            return mid

        deleted_mid = asyncio.run(make_deleted_answer())
        resp = client.post(
            f"/api/v1/admin/qa-records/{deleted_mid}/mark",
            json={"reason": "incomplete"},
            headers={**admin, "Idempotency-Key": str(uuid4())},
        )
        assert resp.status_code == 404
    finally:
        get_settings.cache_clear()


def test_gap_title_redaction_stable_claim_and_concurrent_merge(
    qa_env: tuple[TestClient, dict[str, str], dict[str, str], dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.gaps import service as gap_service
    from app.modules.gaps.schemas import GapCreateRequest

    client, admin, regular, ids = qa_env
    monkeypatch.setenv("DATABASE_URL", os.environ["A08_CTR_RUNTIME_DATABASE_URL"])
    get_settings.cache_clear()
    gaps = "/api/v1/admin/gaps"
    try:
        # 1) 标题手机号脱敏入库与返回，纯手机号/控制符空白标题拒绝；仅手机号不同的标题归一合并。
        phone_a = "138" + "11112222"
        phone_b = "139" + "33334444"
        r1 = client.post(
            gaps,
            json={
                "messageId": str(ids["a2"]),
                "title": f"奖学金评审电话{phone_a}申请条件",
                "topicId": str(_TOPIC_B),
            },
            headers={**admin, "Idempotency-Key": str(uuid4())},
        )
        assert r1.status_code == 201, r1.text
        assert phone_a not in r1.text and "[REDACTED_PHONE]" in r1.json()["title"]
        gid = r1.json()["id"]

        # 另一消息带不同手机号，脱敏后摘要相同应归并到同一缺口
        a_new = asyncio.run(
            _insert_done_message(ids["user_b"], outcome="refused", topic_id=_TOPIC_B)
        )
        r2 = client.post(
            gaps,
            json={
                "messageId": str(a_new),
                "title": f"奖学金评审电话{phone_b}申请条件",
                "topicId": str(_TOPIC_B),
            },
            headers={**admin, "Idempotency-Key": str(uuid4())},
        )
        assert r2.status_code == 200 and r2.json()["id"] == gid and r2.json()["count"] == 2
        for bad_title in (phone_a, "\n\x00   ", "x" * 201):
            rb = client.post(
                gaps,
                json={"messageId": str(ids["a2"]), "title": bad_title, "topicId": str(_TOPIC_B)},
                headers={**admin, "Idempotency-Key": str(uuid4())},
            )
            assert rb.status_code == 422, (bad_title, rb.status_code)

        # 2) 进入 working 记录稳定 claimedAt；后续新贡献推进 updatedAt 不改变 claimedAt。
        w = client.patch(
            f"{gaps}/{gid}",
            json={"status": "working", "note": "认领处理"},
            headers={**admin, "If-Match": str(r2.json()["revision"])},
        ).json()
        claimed_at = w["claimedAt"]
        assert claimed_at is not None
        # 认领后立即产生复测问答（早于后续 contribute 的 updated_at）
        verify_mid = asyncio.run(
            _insert_done_message(ids["user_b"], outcome="answered", topic_id=_TOPIC_B)
        )
        # 同一缺口新贡献（不同消息）
        more_msg = asyncio.run(
            _insert_done_message(ids["user_a"], outcome="refused", topic_id=_TOPIC_B)
        )
        contrib = client.post(
            gaps,
            json={
                "messageId": str(more_msg),
                "title": f"奖学金评审电话{phone_a}申请条件",
                "topicId": str(_TOPIC_B),
            },
            headers={**admin, "Idempotency-Key": str(uuid4())},
        ).json()
        assert contrib["updatedAt"] != w["updatedAt"] and contrib["claimedAt"] == claimed_at

        # 无关问题即使同主题、answered、有引用也不能冒充复测
        irrelevant = asyncio.run(
            _insert_done_message(
                ids["user_b"],
                outcome="answered",
                topic_id=_TOPIC_B,
                question_text="毕业生档案去向查询流程",
            )
        )
        bad_rel = client.patch(
            f"{gaps}/{gid}",
            json={
                "status": "verified",
                "note": "误用无关复测",
                "verificationMessageId": str(irrelevant),
            },
            headers={**admin, "If-Match": str(contrib["revision"])},
        )
        assert bad_rel.status_code == 422 and bad_rel.json()["code"] == "VALIDATION_ERROR"

        ok_v = client.patch(
            f"{gaps}/{gid}",
            json={
                "status": "verified",
                "note": "原问题复测通过",
                "verificationMessageId": str(verify_mid),
            },
            headers={**admin, "If-Match": str(contrib["revision"])},
        )
        assert ok_v.status_code == 200, ok_v.text
        ver = ok_v.json()["verification"]
        assert ver["claimedAt"] == claimed_at and ver["verifyRequestId"]
        hist = ok_v.json()["history"]
        verify_audits = [h for h in hist if h["action"] == "gap.verify"]
        assert {h["detail"]["stage"] for h in verify_audits} == {"request", "result"}
        result_row = [h for h in verify_audits if h["detail"]["stage"] == "result"][0]
        assert int(result_row["detail"]["verifyRequestId"]) == int(ver["verifyRequestId"])

        # API-057 审计接口可按 action=gap.verify 查到该请求与结果（且内容脱敏不泄露令牌）
        audit_res = client.get(
            "/api/v1/admin/audit-logs", params={"action": "gap.verify"}, headers=admin
        )
        assert audit_res.status_code == 200 and audit_res.json()["total"] >= 2

        # 3) 同主题同归一键并发独立贡献（不同幂等键）全部自动归并成功，无需客户端重试。
        msgs = [
            asyncio.run(_insert_done_message(ids["user_a"], outcome="refused", topic_id=_TOPIC_A))
            for _ in range(6)
        ]
        conc_title = "并发合并专用宿舍退宿政策缺口"

        async def run_concurrent() -> list[Any]:
            results = await asyncio.gather(
                *[
                    gap_service.create_gap(
                        body=GapCreateRequest(
                            messageId=str(mid), title=conc_title, topicId=str(_TOPIC_A)
                        ),
                        actor_id=ids["admin"],
                        request_id=str(uuid4()),
                    )
                    for mid in msgs
                ],
                return_exceptions=True,
            )
            return results

        outcomes = asyncio.run(run_concurrent())
        errors = [o for o in outcomes if isinstance(o, Exception)]
        assert not errors, errors
        codes = [code for code, _ in outcomes]
        assert codes.count(201) == 1 and codes.count(200) == len(msgs) - 1, codes
        ids_set = {int(d.id) for _, d in outcomes}
        assert len(ids_set) == 1
        detail = client.get(f"{gaps}/{next(iter(ids_set))}", headers=admin)
        assert detail.status_code == 200 and detail.json()["count"] == len(msgs)
        assert set(detail.json()["messageIds"]) == {str(m) for m in msgs}
    finally:
        get_settings.cache_clear()
