"""0013_embedding_space_switch 迁移结构、最小权限、触发器与升降级往返真库测试。"""

from __future__ import annotations

import asyncio
import secrets

import asyncpg
import pytest
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from conftest import run_alembic

_HEAD = "0013_embedding_space_switch"
_PREV = "0012_experiment_tables"


async def test_0013_migration_privileges_guards_and_roundtrip() -> None:
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)

    suite = load_test_database_suite("migration")
    migration_url = suite.migration_url
    await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")

    owner, _ = await connect_test_database("migration", role="migration")
    runtime, _ = await connect_test_database("migration", role="runtime")
    suffix = secrets.token_hex(4)
    batch_ids: list[int] = []
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version") == _HEAD
        )
        state = await owner.fetchrow("SELECT * FROM public.embedding_space_state WHERE id = 1")
        assert state is not None

        for table in ("embedding_space_state", "embedding_rebuild_batches"):
            assert await runtime.fetchval(
                "SELECT has_table_privilege(current_user, $1, 'SELECT')", f"public.{table}"
            )
            for priv in ("DELETE", "TRUNCATE", "UPDATE", "INSERT"):
                assert not await runtime.fetchval(
                    "SELECT has_table_privilege(current_user, $1, $2)",
                    f"public.{table}",
                    priv,
                )

        assert await runtime.fetchval(
            "SELECT has_column_privilege('campusqa_app', "
            "'public.embedding_space_state', 'active_model_id', 'UPDATE')"
        )
        assert not await runtime.fetchval(
            "SELECT has_column_privilege('campusqa_app', "
            "'public.embedding_space_state', 'id', 'UPDATE')"
        )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute(
                "UPDATE public.embedding_space_state SET created_at = now() WHERE id = 1"
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute("DELETE FROM public.embedding_space_state WHERE id = 1")
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(
                "UPDATE public.embedding_space_state SET status = 'building' WHERE id = 1"
            )

        bid1 = int(
            await owner.fetchval(
                "INSERT INTO public.embedding_rebuild_batches "
                "(source_model_id, target_model_id) VALUES ($1, $2) RETURNING id",
                f"m_src_{suffix}",
                f"m_dst_{suffix}",
            )
        )
        batch_ids.append(bid1)
        with pytest.raises(asyncpg.UniqueViolationError):
            await owner.fetchval(
                "INSERT INTO public.embedding_rebuild_batches "
                "(source_model_id, target_model_id) VALUES ($1, $2) RETURNING id",
                f"m_s2_{suffix}",
                f"m_d2_{suffix}",
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(
                "UPDATE public.embedding_rebuild_batches "
                "SET status = 'completed', revision = revision + 1 WHERE id = $1",
                bid1,
            )
        await owner.execute(
            "UPDATE public.embedding_rebuild_batches "
            "SET status = 'ready', revision = revision + 1 WHERE id = $1",
            bid1,
        )
        await owner.execute(
            "UPDATE public.embedding_rebuild_batches "
            "SET status = 'completed', completed_at = now(), revision = revision + 1 WHERE id = $1",
            bid1,
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(
                "UPDATE public.embedding_rebuild_batches "
                "SET total_chunks = 1, revision = revision + 1 WHERE id = $1",
                bid1,
            )

        existing_chunk_id = await owner.fetchval("SELECT id FROM public.chunks LIMIT 1")
        if existing_chunk_id is not None:
            vec = "[" + ",".join(["0.01"] * 1024) + "]"
            with pytest.raises(asyncpg.CheckViolationError):
                await owner.execute(
                    "UPDATE public.chunks SET shadow_embedding = $2::text::vector, "
                    "shadow_embedding_model = NULL WHERE id = $1",
                    existing_chunk_id,
                    vec,
                )

        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _PREV)
        assert await owner.fetchval(
            "SELECT to_regclass('public.embedding_space_state') IS NULL"
        )
        assert await owner.fetchval(
            "SELECT to_regclass('public.embedding_rebuild_batches') IS NULL"
        )
        assert not await owner.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='chunks' "
            "AND column_name='shadow_embedding')"
        )
        assert await owner.fetchval(
            "SELECT to_regprocedure('public.campusqa_maintain_timestamps()') IS NOT NULL"
        )
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version") == _PREV
        )
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        assert (
            await owner.fetchval("SELECT version_num FROM public.alembic_version") == _HEAD
        )
    finally:
        try:
            await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
            await owner.execute(
                "DELETE FROM public.embedding_rebuild_batches WHERE id = ANY($1::bigint[])",
                batch_ids or [-1],
            )
            await owner.execute(
                "UPDATE public.embedding_space_state SET status = 'stable', "
                "standby_model_id = NULL, active_model_id = 'local-hash-v1', "
                "revision = revision + 1 WHERE id = 1"
            )
        finally:
            await owner.close()
            await runtime.close()
