"""向量空间原子切换/MVCC/回滚与草稿 H7 事务外回填真实 PG 集成测试。"""

from __future__ import annotations

import asyncio
import hashlib
import math
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from conftest import run_alembic

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents import backfill, service, vector_space
from app.modules.documents.parsing import embed_text, vector_literal
from app.modules.documents.schemas import EditChunkRequest, PublishRequest


def _toy_vec(text: str, model_id: str) -> list[float]:
    vec = [0.0] * 1024
    compact = "".join(text.split())
    grams = [compact[i : i + 2] for i in range(max(1, len(compact) - 1))] or [compact]
    for gram in grams:
        digest = hashlib.sha256(f"{model_id}|{gram}".encode()).digest()
        idx = int.from_bytes(digest[:2], "big") % 1024
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class _ToyBgeEmbedder:
    def __init__(self, *, model_id: str = "BAAI/bge-m3", **_: Any) -> None:
        self.model_id = model_id

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [_toy_vec(t, self.model_id) for t in texts]


async def _fake_backfill_vectors(texts: list[str], settings: Any, *, model_id: str | None = None):
    target = model_id or "local-hash-v1"
    return [_toy_vec(t, target) for t in texts]


async def _insert_doc(
    owner: asyncpg.Connection,
    *,
    admin_id: int,
    dept_id: int,
    topic_id: int,
    title: str,
    contents: list[str],
    published: bool,
    extracted_text: str | None = None,
) -> int:
    doc_id = int(
        await owner.fetchval(
            "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, status, "
            "publish_status, candidate_version) VALUES ($1, $2, $3, $4, 'ready', $5, NULL) "
            "RETURNING id",
            title,
            dept_id,
            topic_id,
            admin_id,
            "published" if published else "draft",
        )
    )
    source_url = f"https://www.dgut.edu.cn/test/{uuid4().hex[:12]}"
    full_text = extracted_text if extracted_text is not None else "".join(contents)
    await owner.execute(
        "INSERT INTO public.document_versions (document_id, version_no, change_type, "
        "created_by, title, dept_id, topic_id, file_name, file_type, file_size, file_hash, "
        "storage_path, source_url, issued_on, grades, campuses, status, stage, progress, "
        "chunk_count, embedding_model, published_at, extracted_text) VALUES ($1, 1, $2, $3, $4, "
        "$5, $6, 'seed.pdf', 'pdf', 100, $7, 'test/seed.pdf', $8, '2026-01-01', "
        "ARRAY[2025]::smallint[], ARRAY['松山湖']::text[], 'ready', 'ready', 100, $9, "
        "'local-hash-v1', CASE WHEN $10 THEN now() ELSE NULL END, $11)",
        doc_id,
        "upload" if published else "chunk_edit",
        admin_id,
        title,
        dept_id,
        topic_id,
        hashlib.sha256(title.encode("utf-8")).hexdigest(),
        source_url,
        len(contents),
        published,
        full_text,
    )
    for idx, content in enumerate(contents, start=1):
        stext, tokens = service.search_index_fields(content)
        await owner.execute(
            "INSERT INTO public.chunks (document_id, version_no, chunk_index, "
            "section_title, char_start, char_end, source_text, content, search_text, "
            "token_count, embedding, embedding_model) VALUES ($1, 1, $2, '第三条', 0, $3, $4, $4, "
            "$5, $6, $7::text::vector, 'local-hash-v1')",
            doc_id,
            idx,
            len(content),
            content,
            stext,
            tokens,
            vector_literal(embed_text(content)),
        )
    if published:
        await owner.execute(
            "UPDATE public.documents SET current_version = 1, candidate_version = NULL "
            "WHERE id = $1",
            doc_id,
        )
    else:
        await owner.execute(
            "UPDATE public.documents SET candidate_version = 1 WHERE id = $1",
            doc_id,
        )
    return doc_id


async def test_vector_space_cutover_mvcc_rollback_and_chunk_h7_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = migrated_database
    await asyncio.to_thread(run_alembic, suite.migration_url, "upgrade", "head")

    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://127.0.0.1:8081")
    monkeypatch.setenv("EMBEDDING_MODEL", "BAAI/bge-m3")
    monkeypatch.setenv("MODEL_SERVICE_INSECURE_HOSTS", "")
    get_settings.cache_clear()

    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    rt = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    reader = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)

    doc_ids: list[int] = []
    user_ids: list[int] = []
    dept_ids: list[int] = []
    topic_ids: list[int] = []
    baseline_audit_max = 0
    baseline_batch_max = 0
    initial_state: dict[str, Any] | None = None
    pre_vectors: list[dict[str, Any]] = []

    try:
        assert await rt.fetchval("SELECT current_user") == "campusqa_app"
        initial_state = dict(
            await owner.fetchrow("SELECT * FROM public.embedding_space_state WHERE id = 1")
        )
        baseline_audit_max = int(
            await owner.fetchval("SELECT COALESCE(MAX(id), 0) FROM public.audit_logs")
        )
        baseline_batch_max = int(
            await owner.fetchval(
                "SELECT COALESCE(MAX(id), 0) FROM public.embedding_rebuild_batches"
            )
        )
        pre_vectors = [
            dict(r)
            for r in await owner.fetch(
                "SELECT id, embedding::text AS emb, embedding_model FROM public.chunks"
            )
        ]

        admin_id = int(
            await owner.fetchval(
                "INSERT INTO public.users (username, password_hash, role, nickname) "
                "VALUES ($1, 'synthetic', 'admin', $2) RETURNING id",
                f"vspace_admin_{uuid4().hex[:8]}",
                "向量切量管理员",
            )
        )
        user_ids.append(admin_id)
        dict_suffix = uuid4().hex[:8]
        dept_id = int(
            await owner.fetchval(
                "INSERT INTO public.departments (name, sort_order) VALUES ($1, 0) RETURNING id",
                f"G3A切量自测部门{dict_suffix}",
            )
        )
        dept_ids.append(dept_id)
        topic_id = int(
            await owner.fetchval(
                "INSERT INTO public.topics (name, sort_order) VALUES ($1, 0) RETURNING id",
                f"G3A切量自测主题{dict_suffix}",
            )
        )
        topic_ids.append(topic_id)

        titles = ["松湖甲项奖学金实施细则", "松湖乙项学籍异动管理规定", "松湖丙项宿舍管理办法"]
        for i, title in enumerate(titles):
            doc_ids.append(
                await _insert_doc(
                    owner,
                    admin_id=admin_id,
                    dept_id=dept_id,
                    topic_id=topic_id,
                    title=title,
                    contents=[
                        f"{title}第一条 申请条件与办理流程第{i + 1}款。",
                        f"{title}第二条 审核材料与时限说明第{i + 1}款。",
                        f"{title}第三条 监督申诉渠道补充说明第{i + 1}款。",
                    ],
                    published=True,
                )
            )

        monkeypatch.setattr(backfill, "embed_texts_async", _fake_backfill_vectors)
        monkeypatch.setattr(vector_space, "BgeM3Embedding", _ToyBgeEmbedder)

        st0 = await vector_space.get_space_status()
        assert st0["activeModelId"] == initial_state["active_model_id"]
        if initial_state["active_model_id"] != "local-hash-v1":
            pytest.fail("初始激活空间应为迁移种子 local-hash-v1")

        started = await vector_space.start_space_batch(target_model="BAAI/bge-m3")
        assert started["targetModelId"] == "BAAI/bge-m3"
        with pytest.raises(AppError):
            await vector_space.start_space_batch(target_model="BAAI/bge-m3")
        with pytest.raises(AppError):
            await vector_space.switch_space()

        for _ in range(50):
            if not await backfill.process_shadow_embedding_backfill_once(128):
                break
        st1 = await vector_space.get_space_status()
        assert st1["scope"]["total"] > 0
        assert st1["scope"]["shadowReady"] == st1["scope"]["total"]

        before_rows = await owner.fetch(
            "SELECT id, embedding::text AS emb FROM public.chunks "
            "WHERE document_id = ANY($1::bigint[]) ORDER BY id",
            doc_ids,
        )
        before_emb_by_id = {int(r["id"]): r["emb"] for r in before_rows}
        our_models_before = await owner.fetch(
            "SELECT embedding_model FROM public.chunks WHERE document_id = ANY($1::bigint[])",
            doc_ids,
        )
        assert {r["embedding_model"] for r in our_models_before} == {"local-hash-v1"}

        probe = await vector_space.probe_space_batch(min_doc_recall_at_5=0.5)
        assert probe["passed"] is True and probe["docRecallAt5"] >= 0.5

        async with reader.transaction(isolation="repeatable_read", readonly=True):
            snap_active = await reader.fetchval(
                "SELECT active_model_id FROM public.embedding_space_state WHERE id = 1"
            )
            assert snap_active == "local-hash-v1"

            switched = await vector_space.switch_space()
            assert switched["toModelId"] == "BAAI/bge-m3"
            assert switched["swappedCount"] == st1["scope"]["total"]

            still_old_ptr = await reader.fetchval(
                "SELECT active_model_id FROM public.embedding_space_state WHERE id = 1"
            )
            after_in_old_tx = await reader.fetch(
                "SELECT embedding_model FROM public.chunks WHERE document_id = ANY($1::bigint[])",
                doc_ids,
            )
            assert still_old_ptr == "local-hash-v1"
            assert {r["embedding_model"] for r in after_in_old_tx} == {"local-hash-v1"}

        st_after = await vector_space.get_space_status()
        assert st_after["activeModelId"] == "BAAI/bge-m3" and st_after["spaceStatus"] == "stable"
        after_rows = await owner.fetch(
            "SELECT id, embedding::text AS emb, embedding_model, shadow_embedding::text AS semb, "
            "shadow_embedding_model FROM public.chunks WHERE document_id = ANY($1::bigint[])",
            doc_ids,
        )
        for r in after_rows:
            cid = int(r["id"])
            assert r["embedding_model"] == "BAAI/bge-m3"
            assert r["shadow_embedding_model"] == "local-hash-v1"
            assert r["semb"] == before_emb_by_id[cid]

        assert await service.load_active_model_id(rt) == "BAAI/bge-m3"

        rolled = await vector_space.rollback_space()
        assert rolled["rolledBackTo"] == "local-hash-v1"
        st_rb = await vector_space.get_space_status()
        assert st_rb["activeModelId"] == "local-hash-v1" and st_rb["standbyModelId"] is None
        rb_rows = await owner.fetch(
            "SELECT id, embedding::text AS emb, embedding_model FROM public.chunks "
            "WHERE document_id = ANY($1::bigint[]) ORDER BY id",
            doc_ids,
        )
        for r in rb_rows:
            assert r["embedding_model"] == "local-hash-v1"
            assert r["emb"] == before_emb_by_id[int(r["id"])]
        with pytest.raises(AppError):
            await vector_space.rollback_space()

        # H7：CRUD 短事务置脏不调 HTTP，发布被 409 拦，Worker 回填不增块 revision 后可发布。
        draft_texts = ["原始草稿块一。", "原始草稿块二。", "原始草稿块三。"]
        draft_doc_id = await _insert_doc(
            owner,
            admin_id=admin_id,
            dept_id=dept_id,
            topic_id=topic_id,
            title="草稿切量测试办法",
            contents=draft_texts,
            published=False,
            extracted_text="".join(draft_texts),
        )
        doc_ids.append(draft_doc_id)
        chunk_row = await owner.fetchrow(
            "SELECT id, revision FROM public.chunks WHERE document_id = $1 "
            "AND NOT is_deleted ORDER BY chunk_index LIMIT 1",
            draft_doc_id,
        )
        forbidden_embed = AsyncMock(side_effect=AssertionError("CRUD 内禁止远程嵌入"))
        monkeypatch.setattr(service, "embed_texts_async", forbidden_embed)

        edited = await service.edit_chunk(
            chunk_id=str(chunk_row["id"]),
            body=EditChunkRequest(content="人工修改后的松湖资助条件正文。", reason="H7验证"),
            actor_id=admin_id,
            request_id="req-h7-edit",
            if_match=str(chunk_row["revision"]),
        )
        post_rev = int(edited["revision"])
        db_row = await owner.fetchrow(
            "SELECT embedding, revision FROM public.chunks WHERE id = $1", chunk_row["id"]
        )
        assert db_row["embedding"] is None and int(db_row["revision"]) == post_rev

        detail_rev = await owner.fetchval(
            "SELECT revision FROM public.documents WHERE id = $1", draft_doc_id
        )
        with pytest.raises(AppError) as pub_err:
            await service.publish_document(
                document_id=str(draft_doc_id),
                body=PublishRequest.model_validate(
                {"versionNo": 1, "longTermValidConfirmed": True, "scopeVerified": True}
            ),
                actor_id=admin_id,
                request_id="req-h7-pub-blocked",
                if_match=str(detail_rev),
            )
        assert pub_err.value.status_code == 409 and pub_err.value.code == "NOT_READY"

        target_chunk_id = int(chunk_row["id"])

        async def _concurrent_edit_embed(texts, settings, *, model_id=None):
            vecs = await _fake_backfill_vectors(texts, settings, model_id=model_id)
            await owner.execute(
                "UPDATE public.chunks SET content = content || '追加字' WHERE id = $1",
                target_chunk_id,
            )
            return vecs

        monkeypatch.setattr(backfill, "embed_texts_async", _concurrent_edit_embed)
        assert await backfill.process_main_embedding_backfill_once(128) is True
        still_dirty = await owner.fetchval(
            "SELECT embedding FROM public.chunks WHERE id = $1", target_chunk_id
        )
        assert still_dirty is None, "md5 不匹配时过期向量必须被拒绝写入"

        monkeypatch.setattr(backfill, "embed_texts_async", _fake_backfill_vectors)
        for _ in range(20):
            if not await backfill.process_main_embedding_backfill_once(128):
                break
        ready_row = await owner.fetchrow(
            "SELECT embedding, revision, embedding_model FROM public.chunks WHERE id = $1",
            target_chunk_id,
        )
        assert ready_row["embedding"] is not None
        assert int(ready_row["revision"]) == post_rev
        assert ready_row["embedding_model"] == "local-hash-v1"

        fresh_rev = await owner.fetchval(
            "SELECT revision FROM public.documents WHERE id = $1", draft_doc_id
        )
        published = await service.publish_document(
            document_id=str(draft_doc_id),
            body=PublishRequest.model_validate(
                {"versionNo": 1, "longTermValidConfirmed": True, "scopeVerified": True}
            ),
            actor_id=admin_id,
            request_id="req-h7-pub-ok",
            if_match=str(fresh_rev),
        )
        assert published.publish_status == "published"
    finally:
        async with owner.transaction():
            if initial_state is not None:
                await owner.execute(
                    "UPDATE public.embedding_space_state SET active_model_id = $1, "
                    "standby_model_id = $2, status = $3, revision = revision + 1 WHERE id = 1",
                    initial_state["active_model_id"],
                    initial_state["standby_model_id"],
                    initial_state["status"],
                )
            await owner.execute(
                "DELETE FROM public.embedding_rebuild_batches WHERE id > $1",
                baseline_batch_max,
            )
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE id > $1", baseline_audit_max
            )
            if doc_ids:
                await owner.execute(
                    "UPDATE public.documents SET current_version = NULL, candidate_version = NULL "
                    "WHERE id = ANY($1::bigint[])",
                    doc_ids,
                )
                await owner.execute(
                    "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])", doc_ids
                )
                await owner.execute(
                    "DELETE FROM public.document_versions WHERE document_id = ANY($1::bigint[])",
                    doc_ids,
                )
                await owner.execute(
                    "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
                )
            for row in pre_vectors:
                await owner.execute(
                    "UPDATE public.chunks SET embedding = $2::text::vector, embedding_model = $3 "
                    "WHERE id = $1",
                    row["id"],
                    row["emb"],
                    row["embedding_model"],
                )
            if topic_ids:
                await owner.execute(
                    "DELETE FROM public.topics WHERE id = ANY($1::bigint[])", topic_ids
                )
            if dept_ids:
                await owner.execute(
                    "DELETE FROM public.departments WHERE id = ANY($1::bigint[])", dept_ids
                )
            if user_ids:
                await owner.execute(
                    "DELETE FROM public.users WHERE id = ANY($1::bigint[])", user_ids
                )
        await owner.close()
        await rt.close()
        await reader.close()
        get_settings.cache_clear()
