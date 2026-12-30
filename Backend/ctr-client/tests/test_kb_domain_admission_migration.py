"""0015_kb_domain_admission 迁移结构、D-28 最小权限、CHECK 与升降级回环真库测试。"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform import seed as platform_seed
from campusqa_platform.db import (
    connect_test_database,
    is_db_tests_required,
    load_test_database_suite,
    missing_test_database_environments,
)
from conftest import run_alembic

_PREV_REVISION = "0014_faqs"
_HEAD_REVISION = "0020_experiment_custom_arms"
_NEW_DEPARTMENTS = (
    ("研究生院", 5),
    ("国际交流处", 6),
    ("财务处", 7),
    ("学校办公室", 8),
)
_NEW_DOC_COLUMNS = {"doc_kind", "issuer"}

_INSERT_DOCUMENT = (
    "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, doc_kind, issuer) "
    "VALUES ($1, $2, $3, $4, $5, $6) RETURNING id, doc_kind, issuer"
)
_INSERT_DOCUMENT_DEFAULT = (
    "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by) "
    "VALUES ($1, $2, $3, $4) RETURNING id, doc_kind, issuer"
)
_INSERT_VERSION = (
    "INSERT INTO public.document_versions "
    "(document_id, version_no, created_by, title, dept_id, topic_id, "
    "file_name, file_type, file_size, file_hash, storage_path, doc_kind, issuer) "
    "VALUES ($1, $2, $3, $4, $5, $6, 'd28.pdf', 'pdf', 100, $7, 'synthetic/d28.pdf', $8, $9) "
    "RETURNING id, doc_kind, issuer"
)
_INSERT_CITATION_FULL = (
    "INSERT INTO public.message_citations "
    "(message_id, chunk_id, document_id, version_no, doc_title, section_title, "
    "page_no, page_end, excerpt, rank, score, doc_kind, issuer) "
    "VALUES ($1, NULL, $2, 1, '研究生培养办法', '第一条', 1, 1, '条款摘录', $3, 0.9, $4, $5) "
    "RETURNING id, doc_kind, issuer"
)
_INSERT_CITATION_LEGACY = (
    "INSERT INTO public.message_citations "
    "(message_id, chunk_id, document_id, version_no, doc_title, section_title, "
    "page_no, page_end, excerpt, rank, score) "
    "VALUES ($1, NULL, $2, 1, '旧版办法', '第一条', 1, 1, '旧摘录', $3, NULL) "
    "RETURNING id, doc_kind, issuer"
)


async def _alembic(migration_url: str, *args: str) -> None:
    await asyncio.to_thread(run_alembic, migration_url, *args)


def _require_migration_suite():
    missing = missing_test_database_environments("migration")
    if missing:
        message = f"缺少 {', '.join(missing)}，需要隔离的 migration 测试库"
        if is_db_tests_required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return load_test_database_suite("migration")


async def _expect_pg_error(
    conn: asyncpg.Connection,
    exc_type: type[asyncpg.PostgresError],
    sql: str,
    *args: object,
) -> None:
    with pytest.raises(exc_type):
        async with conn.transaction():
            await conn.execute(sql, *args)


@pytest.fixture
async def d28_db() -> AsyncIterator[tuple[asyncpg.Connection, asyncpg.Connection]]:
    suite = _require_migration_suite()
    await _alembic(suite.migration_url, "upgrade", "head")
    owner, _ = await connect_test_database("migration", role="migration")
    runtime, _ = await connect_test_database("migration", role="runtime")
    try:
        assert await runtime.fetchval("SELECT current_user") == "campusqa_app"
        yield owner, runtime
    finally:
        await runtime.close()
        await owner.close()
        await _alembic(suite.migration_url, "upgrade", "head")


async def test_d28_schema_columns_index_and_grants(d28_db) -> None:
    owner, runtime = d28_db
    assert await owner.fetchval("SELECT version_num FROM public.alembic_version") == (
        _HEAD_REVISION
    )

    for table in ("documents", "document_versions"):
        rows = {
            r["column_name"]: r
            for r in await owner.fetch(
                "SELECT column_name, data_type, character_maximum_length, is_nullable, "
                "column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = $1 "
                "AND column_name IN ('doc_kind', 'issuer')",
                table,
            )
        }
        assert set(rows) == _NEW_DOC_COLUMNS
        assert rows["doc_kind"]["data_type"] == "text"
        assert rows["doc_kind"]["is_nullable"] == "NO"
        assert "'policy'" in rows["doc_kind"]["column_default"]
        assert rows["issuer"]["data_type"] == "character varying"
        assert rows["issuer"]["character_maximum_length"] == 200
        assert rows["issuer"]["is_nullable"] == "YES"
        for col in ("SELECT", "INSERT", "UPDATE"):
            assert await runtime.fetchval(
                "SELECT has_table_privilege(current_user, $1, $2)",
                f"public.{table}",
                col,
            )
        for column in ("doc_kind", "issuer"):
            assert await runtime.fetchval(
                "SELECT has_column_privilege(current_user, $1, $2, 'INSERT')",
                f"public.{table}",
                column,
            )
            assert await runtime.fetchval(
                "SELECT has_column_privilege(current_user, $1, $2, 'UPDATE')",
                f"public.{table}",
                column,
            )

    citation_cols = {
        r["column_name"]: r
        for r in await owner.fetch(
            "SELECT column_name, data_type, character_maximum_length, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'message_citations' "
            "AND column_name IN ('doc_kind', 'issuer')"
        )
    }
    assert citation_cols["doc_kind"]["character_maximum_length"] == 16
    assert citation_cols["doc_kind"]["is_nullable"] == "YES"
    assert citation_cols["issuer"]["character_maximum_length"] == 200
    for column in ("doc_kind", "issuer"):
        assert await runtime.fetchval(
            "SELECT has_column_privilege(current_user, 'public.message_citations', $1, 'INSERT')",
            column,
        )
        assert not await runtime.fetchval(
            "SELECT has_column_privilege(current_user, 'public.message_citations', $1, 'UPDATE')",
            column,
        )

    indexdef = await owner.fetchval(
        "SELECT indexdef FROM pg_catalog.pg_indexes "
        "WHERE schemaname = 'public' AND indexname = 'ix_documents_published_doc_kind'"
    )
    assert indexdef is not None
    assert "CREATE INDEX ix_documents_published_doc_kind" in indexdef
    assert "(publish_status, doc_kind, id)" in indexdef


async def test_ac_d28_12_least_privilege_checks_and_snapshot_insert(d28_db) -> None:
    owner, runtime = d28_db
    suffix = secrets.token_hex(4)
    user_id = await owner.fetchval(
        "INSERT INTO public.users (username, password_hash, nickname) "
        "VALUES ($1, 'd28-fixture-hash', 'D28测试用户') RETURNING id",
        f"d28-test-{suffix}",
    )
    topic_id = await owner.fetchval(
        "INSERT INTO public.topics (name, sort_order, enabled) VALUES ($1, 999, true) RETURNING id",
        f"D28测试主题-{suffix}",
    )
    doc_ids: list[int] = []
    try:
        dept_id = await runtime.fetchval(
            "SELECT id FROM public.departments WHERE name = '研究生院' AND enabled = true"
        )
        assert dept_id is not None

        assert await runtime.fetchval(
            "SELECT has_table_privilege(current_user, 'public.departments', 'SELECT')"
        )
        for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not await runtime.fetchval(
                "SELECT has_table_privilege(current_user, 'public.departments', $1)", priv
            )
        await _expect_pg_error(
            runtime,
            asyncpg.InsufficientPrivilegeError,
            "INSERT INTO public.departments (name, sort_order, enabled) "
            "VALUES ('越权部门', 99, true)",
        )

        for priv in ("UPDATE", "DELETE"):
            assert not await runtime.fetchval(
                "SELECT has_table_privilege(current_user, 'public.audit_logs', $1)", priv
            )
        await _expect_pg_error(
            runtime,
            asyncpg.InsufficientPrivilegeError,
            "DELETE FROM public.audit_logs WHERE false",
        )

        doc_row = await runtime.fetchrow(
            _INSERT_DOCUMENT,
            f"表单{suffix}",
            dept_id,
            topic_id,
            user_id,
            "form",
            "研究生院、国际交流处",
        )
        doc_ids.append(int(doc_row["id"]))
        assert doc_row["doc_kind"] == "form"
        assert doc_row["issuer"] == "研究生院、国际交流处"

        legacy_doc = await runtime.fetchrow(
            _INSERT_DOCUMENT_DEFAULT, f"默认{suffix}", dept_id, topic_id, user_id
        )
        doc_ids.append(int(legacy_doc["id"]))
        assert legacy_doc["doc_kind"] == "policy" and legacy_doc["issuer"] is None

        updated = await runtime.fetchrow(
            "UPDATE public.documents SET doc_kind = 'guide', issuer = '财务处' "
            "WHERE id = $1 RETURNING doc_kind, issuer",
            doc_ids[0],
        )
        assert updated["doc_kind"] == "guide" and updated["issuer"] == "财务处"

        vrow = await runtime.fetchrow(
            _INSERT_VERSION,
            doc_ids[0],
            1,
            user_id,
            f"版本{suffix}",
            dept_id,
            topic_id,
            "a" * 64,
            "reference",
            "教育部",
        )
        assert vrow["doc_kind"] == "reference" and vrow["issuer"] == "教育部"
        v_default = await owner.fetchrow(
            "INSERT INTO public.document_versions "
            "(document_id, version_no, created_by, title, dept_id, topic_id, "
            "file_name, file_type, file_size, file_hash, storage_path) "
            "VALUES ($1, 2, $2, '默认版本', $3, $4, 'default.pdf', 'pdf', 10, $5, 'p') "
            "RETURNING doc_kind, issuer",
            doc_ids[0],
            user_id,
            dept_id,
            topic_id,
            "c" * 64,
        )
        assert v_default["doc_kind"] == "policy" and v_default["issuer"] is None
        v_upd = await runtime.fetchrow(
            "UPDATE public.document_versions SET doc_kind = 'policy', issuer = '教务处' "
            "WHERE id = $1 RETURNING doc_kind, issuer",
            vrow["id"],
        )
        assert v_upd["doc_kind"] == "policy" and v_upd["issuer"] == "教务处"

        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            "UPDATE public.documents SET doc_kind = 'manual' WHERE id = $1",
            doc_ids[0],
        )
        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            "UPDATE public.document_versions SET doc_kind = 'other' WHERE id = $1",
            vrow["id"],
        )
        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            "UPDATE public.documents SET issuer = '   ' WHERE id = $1",
            doc_ids[0],
        )
        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            "UPDATE public.document_versions SET issuer = $1 WHERE id = $2",
            "     ",
            vrow["id"],
        )

        sid = await runtime.fetchval(
            "INSERT INTO public.chat_sessions (user_id, title) VALUES ($1, 'D28引用') RETURNING id",
            user_id,
        )
        uid_msg = await runtime.fetchval(
            "INSERT INTO public.chat_messages "
            "(session_id, role, seq_no, client_request_id, content, status) "
            "VALUES ($1, 'user', 1, $2, '研究生学制', 'done') RETURNING id",
            sid,
            str(uuid4()),
        )
        aid_msg = await runtime.fetchval(
            "INSERT INTO public.chat_messages "
            "(session_id, role, seq_no, reply_to, status) "
            "VALUES ($1, 'assistant', 2, $2, 'streaming') RETURNING id",
            sid,
            uid_msg,
        )

        for bad_kind in ("form", "unknown"):
            await _expect_pg_error(
                runtime,
                asyncpg.CheckViolationError,
                _INSERT_CITATION_FULL,
                aid_msg,
                doc_ids[0],
                1,
                bad_kind,
                None,
            )
        await _expect_pg_error(
            runtime,
            asyncpg.CheckViolationError,
            _INSERT_CITATION_FULL,
            aid_msg,
            doc_ids[0],
            1,
            "guide",
            "   ",
        )

        async with runtime.transaction():
            sid_ok = await runtime.fetchval(
                "INSERT INTO public.chat_sessions (user_id, title) "
                "VALUES ($1, 'D28正例') RETURNING id",
                user_id,
            )
            uid_m1 = await runtime.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, client_request_id, content, status) "
                "VALUES ($1, 'user', 1, $2, '学籍查询', 'done') RETURNING id",
                sid_ok,
                str(uuid4()),
            )
            aid_m1 = await runtime.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, reply_to, status) "
                "VALUES ($1, 'assistant', $2, $3, 'streaming') RETURNING id",
                sid_ok,
                2,
                uid_m1,
            )
            full_cit = await runtime.fetchrow(
                _INSERT_CITATION_FULL, aid_m1, doc_ids[0], 1, "reference", "研究生院"
            )
            assert full_cit["doc_kind"] == "reference"
            assert full_cit["issuer"] == "研究生院"
            await runtime.execute(
                "UPDATE public.chat_messages SET status = 'done', outcome = 'answered', "
                "content = '三年[1]', finished_at = now() WHERE id = $1",
                aid_m1,
            )

        await _expect_pg_error(
            runtime,
            asyncpg.InsufficientPrivilegeError,
            "UPDATE public.message_citations SET doc_kind = 'policy' WHERE id = $1",
            full_cit["id"],
        )
        await _expect_pg_error(
            runtime,
            asyncpg.InsufficientPrivilegeError,
            "UPDATE public.message_citations SET issuer = '教务处' WHERE id = $1",
            full_cit["id"],
        )
        await _expect_pg_error(
            owner,
            asyncpg.CheckViolationError,
            "UPDATE public.message_citations SET doc_kind = 'form' WHERE id = $1",
            full_cit["id"],
        )

        async with runtime.transaction():
            sid_leg = await runtime.fetchval(
                "INSERT INTO public.chat_sessions (user_id, title) "
                "VALUES ($1, 'D28旧码') RETURNING id",
                user_id,
            )
            uid_m2 = await runtime.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, client_request_id, content, status) "
                "VALUES ($1, 'user', 1, $2, '旧代码引用', 'done') RETURNING id",
                sid_leg,
                str(uuid4()),
            )
            aid_m2 = await runtime.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, reply_to, status) "
                "VALUES ($1, 'assistant', $2, $3, 'streaming') RETURNING id",
                sid_leg,
                2,
                uid_m2,
            )
            legacy_cit = await runtime.fetchrow(_INSERT_CITATION_LEGACY, aid_m2, doc_ids[0], 1)
            assert legacy_cit["doc_kind"] is None and legacy_cit["issuer"] is None
            await runtime.execute(
                "UPDATE public.chat_messages SET status = 'done', outcome = 'answered', "
                "content = '旧摘录[1]', finished_at = now() WHERE id = $1",
                aid_m2,
            )
    finally:
        await owner.execute("DELETE FROM public.chat_sessions WHERE user_id = $1", user_id)
        if doc_ids:
            await owner.execute(
                "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", doc_ids
            )
        await owner.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
        await owner.execute("DELETE FROM public.users WHERE id = $1", user_id)


async def test_departments_dictionary_seed_and_migration_idempotency(d28_db) -> None:
    owner, runtime = d28_db
    suite = load_test_database_suite("migration")
    await _alembic(suite.migration_url, "downgrade", _PREV_REVISION)

    await owner.execute("TRUNCATE public.departments RESTART IDENTITY CASCADE")
    for position, name in enumerate(platform_seed.DEPARTMENTS[:4], start=1):
        await owner.execute(
            "INSERT INTO public.departments (name, sort_order, enabled) VALUES ($1, $2, true)",
            name,
            position,
        )
    before = {
        r["name"]: (int(r["id"]), int(r["sort_order"]))
        for r in await owner.fetch("SELECT id, name, sort_order FROM public.departments")
    }
    assert len(before) == 4

    await _alembic(suite.migration_url, "upgrade", "head")
    assert await owner.fetchval("SELECT count(*) FROM public.departments") == 8
    after_rows = await owner.fetch("SELECT id, name, sort_order, enabled FROM public.departments")
    after = {
        r["name"]: (int(r["id"]), int(r["sort_order"]), bool(r["enabled"])) for r in after_rows
    }

    for name, (dept_id, sort_order) in before.items():
        assert after[name] == (dept_id, sort_order, True)
    ids = []
    for name, sort_order in _NEW_DEPARTMENTS:
        row = await runtime.fetchrow(
            "SELECT id, sort_order, enabled FROM public.departments WHERE name = $1", name
        )
        assert row is not None and row["enabled"] is True
        assert int(row["sort_order"]) == sort_order
        ids.append(int(row["id"]))
    assert len(set(ids)) == 4

    await _alembic(suite.migration_url, "downgrade", _PREV_REVISION)
    assert await owner.fetchval("SELECT count(*) FROM public.departments") == 8
    await _alembic(suite.migration_url, "upgrade", "head")
    assert await owner.fetchval("SELECT count(*) FROM public.departments") == 8

    await platform_seed._seed(suite.migration_url, (), accounts=())
    await platform_seed._seed(suite.migration_url, (), accounts=())
    final_rows = await owner.fetch("SELECT id, name, sort_order FROM public.departments")
    final_map = {r["name"]: (int(r["id"]), int(r["sort_order"])) for r in final_rows}
    assert len(final_rows) == 8 and len(final_map) == 8
    for name, (dept_id, sort_order) in before.items():
        assert final_map[name] == (dept_id, sort_order)
    expected_sort_orders = {name: so for name, (_, so) in before.items()} | dict(_NEW_DEPARTMENTS)
    assert {name: so for name, (_, so) in final_map.items()} == expected_sort_orders


async def test_d2_migration_downgrade_upgrade_roundtrip(d28_db) -> None:
    owner, runtime = d28_db
    suite = load_test_database_suite("migration")
    await _alembic(suite.migration_url, "upgrade", "head")
    dept_count_before = await owner.fetchval("SELECT count(*) FROM public.departments")
    new_names_before = await owner.fetch(
        "SELECT name FROM public.departments WHERE name = ANY($1::text[])",
        [name for name, _ in _NEW_DEPARTMENTS],
    )
    assert len(new_names_before) == 4

    await _alembic(suite.migration_url, "downgrade", _PREV_REVISION)
    assert await owner.fetchval("SELECT version_num FROM public.alembic_version") == (
        _PREV_REVISION
    )
    for table in ("documents", "document_versions", "message_citations"):
        remaining = await owner.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = $1 "
            "AND column_name IN ('doc_kind', 'issuer')",
            table,
        )
        assert remaining == 0
    assert not await owner.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_indexes WHERE indexname = $1)",
        "ix_documents_published_doc_kind",
    )
    constraint_count = await owner.fetchval(
        "SELECT count(*) FROM pg_catalog.pg_constraint "
        "WHERE conname IN ('ck_documents_doc_kind', 'ck_documents_issuer', "
        "'ck_document_versions_doc_kind', 'ck_document_versions_issuer', "
        "'ck_message_citations_doc_kind', 'ck_message_citations_issuer')"
    )
    assert constraint_count == 0
    assert await owner.fetchval("SELECT count(*) FROM public.departments") == dept_count_before

    await _alembic(suite.migration_url, "upgrade", "head")
    assert await owner.fetchval("SELECT version_num FROM public.alembic_version") == (
        _HEAD_REVISION
    )
    assert await owner.fetchval("SELECT count(*) FROM public.departments") == dept_count_before
    assert await runtime.fetchval(
        "SELECT has_column_privilege(current_user, $1, 'doc_kind', 'INSERT')",
        "public.message_citations",
    )

async def test_faq_hit_count_grant_round_trip(d28_db) -> None:
    owner, runtime = d28_db
    suite = load_test_database_suite("migration")

    async def grants() -> set[str]:
        assert not await runtime.fetchval(
            "SELECT has_table_privilege(current_user, 'public.faqs', 'UPDATE')"
        )
        rows = await runtime.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='faqs' "
            "AND has_column_privilege(current_user,'public.faqs',column_name,'UPDATE')"
        )
        return {row["column_name"] for row in rows}

    await _alembic(suite.migration_url, "downgrade", "0016_faq_hit_count_grant")
    upgraded = await grants()
    assert {"question", "answer", "hit_count"} <= upgraded
    assert not {"id", "created_by"} & upgraded
    await _alembic(suite.migration_url, "downgrade", "0015_kb_domain_admission")
    assert await owner.fetchval("SELECT version_num FROM public.alembic_version") == (
        "0015_kb_domain_admission"
    )
    assert await grants() == upgraded - {"hit_count"}
    await _expect_pg_error(
        runtime, asyncpg.InsufficientPrivilegeError,
        "UPDATE public.faqs SET hit_count=hit_count+1 WHERE false"
    )
    await _alembic(suite.migration_url, "upgrade", "0016_faq_hit_count_grant")
    assert await grants() == upgraded
    assert await runtime.execute(
        "UPDATE public.faqs SET hit_count=hit_count+1 WHERE false"
    ) == "UPDATE 0"
