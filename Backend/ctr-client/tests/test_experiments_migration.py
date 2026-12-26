"""0012_experiment_tables 迁移结构、权限、保护触发器与升降级往返真库测试（跑独立 migration 库）。"""

from __future__ import annotations

import asyncio
import json
from datetime import date

import asyncpg
import pytest
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from campusqa_shared.rag.config import RagConfig
from conftest import run_alembic

from app.core.config import Settings
from app.modules.experiments.freeze import (
    build_corpus_frozen_block,
    build_frozen_spec,
)

_EXP_TABLES = {"experiment_runs", "experiment_items", "experiment_ratings"}
_RAG_REVISION = "0011_rag_configs"
_EXP_REVISION = "0012_experiment_tables"
_HEAD_REVISION = "0013_embedding_space_switch"


def _sample_frozen_spec() -> str:
    corpus_state = {
        "snapshotId": "csnap_" + "a" * 64,
        "embeddingModels": ["m"],
        "documentCount": 1,
        "chunkCount": 2,
        "ready": True,
        "asOf": date(2026, 12, 25),
        "documents": [
            {
                "documentId": "1",
                "versionNo": 1,
                "fileHash": "a" * 64,
                "chunkCount": 2,
                "embeddingModels": ["m"],
            }
        ],
    }
    corpus_block = build_corpus_frozen_block(
        corpus_state, embedder_model_id="m", embedder_dimension=1024
    )
    frozen = build_frozen_spec(
        groups=["B", "C"],
        target_groups=["B", "C"],
        as_of=date(2026, 12, 25),
        question="学生奖学金申请条件",
        topic_id=None,
        config=RagConfig(),
        config_version_no=1,
        corpus_block=corpus_block,
        models_block={
            "provider": "deepseek",
            "modelId": "m",
            "modelConfigured": False,
            "maxTokens": 2048,
            "allowFailover": False,
        },
        settings=Settings(jwt_secret="s" * 40, database_url=""),
    )
    return json.dumps(frozen, ensure_ascii=False)


async def test_0012_migration_roundtrip_privileges_and_guards() -> None:
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    suite = load_test_database_suite("migration")
    migration_url = suite.migration_url

    owner, _ = await connect_test_database("migration", role="migration")
    runtime, _ = await connect_test_database("migration", role="runtime")
    uid: int | None = None
    run_ids: list[int] = []
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _RAG_REVISION)
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _RAG_REVISION
        for tbl in _EXP_TABLES:
            assert not await owner.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{tbl}")

        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _HEAD_REVISION
        for tbl in _EXP_TABLES:
            assert await owner.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{tbl}")
            assert await owner.fetchval(f"SELECT count(*) FROM public.{tbl}") == 0

        # campusqa_app 仅列级 INSERT/UPDATE 与表级 SELECT，无 DELETE/TRUNCATE/表级全列 UPDATE
        for tbl in _EXP_TABLES:
            assert await runtime.fetchval(
                "SELECT has_table_privilege(current_user, $1, 'SELECT')", f"public.{tbl}"
            )
            for priv in ("DELETE", "TRUNCATE", "UPDATE", "INSERT"):
                assert not await runtime.fetchval(
                    "SELECT has_table_privilege(current_user, $1, $2)", f"public.{tbl}", priv
                )

        uid = await owner.fetchval(
            "INSERT INTO public.users(username, password_hash, role) "
            "VALUES ('exp_mig_owner_test', 'x', 'admin') RETURNING id"
        )
        assert await owner.fetchval(
            "SELECT public.campusqa_valid_experiment_frozen_spec($1::jsonb)", _sample_frozen_spec()
        )

        frozen_json = _sample_frozen_spec()
        run_id = await owner.fetchval(
            "INSERT INTO public.experiment_runs "
            "(kind, status, question, groups, as_of, frozen_spec, estimated_calls, created_by) "
            "VALUES ('sandbox', 'queued', '学生奖学金申请条件', "
            "ARRAY['B','C'], $1, $2::jsonb, 3, $3) "
            "RETURNING id",
            date(2026, 12, 25),
            frozen_json,
            uid,
        )
        run_ids.append(run_id)

        # sandbox 禁止插入 A 组明细（触发器拦截）
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(
                "INSERT INTO public.experiment_items "
                "(run_id, group_code, status, citations_snapshot, stage_metrics) "
                "VALUES ($1, 'A', 'queued', '{}', '{}')",
                run_id,
            )

        # runtime 在事务内验证列权限与零 DELETE：失败强制回滚不留脏行
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute(
                "UPDATE public.experiment_runs SET created_at = now() WHERE id = $1", run_id
            )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute("DELETE FROM public.experiment_runs WHERE id = $1", run_id)

        # runtime 允许插入 queued 明细（列级 INSERT 白名单内）
        item_id = await owner.fetchval(
            "INSERT INTO public.experiment_items "
            "(run_id, group_code, status, citations_snapshot, stage_metrics) "
            "VALUES ($1, 'B', 'queued', '{}', '{}') RETURNING id",
            run_id,
        )
        # 终态行不可回写 running（触发器状态边）
        await owner.execute(
            "UPDATE public.experiment_items "
            "SET status='cancelled', finished_at=now(), revision=revision+1 "
            "WHERE id=$1",
            item_id,
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(
                "UPDATE public.experiment_items SET status='running', finished_at=NULL WHERE id=$1",
                item_id,
            )

        # 降级 0011 再升级回 head 后对象结构复原
        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _RAG_REVISION)
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _RAG_REVISION
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _HEAD_REVISION
        run_cnt = await owner.fetchval("SELECT count(*) FROM public.experiment_runs")
        assert run_cnt == 0
    finally:
        # 若升级后中断，先恢复 head 再清理自有种子行，保证后续测试拿到 0012 干净库
        try:
            cur = await owner.fetchval("SELECT version_num FROM alembic_version")
        except Exception:
            cur = None
        if cur != _HEAD_REVISION:
            await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        await owner.execute(
            "DELETE FROM public.experiment_ratings WHERE item_id IN "
            "(SELECT id FROM public.experiment_items WHERE run_id = ANY($1::bigint[]))",
            run_ids,
        )
        await owner.execute(
            "DELETE FROM public.experiment_items WHERE run_id = ANY($1::bigint[])", run_ids
        )
        await owner.execute(
            "DELETE FROM public.experiment_runs WHERE id = ANY($1::bigint[])", run_ids
        )
        if uid is not None:
            await owner.execute("DELETE FROM public.audit_logs WHERE actor_id = $1", uid)
            await owner.execute("DELETE FROM public.users WHERE id = $1", uid)
        assert await owner.fetchval("SELECT count(*) FROM public.experiment_runs") == 0
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _HEAD_REVISION
        await runtime.close()
        await owner.close()
