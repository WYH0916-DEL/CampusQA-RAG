"""在独立的 PostgreSQL 16 测试库上验证迁移升级与角色权限。"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from conftest import run_alembic

_A08_REVISION = "20261223_a08_routes"
_G1_REVISION = "0001_platform"
_AUTH_REVISION = "0002_auth_boundaries"
_OPERATION_REVISION = "0003_operation_records"
_CHAT_REVISION = "0004_chat_core"
_DOCUMENT_REVISION = "0005_documents"
_G3_REVISION = "0006_feedbacks_quality"
_FAVORITES_REVISION = "0007_favorites"
_GAP_REVISION = "0008_knowledge_gaps"
_STANDARD_QUESTION_REVISION = "0009_standard_questions"
_NOTIFICATION_REVISION = "0010_notifications"
_RAG_CONFIG_REVISION = "0011_rag_configs"
_G1_TABLES = ["users", "login_sessions", "login_attempt_buckets", "departments", "topics"]
_OPERATION_TABLES = ["audit_logs", "operation_keys"]
_CHAT_TABLES = ["chat_sessions", "chat_messages", "message_citations"]
_DOCUMENT_TABLES = ["documents", "document_versions", "chunks"]
_G3_TABLES = ["feedbacks", "corrections", "quality_marks"]
_FAVORITES_TABLES = ["favorites"]
_GAP_TABLES = ["knowledge_gaps", "gap_occurrences"]
_STANDARD_QUESTION_TABLES = ["standard_questions"]
_NOTIFICATION_TABLES = ["notifications"]
_RAG_CONFIG_TABLES = ["rag_config_versions", "rag_config_values"]
_EXPERIMENT_REVISION = "0012_experiment_tables"
_HEAD_REVISION = "0020_experiment_custom_arms"
_EXPERIMENT_TABLES = ["experiment_runs", "experiment_items", "experiment_ratings"]
_ROUTE_TABLE = "model_routes"
_INSERT_ROUTE = (
    "INSERT INTO public.model_routes "
    "(name, provider, base_url, model_name, api_key_ref, priority, enabled) "
    "VALUES ($1, 'openai-compatible', 'https://api.example.com/v1', 'm', "
    "'LLM_GOOD_KEY', $2, false) "
    "RETURNING id"
)


async def _assert_schema(
    connection: asyncpg.Connection, revision: str | None, tables: list[str]
) -> None:
    version = await connection.fetchval("SELECT version_num FROM public.alembic_version")
    assert version == revision
    deployed = await connection.fetch(
        "SELECT tablename FROM pg_catalog.pg_tables "
        "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    assert {row["tablename"] for row in deployed} == set(tables)
    extensions = await connection.fetch(
        "SELECT extname FROM pg_catalog.pg_extension WHERE extname IN ('vector', 'pg_trgm')"
    )
    assert {row["extname"] for row in extensions} == {"vector", "pg_trgm"}


async def _assert_a08_objects(connection: asyncpg.Connection) -> None:
    indexes = {
        row["indexname"]: row["indexdef"]
        for row in await connection.fetch(
            "SELECT indexname, indexdef FROM pg_catalog.pg_indexes "
            "WHERE schemaname = 'public' AND tablename = 'model_routes'"
        )
    }
    partial_def = indexes["uq_model_routes_enabled_priority"]
    assert "CREATE UNIQUE INDEX" in partial_def and "WHERE (enabled = true)" in partial_def
    assert "USING btree (enabled, priority)" in indexes["ix_model_routes_enabled_priority"]

    assert (
        await connection.fetchval(
            "SELECT count(*) FROM pg_catalog.pg_constraint "
            "WHERE conrelid = 'public.model_routes'::regclass AND contype = 'c'"
        )
        >= 7
    )
    assert (
        await connection.fetchval(
            "SELECT tgname FROM pg_catalog.pg_trigger "
            "WHERE tgrelid = 'public.model_routes'::regclass AND NOT tgisinternal"
        )
        == "trg_model_routes_updated_at"
    )


async def _assert_legacy_route_grants_present_at_a08(connection: asyncpg.Connection) -> None:
    """已合入的 A08 迁移保留历史授权；仅当隔离测试库存在旧角色时核对其原授权。"""

    role = await connection.fetchval(
        "SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'campusqa_runtime'"
    )
    if role is None:
        return
    assert await connection.fetchval(
        "SELECT bool_and(has_table_privilege($1::oid, 'public.model_routes', privilege)) "
        "FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) AS access(privilege)",
        role,
    )
    assert await connection.fetchval(
        "SELECT has_sequence_privilege($1::oid, 'public.model_routes_id_seq', 'USAGE')",
        role,
    )


async def _assert_legacy_route_grants(connection: asyncpg.Connection) -> None:
    role = await connection.fetchval(
        "SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'campusqa_runtime'"
    )
    if role is None:
        return
    assert not await connection.fetchval(
        "SELECT bool_or(has_table_privilege($1::oid, 'public.model_routes', privilege)) "
        "FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', "
        "'REFERENCES', 'TRIGGER']) AS access(privilege)",
        role,
    )
    assert not await connection.fetchval(
        "SELECT bool_or(has_sequence_privilege($1::oid, 'public.model_routes_id_seq', privilege)) "
        "FROM unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) AS access(privilege)",
        role,
    )


async def _assert_runtime_route_grants(connection: asyncpg.Connection) -> None:
    async with connection.transaction():
        await connection.execute("LOCK TABLE public.model_routes IN SHARE ROW EXCLUSIVE MODE")
        route_id = await connection.fetchval(_INSERT_ROUTE, "runtime-role-check", 2)
        row = await connection.fetchrow(
            "SELECT revision, health_status, enabled FROM public.model_routes WHERE id = $1",
            route_id,
        )
        assert row is not None and tuple(row) == (1, "unknown", False)
        await connection.execute(
            "UPDATE public.model_routes SET health_status = 'healthy', revision = 2 WHERE id = $1",
            route_id,
        )
        assert (
            await connection.fetchval(
                "SELECT revision FROM public.model_routes WHERE id = $1", route_id
            )
            == 2
        )

    for statement in (
        "TRUNCATE public.model_routes",
        "ALTER TABLE public.model_routes ADD COLUMN unexpected text",
        "DROP TABLE public.model_routes",
        "DELETE FROM public.model_routes WHERE false",
        "SELECT nextval('public.model_routes_id_seq')",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute(statement)


async def _assert_g1_auth_upgrade(
    owner: asyncpg.Connection, runtime: asyncpg.Connection, migration_url: str
) -> None:
    await _assert_schema(owner, _G1_REVISION, [_ROUTE_TABLE, *_G1_TABLES])
    old_user = await owner.fetchrow(
        "INSERT INTO public.users "
        "(username, password_hash, failed_count, fail_since, locked_until) "
        "VALUES ('g1-migration-fixture', 'test fixture', 5, now() - interval '1 minute', "
        "now() + interval '14 minutes') RETURNING *"
    )
    user_id = old_user["id"]
    bucket = await owner.fetchrow(
        "INSERT INTO public.login_attempt_buckets (name_digest, failed_count, fail_since) "
        "VALUES ($1, 2, now() - interval '20 seconds') RETURNING *",
        bytes(32),
    )
    early_revocation = await owner.fetchval(
        "INSERT INTO public.login_sessions (user_id, jti, expires_at, revoked_at) "
        "VALUES ($1, gen_random_uuid(), now() + interval '8 hours', now() - interval '1 second') "
        "RETURNING id",
        user_id,
    )

    await asyncio.to_thread(run_alembic, migration_url, "upgrade", _AUTH_REVISION)
    await _assert_schema(owner, _AUTH_REVISION, [_ROUTE_TABLE, *_G1_TABLES])
    migrated_user = await runtime.fetchrow("SELECT * FROM public.users WHERE id = $1", user_id)
    assert all(migrated_user[key] == old_user[key] for key in old_user.keys())
    assert migrated_user["recent_failed_at"] == [old_user["fail_since"]] * 5
    assert (
        await runtime.fetchval(
            "SELECT recent_failed_at FROM public.login_attempt_buckets WHERE slot = $1",
            bucket["slot"],
        )
        == [bucket["fail_since"]] * 2
    )
    assert await runtime.fetchval(
        "SELECT revoked_at = created_at FROM public.login_sessions WHERE id = $1", early_revocation
    )

    insert = (
        "INSERT INTO public.login_sessions (user_id, jti, expires_at, login_request_digest) "
        "VALUES ($1, gen_random_uuid(), now() + interval '8 hours', $2) RETURNING id"
    )
    session_id = await runtime.fetchval(insert, user_id, bytes(32))
    with pytest.raises(asyncpg.UniqueViolationError):
        await runtime.fetchval(insert, user_id, bytes(32))
    with pytest.raises(asyncpg.CheckViolationError):
        await runtime.fetchval(insert, user_id, bytes(31))
    with pytest.raises(asyncpg.CheckViolationError):
        await runtime.execute(
            "UPDATE public.users SET recent_failed_at = array_fill(now(), ARRAY[6]) WHERE id = $1",
            user_id,
        )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute(
            "UPDATE public.login_sessions SET login_request_digest = NULL WHERE id = $1", session_id
        )
    await runtime.execute(
        "UPDATE public.users SET recent_failed_at = ARRAY[now()] WHERE id = $1", user_id
    )
    await owner.execute("UPDATE public.users SET enabled = false WHERE id = $1", user_id)
    await owner.execute("UPDATE public.users SET enabled = true WHERE id = $1", user_id)
    assert await runtime.fetchval(
        "SELECT revoked_at >= created_at FROM public.login_sessions WHERE id = $1", session_id
    )

    await asyncio.to_thread(run_alembic, migration_url, "downgrade", _G1_REVISION)
    await _assert_schema(owner, _G1_REVISION, [_ROUTE_TABLE, *_G1_TABLES])
    assert await owner.fetchval("SELECT failed_count FROM public.users WHERE id = $1", user_id) == 5
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
            "AND column_name IN ('recent_failed_at', 'login_request_digest')"
        )
        == 0
    )


async def _assert_operation_record_grants(
    owner: asyncpg.Connection, runtime: asyncpg.Connection
) -> None:
    user_id = await owner.fetchval(
        "SELECT id FROM public.users WHERE username='g1-migration-fixture'"
    )
    audit_id = await runtime.fetchval(
        "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id) "
        "VALUES ($1, 'model_route.create', 'model_route', 12) RETURNING id",
        user_id,
    )
    assert await runtime.fetchval(
        "SELECT detail = '{}'::jsonb FROM public.audit_logs WHERE id = $1", audit_id
    )
    request_key = str(uuid4())
    insert = (
        "INSERT INTO public.operation_keys (actor_id, method, path, request_key, request_hash) "
        "VALUES ($1, $2, $3, $4, $5) RETURNING id, status, created_at, updated_at, expires_at"
    )
    path = "/api/v1/admin/model-routes"
    start = await runtime.fetchrow(insert, user_id, "POST", path, request_key, "a" * 64)
    assert start["status"] == "processing"
    assert start["expires_at"] - start["created_at"] == timedelta(hours=24)
    with pytest.raises(asyncpg.UniqueViolationError):
        await runtime.fetchrow(insert, user_id, "POST", path, request_key, "b" * 64)
    for method, request_path, digest in (
        ("post", path, "a" * 64),
        ("POST", path + "?key=value", "a" * 64),
        ("POST", path, "a" * 63),
    ):
        with pytest.raises(asyncpg.CheckViolationError):
            await runtime.fetchrow(insert, user_id, method, request_path, str(uuid4()), digest)
    completed = await runtime.fetchrow(
        "UPDATE public.operation_keys SET status = 'done', result_ref = $1 WHERE id = $2 "
        "RETURNING result_ref, updated_at",
        str(audit_id),
        start["id"],
    )
    assert completed["result_ref"] == str(audit_id)
    assert completed["updated_at"] > start["updated_at"]
    for statement in (
        "UPDATE public.audit_logs SET detail = '{}'::jsonb",
        "DELETE FROM public.audit_logs WHERE false",
        "DELETE FROM public.operation_keys WHERE false",
        "UPDATE public.operation_keys SET actor_id = actor_id",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await runtime.execute(statement)
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "UPDATE public.audit_logs SET created_at = now() WHERE id = $1", audit_id
        )


async def test_alembic_upgrade_downgrade_upgrade_roundtrip_and_privileges() -> None:
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    suite = load_test_database_suite("migration")
    migration_url = suite.migration_url

    owner, _ = await connect_test_database("migration", role="migration")
    runtime = None
    try:
        runtime, _ = await connect_test_database("migration", role="runtime")
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        assert await owner.fetchval("SELECT current_database()") == await runtime.fetchval(
            "SELECT current_database()"
        )

        # 在专用测试库夹具上保证可重复执行：上一次测试运行可能已将库升级到 head。
        await asyncio.to_thread(run_alembic, migration_url, "downgrade", "base")
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", _A08_REVISION)
        await _assert_schema(owner, _A08_REVISION, [_ROUTE_TABLE])
        await _assert_a08_objects(owner)
        await _assert_legacy_route_grants_present_at_a08(owner)

        existing_id = await owner.fetchval(_INSERT_ROUTE, "preexisting-a08-route", 4)
        await owner.execute(
            "UPDATE public.model_routes SET revision = 7, health_status = 'healthy', "
            "enabled = true WHERE id = $1",
            existing_id,
        )
        existing_record = await owner.fetchrow(
            "SELECT * FROM public.model_routes WHERE id = $1", existing_id
        )
        route_oid = await owner.fetchval("SELECT 'public.model_routes'::regclass::oid")

        await asyncio.to_thread(run_alembic, migration_url, "upgrade", _G1_REVISION)
        await _assert_g1_auth_upgrade(owner, runtime, migration_url)
        await _assert_legacy_route_grants(owner)
        assert route_oid == await owner.fetchval("SELECT 'public.model_routes'::regclass::oid")
        assert existing_record == await runtime.fetchrow(
            "SELECT * FROM public.model_routes WHERE id = $1", existing_id
        )
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        all_tables = [
            _ROUTE_TABLE,
            *_G1_TABLES,
            *_OPERATION_TABLES,
            *_CHAT_TABLES,
            *_DOCUMENT_TABLES,
            *_G3_TABLES,
            *_FAVORITES_TABLES,
            *_GAP_TABLES,
            *_STANDARD_QUESTION_TABLES,
            *_NOTIFICATION_TABLES,
            *_RAG_CONFIG_TABLES,
            *_EXPERIMENT_TABLES,
            "embedding_space_state",
            "embedding_rebuild_batches",
            "faqs",
        ]
        await _assert_schema(owner, _HEAD_REVISION, all_tables)
        await _assert_operation_record_grants(owner, runtime)
        citation_fk = await owner.fetchrow(
            """
            SELECT c.confdeltype
            FROM pg_constraint AS c
            WHERE c.conname = 'fk_message_citations_chunk_id'
              AND c.conrelid = 'public.message_citations'::regclass
              AND c.confrelid = 'public.chunks'::regclass
            """
        )
        assert citation_fk is not None and citation_fk["confdeltype"] == b"n"
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app','public.favorites','DELETE')"
            )
            is True
        )
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app','public.favorites','TRUNCATE')"
            )
            is False
        )
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app','public.gap_occurrences','UPDATE')"
            )
            is False
        )
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app','public.gap_occurrences','INSERT')"
            )
            is True
        )
        for table in _DOCUMENT_TABLES:
            assert (
                await runtime.fetchval(
                    "SELECT has_table_privilege('campusqa_app', $1, 'DELETE')", f"public.{table}"
                )
                is False
            )
            assert (
                await runtime.fetchval(
                    "SELECT has_table_privilege('campusqa_app', $1, 'TRUNCATE')", f"public.{table}"
                )
                is False
            )

        # D-26：仅 favorites 额外开放 DELETE 与列级 UPDATE(invalidated_at)，仍无 TRUNCATE。
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app', 'public.favorites', 'DELETE')"
            )
            is True
        )
        assert (
            await runtime.fetchval(
                "SELECT has_table_privilege('campusqa_app', 'public.favorites', 'TRUNCATE')"
            )
            is False
        )
        assert (
            await runtime.fetchval(
                "SELECT has_column_privilege('campusqa_app', 'public.favorites', "
                "'invalidated_at', 'UPDATE')"
            )
            is True
        )
        assert (
            await runtime.fetchval(
                "SELECT has_column_privilege('campusqa_app', 'public.favorites', "
                "'user_id', 'UPDATE')"
            )
            is False
        )

        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _OPERATION_REVISION)
        await _assert_schema(
            owner,
            _OPERATION_REVISION,
            [_ROUTE_TABLE, *_G1_TABLES, *_OPERATION_TABLES],
        )
        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _AUTH_REVISION)
        await _assert_schema(owner, _AUTH_REVISION, [_ROUTE_TABLE, *_G1_TABLES])

        await asyncio.to_thread(run_alembic, migration_url, "downgrade", _A08_REVISION)
        await _assert_schema(owner, _A08_REVISION, [_ROUTE_TABLE])
        assert (
            await runtime.fetchval(
                "SELECT revision FROM public.model_routes WHERE id = $1", existing_id
            )
            == 7
        )

        await asyncio.to_thread(run_alembic, migration_url, "downgrade", "base")
        await _assert_schema(owner, None, [])
        await asyncio.to_thread(run_alembic, migration_url, "upgrade", "head")
        await _assert_schema(owner, _HEAD_REVISION, all_tables)
        await _assert_a08_objects(owner)
        await _assert_runtime_route_grants(runtime)
        await owner.execute("DELETE FROM public.model_routes WHERE name = 'runtime-role-check'")
    finally:
        if runtime is not None:
            await runtime.close()
        await owner.close()
