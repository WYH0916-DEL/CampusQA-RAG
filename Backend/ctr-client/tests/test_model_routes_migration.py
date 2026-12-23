"真实 PostgreSQL 迁移往返、部分唯一索引、约束与运行账号最小权限验证。"

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator

import asyncpg
import pytest
from conftest import run_alembic
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

MIG_DB_URL = os.environ.get(
    "A08_MIG_DATABASE_URL",
    "postgresql+asyncpg://campusqa:campusqa@localhost:55432/campusqa_mig_test",
)
ASYNCPG_DSN = MIG_DB_URL.replace("postgresql+asyncpg://", "postgresql://")
INSERT_SQL = (
    "INSERT INTO model_routes "
    "(name, provider, base_url, model_name, api_key_ref, priority, enabled) "
    "VALUES ($1, 'openai-compatible', 'https://api.example.com/v1', 'm', 'GOOD_KEY', $2, false)"
)


@pytest.fixture(scope="module")
def migrated_roundtrip() -> Iterator[None]:
    run_alembic(MIG_DB_URL, "upgrade", "head")
    yield
    run_alembic(MIG_DB_URL, "downgrade", "base")
    run_alembic(MIG_DB_URL, "upgrade", "head")


async def _query_index_and_table_state() -> dict[str, object]:
    engine = create_async_engine(MIG_DB_URL)
    try:
        async with engine.connect() as conn:
            table_oid = await conn.scalar(text("SELECT to_regclass('public.model_routes')"))
            indexes = {
                row[0]: row[1]
                for row in (
                    await conn.exec_driver_sql(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE tablename = 'model_routes'"
                    )
                ).all()
            }
            checks = (
                await conn.exec_driver_sql(
                    "SELECT con.conname FROM pg_constraint con "
                    "JOIN pg_class c ON c.oid = con.conrelid "
                    "WHERE c.relname = 'model_routes' AND con.contype = 'c'"
                )
            ).scalars().all()
            trigger = (
                await conn.exec_driver_sql(
                    "SELECT t.tgname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE c.relname = 'model_routes' AND NOT t.tgisinternal"
                )
            ).scalar_one_or_none()
        return {
            "table": table_oid,
            "indexes": indexes,
            "checks": checks,
            "trigger": trigger,
        }
    finally:
        await engine.dispose()


async def test_alembic_upgrade_downgrade_upgrade_roundtrip_and_privileges(
    migrated_roundtrip: None,
) -> None:
    state = await _query_index_and_table_state()
    assert state["table"] is not None
    indexes = state["indexes"]
    assert isinstance(indexes, dict)
    partial_def = str(indexes["uq_model_routes_enabled_priority"])
    assert "CREATE UNIQUE INDEX" in partial_def
    assert "WHERE (enabled = true)" in partial_def
    normal_def = str(indexes["ix_model_routes_enabled_priority"])
    assert "USING btree (enabled, priority)" in normal_def
    assert len(state["checks"]) >= 7  # type: ignore[arg-type]
    assert state["trigger"] == "trg_model_routes_updated_at"

    await asyncio.to_thread(run_alembic, MIG_DB_URL, "downgrade", "base")
    assert (await _query_index_and_table_state())["table"] is None
    await asyncio.to_thread(run_alembic, MIG_DB_URL, "upgrade", "head")
    assert (await _query_index_and_table_state())["table"] is not None

    conn = await asyncpg.connect(ASYNCPG_DSN)
    try:
        await conn.execute(INSERT_SQL, "runtime-role-check", 2)
        row = await conn.fetchrow(
            "SELECT name, revision, health_status, enabled FROM model_routes "
            "WHERE name='runtime-role-check'"
        )
        assert row is not None and row["revision"] == 1
        assert row["health_status"] == "unknown" and row["enabled"] is False
        await conn.execute("DELETE FROM model_routes WHERE name='runtime-role-check'")
    finally:
        await conn.close()

    runtime_conn = await asyncpg.connect(
        ASYNCPG_DSN.replace(
            "campusqa:campusqa@", "campusqa_runtime:campusqa_runtime_pw@"
        )
    )
    try:
        assert await runtime_conn.fetchval("SELECT current_user") == "campusqa_runtime"
        await runtime_conn.execute(INSERT_SQL, "non-owner-dml", 3)
        assert await runtime_conn.fetchval("SELECT count(*) FROM model_routes") >= 1
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime_conn.execute("TRUNCATE model_routes")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime_conn.execute("ALTER TABLE model_routes ADD COLUMN evil text")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime_conn.execute("DROP TABLE model_routes")
        await runtime_conn.execute("DELETE FROM model_routes WHERE name='non-owner-dml'")
    finally:
        await runtime_conn.close()
