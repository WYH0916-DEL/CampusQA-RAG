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
_HEAD_REVISION = "0020_experiment_custom_arms"


def test_0020_migration_sql_contract_offline() -> None:
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0020_experiment_custom_arms.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0020", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            statements.append(sql)

    module.op = _Op()
    module.upgrade()
    up_sql = "\n".join(statements)
    assert "DROP CONSTRAINT ck_experiment_runs_groups" in up_sql
    assert "array_to_string(groups, ',')" in up_sql
    assert "group_code ~ '^[a-z][a-z0-9_-]{1,31}$'" in up_sql
    assert "SELECT" not in up_sql.upper()
    statements.clear()
    module.downgrade()
    down_sql = "\n".join(statements)
    assert "ck_experiment_runs_groups" in down_sql
    assert "cardinality(groups) BETWEEN 2 AND 5" in down_sql
    assert "NOT ('A' = ANY(groups))" in down_sql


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


def _sample_custom_frozen_spec(arm_keys: list[str]) -> str:
    custom_arms = [
        {
            "armKey": key,
            "label": f"自定义臂 {key}",
            "scheme": {"retrieval": "rrf", "rerankEngine": "disabled", "topK": 5},
        }
        for key in arm_keys
    ]
    corpus_block = {
        "snapshotId": "csnap_" + "a" * 64,
        "indexVersion": "test",
        "embeddingModelId": "m",
        "embeddingDimension": 1024,
        "embeddingModels": ["m"],
        "embeddingSpaceMatched": True,
        "documentCount": 1,
        "chunkCount": 2,
        "documents": [],
    }
    frozen = build_frozen_spec(
        groups=arm_keys,
        target_groups=arm_keys,
        custom_arms=custom_arms,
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


async def test_0020_custom_arms_constraints_runtime_and_roundtrip() -> None:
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
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _HEAD_REVISION
        uid = await owner.fetchval(
            "INSERT INTO public.users(username, password_hash, role) "
            "VALUES ('exp_mig_custom_test', 'x', 'admin') RETURNING id"
        )
        arm_keys = [f"arm0{i}" for i in range(1, 7)]
        frozen_json = _sample_custom_frozen_spec(arm_keys)
        run_id = await runtime.fetchval(
            "INSERT INTO public.experiment_runs "
            "(kind, status, question, groups, as_of, frozen_spec, "
            "estimated_calls, created_by, revision) "
            "VALUES ('sandbox', 'queued', '学生奖学金申请条件', "
            "$1::text[], $2, $3::jsonb, 12, $4, 1) "
            "RETURNING id",
            arm_keys,
            date(2026, 12, 25),
            frozen_json,
            uid,
        )
        for key in arm_keys:
            await runtime.execute(
                "INSERT INTO public.experiment_items "
                "(run_id, group_code, status, citations_snapshot, stage_metrics) "
                "VALUES ($1, $2, 'queued', '{}', '{}')",
                run_id,
                key,
            )
        assert await owner.fetchval(
            "SELECT count(*) FROM public.experiment_items WHERE run_id=$1", run_id
        ) == 6

        invalid_groups = (
            arm_keys + ["arm07"],
            ["arm01", "arm02", "arm03", "arm04", "arm05", "arm06", "arm07"],
            ["arm01", "arm01"],
            ["UPPER"],
            ["has space"],
            ["arm01,arm02"],
            ["A", "B"],
        )
        for groups in invalid_groups:
            with pytest.raises(asyncpg.CheckViolationError):
                await owner.execute(
                    "INSERT INTO public.experiment_runs "
                    "(kind, status, question, groups, as_of, frozen_spec, "
                    "estimated_calls, created_by) "
                    "VALUES ('sandbox', 'queued', '约束负例', $1::text[], $2, $3::jsonb, 3, $4)",
                    groups,
                    date(2026, 12, 25),
                    frozen_json,
                    uid,
                )
        for bad_item_code in ("Bad", "has space", "arm01,arm02"):
            with pytest.raises(asyncpg.CheckViolationError):
                await owner.execute(
                    "INSERT INTO public.experiment_items "
                    "(run_id, group_code, status, citations_snapshot, stage_metrics) "
                    "VALUES ($1, $2, 'queued', '{}', '{}')",
                    run_id,
                    bad_item_code,
                )
        # 清理 custom 行后可回退到 0019 再升级回 0020（无 custom 行时回环）
        await owner.execute(
            "DELETE FROM public.experiment_items WHERE run_id=$1", run_id
        )
        await owner.execute("DELETE FROM public.experiment_runs WHERE id=$1", run_id)
        await asyncio.to_thread(run_alembic, migration_url, "downgrade", "0019_doc_page_confirm")
        assert (
            await owner.fetchval("SELECT version_num FROM alembic_version")
            == "0019_doc_page_confirm"
        )
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        assert await owner.fetchval("SELECT version_num FROM alembic_version") == _HEAD_REVISION
    finally:
        try:
            cur = await owner.fetchval("SELECT version_num FROM alembic_version")
        except Exception:
            cur = None
        if cur != _HEAD_REVISION:
            await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        if uid is not None:
            await owner.execute(
                "DELETE FROM public.experiment_items WHERE run_id IN "
                "(SELECT id FROM public.experiment_runs WHERE created_by=$1)",
                uid,
            )
            await owner.execute(
                "DELETE FROM public.experiment_runs WHERE created_by=$1", uid
            )
            await owner.execute("DELETE FROM public.audit_logs WHERE actor_id=$1", uid)
            await owner.execute("DELETE FROM public.users WHERE id=$1", uid)
        assert await owner.fetchval("SELECT count(*) FROM public.experiment_runs") == 0
        await runtime.close()
        await owner.close()
