"""API-065～069 真实 PostgreSQL 集成测试：来源绑定、幂等、发布、文档联动与审计。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.faqs import service
from app.modules.faqs.schemas import FaqCreate, FaqOut, FaqPatch


def _create_body(*, topic_id: int, doc_id: int, chunk_ids: list[int]) -> FaqCreate:
    return FaqCreate.model_validate(
        {
            "question": "学生社区入住需要提交什么材料？",
            "answer": "应提交入住申请表[1]，并核对验收依据[2]。",
            "topicId": str(topic_id),
            "documentId": str(doc_id),
            "versionNo": 1,
            "chunkIds": [str(chunk_id) for chunk_id in chunk_ids],
        }
    )


@pytest.fixture
async def faq_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    suffix = uuid4().hex[:8]
    ctx: dict[str, Any] = {"admin_id": None, "topic_id": None, "dept_id": None, "doc_id": None}
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        async with owner.transaction():
            admin_id = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','admin','FAQ测试管理员') RETURNING id",
                    f"faq_admin_{suffix}",
                )
            )
            ctx["admin_id"] = admin_id
            topic_id = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,999,true) RETURNING id",
                    f"FAQ测试主题_{suffix}",
                )
            )
            ctx["topic_id"] = topic_id
            dept_id = int(
                await owner.fetchval(
                    "INSERT INTO public.departments(name,sort_order,enabled) "
                    "VALUES($1,999,true) RETURNING id",
                    f"FAQ测试部门_{suffix}",
                )
            )
            ctx["dept_id"] = dept_id
            doc_id = int(
                await owner.fetchval(
                    "INSERT INTO public.documents"
                    "(title,dept_id,topic_id,uploaded_by,candidate_version,status) "
                    "VALUES($1,$2,$3,$4,1,'ready') RETURNING id",
                    f"FAQ来源文档_{suffix}",
                    dept_id,
                    topic_id,
                    admin_id,
                )
            )
            ctx["doc_id"] = doc_id
            await owner.execute(
                "INSERT INTO public.document_versions ("
                "document_id, version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path, "
                "issued_on, source_url, valid_from, valid_to, audiences, grades, campuses, "
                "status, stage, progress, chunk_count, embedding_model"
                ") VALUES ("
                "$1,1,$2,$3,$4,$5,'faq-source.pdf','pdf',1024,$6,$7,"
                "DATE '2026-01-01',$8,DATE '2020-01-01',DATE '2030-12-31',"
                "ARRAY['undergraduate'],ARRAY[2026]::smallint[],ARRAY['松山湖'],"
                "'ready','completed',100,2,'local-hash-v1')",
                doc_id,
                admin_id,
                f"FAQ来源文档_{suffix}",
                dept_id,
                topic_id,
                "a" * 64,
                f"documents/{doc_id}/faq-source.pdf",
                "https://example.edu/faq-source",
            )
            await owner.execute(
                "UPDATE public.documents SET current_version=1, publish_status='published', "
                "status='ready' WHERE id=$1",
                doc_id,
            )
            chunk_ids: list[int] = []
            contents = (
                "学生社区入住申请表：申请人须提交入住申请表。",
                "国有资产验收依据：验收合格后办理入账。",
            )
            for index, content in enumerate(contents, start=1):
                chunk_id = int(
                    await owner.fetchval(
                        "INSERT INTO public.chunks ("
                        "document_id, version_no, chunk_index, char_start, char_end, "
                        "source_text, content, search_text, token_count"
                        ") VALUES ($1,1,$2,0,$3,$4,$4,$4,8) RETURNING id",
                        doc_id,
                        index,
                        len(content),
                        content,
                    )
                )
                chunk_ids.append(chunk_id)
            ctx["chunk_ids"] = chunk_ids

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        get_settings.cache_clear()
        ctx["owner"] = owner
        ctx["runtime"] = runtime
        yield ctx
    finally:
        try:
            get_settings.cache_clear()
            async with owner.transaction():
                if ctx["doc_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.audit_logs WHERE target_type='faq' "
                        "AND (detail->>'documentId') = $1",
                        str(ctx["doc_id"]),
                    )
                if ctx["admin_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id=$1", ctx["admin_id"]
                    )
                    await owner.execute(
                        "DELETE FROM public.audit_logs WHERE actor_id=$1", ctx["admin_id"]
                    )
                if ctx["admin_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.faqs WHERE created_by=$1", ctx["admin_id"]
                    )
                    await owner.execute(
                        "DELETE FROM public.standard_questions WHERE reviewed_by=$1",
                        ctx["admin_id"],
                    )
                if ctx["doc_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.documents WHERE id=$1", ctx["doc_id"]
                    )
                if ctx["topic_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.topics WHERE id=$1", ctx["topic_id"]
                    )
                if ctx["dept_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.departments WHERE id=$1", ctx["dept_id"]
                    )
                if ctx["admin_id"] is not None:
                    await owner.execute(
                        "DELETE FROM public.users WHERE id=$1", ctx["admin_id"]
                    )
        finally:
            await runtime.close()
            await owner.close()


async def test_faq_lifecycle_source_stale_and_document_linkage(
    faq_pg: dict[str, Any],
) -> None:
    ctx = faq_pg
    owner: asyncpg.Connection = ctx["owner"]
    runtime: asyncpg.Connection = ctx["runtime"]
    admin_id = int(ctx["admin_id"])
    topic_id = int(ctx["topic_id"])
    doc_id = int(ctx["doc_id"])
    chunk_ids = list(ctx["chunk_ids"])
    key = str(uuid4())

    created_status, raw = await service.create_faq(
        body=_create_body(topic_id=topic_id, doc_id=doc_id, chunk_ids=chunk_ids),
        actor_id=admin_id,
        request_id="req-faq-create",
        path="/api/v1/admin/faqs",
        idempotency_key=key,
    )
    assert created_status == 201
    faq = FaqOut.model_validate(raw)
    assert faq.status == "draft"
    assert faq.enabled is False
    assert faq.revision == 1
    assert faq.chunk_ids == [str(value) for value in chunk_ids]
    assert faq.citation_count == 2
    faq_id = faq.id

    replay_status, replay_raw = await service.create_faq(
        body=_create_body(topic_id=topic_id, doc_id=doc_id, chunk_ids=chunk_ids),
        actor_id=admin_id,
        request_id="req-faq-create-replay",
        path="/api/v1/admin/faqs",
        idempotency_key=key,
    )
    assert replay_status == 201
    assert FaqOut.model_validate(replay_raw).id == faq_id
    assert await owner.fetchval("SELECT count(*) FROM public.faqs WHERE id=$1", int(faq_id)) == 1

    listed = await service.list_faqs(
        keyword="学生社区",
        topic_id=str(topic_id),
        status="draft",
        page=1,
        page_size=20,
    )
    assert listed.total == 1 and listed.items[0].id == faq_id

    published = await service.patch_faq(
        raw_id=faq_id,
        body=FaqPatch.model_validate({"status": "published"}),
        if_match="1",
        actor_id=admin_id,
        request_id="req-faq-publish",
    )
    assert published.status == "published"
    assert published.enabled is True
    assert published.revision == 2
    assert published.reviewed_by == str(admin_id)
    assert published.reviewed_at is not None

    with pytest.raises(AppError) as published_delete:
        await service.delete_faq(
            raw_id=faq_id,
            if_match="2",
            actor_id=admin_id,
            request_id="req-faq-delete-published",
        )
    assert published_delete.value.status_code == 409
    assert published_delete.value.code == "INVALID_TRANSITION"

    reviewed = await service.patch_faq(
        raw_id=faq_id,
        body=FaqPatch.model_validate(
            {"answer": "更新依据[1]与[2]。", "chunkIds": [str(value) for value in chunk_ids]}
        ),
        if_match="2",
        actor_id=admin_id,
        request_id="req-faq-edit",
    )
    assert reviewed.status == "review"
    assert reviewed.enabled is False
    assert reviewed.reviewed_by is None
    assert reviewed.reviewed_at is None
    assert reviewed.revision == 3

    republished = await service.patch_faq(
        raw_id=faq_id,
        body=FaqPatch.model_validate({"status": "published"}),
        if_match="3",
        actor_id=admin_id,
        request_id="req-faq-republish",
    )
    assert republished.status == "published" and republished.revision == 4

    before_faq = await owner.fetchrow(
        "SELECT updated_at, revision FROM public.faqs WHERE id=$1", int(faq_id)
    )
    await runtime.execute(
        "UPDATE public.documents SET publish_status='disabled', revision=revision+1 WHERE id=$1",
        doc_id,
    )
    after_disable = await owner.fetchrow(
        "SELECT status, enabled, revision, reviewed_by, reviewed_at, updated_at "
        "FROM public.faqs WHERE id=$1",
        int(faq_id),
    )
    assert after_disable["status"] == "review"
    assert after_disable["enabled"] is False
    assert after_disable["revision"] == 5
    assert after_disable["reviewed_by"] is None
    assert after_disable["reviewed_at"] is None
    assert after_disable["updated_at"] > before_faq["updated_at"]
    review_audit = await owner.fetchrow(
        "SELECT actor_id, detail FROM public.audit_logs "
        "WHERE action='faq.review' AND target_type='faq' AND target_id=$1 "
        "AND actor_id IS NULL AND detail->>'reason' = 'source_disabled'",
        int(faq_id),
    )
    assert review_audit is not None
    assert review_audit["actor_id"] is None
    audit_detail = review_audit["detail"]
    if isinstance(audit_detail, str):
        audit_detail = json.loads(audit_detail)
    assert audit_detail["reason"] == "source_disabled"

    with pytest.raises(AppError) as stale:
        await service.patch_faq(
            raw_id=faq_id,
            body=FaqPatch.model_validate({"status": "published"}),
            if_match="5",
            actor_id=admin_id,
            request_id="req-faq-stale-publish",
        )
    assert stale.value.status_code == 409
    assert stale.value.code == "SOURCE_STALE"

    await service.delete_faq(
        raw_id=faq_id,
        if_match="5",
        actor_id=admin_id,
        request_id="req-faq-delete",
    )
    archived = await owner.fetchrow(
        "SELECT status, enabled, deleted_at FROM public.faqs WHERE id=$1", int(faq_id)
    )
    assert archived["status"] == "disabled"
    assert archived["enabled"] is False
    assert archived["deleted_at"] is not None
    with pytest.raises(AppError) as hidden:
        await service.get_faq(faq_id)
    assert hidden.value.status_code == 404
    empty_after_archive = await service.list_faqs(
        keyword=None, topic_id=str(topic_id), status=None, page=1, page_size=20
    )
    assert empty_after_archive.total == 0
    assert await owner.fetchval(
        "SELECT count(*) FROM public.audit_logs "
        "WHERE action='faq.delete' AND target_type='faq' AND target_id=$1",
        int(faq_id),
    ) == 1


async def test_archived_faq_keeps_terminal_message_and_citation(
    faq_pg: dict[str, Any],
) -> None:
    """被终态回答与引用快照引用的 FAQ 软删除后不触碰 chat_messages，历史引用原样保留。"""
    ctx = faq_pg
    owner: asyncpg.Connection = ctx["owner"]
    runtime: asyncpg.Connection = ctx["runtime"]
    admin_id = int(ctx["admin_id"])
    topic_id = int(ctx["topic_id"])
    doc_id = int(ctx["doc_id"])
    chunk_ids = list(ctx["chunk_ids"])
    single_chunk = [chunk_ids[0]]
    body = FaqCreate.model_validate(
        {
            "question": "学生社区入住需要什么材料？",
            "answer": "应提交入住申请表[1]。",
            "topicId": str(topic_id),
            "documentId": str(doc_id),
            "versionNo": 1,
            "chunkIds": [str(value) for value in single_chunk],
        }
    )
    _status, raw = await service.create_faq(
        body=body,
        actor_id=admin_id,
        request_id="req-faq-ref-create",
        path="/api/v1/admin/faqs",
        idempotency_key=str(uuid4()),
    )
    faq = FaqOut.model_validate(raw)
    faq_id = int(faq.id)
    published = await service.patch_faq(
        raw_id=faq.id,
        body=FaqPatch.model_validate({"status": "published"}),
        if_match="1",
        actor_id=admin_id,
        request_id="req-faq-ref-publish",
    )
    assert published.status == "published"
    await service.patch_faq(
        raw_id=faq.id,
        body=FaqPatch.model_validate({"status": "disabled"}),
        if_match="2",
        actor_id=admin_id,
        request_id="req-faq-ref-disable",
    )

    user_id = int(
        await owner.fetchval(
            "INSERT INTO public.users(username,password_hash,role,nickname) "
            "VALUES($1,'synthetic','user','引用测试用户') RETURNING id",
            f"faq_ref_user_{uuid4().hex[:8]}",
        )
    )
    session_id = int(
        await owner.fetchval(
            "INSERT INTO public.chat_sessions(user_id,title) "
            "VALUES($1,'引用测试会话') RETURNING id",
            user_id,
        )
    )
    async with owner.transaction():
        question_message = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages"
                "(session_id,role,seq_no,client_request_id,content,status) "
                "VALUES($1,'user',1,$2,'入住材料？','done') RETURNING id",
                session_id,
                str(uuid4()),
            )
        )
        answer_message = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages"
                "(session_id,role,seq_no,reply_to,status,outcome,content,faq_id,finished_at) "
                "VALUES($1,'assistant',2,$2,'done','answered','应提交入住申请表[1]。',$3,now()) "
                "RETURNING id",
                session_id,
                question_message,
                faq_id,
            )
        )
        citation_id = int(
            await owner.fetchval(
                "INSERT INTO public.message_citations"
                "(message_id,chunk_id,document_id,version_no,doc_title,rank,score,excerpt) "
                "VALUES($1,$2,$3,1,'入住材料说明',1,0.9,'应提交入住申请表') RETURNING id",
                answer_message,
                chunk_ids[0],
                doc_id,
            )
        )

    # 运行角色仅有 SELECT/受控列 UPDATE，无物理 DELETE 权限。
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("DELETE FROM public.faqs WHERE id=$1", faq_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute(
            "UPDATE public.faqs SET created_by=$2 WHERE id=$1", faq_id, admin_id
        )

    # 非 FAQ 的文档停用/发布更新触发 review_faqs_on_document_change 时，
    # 运行角色仅需触发器显式 SET 的列权限（updated_at 由 BEFORE UPDATE 触发器维护，无需列授权）。
    async with runtime.transaction():
        await runtime.execute(
            "UPDATE public.documents SET status = 'ready', revision = revision + 1 WHERE id=$1",
            doc_id,
        )
        await runtime.execute(
            "UPDATE public.documents SET publish_status = 'disabled', revision = revision + 1 "
            "WHERE id=$1",
            doc_id,
        )
        await runtime.execute(
            "UPDATE public.documents SET publish_status = 'published', revision = revision + 1 "
            "WHERE id=$1",
            doc_id,
        )

    await service.delete_faq(
        raw_id=faq.id,
        if_match="3",
        actor_id=admin_id,
        request_id="req-faq-ref-delete",
    )

    row = await owner.fetchrow(
        "SELECT status, faq_id, content FROM public.chat_messages WHERE id=$1", answer_message
    )
    assert row["status"] == "done" and int(row["faq_id"]) == faq_id
    assert row["content"] == "应提交入住申请表[1]。"
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.message_citations WHERE id=$1", citation_id
        )
        == 1
    )
    archived = await owner.fetchrow(
        "SELECT status, enabled, deleted_at FROM public.faqs WHERE id=$1", faq_id
    )
    assert archived["status"] == "disabled" and archived["deleted_at"] is not None

    # 夹具兜底清理前先清引用，避免 chat_messages.faq_id RESTRICT 阻塞物理删除。
    await owner.execute("DELETE FROM public.message_citations WHERE id=$1", citation_id)
    await owner.execute(
        "DELETE FROM public.chat_messages WHERE id IN ($1,$2)", question_message, answer_message
    )
    await owner.execute("DELETE FROM public.chat_sessions WHERE id=$1", session_id)
    await owner.execute("DELETE FROM public.users WHERE id=$1", user_id)

@pytest.mark.parametrize("available", [True, False])
async def test_publish_embeds_reviewed_question_outside_db(
    faq_pg: dict[str, Any], monkeypatch: pytest.MonkeyPatch, available: bool
) -> None:
    body = _create_body(
        topic_id=faq_pg["topic_id"], doc_id=faq_pg["doc_id"], chunk_ids=faq_pg["chunk_ids"]
    )
    _, raw = await service.create_faq(
        body=body, actor_id=faq_pg["admin_id"], request_id="faq-create",
        path="/api/v1/admin/faqs", idempotency_key=str(uuid4())
    )
    faq = FaqOut.model_validate(raw)
    calls = []

    class Embedding:
        model_id = "BAAI/bge-m3"

        async def embed_query(self, text: str) -> list[float]:
            calls.append(text)
            # 独立会话应可立刻锁定该草稿，发布流程不能跨推理持锁。
            async with faq_pg["owner"].transaction():
                await faq_pg["owner"].fetchval(
                    "SELECT id FROM public.faqs WHERE id=$1 FOR UPDATE NOWAIT", int(faq.id)
                )
            if not available:
                raise TimeoutError
            return [1.0] + [0.0] * 1023

    monkeypatch.setattr(service, "build_embedding_port", lambda settings: Embedding())
    published = await service.patch_faq(
        raw_id=faq.id, body=FaqPatch.model_validate({"status": "published"}),
        if_match="1", actor_id=faq_pg["admin_id"], request_id="faq-publish"
    )
    assert calls == [body.question]
    assert published.status == "published"
    vector = await faq_pg["owner"].fetchrow(
        "SELECT vector_dims(embedding),embedding_model FROM public.faqs WHERE id=$1", int(faq.id)
    )
    assert tuple(vector) == ((1024, Embedding.model_id) if available else (None, None))
    await service.patch_faq(
        raw_id=faq.id, body=FaqPatch.model_validate({"question": "修订后的测试问题"}),
        if_match="2", actor_id=faq_pg["admin_id"], request_id="faq-edit"
    )
    assert await faq_pg["owner"].fetchval(
        "SELECT embedding IS NULL AND embedding_model IS NULL FROM public.faqs WHERE id=$1",
        int(faq.id),
    )


@pytest.mark.parametrize("target_status", ["disabled", "review"])
async def test_status_only_transition_preserves_embedding(
    faq_pg: dict[str, Any], monkeypatch: pytest.MonkeyPatch, target_status: str
) -> None:
    body = _create_body(
        topic_id=faq_pg["topic_id"], doc_id=faq_pg["doc_id"], chunk_ids=faq_pg["chunk_ids"]
    )
    body = body.model_copy(update={"question": f"{body.question}（状态流转{target_status}）"})
    _, raw = await service.create_faq(
        body=body, actor_id=faq_pg["admin_id"], request_id="faq-create-vec",
        path="/api/v1/admin/faqs", idempotency_key=str(uuid4())
    )
    faq = FaqOut.model_validate(raw)

    class Embedding:
        model_id = "BAAI/bge-m3"

        async def embed_query(self, text: str) -> list[float]:
            return [1.0] + [0.0] * 1023

    monkeypatch.setattr(service, "build_embedding_port", lambda settings: Embedding())
    await service.patch_faq(
        raw_id=faq.id, body=FaqPatch.model_validate({"status": "published"}),
        if_match="1", actor_id=faq_pg["admin_id"], request_id="faq-publish-vec"
    )
    await service.patch_faq(
        raw_id=faq.id, body=FaqPatch.model_validate({"status": target_status}),
        if_match="2", actor_id=faq_pg["admin_id"], request_id=f"faq-{target_status}"
    )
    kept = await faq_pg["owner"].fetchrow(
        "SELECT vector_dims(embedding), embedding_model FROM public.faqs WHERE id=$1",
        int(faq.id),
    )
    assert tuple(kept) == (1024, Embedding.model_id)
