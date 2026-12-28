"""G2-D PostgreSQL 仓储在发布指针、候选稿、有效期和停用下的真实库回归。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.knowledge.repository import (
    PostgresKnowledgeRepository,
    get_knowledge_repository,
)

DEPT_A, DEPT_B, DEPT_OFF = 9101, 9102, 9103
TOPIC_A, TOPIC_B = 9201, 9202
ACTOR = 900002
TODAY = date(2026, 12, 23)
HASH = "a" * 64


async def _insert_version(
    connection: asyncpg.Connection,
    *,
    document_id: int,
    version_no: int,
    title: str,
    status: str = "ready",
    chunk_count: int = 2,
    issued_on: date | None = date(2026, 8, 15),
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> None:
    await connection.execute(
        """
        INSERT INTO public.document_versions (
            document_id, version_no, change_type, created_by, title, dept_id, topic_id,
            file_name, file_type, file_size, file_hash, storage_path, status, stage,
            progress, chunk_count, issued_on, valid_from, valid_to, published_at
        ) VALUES (
            $1,$2,'upload',$3,$4,$5,$6,'policy.pdf','pdf',100,$7,'synthetic/policy.pdf',
            $8,'ready',100,$9,$10,$11,$12,now()
        )
        """,
        document_id,
        version_no,
        ACTOR,
        title,
        DEPT_A if document_id % 2 else DEPT_B,
        TOPIC_A if document_id % 2 else TOPIC_B,
        HASH,
        status,
        chunk_count,
        issued_on,
        valid_from,
        valid_to,
    )


async def _insert_document(
    connection: asyncpg.Connection,
    *,
    document_id: int,
    title: str,
    publish_status: str = "published",
    status: str = "ready",
    current_version: int | None = 1,
    candidate_version: int | None = None,
    version_status: str = "ready",
    chunk_count: int = 2,
    issued_on: date | None = date(2026, 8, 15),
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> None:
    dept_id = DEPT_A if document_id % 2 else DEPT_B
    topic_id = TOPIC_A if document_id % 2 else TOPIC_B
    await connection.execute(
        """
        INSERT INTO public.documents (
            id, title, dept_id, topic_id, uploaded_by, current_version,
            candidate_version, status, publish_status, deleted_at
        ) OVERRIDING SYSTEM VALUE VALUES (
            $1,$2,$3,$4,$5,NULL,NULL,$6,$7,
            CASE WHEN $7 = 'deleted' THEN now() ELSE NULL END
        )
        """,
        document_id,
        title,
        dept_id,
        topic_id,
        ACTOR,
        status,
        publish_status,
    )
    if current_version is not None:
        await _insert_version(
            connection,
            document_id=document_id,
            version_no=current_version,
            title=title,
            status=version_status,
            chunk_count=chunk_count,
            issued_on=issued_on,
            valid_from=valid_from,
            valid_to=valid_to,
        )
    if candidate_version is not None and candidate_version != current_version:
        await _insert_version(
            connection,
            document_id=document_id,
            version_no=candidate_version,
            title="尚未发布的候选稿",
            issued_on=issued_on,
        )
    await connection.execute(
        "UPDATE public.documents SET current_version=$2, candidate_version=$3 WHERE id=$1",
        document_id,
        current_version,
        candidate_version,
    )


@pytest.fixture
async def repository(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[PostgresKnowledgeRepository]:
    suite = migrated_user_database
    connection = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    try:
        await connection.execute(
            "TRUNCATE public.chunks, public.document_versions, public.documents "
            "RESTART IDENTITY CASCADE"
        )
        await connection.execute(
            "INSERT INTO public.users(id,username,password_hash,role,nickname) "
            "OVERRIDING SYSTEM VALUE VALUES ($1,'kb_repo_test','synthetic','admin','仓储测试') "
            "ON CONFLICT (id) DO NOTHING",
            ACTOR,
        )
        await connection.execute(
            "INSERT INTO public.departments(id,name,sort_order,enabled) OVERRIDING SYSTEM VALUE "
            "VALUES ($1,'乙部门',2,true),($2,'甲部门',1,true),($3,'停用部门',3,false) "
            "ON CONFLICT (id) DO NOTHING",
            DEPT_B,
            DEPT_A,
            DEPT_OFF,
        )
        await connection.execute(
            "INSERT INTO public.topics(id,name,sort_order,enabled) OVERRIDING SYSTEM VALUE "
            "VALUES ($1,'主题甲',20,true),($2,'主题乙',10,true),($3,'停用主题',1,false) "
            "ON CONFLICT (id) DO NOTHING",
            TOPIC_A,
            TOPIC_B,
            9203,
        )
        # 奇偶映射：奇数文档属于甲部门/主题甲，偶数属于乙部门/主题乙。
        await _insert_document(
            connection, document_id=9301, title="线上旧版", issued_on=date(2026, 8, 15)
        )
        await _insert_document(
            connection,
            document_id=9302,
            title="最新政策",
            issued_on=date(2026, 12, 1),
            valid_from=date(2026, 12, 1),
            valid_to=date(2027, 12, 31),
        )
        await _insert_document(
            connection,
            document_id=9303,
            title="候选稿隔离",
            candidate_version=2,
            issued_on=date(2026, 10, 1),
        )
        await _insert_document(
            connection,
            document_id=9304,
            title="已停用",
            publish_status="disabled",
            issued_on=date(2026, 11, 1),
        )
        await _insert_document(
            connection,
            document_id=9305,
            title="未来政策",
            valid_from=date(2027, 1, 1),
            issued_on=date(2026, 12, 20),
        )
        await _insert_document(
            connection,
            document_id=9306,
            title="过期政策",
            valid_to=date(2026, 12, 22),
        )
        await _insert_document(
            connection,
            document_id=9307,
            title="线上版本失败",
            version_status="failed",
        )
        await _insert_document(
            connection,
            document_id=9308,
            title="草稿",
            publish_status="draft",
            current_version=None,
            candidate_version=1,
        )
        await _insert_document(
            connection,
            document_id=9309,
            title="无发文日期",
            issued_on=None,
            candidate_version=1,
        )
        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        get_settings.cache_clear()
        selected = get_knowledge_repository()
        assert isinstance(selected, PostgresKnowledgeRepository)
        yield selected
    finally:
        get_settings.cache_clear()
        await connection.execute(
            "TRUNCATE public.chunks, public.document_versions, public.documents "
            "RESTART IDENTITY CASCADE"
        )
        await connection.execute(
            "DELETE FROM public.departments WHERE id = ANY($1::bigint[])",
            [DEPT_A, DEPT_B, DEPT_OFF],
        )
        await connection.close()


@pytest.mark.asyncio
async def test_repository_hides_candidate_disabled_expired_and_failed(
    repository: PostgresKnowledgeRepository,
    migrated_user_database: TestDatabaseSuite,
) -> None:
    departments = await repository.list_departments()
    owner = await asyncpg.connect(
        normalize_database_url(migrated_user_database.migration_url), timeout=10
    )
    try:
        d28_rows = {
            r["name"]: int(r["id"])
            for r in await owner.fetch(
                "SELECT id, name FROM public.departments WHERE name = ANY($1::text[])",
                ["研究生院", "国际交流处", "财务处", "学校办公室"],
            )
        }
    finally:
        await owner.close()
    assert len(d28_rows) == 4
    expected_departments = [
        (DEPT_A, "甲部门"),
        (DEPT_B, "乙部门"),
        (d28_rows["研究生院"], "研究生院"),
        (d28_rows["国际交流处"], "国际交流处"),
        (d28_rows["财务处"], "财务处"),
        (d28_rows["学校办公室"], "学校办公室"),
    ]
    assert [(item.id, item.name) for item in departments] == expected_departments
    topics = await repository.list_topics()
    assert [(item.id, item.name, item.sort_order) for item in topics] == [
        (TOPIC_B, "主题乙", 10),
        (TOPIC_A, "主题甲", 20),
    ]
    rows, total = await repository.list_visible_documents(
        dept_id=None, topic_id=None, page=1, page_size=20, today=TODAY
    )
    assert total == 4
    assert [item.id for item in rows] == [9302, 9303, 9301, 9309]
    by_id = {item.id: item for item in rows}
    assert by_id[9303].title == "候选稿隔离" and by_id[9303].version_no == 1
    assert all(item.id not in {9304, 9305, 9306, 9307, 9308} for item in rows)


@pytest.mark.asyncio
async def test_repository_intersection_and_pagination_totals(
    repository: PostgresKnowledgeRepository,
) -> None:
    rows, total = await repository.list_visible_documents(
        dept_id=DEPT_B, topic_id=TOPIC_B, page=1, page_size=20, today=TODAY
    )
    assert total == 1 and [item.id for item in rows] == [9302]
    none_rows, none_total = await repository.list_visible_documents(
        dept_id=DEPT_A, topic_id=TOPIC_B, page=1, page_size=20, today=TODAY
    )
    assert none_total == 0 and not none_rows
    page1, total1 = await repository.list_visible_documents(
        dept_id=None, topic_id=None, page=1, page_size=2, today=TODAY
    )
    page4, total4 = await repository.list_visible_documents(
        dept_id=None, topic_id=None, page=4, page_size=2, today=TODAY
    )
    assert total1 == 4 and total4 == 4
    assert [item.id for item in page1] == [9302, 9303]
    assert not page4


def test_ac_u11_01_u11_04_http_filter_order_and_pagination_on_real_pg(
    repository: PostgresKnowledgeRepository,
    migrated_user_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-U11-01 查询参数换序结果一致；AC-U11-02 交叉空结果；AC-U11-04 带筛选翻页不丢筛选不重复。"""
    suite = migrated_user_database
    secret = "s" * 64
    actor = User(id=ACTOR, username="g5d_u11_http", role="user", nickname="U11 HTTP 测试")
    store = AsyncMock(spec=AuthStore)
    store.resolve.return_value = actor
    original_store = app.state.auth_store
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("JWT_SECRET", secret)
    get_settings.cache_clear()
    app.state.auth_store = store
    issued_at = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=actor,
        jti=uuid4(),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(hours=1),
        secret=secret,
    )
    headers = {"Authorization": f"Bearer {token}"}
    try:
        client = TestClient(app)
        try:
            unauth = client.get(
                "/api/v1/kb/documents", params={"deptId": str(DEPT_A)}
            )
            assert unauth.status_code == 401

            r1 = client.get(
                "/api/v1/kb/documents",
                params={"deptId": str(DEPT_A), "topicId": str(TOPIC_A)},
                headers=headers,
            )
            r2 = client.get(
                "/api/v1/kb/documents",
                params={"topicId": str(TOPIC_A), "deptId": str(DEPT_A)},
                headers=headers,
            )
            assert r1.status_code == 200 and r2.status_code == 200
            assert r1.json() == r2.json() and r1.json()["total"] >= 2

            cross = client.get(
                "/api/v1/kb/documents",
                params={"deptId": str(DEPT_A), "topicId": str(TOPIC_B)},
                headers=headers,
            )
            assert cross.status_code == 200
            assert cross.json()["total"] == 0 and cross.json()["items"] == []

            b1 = client.get(
                "/api/v1/kb/documents",
                params={"deptId": str(DEPT_A), "page": 1, "pageSize": 1},
                headers=headers,
            ).json()
            b2 = client.get(
                "/api/v1/kb/documents",
                params={"deptId": str(DEPT_A), "page": 2, "pageSize": 1},
                headers=headers,
            ).json()
            b_far = client.get(
                "/api/v1/kb/documents",
                params={"deptId": str(DEPT_A), "page": 99, "pageSize": 1},
                headers=headers,
            ).json()
            assert b1["total"] == b2["total"] == b_far["total"]
            ids1 = [item["id"] for item in b1["items"]]
            ids2 = [item["id"] for item in b2["items"]]
            assert len(ids1) == 1 and len(ids2) == 1 and ids1 != ids2
            assert b_far["items"] == []
        finally:
            client.close()
    finally:
        app.state.auth_store = original_store
        app.dependency_overrides.clear()
        get_settings.cache_clear()
