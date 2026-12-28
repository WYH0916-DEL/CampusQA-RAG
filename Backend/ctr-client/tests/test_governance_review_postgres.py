"""API-054～056 真实 PostgreSQL 集成测试：鉴权、If-Match、并发唯一生效、列级通知权限与审计事务。

运行约束（CI 与本地一致）：
- 运行库夹具使用 `migrated_database`（conftest 负责迁移至 head）；
- 接口服务连接 `DATABASE_URL` 指向最小权限运行账号 `campusqa_app`（suite.runtime_url）；
- 种子与清理使用迁移角色（suite.migration_url），种子单事务提交、失败自动回滚且 finally 兜底清理。
"""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.tokens import encode_access_token

from app.core.config import get_settings
from app.core.errors import AppError
from app.main import app
from app.modules.governance import service

_SECRET = secrets.token_hex(32)
_CORR_BASE = "/api/v1/admin/corrections"
_MARK_BASE = "/api/v1/admin/quality-marks"


def _headers(user: User) -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


async def _seed_message_pair(
    conn: asyncpg.Connection, *, session_id: int, seq_no: int, question: str
) -> tuple[int, int]:
    q_id = int(
        await conn.fetchval(
            "INSERT INTO public.chat_messages(session_id,role,seq_no,client_request_id,"
            "content,status) VALUES($1,'user',$2,$3,$4,'done') RETURNING id",
            session_id,
            seq_no,
            str(uuid4()),
            question,
        )
    )
    a_id = int(
        await conn.fetchval(
            "INSERT INTO public.chat_messages(session_id,role,seq_no,reply_to,"
            "status,outcome,content,finished_at) "
            "VALUES($1,'assistant',$2,$3,'done','clarify','待补充澄清的原回答',now()) RETURNING id",
            session_id,
            seq_no + 1,
            q_id,
        )
    )
    return q_id, a_id


async def _seed_correction(
    conn: asyncpg.Connection,
    *,
    session_id: int,
    user_id: int,
    seq_no: int,
    kind: str,
    content: str,
    created_at: datetime,
) -> int:
    _q_id, a_id = await _seed_message_pair(
        conn, session_id=session_id, seq_no=seq_no, question=f"{content}-提问"
    )
    return int(
        await conn.fetchval(
            "INSERT INTO public.corrections(message_id,user_id,kind,content,created_at,updated_at) "
            "VALUES($1,$2,$3,$4,$5,$5) RETURNING id",
            a_id,
            user_id,
            kind,
            content,
            created_at,
        )
    )


async def _cleanup(owner: asyncpg.Connection, ctx: dict[str, Any]) -> None:
    async with owner.transaction():
        if ctx["admin_ids"]:
            await owner.execute(
                "DELETE FROM public.audit_logs WHERE actor_id = ANY($1::bigint[])",
                ctx["admin_ids"],
            )
        if ctx["user_ids"] or ctx["correction_ids"]:
            await owner.execute(
                "DELETE FROM public.notifications WHERE user_id = ANY($1::bigint[]) "
                "OR correction_id = ANY($2::bigint[])",
                ctx["user_ids"],
                ctx["correction_ids"],
            )
        if ctx["correction_ids"]:
            await owner.execute(
                "DELETE FROM public.corrections WHERE id = ANY($1::bigint[])",
                ctx["correction_ids"],
            )
        if ctx["mark_ids"]:
            await owner.execute(
                "DELETE FROM public.quality_marks WHERE id = ANY($1::bigint[])",
                ctx["mark_ids"],
            )
        if ctx["session_ids"]:
            await owner.execute(
                "DELETE FROM public.chat_messages WHERE session_id = ANY($1::bigint[])",
                ctx["session_ids"],
            )
            await owner.execute(
                "DELETE FROM public.chat_sessions WHERE id = ANY($1::bigint[])",
                ctx["session_ids"],
            )
        all_user_ids = [*ctx["admin_ids"], *ctx["user_ids"]]
        if all_user_ids:
            await owner.execute(
                "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                all_user_ids,
            )


@pytest.fixture
async def gov_pg(
    migrated_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict[str, Any]]:
    suite = migrated_database
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    runtime_pg = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
    ctx: dict[str, Any] = {
        "admin_ids": [],
        "user_ids": [],
        "session_ids": [],
        "correction_ids": [],
        "mark_ids": [],
        "corr": {},
    }
    suffix = uuid4().hex[:8]
    try:
        assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"
        base_time = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)

        # 种子放进单个事务：任何一条失败都整体回滚，不留下半截数据。
        async with owner.transaction():
            for label, role, notify in (
                ("admin_a", "admin", True),
                ("admin_b", "admin", True),
                ("user_notify", "user", True),
                ("user_muted", "user", False),
            ):
                uid = int(
                    await owner.fetchval(
                        "INSERT INTO public.users("
                        "username,password_hash,role,nickname,notify_enabled) "
                        "VALUES($1,'synthetic',$2,$3,$4) RETURNING id",
                        f"gov_pg_{label}_{suffix}",
                        role,
                        f"治理测试{label}",
                        notify,
                    )
                )
                ctx[label] = uid
                if role == "admin":
                    ctx["admin_ids"].append(uid)
                else:
                    ctx["user_ids"].append(uid)

            for label in ("user_notify", "user_muted"):
                sid = int(
                    await owner.fetchval(
                        "INSERT INTO public.chat_sessions(user_id,title) VALUES($1,'治理真库测试') "
                        "RETURNING id",
                        ctx[label],
                    )
                )
                ctx[f"session_{label}"] = sid
                ctx["session_ids"].append(sid)

            # 4 条待处理纠错：覆盖 4 种用途与不同 kind/时间序。
            plans = [
                ("c_list_1", "user_notify", "correction", "奖学金条件写错", 60),
                ("c_list_2", "user_notify", "supplement", "补充红头文件文号", 50),
                ("c_list_3", "user_notify", "correction", "报修电话过时", 40),
                ("c_concurrent", "user_notify", "correction", "并发裁决目标", 30),
                ("c_already", "user_notify", "supplement", "重复裁决目标", 20),
                ("c_muted", "user_muted", "supplement", "关闭通知用户的纠错", 10),
                ("c_rollback", "user_notify", "correction", "事务回滚注入目标", 5),
            ]
            for key, user_label, kind, content, offset_sec in plans:
                cid = int(
                    await _seed_correction(
                        owner,
                        session_id=ctx[f"session_{user_label}"],
                        user_id=ctx[user_label],
                        seq_no=(offset_sec + 1) * 10,
                        kind=kind,
                        content=content,
                        created_at=base_time + timedelta(minutes=offset_sec),
                    )
                )
                ctx["corr"][key] = cid
                ctx["correction_ids"].append(cid)

            mark_id = int(
                await owner.fetchval(
                    "INSERT INTO public.quality_marks(message_id,admin_id,reason,note,status) "
                    "VALUES((SELECT message_id FROM public.corrections WHERE id=$1),"
                    "$2,'bad_citation','页码与原文不符','open') RETURNING id",
                    ctx["corr"]["c_list_1"],
                    ctx["admin_a"],
                )
            )
            ctx["mark_ids"].append(mark_id)
            ctx["mark_id"] = mark_id

        monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
        monkeypatch.setenv("JWT_SECRET", _SECRET)
        get_settings.cache_clear()

        users_map = {
            ctx["admin_a"]: User(
                id=ctx["admin_a"],
                username=f"gov_admin_a_{suffix}",
                role="admin",
                nickname="治理管理员甲",
            ),
            ctx["admin_b"]: User(
                id=ctx["admin_b"],
                username=f"gov_admin_b_{suffix}",
                role="admin",
                nickname="治理管理员乙",
            ),
            ctx["user_notify"]: User(
                id=ctx["user_notify"],
                username=f"gov_user_n_{suffix}",
                role="user",
                nickname="普通用户开通知",
            ),
            ctx["user_muted"]: User(
                id=ctx["user_muted"],
                username=f"gov_user_m_{suffix}",
                role="user",
                nickname="普通用户关通知",
            ),
        }
        original_store = getattr(app.state, "auth_store", None)
        store = AsyncMock(spec=AuthStore)
        store.resolve.side_effect = lambda uid, _jti: users_map.get(int(uid))
        app.state.auth_store = store
        ctx["users"] = users_map
        ctx["owner"] = owner
        ctx["runtime_pg"] = runtime_pg
        ctx["admin_a"] = users_map[ctx["admin_a"]]
        ctx["admin_b"] = users_map[ctx["admin_b"]]
        ctx["user_plain"] = users_map[ctx["user_notify"]]
        yield ctx
    finally:
        try:
            if "original_store" in locals():
                app.state.auth_store = original_store
            get_settings.cache_clear()
            await _cleanup(owner, ctx)
        finally:
            await runtime_pg.close()
            await owner.close()


def _detail(row: asyncpg.Record) -> dict[str, Any]:
    raw = row["detail"]
    return json.loads(raw) if isinstance(raw, str) else dict(raw)


async def _audit_rows(owner: asyncpg.Connection, target_id: int) -> list[asyncpg.Record]:
    return await owner.fetch(
        "SELECT actor_id, action, detail FROM public.audit_logs "
        "WHERE target_id = $1 AND action IN ('correction.accept', 'correction.reject') ORDER BY id",
        target_id,
    )


async def test_pg_01_list_authz_bounds_and_no_write_audit(gov_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = gov_pg["owner"]
    runtime_pg: asyncpg.Connection = gov_pg["runtime_pg"]
    admin_ids = gov_pg["admin_ids"]
    h_admin = _headers(gov_pg["admin_a"])
    h_plain = _headers(gov_pg["user_plain"])

    before = int(
        await owner.fetchval(
            "SELECT count(*) FROM public.audit_logs "
            "WHERE actor_id = ANY($1::bigint[]) AND action = 'correction.list'",
            admin_ids,
        )
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get(_CORR_BASE)).status_code == 401
        assert (await client.get(_CORR_BASE, headers=h_plain)).status_code == 403

        for suffix in (
            "?status=unknown",
            "?page=0",
            "?page=1000001",
            f"?page={10**23}",
            "?pageSize=0",
            "?pageSize=101",
            "?keyword=奖学金",
            "?status=pending&status=accepted",
        ):
            resp = await client.get(f"{_CORR_BASE}{suffix}", headers=h_admin)
            assert resp.status_code == 422, (suffix, resp.status_code, resp.text)
            assert resp.json()["code"] == "VALIDATION_ERROR"

        max_page = await client.get(f"{_CORR_BASE}?page=1000000&pageSize=20", headers=h_admin)
        assert max_page.status_code == 200 and max_page.json()["items"] == []
        assert max_page.json()["page"] == 1000000
        assert max_page.headers["cache-control"] == "no-store"

        listed = await client.get(
            f"{_CORR_BASE}?status=pending&pageSize=100&page=1", headers=h_admin
        )
        assert listed.status_code == 200, listed.text
        mine = [
            item
            for item in listed.json()["items"]
            if int(item["id"]) in set(gov_pg["correction_ids"])
        ]
        assert len(mine) == len(gov_pg["correction_ids"])
        by_id = {item["id"]: item for item in mine}
        for cid in gov_pg["correction_ids"]:
            item = by_id[str(cid)]
            assert isinstance(item["id"], str) and isinstance(item["messageId"], str)
            assert isinstance(item["userId"], str) and item["kind"] in ("correction", "supplement")
            assert item["revision"] == 1 and item["status"] == "pending"

        # 新种子的 created_at 明确，列表严格按 created_at DESC, id DESC。
        created_seq = [datetime.fromisoformat(item["createdAt"]) for item in mine]
        assert created_seq == sorted(created_seq, reverse=True)

    after = int(
        await owner.fetchval(
            "SELECT count(*) FROM public.audit_logs "
            "WHERE actor_id = ANY($1::bigint[]) AND action = 'correction.list'",
            admin_ids,
        )
    )
    assert after == before, "只读分页不应再写 correction.list 审计"

    # 运行角色必须是 campusqa_app，且通知表只允许白名单 6 列 INSERT、只允许 UPDATE read_at。
    assert await runtime_pg.fetchval("SELECT current_user") == "campusqa_app"
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with runtime_pg.transaction():
            await runtime_pg.execute(
                "INSERT INTO public.notifications(user_id,event_key,content,read_at) "
                "VALUES($1,'forbidden_col','不应写入',now())",
                gov_pg["user_plain"].id,
            )
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with runtime_pg.transaction():
            await runtime_pg.execute("UPDATE public.notifications SET content='篡改' WHERE id = -1")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with runtime_pg.transaction():
            await runtime_pg.execute("DELETE FROM public.notifications WHERE id = -1")

    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.notifications WHERE event_key = 'forbidden_col'"
        )
        == 0
    )


async def test_pg_02_patch_if_match_and_concurrent_single_winner(gov_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = gov_pg["owner"]
    cid = gov_pg["corr"]["c_concurrent"]
    cid_dup = gov_pg["corr"]["c_already"]
    url = f"{_CORR_BASE}/{cid}"
    h_a = {**_headers(gov_pg["admin_a"]), "If-Match": "1"}
    h_b = {**_headers(gov_pg["admin_b"]), "If-Match": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.patch(url, json={"status": "accepted", "reply": "无令牌"})
        ).status_code == 401
        assert (
            await client.patch(
                url,
                json={"status": "accepted", "reply": "非管理员"},
                headers=_headers(gov_pg["user_plain"]),
            )
        ).status_code == 403

        for bad_headers in (
            _headers(gov_pg["admin_a"]),
            {**_headers(gov_pg["admin_a"]), "If-Match": "abc"},
            {**_headers(gov_pg["admin_a"]), "If-Match": "01"},
        ):
            resp = await client.patch(
                url, json={"status": "accepted", "reply": "缺版本"}, headers=bad_headers
            )
            assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"

        dup_header_resp = await client.patch(
            url,
            json={"status": "accepted", "reply": "重复头"},
            headers=[
                ("Authorization", _headers(gov_pg["admin_a"])["Authorization"]),
                ("If-Match", "1"),
                ("If-Match", "1"),
            ],
        )
        assert dup_header_resp.status_code == 400

        stale = await client.patch(
            url,
            json={"status": "accepted", "reply": "旧版本号"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "9"},
        )
        assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
        row = await owner.fetchrow(
            "SELECT status, revision FROM public.corrections WHERE id=$1", cid
        )
        assert row["status"] == "pending" and int(row["revision"]) == 1
        assert (
            await owner.fetchval(
                "SELECT count(*) FROM public.notifications WHERE correction_id=$1", cid
            )
            == 0
        )
        assert await _audit_rows(owner, cid) == []

        # 两名管理员并发带同一 If-Match 裁决同一纠错：行锁 + 乐观锁保证恰好一人成功。
        r1, r2 = await asyncio.gather(
            client.patch(url, json={"status": "accepted", "reply": "甲采纳意见"}, headers=h_a),
            client.patch(url, json={"status": "rejected", "reply": "乙驳回意见"}, headers=h_b),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 409], (r1.text, r2.text)
        body = r1.json() if r1.status_code == 200 else r2.json()
        assert body["revision"] == 2 and body["handledBy"] in (
            str(gov_pg["admin_ids"][0]),
            str(gov_pg["admin_ids"][1]),
        )
        assert body["userId"] == str(gov_pg["user_plain"].id)

        row = await owner.fetchrow(
            "SELECT status, resolution, revision FROM public.corrections WHERE id=$1", cid
        )
        assert int(row["revision"]) == 2 and row["resolution"] in ("甲采纳意见", "乙驳回意见")
        notices = await owner.fetch(
            "SELECT event_key, category, kind, content, read_at FROM public.notifications "
            "WHERE correction_id=$1",
            cid,
        )
        assert len(notices) == 1
        notice = notices[0]
        assert notice["event_key"] == f"correction_result:{cid}"
        assert notice["category"] == "correction_result" and notice["kind"] == "correction_result"
        assert notice["read_at"] is None
        assert "已修订相关政策说明" not in notice["content"]
        if body["status"] == "accepted":
            assert notice["content"] == service._ACCEPTED_SUMMARY
        audits = await _audit_rows(owner, cid)
        expected_action = (
            "correction.accept" if body["status"] == "accepted" else "correction.reject"
        )
        assert len(audits) == 1 and audits[0]["action"] == expected_action
        assert _detail(audits[0])["notified"] is True

        # 顺序重复裁决（另一目标带最新 revision=2）：409 ALREADY_HANDLED，通知与审计不新增。
        dup_url = f"{_CORR_BASE}/{cid_dup}"
        first_dup = await client.patch(
            dup_url,
            json={"status": "rejected", "reply": "首次驳回"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "1"},
        )
        assert first_dup.status_code == 200, first_dup.text
        again = await client.patch(
            dup_url,
            json={"status": "accepted", "reply": "再次裁决"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "2"},
        )
        assert again.status_code == 409 and again.json()["code"] == "ALREADY_HANDLED"
        assert len(await _audit_rows(owner, cid_dup)) == 1
        dup_notices = int(
            await owner.fetchval(
                "SELECT count(*) FROM public.notifications WHERE correction_id=$1", cid_dup
            )
        )
        assert dup_notices == 1

        # 数据库层 (user_id, event_key) 唯一约束兜底去重。
        with pytest.raises(asyncpg.UniqueViolationError):
            async with owner.transaction():
                await owner.execute(
                    "INSERT INTO public.notifications(user_id,event_key,content,correction_id) "
                    "VALUES($1,$2,'重复事件键兜底',$3)",
                    gov_pg["user_plain"].id,
                    notice["event_key"],
                    cid,
                )


async def test_pg_03_notify_switch_and_transaction_rollback(
    gov_pg: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    owner: asyncpg.Connection = gov_pg["owner"]
    muted_cid = gov_pg["corr"]["c_muted"]
    rb_cid = gov_pg["corr"]["c_rollback"]
    h_muted = {**_headers(gov_pg["admin_a"]), "If-Match": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        rejected = await client.patch(
            f"{_CORR_BASE}/{muted_cid}",
            json={"status": "rejected", "reply": "已核实原回答无误"},
            headers=h_muted,
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
        assert (
            await owner.fetchval(
                "SELECT count(*) FROM public.notifications WHERE correction_id=$1", muted_cid
            )
            == 0
        )
        audits_muted = await _audit_rows(owner, muted_cid)
        assert len(audits_muted) == 1 and audits_muted[0]["action"] == "correction.reject"
        assert _detail(audits_muted[0])["notified"] is False

        # 故障注入：更新纠错、插入通知与写审计均完成后，在审计函数末尾抛错 → 整笔事务必须回滚。
        original_audit = service._audit

        async def _flaky_audit(conn: asyncpg.Connection, **kwargs: Any) -> None:
            await original_audit(conn, **kwargs)
            if kwargs["action"] == "correction.accept" and kwargs["target_id"] == rb_cid:
                raise AppError(503, "UNAVAILABLE", "注入审计写入异常")

        monkeypatch.setattr(service, "_audit", _flaky_audit)
        failed = await client.patch(
            f"{_CORR_BASE}/{rb_cid}",
            json={"status": "accepted", "reply": "应被事务回滚的裁决"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "1"},
        )
        assert failed.status_code == 503

    row = await owner.fetchrow(
        "SELECT status, handled_by, resolution, revision FROM public.corrections WHERE id=$1",
        rb_cid,
    )
    assert row["status"] == "pending" and row["handled_by"] is None and row["resolution"] is None
    assert int(row["revision"]) == 1
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM public.notifications WHERE correction_id=$1", rb_cid
        )
        == 0
    )
    assert await _audit_rows(owner, rb_cid) == []


async def test_pg_04_quality_mark_lifecycle_and_if_match(gov_pg: dict[str, Any]) -> None:
    owner: asyncpg.Connection = gov_pg["owner"]
    mark_id = gov_pg["mark_id"]
    url = f"{_MARK_BASE}/{mark_id}"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.patch(url, json={"status": "resolved", "note": "匿名"})
        ).status_code == 401
        assert (
            await client.patch(
                url,
                json={"status": "resolved", "note": "非管理员"},
                headers=_headers(gov_pg["user_plain"]),
            )
        ).status_code == 403

        stale = await client.patch(
            url,
            json={"status": "resolved", "note": "版本不对"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "5"},
        )
        assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"

        same = await client.patch(
            url,
            json={"status": "open", "note": "状态未变"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "1"},
        )
        assert same.status_code == 409 and same.json()["code"] == "INVALID_TRANSITION"

        resolved = await client.patch(
            url,
            json={"status": "resolved", "note": "已核对文档第 3 页"},
            headers={**_headers(gov_pg["admin_a"]), "If-Match": "1"},
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["status"] == "resolved" and resolved.json()["revision"] == 2
        assert resolved.json()["resolvedBy"] == str(gov_pg["admin_a"].id)

        reopened = await client.patch(
            url,
            json={"status": "open", "note": "仍有遗漏"},
            headers={**_headers(gov_pg["admin_b"]), "If-Match": "2"},
        )
        assert reopened.status_code == 200 and reopened.json()["status"] == "open"
        assert reopened.json()["revision"] == 3 and reopened.json()["resolvedBy"] is None

    audits = await owner.fetch(
        "SELECT actor_id, action FROM public.audit_logs "
        "WHERE target_type='quality_mark' AND target_id=$1 "
        "AND action IN ('quality_mark.resolve','quality_mark.reopen') "
        "ORDER BY id",
        mark_id,
    )
    assert [(int(r["actor_id"]), r["action"]) for r in audits] == [
        (gov_pg["admin_a"].id, "quality_mark.resolve"),
        (gov_pg["admin_b"].id, "quality_mark.reopen"),
    ]


@pytest.mark.asyncio
async def test_ac_u07_03_rejected_invalid_reply_422_without_side_effects_on_real_pg(
    gov_pg: dict[str, Any],
) -> None:
    """AC-U07-03 驳回缺原因/空串/纯空白/超 1000 字均 422，纠错保持 pending 且不写通知。"""
    owner: asyncpg.Connection = gov_pg["owner"]
    cid = gov_pg["corr"]["c_concurrent"]
    headers = {**_headers(gov_pg["admin_a"]), "If-Match": "1"}
    url = f"{_CORR_BASE}/{cid}"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for body in (
            {"status": "rejected"},
            {"status": "rejected", "reply": ""},
            {"status": "rejected", "reply": "  \n  "},
            {"status": "rejected", "reply": "驳" * 1001},
        ):
            resp = await client.patch(url, json=body, headers=headers)
            assert resp.status_code == 422, (body, resp.status_code)
            row = await owner.fetchrow(
                "SELECT status, revision, handled_by, handled_at "
                "FROM public.corrections WHERE id=$1",
                cid,
            )
            assert (
                row["status"] == "pending"
                and int(row["revision"]) == 1
                and row["handled_by"] is None
                and row["handled_at"] is None
            )
            notices = int(
                await owner.fetchval(
                    "SELECT count(*) FROM public.notifications WHERE correction_id=$1", cid
                )
            )
            assert notices == 0


@pytest.mark.asyncio
async def test_ac_u07_04_accept_persists_handled_by_and_handled_at_on_real_pg(
    gov_pg: dict[str, Any],
) -> None:
    """AC-U07-04 采纳后响应与 DB handled_by/handled_at 一致且时间有效。"""
    owner: asyncpg.Connection = gov_pg["owner"]
    cid = gov_pg["corr"]["c_already"]
    admin_id = gov_pg["admin_a"].id
    headers = {**_headers(gov_pg["admin_a"]), "If-Match": "1"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.patch(
            f"{_CORR_BASE}/{cid}",
            json={"status": "accepted", "reply": "  核对无误予以采纳  "},
            headers=headers,
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["handledBy"] == str(admin_id)
    assert body["handledAt"] is not None and body["reply"] == "核对无误予以采纳"

    row = await owner.fetchrow(
        "SELECT handled_by, handled_at, resolution, status FROM public.corrections WHERE id=$1",
        cid,
    )
    assert int(row["handled_by"]) == admin_id
    assert row["handled_at"] is not None and row["status"] == "accepted"
    assert row["resolution"] == "核对无误予以采纳"
    assert abs((datetime.now(UTC) - row["handled_at"]).total_seconds()) < 600


@pytest.mark.asyncio
async def test_ac_u10_03_staff_identity_with_user_role_forbidden_on_admin_routes(
    gov_pg: dict[str, Any],
) -> None:
    """AC-U10-03 改为教职工身份后 DB role 仍为 user，新令牌访问管理端全部 403、无令牌 401。"""
    owner: asyncpg.Connection = gov_pg["owner"]
    uid = gov_pg["user_plain"].id
    await owner.execute(
        "UPDATE public.users SET identity_type='staff' WHERE id=$1", uid
    )
    row = await owner.fetchrow(
        "SELECT username, role, nickname FROM public.users WHERE id=$1", uid
    )
    assert row["role"] == "user"
    fresh_user = User(
        id=uid, username=row["username"], role=row["role"], nickname=row["nickname"]
    )
    headers = _headers(fresh_user)

    concrete_admin_paths = [
        "/api/v1/admin/corrections",
        "/api/v1/admin/quality-marks",
        "/api/v1/admin/faqs",
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        unauth = await client.get("/api/v1/admin/corrections")
        assert unauth.status_code == 401
        for path in concrete_admin_paths:
            resp = await client.get(path, headers=headers)
            assert resp.status_code == 403, (path, resp.status_code)
        spoof = await client.get(
            "/api/v1/admin/corrections?role=admin", headers=headers
        )
        assert spoof.status_code in (403, 422)
