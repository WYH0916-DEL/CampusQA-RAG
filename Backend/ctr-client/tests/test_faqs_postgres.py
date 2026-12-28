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

    await owner.execute(
        "UPDATE public.documents SET publish_status='disabled', revision=revision+1 WHERE id=$1",
        doc_id,
    )
    after_disable = await owner.fetchrow(
        "SELECT status, enabled, revision, reviewed_by, reviewed_at "
        "FROM public.faqs WHERE id=$1",
        int(faq_id),
    )
    assert after_disable["status"] == "review"
    assert after_disable["enabled"] is False
    assert after_disable["revision"] == 5
    assert after_disable["reviewed_by"] is None
    assert after_disable["reviewed_at"] is None
    review_audit = await owner.fetchrow(
        "SELECT actor_id, detail FROM public.audit_logs "
        "WHERE action='faq.review' AND target_type='faq' AND target_id=$1",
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
    assert await owner.fetchval("SELECT count(*) FROM public.faqs WHERE id=$1", int(faq_id)) == 0
    assert await owner.fetchval(
        "SELECT count(*) FROM public.audit_logs "
        "WHERE action='faq.delete' AND target_type='faq' AND target_id=$1",
        int(faq_id),
    ) == 1
