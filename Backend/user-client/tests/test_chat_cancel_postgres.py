"""API-011 取消接口与断流恢复闭环的真实 PostgreSQL 16 集成测试（campusqa_app 运行连接）。"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest
from campusqa_platform.auth import AuthStore
from campusqa_platform.db import TestDatabaseSuite, normalize_database_url
from campusqa_platform.passwords import hash_password
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.integrations.health_gate import ConsecutiveHealthGate
from app.integrations.route_resolver import build_primary_route_config
from app.main import create_app
from app.modules.chat import ask_repository
from app.modules.chat.ask_schemas import AskRequest
from app.modules.chat.ask_service import ChatAskService, get_chat_ask_service
from app.rag.turn.contracts import RagConfigSnapshot
from app.rag.turn.embeddings import LocalHashEmbedding, hash_embed_text, tokenize_lexical
from app.schemas.rag_config import RagConfig

API = "/api/v1"
GOOD_ANSWER = "蓝桥奖申请条件为绩点不低于 3.0。[1]"


class StaticReranker:
    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        return [4.0] * len(passages)


class SlowScriptStream(httpx.AsyncByteStream):
    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.started = asyncio.Event()
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.started.set()
        for step in self.steps:
            if isinstance(step, tuple) and step[0] == "wait":
                await asyncio.wait_for(step[1].wait(), timeout=15.0)
                continue
            yield step if isinstance(step, bytes) else str(step).encode("utf-8")

    async def aclose(self) -> None:
        self.closed = True


def _chunk(text: str, finish: bool = False) -> bytes:
    payload = {
        "model": "mock-cancel-model",
        "choices": [{"index": 0, "delta": {} if finish else {"content": text}}],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


END_FRAME = b"data: [DONE]\n\n"


def _sse_events(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for block in raw.decode("utf-8").split("\n\n"):
        if not block.strip():
            continue
        ev, data_lines = "", []
        for line in block.split("\n"):
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            out.append((ev, json.loads("\n".join(data_lines))))
    return out


@dataclass
class CancelEnv:
    suite: TestDatabaseSuite
    app: Any
    client: TestClient
    owner: asyncpg.Connection
    users: dict[str, dict[str, Any]]
    tokens: dict[str, str]
    dept_id: int
    topic_id: int
    doc_ids: list[int] = field(default_factory=list)
    stream_calls: int = 0

    def headers(self, who: str = "jia") -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[who]}"}

    def create_session(self, who: str = "jia", title: str = "取消测试会话") -> dict[str, Any]:
        r = self.client.post(
            f"{API}/chat/sessions",
            json={"title": title},
            headers={**self.headers(who), "Idempotency-Key": str(uuid4())},
        )
        assert r.status_code == 201, r.text
        return r.json()

    def cancel(self, sid: str | int, crid: str, *, who: str = "jia", **kw: Any) -> httpx.Response:
        return self.client.post(
            f"{API}/chat/sessions/{sid}/cancel",
            json={"clientRequestId": crid},
            headers=self.headers(who),
            **kw,
        )

    def messages_by_key(self, sid: str | int, crid: str, who: str = "jia") -> dict[str, Any]:
        r = self.client.get(
            f"{API}/chat/sessions/{sid}/messages",
            params={"clientRequestId": crid},
            headers=self.headers(who),
        )
        assert r.status_code == 200, r.text
        return r.json()

    def make_service(self, script: list[Any] | SlowScriptStream | None = None) -> ChatAskService:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if not body.get("stream"):
                return httpx.Response(
                    200,
                    json={
                        "model": body.get("model", "m"),
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                    },
                )
            self.stream_calls += 1
            steps = script if isinstance(script, list) else None
            st = (
                script
                if isinstance(script, SlowScriptStream)
                else SlowScriptStream(steps or [_chunk(GOOD_ANSWER), _chunk("", True), END_FRAME])
            )
            return httpx.Response(
                200, headers={"Content-Type": "text/event-stream; charset=utf-8"}, stream=st
            )

        settings = get_settings()
        gate = ConsecutiveHealthGate()
        primary = build_primary_route_config(settings)
        gate.reconcile([primary], {})
        gate.record_result(primary.name, True)
        gate.record_result(primary.name, True)
        service = ChatAskService(
            settings,
            health_gate=gate,
            llm_transport=httpx.MockTransport(handler),
            embedding_port=LocalHashEmbedding(),
            rerank_port=StaticReranker(),
        )
        orig_reg = service.register_turn

        async def wrapped_register(**kwargs: Any) -> Any:
            reg = await orig_reg(**kwargs)
            reg.config_snapshot = RagConfigSnapshot(
                config=RagConfig(), version_no=None, source="test"
            )
            return reg

        service.register_turn = wrapped_register  # type: ignore[method-assign]
        return service

    def use_service(self, service: ChatAskService) -> None:
        self.app.dependency_overrides[get_chat_ask_service] = lambda: service

    async def seed_policy_chunk(self) -> None:
        content = "蓝桥奖申请条件为绩点不低于 3.0。"
        search_text = " ".join(tokenize_lexical(f"蓝桥奖学金办法 {content}"))
        vec_literal = (
            "[" + ",".join(f"{v:.8f}" for v in hash_embed_text(f"蓝桥奖学金办法 {content}")) + "]"
        )
        async with self.owner.transaction():
            doc_id = int(
                await self.owner.fetchval(
                    "INSERT INTO public.documents (title, dept_id, topic_id, "
                    "uploaded_by, status, publish_status, current_version) "
                    "VALUES ('蓝桥奖学金办法', $1, $2, $3, 'ready', 'published', NULL) "
                    "RETURNING id",
                    self.dept_id,
                    self.topic_id,
                    self.users["admin"]["id"],
                )
            )
            await self.owner.execute(
                "INSERT INTO public.document_versions (document_id, "
                "version_no, created_by, title, dept_id, topic_id, "
                "file_name, file_type, file_size, file_hash, storage_path, "
                "status, stage, progress, chunk_count, published_at) "
                "VALUES ($1, 1, $2, '蓝桥奖学金办法', $3, $4, 'p.pdf', 'pdf', 100, "
                "$5, 's/p.pdf', 'ready', 'ready', 100, 1, now())",
                doc_id,
                self.users["admin"]["id"],
                self.dept_id,
                self.topic_id,
                "d" * 64,
            )
            await self.owner.execute(
                "UPDATE public.documents SET current_version = 1 WHERE id = $1", doc_id
            )
            await self.owner.execute(
                "INSERT INTO public.chunks (document_id, version_no, "
                "chunk_index, section_title, page_no, page_end, "
                "char_start, char_end, source_text, content, search_text, "
                "token_count, embedding, embedding_model) "
                "VALUES ($1, 1, 1, '第三条', 1, 1, 0, $2, $3, $3, $4, $5, "
                "$6::text::vector, 'local-hash-v1')",
                doc_id,
                len(content),
                content,
                search_text,
                max(1, len(search_text.split())),
                vec_literal,
            )
        self.doc_ids.append(doc_id)

    async def insert_manual_turn(
        self,
        session_id: int,
        crid: str,
        *,
        status: str = "streaming",
        content: str = "",
        trace: dict[str, Any] | None = None,
    ) -> tuple[int, int]:
        body = content if content else ("已完成回答正文" if status == "done" else "部分片段")
        outcome = "refused" if status == "done" else None
        err_code = "LLM_UNAVAILABLE" if status == "error" else None
        async with self.owner.transaction():
            base_seq = int(
                await self.owner.fetchval(
                    "SELECT COALESCE(MAX(seq_no), 0) FROM public.chat_messages WHERE session_id=$1",
                    session_id,
                )
            )
            uid = int(
                await self.owner.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id, role, seq_no, client_request_id, content, status) "
                    "VALUES ($1, 'user', $2, $3, '手动测试提问', 'done') RETURNING id",
                    session_id,
                    base_seq + 1,
                    crid,
                )
            )
            aid = int(
                await self.owner.fetchval(
                    "INSERT INTO public.chat_messages "
                    "(session_id, role, seq_no, reply_to, content, status, "
                    "outcome, error_code, finished_at, trace) "
                    "VALUES ($1, 'assistant', $2, $3, $4, $5, $6, $7, "
                    "CASE WHEN $5 = 'streaming' THEN NULL ELSE statement_timestamp() END, "
                    "$8::jsonb) RETURNING id",
                    session_id,
                    base_seq + 2,
                    uid,
                    body if status != "streaming" else content,
                    status,
                    outcome,
                    err_code,
                    json.dumps(trace or {}, ensure_ascii=False),
                )
            )
        return uid, aid


@pytest.fixture
async def cenv(
    migrated_user_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[CancelEnv]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://cancel.mock-llm.test")
    monkeypatch.setenv("DEEPSEEK_MODEL", "cancel-mock-model")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-cancel-mock-key")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    get_settings.cache_clear()

    suffix = uuid4().hex[:10]
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    env: CancelEnv | None = None
    try:
        # 运行库 URL 核对确为 campusqa_app
        rc = await asyncpg.connect(normalize_database_url(suite.runtime_url), timeout=10)
        assert await rc.fetchval("SELECT current_user") == "campusqa_app"
        await rc.close()

        dept_id = int(
            await owner.fetchval(
                "INSERT INTO public.departments (name, sort_order) VALUES ($1, 0) RETURNING id",
                f"取消测试部门-{suffix}",
            )
        )
        topic_id = int(
            await owner.fetchval(
                "INSERT INTO public.topics (name, sort_order) VALUES ($1, 0) RETURNING id",
                f"取消测试主题-{suffix}",
            )
        )
        users: dict[str, dict[str, Any]] = {}
        for key, role, ident in (
            ("jia", "user", "undergraduate"),
            ("yi", "user", "graduate"),
            ("admin", "admin", "unset"),
        ):
            uname = f"cxl_pg_{key}_{suffix}"
            pwd = f"pw-{uuid4().hex}"
            uid = int(
                await owner.fetchval(
                    "INSERT INTO public.users (username, password_hash, role, "
                    "identity_type, nickname) VALUES ($1, $2, $3, $4, $5) "
                    "RETURNING id",
                    uname,
                    hash_password(pwd),
                    role,
                    ident,
                    f"取消用户{key}",
                )
            )
            users[key] = {"id": uid, "username": uname, "password": pwd, "role": role}

        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            tokens = {}
            for key, u in users.items():
                lr = client.post(
                    f"{API}/auth/login", json={"username": u["username"], "password": u["password"]}
                )
                assert lr.status_code == 200, lr.text
                tokens[key] = lr.json()["accessToken"]
            env = CancelEnv(
                suite=suite,
                app=app,
                client=client,
                owner=owner,
                users=users,
                tokens=tokens,
                dept_id=dept_id,
                topic_id=topic_id,
            )
            try:
                yield env
            finally:
                uids = [int(u["id"]) for u in users.values()]
                async with owner.transaction():
                    await owner.execute(
                        "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])", uids
                    )
                    if env.doc_ids:
                        await owner.execute(
                            "UPDATE public.documents SET current_version = NULL, "
                            "candidate_version = NULL WHERE id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.document_versions WHERE document_id = "
                            "ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", env.doc_ids
                        )
                    await owner.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])", uids
                    )
                    await owner.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])", uids
                    )
                    await owner.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])", uids
                    )
                    await owner.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
                    await owner.execute("DELETE FROM public.departments WHERE id = $1", dept_id)
    finally:
        await owner.close()
        get_settings.cache_clear()


# ---------- PG-01～PG-14 ----------


async def test_pg01_unauthenticated_and_bad_token_return_401_even_without_db(
    cenv: CancelEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = cenv.create_session()
    sid = s["id"]
    for hdrs in ({}, {"Authorization": "Bearer broken-jwt"}):
        r = cenv.client.post(
            f"{API}/chat/sessions/{sid}/cancel",
            json={"clientRequestId": str(uuid4())},
            headers=hdrs,
        )
        assert r.status_code == 401 and r.json()["code"] == "AUTH_EXPIRED"
    monkeypatch.setenv("DATABASE_URL", "")
    get_settings.cache_clear()
    no_auth = cenv.client.post(
        f"{API}/chat/sessions/{sid}/cancel", json={"clientRequestId": str(uuid4())}
    )
    assert no_auth.status_code == 401 and no_auth.json()["code"] == "AUTH_EXPIRED"
    monkeypatch.setenv("DATABASE_URL", cenv.suite.runtime_url)
    get_settings.cache_clear()
    cnt = await cenv.owner.fetchval(
        "SELECT count(*) FROM public.chat_messages WHERE session_id=$1", int(sid)
    )
    assert int(cnt) == 0


async def test_pg02_idor_admin_soft_deleted_and_validation(cenv: CancelEnv) -> None:
    s = cenv.create_session("jia")
    sid = s["id"]
    crid = str(uuid4())
    # 甲有真实一轮 done 消息，乙与 admin 均无法触碰
    await cenv.insert_manual_turn(int(sid), crid, status="done")

    for who in ("yi", "admin"):
        r = cenv.cancel(sid, crid, who=who)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    for bad_id in ("abc", "0", "9223372036854775808"):
        r = cenv.cancel(bad_id, crid)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    assert cenv.cancel(sid, crid, params={"foo": "1"}).status_code == 422
    assert (
        cenv.client.post(
            f"{API}/chat/sessions/{sid}/cancel",
            json={"clientRequestId": crid, "userId": str(cenv.users["yi"]["id"])},
            headers=cenv.headers(),
        ).status_code
        == 422
    )

    # 软删后甲本人取消也 404
    rev = int(s["revision"])
    deleted = cenv.client.delete(
        f"{API}/chat/sessions/{sid}", headers={**cenv.headers(), "If-Match": str(rev)}
    )
    assert deleted.status_code == 204
    assert cenv.cancel(sid, crid).status_code == 404
    rerr = cenv.cancel(sid, crid, who="yi")
    assert rerr.json()["requestId"] == rerr.headers["x-request-id"]


async def test_pg03_nonexistent_or_cross_session_client_request_404(cenv: CancelEnv) -> None:
    sa = cenv.create_session("jia")
    sb = cenv.create_session("jia")
    crid_b = str(uuid4())
    await cenv.insert_manual_turn(int(sb["id"]), crid_b, status="done")
    # 同会话不存在的键
    assert cenv.cancel(sa["id"], str(uuid4())).status_code == 404
    # 属于甲另一个会话的键 → 在会话 A 取消返回 404
    r = cenv.cancel(sa["id"], crid_b)
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


async def test_pg04_streaming_cancel_persists_before_200_and_closes_stream_without_done(
    cenv: CancelEnv,
) -> None:
    await cenv.seed_policy_chunk()
    s = cenv.create_session("jia")
    sid = int(s["id"])
    crid = str(uuid4())
    gate_ev = asyncio.Event()
    stream = SlowScriptStream([_chunk(GOOD_ANSWER), ("wait", gate_ev), _chunk("", True), END_FRAME])
    service = cenv.make_service(script=stream)
    cenv.use_service(service)

    # 通过真实 HTTP SSE 启动发问（TestClient.stream 流式读取）
    events_received: list[tuple[str, dict[str, Any]]] = []
    first_token_seen = asyncio.Event()
    loop = asyncio.get_running_loop()

    # Starlette TestClient 在 portal 线程运行 ASGI，子线程读取流与主线程 cancel 请求互不阻塞。
    def _stream_reader() -> None:
        with cenv.client.stream(
            "POST",
            f"{API}/chat/sessions/{sid}/messages",
            json={"clientRequestId": crid, "content": "蓝桥奖申请条件是什么"},
            headers=cenv.headers(),
        ) as resp:
            assert resp.status_code == 200
            buffer = b""
            for chunk in resp.iter_bytes():
                buffer += chunk
                while b"\n\n" in buffer:
                    block, buffer = buffer.split(b"\n\n", 1)
                    for ev, d in _sse_events(block + b"\n\n"):
                        events_received.append((ev, d))
                        if ev == "token":
                            loop.call_soon_threadsafe(first_token_seen.set)
            if buffer.strip():
                for ev, d in _sse_events(buffer + b"\n\n"):
                    events_received.append((ev, d))

    reader_task = asyncio.create_task(asyncio.to_thread(_stream_reader))
    await asyncio.wait_for(first_token_seen.wait(), timeout=10.0)
    await asyncio.sleep(0.05)

    t0 = time.monotonic()
    resp = cenv.cancel(sid, crid)
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "cancelled" and body["messageId"].isdigit()
    assert resp.headers["cache-control"] == "no-store"
    assert elapsed < 2.5, f"取消接口耗时 {elapsed:.2f}s 超出有界优雅窗口（不应盲等 3 秒）"

    # 返回瞬间 DB 已经是 cancelled（不持有连接等待后残留的 streaming）
    row = await cenv.owner.fetchrow(
        "SELECT status, outcome, error_code, content, finished_at FROM "
        "public.chat_messages WHERE id=$1",
        int(body["messageId"]),
    )
    assert row["status"] == "cancelled" and row["outcome"] is None and row["error_code"] is None
    assert row["finished_at"] is not None and GOOD_ANSWER[:6] in row["content"]

    await asyncio.wait_for(reader_task, timeout=10.0)
    names = [e for e, _ in events_received]
    assert "token" in names and "done" not in names and "error" not in names

    hist = cenv.messages_by_key(sid, crid)
    items = hist["items"]
    assert len(items) == 2 and items[1]["status"] == "cancelled"
    assert (
        items[1]["citations"] == []
        and items[1]["outcome"] is None
        and items[1]["errorCode"] is None
    )
    assert items[1]["content"] == row["content"]


async def test_pg05_repeat_cancel_idempotent_and_finished_at_unchanged(cenv: CancelEnv) -> None:
    s = cenv.create_session()
    crid = str(uuid4())
    _, aid = await cenv.insert_manual_turn(int(s["id"]), crid, status="streaming")
    r1 = cenv.cancel(s["id"], crid)
    ts1 = await cenv.owner.fetchval("SELECT finished_at FROM public.chat_messages WHERE id=$1", aid)
    await asyncio.sleep(0.02)
    r2 = cenv.cancel(s["id"], crid)
    r3 = cenv.cancel(s["id"], crid)
    ts2 = await cenv.owner.fetchval("SELECT finished_at FROM public.chat_messages WHERE id=$1", aid)
    assert r1.json() == r2.json() == r3.json() == {"messageId": str(aid), "status": "cancelled"}
    assert ts1 == ts2


async def test_pg06_done_and_error_turns_not_overwritten(cenv: CancelEnv) -> None:
    await cenv.seed_policy_chunk()
    s = cenv.create_session()
    crid = str(uuid4())
    cenv.use_service(cenv.make_service())
    r_ask = cenv.client.post(
        f"{API}/chat/sessions/{s['id']}/messages",
        json={"clientRequestId": crid, "content": "蓝桥奖申请条件"},
        headers=cenv.headers(),
    )
    assert r_ask.status_code == 200
    evs = _sse_events(r_ask.content)
    done_ev = [d for e, d in evs if e == "done"][-1]
    aid = int(done_ev["messageId"])
    before = await cenv.owner.fetchrow(
        "SELECT status, content, outcome, finished_at FROM public.chat_messages WHERE id=$1", aid
    )
    cit_count_before = int(
        await cenv.owner.fetchval(
            "SELECT count(*) FROM public.message_citations WHERE message_id=$1", aid
        )
    )
    assert cit_count_before >= 1

    r_cancel = cenv.cancel(s["id"], crid)
    assert r_cancel.status_code == 200 and r_cancel.json() == {
        "messageId": str(aid),
        "status": "done",
    }
    after = await cenv.owner.fetchrow(
        "SELECT status, content, outcome, finished_at FROM public.chat_messages WHERE id=$1", aid
    )
    assert dict(before) == dict(after)
    assert (
        int(
            await cenv.owner.fetchval(
                "SELECT count(*) FROM public.message_citations WHERE message_id=$1", aid
            )
        )
        == cit_count_before
    )

    # error 轮取消返回 error 且 errorCode 保留
    crid_err = str(uuid4())
    _, err_id = await cenv.insert_manual_turn(int(s["id"]), crid_err, status="error")
    r_err_c = cenv.cancel(s["id"], crid_err)
    assert r_err_c.status_code == 200 and r_err_c.json() == {
        "messageId": str(err_id),
        "status": "error",
    }
    hist = cenv.messages_by_key(s["id"], crid_err)["items"][1]
    assert hist["status"] == "error" and hist["errorCode"] == "LLM_UNAVAILABLE"


async def test_pg07_atomic_cas_exactly_one_terminal_winner(cenv: CancelEnv) -> None:
    from app.modules.chat import repository

    s = cenv.create_session()
    crid = str(uuid4())
    _, aid = await cenv.insert_manual_turn(int(s["id"]), crid, status="streaming")
    settings = get_settings()

    async def do_done() -> bool:
        async with repository._chat_db(settings) as conn:
            row = await ask_repository.finalize_done(
                conn,
                message_id=aid,
                session_id=int(s["id"]),
                content="完整答案",
                outcome="refused",
                latency_ms=10,
                first_token_ms=None,
                trace={},
                frame_effective={},
            )
            return row is not None

    async def do_cancel() -> bool:
        async with repository._chat_db(settings) as conn:
            return await ask_repository.finalize_cancelled(
                conn,
                message_id=aid,
                session_id=int(s["id"]),
                content="",
                latency_ms=0,
                first_token_ms=None,
                trace={"cancelReason": "race"},
            )

    outcomes = await asyncio.gather(do_done(), do_cancel())
    assert sum(1 for x in outcomes if x) == 1  # 恰有一个赢家，另一个 UPDATE 0 行不触发终态触发器
    final_status = await cenv.owner.fetchval(
        "SELECT status FROM public.chat_messages WHERE id=$1", aid
    )
    assert final_status == ("done" if outcomes[0] else "cancelled")

    # HTTP API-011 对终态返回一致结果
    r = cenv.cancel(s["id"], crid)
    assert r.status_code == 200 and r.json() == {"messageId": str(aid), "status": final_status}


async def test_pg08_cancel_works_when_model_and_health_gate_unavailable(
    cenv: CancelEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = cenv.create_session()
    crid = str(uuid4())
    await cenv.insert_manual_turn(int(s["id"]), crid, status="streaming")

    class ExplodingProvider:
        async def acquire_router(self) -> Any:
            raise AssertionError("cancel_turn 不允许调用模型预检")

    settings = get_settings()
    service = ChatAskService(settings, model_provider=ExplodingProvider())
    cenv.use_service(service)
    r = cenv.cancel(s["id"], crid)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    # 取消后立即恢复模型可用时可立刻发起新一轮（不被僵尸 SESSION_BUSY 卡住）
    s2 = cenv.create_session()
    await cenv.seed_policy_chunk()
    good_service = cenv.make_service()
    cenv.use_service(good_service)
    r_ask = cenv.client.post(
        f"{API}/chat/sessions/{s2['id']}/messages",
        json={"clientRequestId": str(uuid4()), "content": "蓝桥奖申请条件"},
        headers=cenv.headers(),
    )
    assert r_ask.status_code == 200 and b"event: done" in r_ask.content


async def test_pg09_non_uuid_key_and_parameter_boundaries(cenv: CancelEnv) -> None:
    s = cenv.create_session()
    await cenv.insert_manual_turn(int(s["id"]), "legacy-cancel-key-01", status="streaming")
    r = cenv.cancel(s["id"], "  legacy-cancel-key-01 ")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    for bad_crid in ("   ", "k" * 129, ""):
        assert cenv.cancel(s["id"], bad_crid).status_code == 422
    assert (
        cenv.client.post(
            f"{API}/chat/sessions/{s['id']}/cancel", json={}, headers=cenv.headers()
        ).status_code
        == 422
    )
    assert (
        cenv.client.post(
            f"{API}/chat/sessions/{s['id']}/cancel", json=[], headers=cenv.headers()
        ).status_code
        == 422
    )
    bad_json = cenv.client.post(
        f"{API}/chat/sessions/{s['id']}/cancel",
        content="{bad",
        headers={**cenv.headers(), "Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400 and bad_json.json()["code"] == "BAD_REQUEST"
    assert cenv.cancel(s["id"], "x", params={"a": "1"}).status_code == 422
    dup = cenv.client.get(
        f"{API}/chat/sessions/{s['id']}/messages?clientRequestId=a&clientRequestId=b",
        headers=cenv.headers(),
    )
    assert dup.status_code == 422


async def test_pg10_fallback_preserves_content_latency_and_merges_trace(cenv: CancelEnv) -> None:
    s = cenv.create_session()
    crid = str(uuid4())
    _, aid = await cenv.insert_manual_turn(
        int(s["id"]),
        crid,
        status="streaming",
        content="已落库的片段内容",
        trace={"retrieval": {"vectorCount": 2}, "keepMe": "yes"},
    )
    await cenv.owner.execute("UPDATE public.chat_messages SET latency_ms = 123 WHERE id = $1", aid)

    # 让本地注册表无该活跃流（走 Tx2 直接兜底），测试非破坏式 SQL CASE/COALESCE 与 trace || 合并。
    service = ChatAskService(
        get_settings(), model_provider=None
    )  # model_provider=None 会构造默认 provider 但不会被调用
    out = await service.cancel_turn(
        session_id=int(s["id"]), user_id=cenv.users["jia"]["id"], client_request_id=crid
    )
    assert out.status == "cancelled" and out.message_id == str(aid)

    row = await cenv.owner.fetchrow(
        "SELECT content, latency_ms, outcome, error_code, trace FROM "
        "public.chat_messages WHERE id=$1",
        aid,
    )
    assert row["content"] == "已落库的片段内容" and int(row["latency_ms"]) == 123
    assert row["outcome"] is None and row["error_code"] is None
    trace = json.loads(row["trace"]) if isinstance(row["trace"], str) else row["trace"]
    assert (
        trace["keepMe"] == "yes"
        and trace["retrieval"]["vectorCount"] == 2
        and "cancelReason" in trace
    )


async def test_pg11_concurrent_soft_delete_does_not_leave_streaming_zombie(
    cenv: CancelEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = cenv.create_session()
    sid = int(s["id"])
    crid = str(uuid4())
    await cenv.insert_manual_turn(sid, crid, status="streaming")

    # 在 Tx1 结束与 Tx2 开始之间把会话标记为已软删（模拟另一标签页在取消途中软删）。
    orig_lock_sid = ask_repository.lock_session_row_by_id
    done_once = False

    async def wrapped_lock_sid(conn: Any, *, session_id: int) -> Any:
        nonlocal done_once
        if not done_once:
            done_once = True
            await cenv.owner.execute(
                "UPDATE public.chat_sessions SET is_deleted = true, deleted_at "
                "= statement_timestamp() WHERE id = $1",
                sid,
            )
        return await orig_lock_sid(conn, session_id=session_id)

    monkeypatch.setattr(ask_repository, "lock_session_row_by_id", wrapped_lock_sid)
    service = ChatAskService(get_settings(), model_provider=None)
    # monkeypatch 下用真实 _chat_db（repository 未替换）
    out = await service.cancel_turn(
        session_id=sid, user_id=cenv.users["jia"]["id"], client_request_id=crid
    )
    assert out.status == "cancelled"
    st = await cenv.owner.fetchval(
        "SELECT status FROM public.chat_messages WHERE id IN (SELECT "
        "id FROM public.chat_messages WHERE session_id=$1 AND "
        "role='assistant')",
        sid,
    )
    assert st == "cancelled"


async def test_pg12_suspended_placeholder_cancel_frees_session_immediately(cenv: CancelEnv) -> None:
    s = cenv.create_session()
    crid = str(uuid4())
    # 手动插入占位但完全不启动任何流生成器消费（模拟悬挂占位）。
    await cenv.insert_manual_turn(int(s["id"]), crid, status="streaming")
    t0 = time.monotonic()
    r = cenv.cancel(s["id"], crid)
    elapsed = time.monotonic() - t0
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert elapsed < 2.0

    # 紧接新键发问不再 409 SESSION_BUSY（换用带模型正常 mock 的服务）
    await cenv.seed_policy_chunk()
    cenv.use_service(cenv.make_service())
    r2 = cenv.client.post(
        f"{API}/chat/sessions/{s['id']}/messages",
        json={"clientRequestId": str(uuid4()), "content": "蓝桥奖申请条件"},
        headers=cenv.headers(),
    )
    assert r2.status_code == 200, r2.text


async def test_pg13_client_disconnect_converges_via_api009_polling(cenv: CancelEnv) -> None:
    await cenv.seed_policy_chunk()
    s = cenv.create_session()
    crid = str(uuid4())
    gate_ev = asyncio.Event()
    stream = SlowScriptStream(
        [
            _chunk(GOOD_ANSWER),
            ("wait", gate_ev),
            _chunk("第二句更多内容。", False),
            _chunk("", True),
            END_FRAME,
        ]
    )
    service = cenv.make_service(script=stream)
    reg = await service.register_turn(
        session_id=int(s["id"]),
        user_id=cenv.users["jia"]["id"],
        data=AskRequest(clientRequestId=crid, content="蓝桥奖申请条件"),
    )
    agen = service.stream_turn(reg, request_id="pg13-disc")
    # 读到 token 后立即 aclose() 模拟客户端断开触发 _shield_cancel_cleanup
    async with asyncio.timeout(8.0):
        async for chunk in agen:
            if b"event: token" in chunk:
                break
    gate_ev.set()
    await agen.aclose()

    # 模拟断流恢复轮询 API-009：在预算内必须收敛到非 streaming 终态
    converged = None
    for _ in range(20):
        data = cenv.messages_by_key(s["id"], crid)
        assistant = data["items"][1] if len(data["items"]) >= 2 else None
        if assistant is not None and assistant["status"] != "streaming":
            converged = assistant
            break
        await asyncio.sleep(0.05)
    assert converged is not None
    assert converged["status"] in ("cancelled", "done")
    if converged["status"] == "cancelled":
        assert converged["citations"] == [] and converged["outcome"] is None


async def test_pg14_cancel_writes_no_audit_logs_and_compat_delegate(cenv: CancelEnv) -> None:
    s = cenv.create_session()
    crid = str(uuid4())
    await cenv.insert_manual_turn(int(s["id"]), crid, status="streaming")
    uid = cenv.users["jia"]["id"]
    audits_before = int(
        await cenv.owner.fetchval("SELECT count(*) FROM public.audit_logs WHERE actor_id=$1", uid)
    )
    r = cenv.cancel(s["id"], crid)
    assert r.status_code == 200
    audits_after = int(
        await cenv.owner.fetchval("SELECT count(*) FROM public.audit_logs WHERE actor_id=$1", uid)
    )
    assert audits_after == audits_before

    # 兼容旧内部方法薄委托仍可用
    crid2 = str(uuid4())
    await cenv.insert_manual_turn(int(s["id"]), crid2, status="streaming")
    service = ChatAskService(get_settings(), model_provider=None)
    res = await service.cancel_by_client_request(
        session_id=int(s["id"]), user_id=uid, client_request_id=crid2
    )
    assert res["status"] == "cancelled" and res["messageId"].isdigit()


async def test_pg15_cancel_during_rerank_never_calls_model(cenv: CancelEnv) -> None:
    import threading

    await cenv.seed_policy_chunk()
    s = cenv.create_session("jia")
    sid = int(s["id"])
    crid = str(uuid4())

    class _SlowRR:
        model_id = "slow-rerank-pg"

        def __init__(self) -> None:
            self.started = threading.Event()

        async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
            self.started.set()
            await asyncio.sleep(0.8)
            return [4.0] * len(passages)

    slow_rr = _SlowRR()
    service = cenv.make_service(script=[_chunk(GOOD_ANSWER), _chunk("", True), END_FRAME])
    service._reranker = slow_rr
    cenv.use_service(service)

    events_received: list[tuple[str, dict[str, Any]]] = []

    def _stream_reader() -> None:
        with cenv.client.stream(
            "POST",
            f"{API}/chat/sessions/{sid}/messages",
            json={"clientRequestId": crid, "content": "蓝桥奖申请条件是什么"},
            headers=cenv.headers(),
        ) as resp:
            assert resp.status_code == 200
            buffer = b""
            for chunk in resp.iter_bytes():
                buffer += chunk
                while b"\n\n" in buffer:
                    block, buffer = buffer.split(b"\n\n", 1)
                    events_received.extend(_sse_events(block + b"\n\n"))
            if buffer.strip():
                events_received.extend(_sse_events(buffer + b"\n\n"))

    reader_task = asyncio.create_task(asyncio.to_thread(_stream_reader))
    started_ok = await asyncio.wait_for(
        asyncio.to_thread(slow_rr.started.wait), timeout=10.0
    )
    assert started_ok

    t0 = time.monotonic()
    resp = cenv.cancel(sid, crid)
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    assert elapsed < 2.5

    await asyncio.wait_for(reader_task, timeout=10.0)
    assert cenv.stream_calls == 0, f"取消后仍发起了 {cenv.stream_calls} 次模型流请求"
    names = [e for e, _ in events_received]
    assert "token" not in names and "done" not in names and "error" not in names
    row = await cenv.owner.fetchrow(
        "SELECT status, outcome, error_code, trace FROM public.chat_messages "
        "WHERE session_id=$1 AND role='assistant'",
        sid,
    )
    assert row is not None and row["status"] == "cancelled"
    assert row["outcome"] is None and row["error_code"] is None
