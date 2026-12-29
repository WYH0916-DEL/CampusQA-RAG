"""FR-U12（全文检索 AC-U12-01/02/04）与 FR-U04（主题启停可见性）隔离真库验收测试。"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url

from app.core.config import get_settings
from app.modules.knowledge.repository import PostgresKnowledgeRepository
from app.modules.knowledge.service import KnowledgeService


def _tokens_text(text: str) -> str:
    features: list[str] = []
    for token in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", text.lower()):
        if ord(token[0]) < 128:
            features.append(token)
        elif len(token) == 1:
            features.append(token)
        else:
            features.extend(token[i : i + 2] for i in range(len(token) - 1))
    return " ".join(features)


@pytest.fixture
async def kb_fr_env(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_user_database
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    suffix = uuid4().hex[:8]
    ctx: dict[str, Any] = {"owner": owner, "runtime": runtime}
    ctx["runtime_url"] = suite.runtime_url
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        async with owner.transaction():
            uid = int(
                await owner.fetchval(
                    "INSERT INTO public.users(username,password_hash,role,nickname) "
                    "VALUES($1,'synthetic','admin','FR测试管理员') RETURNING id",
                    f"fr_u12_admin_{suffix}",
                )
            )
            dept_a = int(
                await owner.fetchval(
                    "INSERT INTO public.departments(name,sort_order,enabled) "
                    "VALUES($1,991,true) RETURNING id",
                    f"FR部门甲_{suffix}",
                )
            )
            dept_b = int(
                await owner.fetchval(
                    "INSERT INTO public.departments(name,sort_order,enabled) "
                    "VALUES($1,992,true) RETURNING id",
                    f"FR部门乙_{suffix}",
                )
            )
            topic_new = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,991,true) RETURNING id",
                    f"新增主题_{suffix}",
                )
            )
            topic_off = int(
                await owner.fetchval(
                    "INSERT INTO public.topics(name,sort_order,enabled) "
                    "VALUES($1,992,false) RETURNING id",
                    f"停用主题_{suffix}",
                )
            )
            ctx.update(
                uid=uid,
                dept_a=dept_a,
                dept_b=dept_b,
                topic_new=topic_new,
                topic_off=topic_off,
            )
            doc_ids: dict[str, int] = {}
            for key, title, dept, topic, content in [
                (
                    "a",
                    "本科生转专业实施办法",
                    dept_a,
                    topic_new,
                    "学生申请转专业须在一年级第二学期提交转专业申请表。",
                ),
                ("b", "后勤宿舍调整细则", dept_b, topic_new, "宿舍转专业配套床位调整流程说明。"),
            ]:
                did = int(
                    await owner.fetchval(
                        "INSERT INTO public.documents(title,dept_id,topic_id,uploaded_by,"
                        "current_version,status,publish_status) "
                        "VALUES($1,$2,$3,$4,1,'ready','published') RETURNING id",
                        f"{title}_{suffix}",
                        dept,
                        topic,
                        uid,
                    )
                )
                await owner.execute(
                    "INSERT INTO public.document_versions(document_id,version_no,change_type,"
                    "created_by,title,dept_id,topic_id,file_name,file_type,file_size,file_hash,"
                    "storage_path,status,stage,progress,chunk_count,valid_from,published_at) "
                    "VALUES($1,1,'upload',$2,$3,$4,$5,'fr.pdf','pdf',100,$6,$7,"
                    "'ready','ready',100,1,DATE '2020-01-01',now())",
                    did,
                    uid,
                    f"{title}_{suffix}",
                    dept,
                    topic,
                    "b" * 64,
                    f"fr/{suffix}-{key}.pdf",
                )
                search_text = _tokens_text(f"{title} {content}")
                await owner.execute(
                    "INSERT INTO public.chunks(document_id,version_no,chunk_index,section_title,"
                    "char_start,char_end,source_text,content,search_text,token_count) "
                    "VALUES($1,1,1,'第二章 申请',0,$2,$3,$3,$4,$5)",
                    did,
                    len(content),
                    content,
                    search_text,
                    max(1, len(search_text.split())),
                )
                doc_ids[key] = did
            ctx["doc_ids"] = doc_ids

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        get_settings.cache_clear()
        yield ctx
    finally:
        get_settings.cache_clear()
        try:
            async with owner.transaction():
                for did in ctx.get("doc_ids", {}).values():
                    await owner.execute("DELETE FROM public.chunks WHERE document_id=$1", did)
                    await owner.execute(
                        "UPDATE public.documents SET current_version=NULL, candidate_version=NULL "
                        "WHERE id=$1",
                        did,
                    )
                    await owner.execute(
                        "DELETE FROM public.document_versions WHERE document_id=$1", did
                    )
                    await owner.execute("DELETE FROM public.documents WHERE id=$1", did)
                for key in ("topic_new", "topic_off"):
                    if ctx.get(key):
                        await owner.execute("DELETE FROM public.topics WHERE id=$1", ctx[key])
                for key in ("dept_a", "dept_b"):
                    if ctx.get(key):
                        await owner.execute("DELETE FROM public.departments WHERE id=$1", ctx[key])
                if ctx.get("uid"):
                    await owner.execute("DELETE FROM public.users WHERE id=$1", ctx["uid"])
        finally:
            await runtime.close()
            await owner.close()


async def test_fr_u12_ac_real_pg_search_highlight_dept_filter_and_removal(
    kb_fr_env: dict[str, Any],
) -> None:
    repo = PostgresKnowledgeRepository(kb_fr_env["runtime_url"])
    service = KnowledgeService(repo)
    target_ids = {int(d) for d in kb_fr_env["doc_ids"].values()}

    all_res = await service.search_documents(
        q="转专业", dept_id=None, topic_id=None, page=1, page_size=20
    )
    matched = [item for item in all_res.items if int(item.document_id) in target_ids]
    assert {int(item.document_id) for item in matched} == target_ids
    for item in matched:
        assert item.highlights
        for start, end in item.highlights:
            assert item.snippet[start:end] == "转专业"

    dept_a_res = await service.search_documents(
        q="转专业",
        dept_id=str(kb_fr_env["dept_a"]),
        topic_id=None,
        page=1,
        page_size=20,
    )
    filtered = [item for item in dept_a_res.items if int(item.document_id) in target_ids]
    assert {int(item.document_id) for item in filtered} == {kb_fr_env["doc_ids"]["a"]}
    assert len(filtered) < len(matched)

    owner: asyncpg.Connection = kb_fr_env["owner"]
    doc_a = kb_fr_env["doc_ids"]["a"]
    await owner.execute(
        "UPDATE public.documents SET publish_status='disabled' WHERE id=$1", doc_a
    )
    after_disable = await service.search_documents(
        q="转专业", dept_id=None, topic_id=None, page=1, page_size=20
    )
    assert doc_a not in {int(item.document_id) for item in after_disable.items}

    await owner.execute(
        "UPDATE public.documents SET publish_status='published' WHERE id=$1", doc_a
    )
    await owner.execute(
        "UPDATE public.chunks SET is_deleted=true WHERE document_id=$1", doc_a
    )
    after_delete = await service.search_documents(
        q="转专业", dept_id=None, topic_id=None, page=1, page_size=20
    )
    assert doc_a not in {int(item.document_id) for item in after_delete.items}


async def test_fr_u12_ac04_document_deleted_exits_search_real_pg(
    kb_fr_env: dict[str, Any],
) -> None:
    repo = PostgresKnowledgeRepository(kb_fr_env["runtime_url"])
    service = KnowledgeService(repo)
    target_ids = {int(d) for d in kb_fr_env["doc_ids"].values()}
    doc_a = int(kb_fr_env["doc_ids"]["a"])
    runtime: asyncpg.Connection = kb_fr_env["runtime"]

    before = await service.search_documents(
        q="转专业", dept_id=None, topic_id=None, page=1, page_size=20
    )
    assert target_ids <= {int(item.document_id) for item in before.items}

    deleted = await runtime.fetchrow(
        "UPDATE public.documents SET publish_status='deleted', deleted_at=now(), "
        "revision=revision+1 WHERE id=$1 AND publish_status='published' "
        "RETURNING publish_status, is_deleted, deleted_at",
        doc_a,
    )
    assert deleted is not None
    assert deleted["publish_status"] == "deleted"
    assert deleted["is_deleted"] is True
    assert deleted["deleted_at"] is not None
    assert (
        await runtime.fetchval(
            "SELECT count(*) FROM public.chunks "
            "WHERE document_id=$1 AND NOT is_deleted",
            doc_a,
        )
        == 1
    )

    after_delete = await service.search_documents(
        q="转专业", dept_id=None, topic_id=None, page=1, page_size=20
    )
    remaining = {int(item.document_id) for item in after_delete.items} & target_ids
    assert doc_a not in remaining
    assert remaining == target_ids - {doc_a}


async def test_fr_u04_ac01_topic_enabled_visibility_real_pg(
    kb_fr_env: dict[str, Any],
) -> None:
    repo = PostgresKnowledgeRepository(kb_fr_env["runtime_url"])
    service = KnowledgeService(repo)
    topic_ids = {int(t.id) for t in await service.list_topics()}
    assert kb_fr_env["topic_new"] in topic_ids
    assert kb_fr_env["topic_off"] not in topic_ids
