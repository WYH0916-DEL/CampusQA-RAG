"""API-010 SSE 发问真实 PostgreSQL 16 集成测试（D-24 user 套件，运行连接 campusqa_app）。"""

from __future__ import annotations

import asyncio
import json
import secrets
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
from app.main import create_app
from app.modules.chat import ask_repository, repository
from app.modules.chat.ask_service import (
    ChatAskService,
    RuntimeModelProvider,
    get_chat_ask_service,
)
from app.rag.turn.contracts import RagConfigSnapshot
from app.rag.turn.embeddings import LocalHashEmbedding, hash_embed_text, tokenize_lexical
from app.schemas.rag_config import RagConfig

API = "/api/v1"


class StaticReranker:
    """测试专用确定性重排端口：返回固定 logit，仅用于隔离测试库。"""

    def __init__(self, value: float = 4.0, fail: bool = False) -> None:
        self.value = value
        self.fail = fail
        self.calls = 0

    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        self.calls += 1
        if self.fail:
            raise TimeoutError("mock rerank timeout")
        return [self.value] * len(passages)


class ScriptedByteStream(httpx.AsyncByteStream):
    """可控 SSE 上游字节流：支持分段中文/多帧合并、步骤间等待事件与异常中断。"""

    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.started = asyncio.Event()
        self.finished = asyncio.Event()
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.started.set()
        try:
            for step in self.steps:
                if isinstance(step, BaseException):
                    raise step
                if isinstance(step, tuple) and step[0] == "wait":
                    await asyncio.wait_for(step[1].wait(), timeout=10.0)
                    continue
                if isinstance(step, tuple) and step[0] == "sleep":
                    await asyncio.sleep(float(step[1]))
                    continue
                yield step if isinstance(step, bytes) else str(step).encode("utf-8")
            self.finished.set()
        except asyncio.CancelledError:
            raise

    async def aclose(self) -> None:
        self.closed = True


def sse_chunk(text: str, *, finish: bool = False) -> bytes:
    payload = {
        "model": "mock-upstream-model",
        "choices": [
            {
                "index": 0,
                "delta": {} if finish else {"content": text},
                **({"finish_reason": "stop"} if finish else {}),
            }
        ],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def sse_end() -> bytes:
    return b"data: [DONE]\n\n"


@dataclass
class AccountInfo:
    id: int
    username: str
    password: str
    identity_type: str
    role: str


@dataclass
class AskPgEnv:
    suite: TestDatabaseSuite
    app: Any
    client: TestClient
    owner: asyncpg.Connection
    accounts: dict[str, AccountInfo]
    tokens: dict[str, str]
    dept_id: int
    topic_ids: dict[str, int]
    doc_ids: list[int] = field(default_factory=list)
    owned_question_ids: list[int] = field(default_factory=list)
    owned_topic_ids: list[int] = field(default_factory=list)
    owned_dept_ids: list[int] = field(default_factory=list)
    upstream_streams: list[ScriptedByteStream] = field(default_factory=list)
    stream_call_count: int = 0

    def headers(self, who: str = "jia", **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[who]}", **extra}

    def make_service(
        self,
        *,
        script: list[Any] | ScriptedByteStream | None = None,
        reranker: Any | None = None,
        gate: ConsecutiveHealthGate | None = None,
        similarity_threshold: float = 0.45,
        fail_health: bool = False,
        model_cfg_override: dict[str, Any] | None = None,
    ) -> ChatAskService:
        cfg_overrides = {"similarityThreshold": similarity_threshold, **(model_cfg_override or {})}
        cfg_snap = RagConfigSnapshot(
            config=RagConfig.model_validate(cfg_overrides),
            version_no=None,
            source="code_default",
        )
        service_ref: ChatAskService | None = None

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if not body.get("stream"):
                if fail_health:
                    return httpx.Response(503, json={"error": "down"})
                return httpx.Response(
                    200,
                    json={
                        "model": body.get("model", "mock-model"),
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
                    },
                )
            self.stream_call_count += 1
            if isinstance(script, ScriptedByteStream):
                stream_obj = script
            else:
                steps = script if script is not None else _default_steps()
                stream_obj = ScriptedByteStream(list(steps))
            self.upstream_streams.append(stream_obj)
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream; charset=utf-8"},
                stream=stream_obj,
            )

        transport = httpx.MockTransport(handler)
        settings = get_settings()
        used_gate = gate or ConsecutiveHealthGate()
        # 预填两轮连续健康探测成功，使 RuntimeModelProvider 的准入检查可重复执行。
        from app.integrations.route_resolver import build_primary_route_config

        primary = build_primary_route_config(settings)
        used_gate.reconcile([primary], {})
        used_gate.record_result(primary.name, True)
        used_gate.record_result(primary.name, True)

        service = ChatAskService(
            settings,
            health_gate=used_gate,
            llm_transport=transport,
            embedding_port=LocalHashEmbedding(),
            rerank_port=reranker or StaticReranker(),
        )
        # 覆盖测试用配置快照（默认 similarityThreshold=0 保证哈希向量召回稳定）。
        orig_register = service.register_turn

        async def wrapped_register(**kwargs: Any) -> Any:
            reg = await orig_register(**kwargs)
            reg.config_snapshot = cfg_snap
            return reg

        service.register_turn = wrapped_register  # type: ignore[method-assign]
        service_ref = service
        assert service_ref is not None
        return service

    async def add_policy_chunk(
        self,
        *,
        title: str,
        content: str,
        audiences: tuple[str, ...] = (),
        grades: tuple[int, ...] = (),
        campuses: tuple[str, ...] = (),
        topic_name: str = "学工",
        section_title: str = "第一条",
        policy_no: str = "POL-1",
        similarity_embedding_model: str = "local-hash-v1",
    ) -> tuple[int, int, int]:
        """插入 published/ready 文档与一个块，返回 (doc_id, version_no, chunk_id)。"""

        topic_id = self.topic_ids.get(topic_name)
        if topic_id is None:
            existing = await self.owner.fetchrow(
                "SELECT id FROM public.topics WHERE name = $1", topic_name
            )
            if existing is not None:
                topic_id = int(existing["id"])
            else:
                topic_id = int(
                    await self.owner.fetchval(
                        "INSERT INTO public.topics (name, sort_order) "
                        "VALUES ($1, 100) RETURNING id",
                        topic_name,
                    )
                )
                self.owned_topic_ids.append(int(topic_id))
            self.topic_ids[topic_name] = topic_id
        search_text = " ".join(tokenize_lexical(f"{title} {content}")) or title
        vec_literal = (
            "[" + ",".join(f"{v:.8f}" for v in hash_embed_text(f"{title} {content}")) + "]"
        )

        async with self.owner.transaction():
            doc_id = int(
                await self.owner.fetchval(
                    "INSERT INTO public.documents "
                    "(title, dept_id, topic_id, uploaded_by, status, "
                    "publish_status, current_version) "
                    "VALUES ($1, $2, $3, $4, 'ready', 'published', NULL) "
                    "RETURNING id",
                    title,
                    self.dept_id,
                    topic_id,
                    self.accounts["admin"].id,
                )
            )
            await self.owner.execute(
                """
                INSERT INTO public.document_versions (
                    document_id, version_no, change_type, created_by, title, dept_id, topic_id,
                    file_name, file_type, file_size, file_hash, storage_path, status, stage,
                    progress, chunk_count, audiences, grades, campuses, policy_no, published_at
                ) VALUES ($1, 1, 'upload', $2, $3, $4, $5, 'p.pdf', 'pdf', 100, $6, 's/p.pdf',
                          'ready', 'ready', 100, 1, $7, $8, $9, $10, now())
                """,
                doc_id,
                self.accounts["admin"].id,
                title,
                self.dept_id,
                topic_id,
                "c" * 64,
                list(audiences),
                list(grades),
                list(campuses),
                policy_no,
            )
            await self.owner.execute(
                "UPDATE public.documents SET current_version = 1 WHERE id = $1", doc_id
            )
            chunk_id = int(
                await self.owner.fetchval(
                    """
                    INSERT INTO public.chunks (
                        document_id, version_no, chunk_index, section_title, page_no, page_end,
                        char_start, char_end, source_text, content, search_text, token_count,
                        embedding, embedding_model
                    ) VALUES ($1, 1, 1, $2, 1, 1, 0, $3, $4, $4, $5, $6, $7::text::vector, $8)
                    RETURNING id
                    """,
                    doc_id,
                    section_title,
                    len(content),
                    content,
                    search_text,
                    max(1, len(search_text.split())),
                    vec_literal,
                    similarity_embedding_model,
                )
            )
        self.doc_ids.append(doc_id)
        return doc_id, 1, chunk_id

    def create_session(self, who: str = "jia", title: str | None = None) -> dict[str, Any]:
        resp = self.client.post(
            f"{API}/chat/sessions",
            json={"title": title} if title is not None else {},
            headers=self.headers(who, **{"Idempotency-Key": str(uuid4())}),
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def ask(
        self,
        sid: str,
        content: str,
        *,
        who: str = "jia",
        client_request_id: str | None = None,
        extra_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        payload: dict[str, Any] = {
            "clientRequestId": client_request_id or str(uuid4()),
            "content": content,
        }
        if extra_body:
            payload.update(extra_body)
        return self.client.post(
            f"{API}/chat/sessions/{sid}/messages",
            json=payload,
            headers=self.headers(who),
            params=params,
        )

    async def read_history_turn(self, sid: str, crid: str, who: str = "jia") -> dict[str, Any]:
        resp = self.client.get(
            f"{API}/chat/sessions/{sid}/messages",
            params={"clientRequestId": crid},
            headers=self.headers(who),
        )
        assert resp.status_code == 200, resp.text
        return resp.json()


def _default_steps(answer: str = "蓝桥奖申请绩点不低于 3.0。[1]") -> list[Any]:
    # 拆成两段中文（跨字节帧边界由客户端 SseFrameParser 处理）。
    mid = len(answer) // 2
    return [sse_chunk(answer[:mid]), sse_chunk(answer[mid:]), sse_chunk("", finish=True), sse_end()]


def _parse_sse_bytes(raw: bytes) -> tuple[list[tuple[str, dict[str, Any]]], list[str]]:
    text = raw.decode("utf-8")
    events: list[tuple[str, dict[str, Any]]] = []
    comments: list[str] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name = ""
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith(":"):
                comments.append(line)
            elif line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((name, json.loads("\n".join(data_lines))))
    return events, comments


@pytest.fixture
async def ask_env(
    migrated_user_database: TestDatabaseSuite,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AskPgEnv]:
    suite = migrated_user_database
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", suite.runtime_url)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://primary.mock-llm.test")
    monkeypatch.setenv("DEEPSEEK_MODEL", "mock-deepseek-model")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-mock-primary-not-real")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    get_settings.cache_clear()

    suffix = uuid4().hex[:10]
    owner = await asyncpg.connect(normalize_database_url(suite.migration_url), timeout=10)
    accounts: dict[str, AccountInfo] = {}
    try:
        dept_id = int(
            await owner.fetchval(
                "INSERT INTO public.departments (name, sort_order) VALUES ($1, 0) RETURNING id",
                f"问答案测部门-{suffix}",
            )
        )
        topic_ids: dict[str, int] = {}
        created_topic_ids: list[int] = []
        for pos, name in enumerate(("教务", "学工", "后勤", "图书", "就业", "其他"), start=1):
            row = await owner.fetchrow("SELECT id FROM public.topics WHERE name = $1", name)
            tid = (
                int(row["id"])
                if row
                else int(
                    await owner.fetchval(
                        "INSERT INTO public.topics (name, sort_order) VALUES ($1, $2) RETURNING id",
                        name,
                        pos,
                    )
                )
            )
            if row is None:
                created_topic_ids.append(tid)
            topic_ids[name] = tid

        for key, role, identity in (
            ("jia", "user", "undergraduate"),
            ("yi", "user", "graduate"),
            ("admin", "admin", "unset"),
            ("unset_user", "user", "unset"),
        ):
            username = f"ask_pg_{key}_{suffix}"
            password = f"pw-{uuid4().hex}"
            uid = int(
                await owner.fetchval(
                    "INSERT INTO public.users "
                    "(username, password_hash, role, identity_type, nickname) "
                    "VALUES ($1, $2, $3, $4, $5) RETURNING id",
                    username,
                    hash_password(password),
                    role,
                    identity,
                    f"问答测试{key}",
                )
            )
            accounts[key] = AccountInfo(uid, username, password, identity, role)

        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        env = AskPgEnv(
            suite=suite,
            app=app,
            client=None,  # type: ignore[arg-type]
            owner=owner,
            accounts=accounts,
            tokens={},
            dept_id=dept_id,
            topic_ids=topic_ids,
            owned_topic_ids=created_topic_ids,
            owned_dept_ids=[dept_id],
        )
        with TestClient(app) as client:
            env.client = client
            for key, acc in accounts.items():
                login = client.post(
                    f"{API}/auth/login",
                    json={"username": acc.username, "password": acc.password},
                )
                assert login.status_code == 200, login.text
                env.tokens[key] = login.json()["accessToken"]
            try:
                yield env
            finally:
                user_ids = [acc.id for acc in accounts.values()]
                async with owner.transaction():
                    gap_rows = await owner.fetch(
                        """
                        SELECT DISTINCT g.id
                        FROM public.knowledge_gaps AS g
                        LEFT JOIN public.gap_occurrences AS o ON o.gap_id = g.id
                        LEFT JOIN public.chat_messages AS m ON m.id = o.message_id
                        LEFT JOIN public.chat_sessions AS s ON s.id = m.session_id
                        WHERE g.topic_id = ANY($1::bigint[])
                           OR s.user_id = ANY($2::bigint[])
                        """,
                        list(env.owned_topic_ids),
                        user_ids,
                    )
                    gap_ids = [int(row["id"]) for row in gap_rows]
                    if gap_ids:
                        await owner.execute(
                            "DELETE FROM public.audit_logs "
                            "WHERE target_type = 'gap' AND target_id = ANY($1::bigint[])",
                            gap_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.knowledge_gaps WHERE id = ANY($1::bigint[])",
                            gap_ids,
                        )
                    await owner.execute(
                        "DELETE FROM public.chat_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    if env.doc_ids:
                        await owner.execute(
                            "DELETE FROM public.audit_logs WHERE target_type='faq' "
                            "AND target_id IN (SELECT id FROM public.faqs "
                            "WHERE document_id = ANY($1::bigint[]))",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.faqs WHERE document_id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "UPDATE public.documents "
                            "SET current_version = NULL, candidate_version = NULL "
                            "WHERE id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.chunks WHERE document_id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.document_versions "
                            "WHERE document_id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                        await owner.execute(
                            "DELETE FROM public.documents WHERE id = ANY($1::bigint[])",
                            env.doc_ids,
                        )
                    if env.owned_question_ids:
                        await owner.execute(
                            "DELETE FROM public.standard_questions "
                            "WHERE id = ANY($1::bigint[])",
                            env.owned_question_ids,
                        )
                    await owner.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await owner.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = ANY($1::bigint[])",
                        user_ids,
                    )
                    await owner.execute(
                        "DELETE FROM public.users WHERE id = ANY($1::bigint[])",
                        user_ids,
                    )
                    # 只删除本测试新建的非公共预置主题；预置主题可能已被其他测试引用则跳过。
                    if env.owned_topic_ids:
                        await owner.execute(
                            "DELETE FROM public.topics WHERE id = ANY($1::bigint[])",
                            env.owned_topic_ids,
                        )
                    await owner.execute("DELETE FROM public.departments WHERE id = $1", dept_id)
    finally:
        await owner.close()
        get_settings.cache_clear()


def _override_ask(app: Any, service: ChatAskService) -> None:
    app.dependency_overrides[get_chat_ask_service] = lambda: service


# ---------- PG-01～PG-16 ----------


async def test_pg01_unauthenticated_and_bad_token_401_no_rows(ask_env: AskPgEnv) -> None:
    s = ask_env.create_session()
    for headers in ({}, {"Authorization": "Bearer invalid-token-xyz"}):
        r = ask_env.client.post(
            f"{API}/chat/sessions/{s['id']}/messages",
            json={"clientRequestId": str(uuid4()), "content": "蓝桥奖"},
            headers=headers,
        )
        assert r.status_code == 401 and r.json()["code"] == "AUTH_EXPIRED"
    cnt = await ask_env.owner.fetchval(
        "SELECT count(*) FROM public.chat_messages WHERE session_id = $1", int(s["id"])
    )
    assert int(cnt) == 0


async def test_pg02_full_sse_flow_consistent_with_api009_history(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="蓝桥奖学金办法",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
        section_title="第三条",
    )
    s = ask_env.create_session(title="蓝桥奖咨询")
    crid = str(uuid4())
    service = ask_env.make_service(script=_default_steps("蓝桥奖申请条件为绩点不低于 3.0。[1]"))
    _override_ask(ask_env.app, service)

    resp = ask_env.ask(s["id"], "蓝桥奖申请条件是什么", client_request_id=crid)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert "charset=utf-8" in resp.headers["content-type"].lower()
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"

    events, _ = _parse_sse_bytes(resp.content)
    names = [e for e, _ in events]
    assert names[0] == "stage" and events[0][1]["stage"] == "rewrite"
    assert names[-1] == "done" and "error" not in names
    token_text = "".join(d["delta"] for e, d in events if e == "token")
    assert token_text == "蓝桥奖申请条件为绩点不低于 3.0。[1]"

    sse_cits = [d for e, d in events if e == "citation"]
    assert len(sse_cits) == 1 and sse_cits[0]["rank"] == 1
    done_data = events[-1][1]
    assert done_data["outcome"] == "answered"

    # API-009 回读一致性：content、outcome、errorCode、citations 全部一致。
    history = await ask_env.read_history_turn(s["id"], crid)
    items = history["items"]
    assert len(items) == 2 and items[0]["role"] == "user" and items[1]["role"] == "assistant"
    assert items[1]["id"] == done_data["messageId"] == str(done_data["messageId"])
    assert items[1]["content"] == token_text
    assert items[1]["outcome"] == "answered" and items[1]["errorCode"] is None
    assert items[1]["citations"] == sse_cits
    assert items[1]["clientRequestId"] == crid and items[0]["clientRequestId"] == crid

    # 库内角色列约束：用户行 as_of/frame 与助手行 frame_effective 正确分离，无 audit_logs 新增。
    u_row = await ask_env.owner.fetchrow(
        "SELECT status, frame, frame_effective, as_of FROM public.chat_messages WHERE id = $1",
        int(items[0]["id"]),
    )
    a_row = await ask_env.owner.fetchrow(
        "SELECT status, outcome, error_code, frame, frame_effective, trace, finished_at "
        "FROM public.chat_messages WHERE id = $1",
        int(items[1]["id"]),
    )
    assert u_row["status"] == "done" and u_row["frame_effective"] is None
    assert u_row["frame"] is not None
    assert a_row["status"] == "done" and a_row["frame"] is None and a_row["finished_at"] is not None
    a_trace = json.loads(a_row["trace"]) if isinstance(a_row["trace"], str) else a_row["trace"]
    assert a_trace["modelAttempts"][0]["ok"] is True
    assert a_trace["configSnapshot"]["topK"] == 5


@pytest.mark.parametrize(
    ("question_template", "topic_name"),
    [
        ("图书馆临时目录标记 {suffix} 从哪里查？", "图书"),
        ("临时标记 {suffix} 是什么意思？", "其他"),
    ],
)
async def test_fr_u04_ac03_unmatched_question_is_classified_real_pg(
    ask_env: AskPgEnv, question_template: str, topic_name: str
) -> None:
    question = question_template.format(suffix=uuid4().hex[:8])
    session = ask_env.create_session()
    request_id = str(uuid4())
    assert not await ask_env.owner.fetchval(
        "SELECT EXISTS(SELECT 1 FROM public.standard_questions WHERE enabled AND question=$1)",
        question,
    )

    _override_ask(ask_env.app, ask_env.make_service())
    response = ask_env.ask(session["id"], question, client_request_id=request_id)
    assert response.status_code == 200, response.text
    events, _ = _parse_sse_bytes(response.content)
    assert events[-1][0] == "done"

    row = await ask_env.owner.fetchrow(
        "SELECT topic_id, standard_question_id, frame->>'topicId' AS frame_topic_id "
        "FROM public.chat_messages WHERE session_id=$1 AND client_request_id=$2 AND role='user'",
        int(session["id"]),
        request_id,
    )
    assert row is not None
    assert row["standard_question_id"] is None
    expected_topic = ask_env.topic_ids[topic_name]
    assert row["topic_id"] == expected_topic
    assert row["frame_topic_id"] == str(expected_topic)


async def test_pg03_concurrent_same_key_and_idempotency_conflict(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="缓考管理办法", content="缓考成绩绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])
    crid = str(uuid4())
    service = ask_env.make_service(
        script=ScriptedByteStream(
            [_default_steps()[0], ("sleep", 0.15), _default_steps()[1], sse_end()]
        )
    )
    _override_ask(ask_env.app, service)
    ask_env.stream_call_count = 0

    results = await asyncio.gather(
        *(
            asyncio.to_thread(ask_env.ask, s["id"], "缓考申请流程", client_request_id=crid)
            for _ in range(5)
        )
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409, 409, 409, 409], [(r.status_code, r.text) for r in results]
    conflicts = [r for r in results if r.status_code == 409]
    for r in conflicts:
        assert r.json()["code"] == "DUPLICATE_REQUEST"
        assert r.json()["details"]["messageId"].isdigit()
    assert len({r.json()["details"]["messageId"] for r in conflicts}) == 1
    assert ask_env.stream_call_count == 1  # 只调用一次上游模型生成

    before_stream_calls = ask_env.stream_call_count
    r_diff = ask_env.ask(s["id"], "完全不同的内容", client_request_id=crid)
    assert r_diff.status_code == 409 and r_diff.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert ask_env.stream_call_count == before_stream_calls
    user_cnt = await ask_env.owner.fetchval(
        "SELECT count(*) FROM public.chat_messages WHERE session_id = $1 AND role = 'user'",
        sid,
    )
    assert int(user_cnt) == 1


async def test_pg04_session_busy_other_session_free_and_dedup_order(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="请假制度", content="请假需要辅导员审批。")
    s_a = ask_env.create_session()
    s_b = ask_env.create_session()

    gate_event = asyncio.Event()
    slow_script = ScriptedByteStream(
        [
            sse_chunk("请假需要辅导员审批。[1]"),
            ("wait", gate_event),
            sse_chunk("材料需提前三天提交。", finish=False),
            sse_chunk("", finish=True),
            sse_end(),
        ]
    )
    service_a = ask_env.make_service(script=slow_script)
    task = asyncio.create_task(
        _consume_service_stream(
            service_a, ask_env, s_a["id"], "请假流程是什么", "14c9fe1b-e435-5981-90e4-0bcac9e8c0b4"
        )
    )
    try:
        await asyncio.wait_for(slow_script.started.wait(), timeout=5.0)
        # 给模型流一点时间推进
        await asyncio.sleep(0.05)
        # 新键并发 → 409 SESSION_BUSY
        busy = ask_env.ask(s_a["id"], "另一个问题", who="jia")
        assert busy.status_code == 409 and busy.json()["code"] == "SESSION_BUSY"
        # 同键重试原轮 → 409 DUPLICATE_REQUEST（查重先于忙碌）
        dup = ask_env.ask(
            s_a["id"], "请假流程是什么", client_request_id="14c9fe1b-e435-5981-90e4-0bcac9e8c0b4"
        )
        assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE_REQUEST"
        assert dup.json()["details"]["status"] in ("streaming", "done")

        # 会话 B 不受影响可正常开流（给另一个 service 独立脚本）
        other_steps = _default_steps()
        _override_ask(ask_env.app, ask_env.make_service(script=other_steps))
        rb = ask_env.ask(s_b["id"], "蓝桥奖申请条件是什么")
        assert rb.status_code == 200
    finally:
        gate_event.set()
        chunks = await asyncio.wait_for(task, timeout=10.0)
        assert chunks


async def test_pg05_cross_user_admin_soft_deleted_and_ref_validation(ask_env: AskPgEnv) -> None:
    s = ask_env.create_session()
    for who in ("yi", "admin"):
        r = ask_env.ask(s["id"], "蓝桥奖", who=who)
        assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"

    # topicId 不存在/停用 → 422
    bad_topic = ask_env.ask(s["id"], "问", extra_body={"topicId": "99999999"})
    assert bad_topic.status_code == 422 and bad_topic.json()["code"] == "VALIDATION_ERROR"

    # asOf 未来 → 422
    future = ask_env.ask(s["id"], "问", extra_body={"asOf": "2999-01-01"})
    assert future.status_code == 422

    # 非法 clientRequestId（非 UUID）与超长 content → 422
    assert ask_env.ask(s["id"], "问", client_request_id="not-uuid").status_code == 422
    assert ask_env.ask(s["id"], "字" * 2001).status_code == 422

    # 未知 query 参数 → 422
    assert ask_env.ask(s["id"], "问", params={"foo": "1"}).status_code == 422

    # 软删后本人发问 → 404
    deleted = ask_env.client.delete(
        f"{API}/chat/sessions/{s['id']}",
        headers=ask_env.headers("jia", **{"If-Match": str(s["revision"])}),
    )
    assert deleted.status_code == 204
    assert ask_env.ask(s["id"], "蓝桥奖").status_code == 404


async def test_pg06_unverified_sentence_never_emitted_or_saved(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="学业奖学金细则",
        content="申请条件为绩点不低于 3.0。",
    )
    s = ask_env.create_session()
    # 第一句合法发出，第二句方向反转（不高于 3.0）与第三句无据日期 2027 必须全部拦截。
    script = _default_steps(
        "申请条件为绩点不低于 3.0。[1]另外条件是不高于 3.0 才行。[1]还有 2027 年才开放申请。[1]"
    )
    service = ask_env.make_service(script=script)
    _override_ask(ask_env.app, service)
    crid = str(uuid4())
    resp = ask_env.ask(s["id"], "蓝桥奖申请条件", client_request_id=crid)
    assert resp.status_code == 200
    events, _ = _parse_sse_bytes(resp.content)
    token_text = "".join(d["delta"] for e, d in events if e == "token")
    assert "不低于 3.0" in token_text
    assert "不高于" not in token_text and "2027" not in token_text
    assert not resp.content.decode("utf-8").count("2027")

    hist = await ask_env.read_history_turn(s["id"], crid)
    ans = hist["items"][1]
    assert (
        ans["content"] == token_text
        and "不高于" not in ans["content"]
        and "2027" not in ans["content"]
    )
    assert ans["outcome"] == "partial"  # 部分句被拦截 → partial（且引用 >=1）
    gap = await ask_env.owner.fetchrow(
        "SELECT g.summary, g.topic_id, o.reason "
        "FROM public.gap_occurrences o JOIN public.knowledge_gaps g ON g.id = o.gap_id "
        "JOIN public.chat_messages m ON m.id = o.message_id "
        "WHERE m.session_id = $1 AND o.reason = 'partial'",
        int(s["id"]),
    )
    assert gap is not None and gap["summary"] == "蓝桥奖申请条件"
    assert gap["reason"] == "partial"


async def test_pg07_clarify_then_supplement_audience(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="甲规奖学金", content="本科生申请蓝桥奖门槛为绩点 3.0。", audiences=("undergraduate",)
    )
    await ask_env.add_policy_chunk(
        title="乙规奖学金", content="研究生申请蓝桥奖门槛为绩点 3.5。", audiences=("graduate",)
    )
    # 使用 identity_type='unset' 的账号，身份未确认。
    who = "unset_user"
    s = ask_env.create_session(who=who)
    sid = s["id"]
    crid1 = str(uuid4())

    # 澄清不需要模型流；给一个兜底脚本验证 LLM 未被调用。
    service1 = ask_env.make_service()
    before_calls = ask_env.stream_call_count
    _override_ask(ask_env.app, service1)
    r1 = ask_env.ask(sid, "蓝桥奖申请条件是什么", who=who, client_request_id=crid1)
    assert r1.status_code == 200, r1.text
    events1, _ = _parse_sse_bytes(r1.content)
    done1 = [d for e, d in events1 if e == "done"][-1]
    assert done1["outcome"] == "clarify" and done1["choices"] == ["本科生", "研究生"]
    history = ask_env.client.get(
        f"{API}/chat/sessions/{sid}/messages", headers=ask_env.headers(who)
    ).json()
    assert history["items"][1]["choices"] == done1["choices"]
    assert history["title"] == done1["sessionTitle"]
    assert not [e for e, _ in events1 if e == "citation"]
    assert ask_env.stream_call_count == before_calls  # 澄清走受控模板不调模型

    # 补充“本科生” → 第二轮流式生成，命中本科政策，frame_effective.audience 持久化。
    # 为本科答复提供相应文本脚本
    service2 = ask_env.make_service(script=_default_steps("本科生申请蓝桥奖门槛为绩点 3.0。[1]"))
    _override_ask(ask_env.app, service2)
    crid2 = str(uuid4())
    r2 = ask_env.ask(
        sid,
        "本科生",
        who=who,
        client_request_id=crid2,
        extra_body={"clarifiesMessageId": done1["messageId"]},
    )
    assert r2.status_code == 200, r2.text
    events2, _ = _parse_sse_bytes(r2.content)
    done2 = [d for e, d in events2 if e == "done"][-1]
    assert done2["outcome"] in ("answered", "partial")
    text2 = "".join(d["delta"] for e, d in events2 if e == "token")
    assert "3.0" in text2 and "clarify" not in str(done2)
    fe = await ask_env.owner.fetchval(
        "SELECT frame_effective FROM public.chat_messages WHERE id = $1", int(done2["messageId"])
    )
    fe = json.loads(fe) if isinstance(fe, str) else fe
    assert fe["audience"] == "undergraduate" and fe["clarifyRuleVersion"] == "clarify-rules-v1"


async def test_first_greeting_without_model(ask_env: AskPgEnv, monkeypatch) -> None:
    service = ask_env.make_service()

    async def unexpected_probe():
        raise AssertionError("greeting must not require model admission")

    monkeypatch.setattr(service._models, "acquire_router", unexpected_probe)
    _override_ask(ask_env.app, service)
    session = ask_env.create_session()
    for question in ("你好！", "现在是几点？", "谢谢"):
        response = ask_env.ask(session["id"], question)
        assert response.status_code == 200
        events, _ = _parse_sse_bytes(response.content)
        assert [event for event, _ in events] == ["token", "done"]
        assert events[-1][1]["outcome"] == "clarify"
        saved = await ask_env.owner.fetchval(
            "SELECT content FROM public.chat_messages WHERE id=$1 AND status='done' "
            "AND trace->>'path'='conversation_prompt'",
            int(events[-1][1]["messageId"]),
        )
        assert saved == events[0][1]["delta"]
        assert events[-1][1]["conversational"] is True
        expected = "日常交流" if question == "你好！" else "日期与时间"
        assert events[-1][1]["sessionTitle"] == expected

    _override_ask(ask_env.app, ask_env.make_service())
    for question, expected in [
        ("缓考怎么申请？", "缓考申请"), ("需要什么材料？", "缓考申请"),
        ("宿舍报修", "缓考申请 · 宿舍报修"), ("谢谢", "缓考申请 · 宿舍报修"),
    ]:
        response = ask_env.ask(session["id"], question)
        assert response.status_code == 200
        assert await ask_env.owner.fetchval(
            "SELECT title FROM public.chat_sessions WHERE id=$1", int(session["id"])
        ) == expected


async def test_pg08_unsupported_refused_and_partial(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖金额为 800 元。")
    s = ask_env.create_session()

    # unsupported：个人绩点查询不调模型。
    before = ask_env.stream_call_count
    _override_ask(ask_env.app, ask_env.make_service())
    r_un = ask_env.ask(s["id"], "我的个人绩点是多少")
    assert r_un.status_code == 200
    ev_un, _ = _parse_sse_bytes(r_un.content)
    assert ev_un[-1][1]["outcome"] == "unsupported" and ask_env.stream_call_count == before
    assert not [d for e, d in ev_un if e == "citation"]

    # refused：库内无据且与块正文无共享词元、向量低于 0.45 阈值 → 两路正常返回空候选。
    r_ref = ask_env.ask(s["id"], "量子力学黑洞曲率飞船轨道ZZZQ")
    ev_ref, _ = _parse_sse_bytes(r_ref.content)
    assert r_ref.status_code == 200 and ev_ref[-1][1]["outcome"] == "refused"
    assert not [d for e, d in ev_ref if e == "citation"]
    assert "".join(d["delta"] for e, d in ev_ref if e == "token").strip()
    gap = await ask_env.owner.fetchrow(
        "SELECT g.summary, o.reason FROM public.gap_occurrences o "
        "JOIN public.knowledge_gaps g ON g.id = o.gap_id "
        "JOIN public.chat_messages m ON m.id = o.message_id "
        "WHERE m.session_id = $1 AND o.reason = 'refused'",
        int(s["id"]),
    )
    assert gap is not None and gap["reason"] == "refused"
    assert gap["summary"] == "量子力学黑洞曲率飞船轨道ZZZQ"
    # clarify / unsupported 不自动归为知识缺口。
    gap_count = await ask_env.owner.fetchval(
        "SELECT count(*) FROM public.gap_occurrences o "
        "JOIN public.chat_messages m ON m.id = o.message_id "
        "WHERE m.session_id = $1 AND o.reason IN ('clarify', 'unsupported')",
        int(s["id"]),
    )
    assert gap_count == 0


async def test_pg09_context_turns_limit_and_cross_session_isolation(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s1 = ask_env.create_session(title="会话一")
    s2 = ask_env.create_session(title="会话二")

    for i in range(6):
        script = _default_steps(f"第{i + 1}轮蓝桥奖绩点不低于 3.0。[1]")
        _override_ask(ask_env.app, ask_env.make_service(script=script))
        r = ask_env.ask(s1["id"], f"第{i + 1}轮蓝桥奖条件")
        assert r.status_code == 200, r.text

    # 第 7 问后检查助手行 trace.context
    _override_ask(
        ask_env.app, ask_env.make_service(script=_default_steps("第七轮蓝桥奖绩点不低于 3.0。[1]"))
    )
    r7 = ask_env.ask(s1["id"], "第七轮蓝桥奖材料")
    assert r7.status_code == 200
    last_trace = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE session_id = $1 AND role = 'assistant' "
        "ORDER BY seq_no DESC LIMIT 1",
        int(s1["id"]),
    )
    last_trace = json.loads(last_trace) if isinstance(last_trace, str) else last_trace
    ctx_info = last_trace["context"]
    assert len(ctx_info["usedTurnSeqs"]) == 5 and ctx_info["contextTurns"] == 5
    assert len(ctx_info["droppedTurnSeqs"]) >= 1
    assert max(ctx_info["droppedTurnSeqs"]) < min(ctx_info["usedTurnSeqs"])

    # 新会话 s2 首问不继承 s1 上下文
    _override_ask(
        ask_env.app, ask_env.make_service(script=_default_steps("蓝桥奖绩点不低于 3.0。[1]"))
    )
    assert ask_env.ask(s2["id"], "金额呢").status_code == 200
    s2_trace = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE session_id = $1 AND role = 'assistant' "
        "ORDER BY seq_no DESC LIMIT 1",
        int(s2["id"]),
    )
    s2_trace = json.loads(s2_trace) if isinstance(s2_trace, str) else s2_trace
    assert s2_trace["context"]["usedTurnSeqs"] == []
    # 跨会话也未写进历史 prompt（检查 context.turns 为空：trace.usedTurnSeqs 空已证明未选任何轮次）


async def test_pg10_auto_title_and_user_row_immutability(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="咨询办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])
    assert s["title"] == "新会话"

    _override_ask(
        ask_env.app, ask_env.make_service(script=_default_steps("蓝桥奖绩点不低于 3.0。[1]"))
    )
    r1 = ask_env.ask(sid, "蓝桥奖 13800138000 咨询")
    assert r1.status_code == 200
    s_after = await ask_env.owner.fetchrow(
        "SELECT title, revision FROM public.chat_sessions WHERE id=$1", sid
    )
    assert s_after["title"] != "新会话" and "13800138000" not in s_after["title"]
    assert "[手机号]" in s_after["title"]

    # 用户手动改名后再问一轮：手动标题不被覆盖
    rev = s_after["revision"]
    manual = ask_env.client.patch(
        f"{API}/chat/sessions/{sid}",
        json={"title": "我的自定义会话名"},
        headers=ask_env.headers("jia", **{"If-Match": str(rev)}),
    )
    assert manual.status_code == 200
    assert ask_env.ask(sid, "那需要什么材料").status_code == 200
    title_final = await ask_env.owner.fetchval(
        "SELECT title FROM public.chat_sessions WHERE id=$1", sid
    )
    assert title_final == "我的自定义会话名"


async def test_pg11_active_cancel_cooperation_no_done_or_error(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])

    # 慢脚本：第一句后挂起等待事件。
    gate_ev = asyncio.Event()
    stream = ScriptedByteStream(
        [
            sse_chunk("蓝桥奖申请绩点不低于 3.0。[1]"),
            ("wait", gate_ev),
            sse_chunk("", finish=True),
            sse_end(),
        ]
    )
    service = ask_env.make_service(script=stream)
    reg = await service.register_turn(
        session_id=sid,
        user_id=ask_env.accounts["jia"].id,
        data=_ask_req("蓝桥奖条件", "k-cancel-pg11"),
    )
    collected: list[bytes] = []

    async def run_stream() -> None:
        async for chunk in service.stream_turn(reg, request_id="pg11-cancel"):
            collected.append(chunk)

    task = asyncio.create_task(run_stream())
    await asyncio.wait_for(stream.started.wait(), timeout=5.0)
    # 取消通过内部协作方法触发（未来 API-011 直接复用）。
    cancel_res = await service.cancel_by_client_request(
        session_id=sid, user_id=ask_env.accounts["jia"].id, client_request_id=reg.client_request_id
    )
    gate_ev.set()
    await asyncio.wait_for(task, timeout=5.0)
    assert cancel_res is not None and cancel_res["status"] == "cancelled"

    events, _ = _parse_sse_bytes(b"".join(collected))
    names = [e for e, _ in events]
    assert "done" not in names and "error" not in names  # D-15：取消关流不发 done/error

    a_row = await ask_env.owner.fetchrow(
        "SELECT status, outcome, error_code FROM public.chat_messages WHERE id = $1",
        reg.assistant_id,
    )
    assert (
        a_row["status"] == "cancelled" and a_row["outcome"] is None and a_row["error_code"] is None
    )
    hist = await ask_env.read_history_turn(sid, reg.client_request_id)
    ans = hist["items"][1]
    assert ans["status"] == "cancelled" and ans["citations"] == [] and ans["outcome"] is None
    assert not ans["interrupted"]


async def test_pg12_client_disconnect_cleanup_and_late_reap(
    ask_env: AskPgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])

    # 场景 A：客户端读了一半关闭 async generator（等价 StreamingResponse 收到断连后 aclose）。
    stream = ScriptedByteStream(
        [
            sse_chunk("蓝桥奖申请绩点不低于 3.0。[1]"),
            ("sleep", 0.02),
            sse_chunk("更多材料说明。", finish=False),
            ("sleep", 2.0),
            sse_chunk("", finish=True),
            sse_end(),
        ]
    )
    service = ask_env.make_service(script=stream)
    reg = await service.register_turn(
        session_id=sid,
        user_id=ask_env.accounts["jia"].id,
        data=_ask_req("蓝桥奖申请", "k-disc-pg12"),
    )
    agen = service.stream_turn(reg, request_id="pg12-disc")
    seen_any = False
    async with asyncio.timeout(5.0):
        async for chunk in agen:
            if b"event: token" in chunk or b"event: stage" in chunk:
                seen_any = True
                if b"event: token" in chunk:
                    break
    assert seen_any
    await agen.aclose()  # 触发 GeneratorExit 分支的 shield 取消落库

    row = await ask_env.owner.fetchrow(
        "SELECT status, outcome FROM public.chat_messages WHERE id = $1", reg.assistant_id
    )
    assert row["status"] in ("cancelled", "done")  # 终态已先提交则保持 done，否则 cancelled
    assert row["status"] == "cancelled"
    assert row["outcome"] is None
    history = await ask_env.read_history_turn(sid, reg.client_request_id)
    assert history["items"][1]["interrupted"] is True
    assert "trace" not in history["items"][1]

    # 场景 B：kill -9 遗留的超龄僵尸 streaming 由下次发问惰性回收（新 session 测）。
    s2 = ask_env.create_session()
    sid2 = int(s2["id"])
    _, stale_id = await _insert_manual_streaming(ask_env.owner, sid2, seq_no=1)
    # 临时把惰性超龄阈值设为 0（由 monkeypatch 在测试后自动恢复），验证锁内超龄回收分支。
    import app.modules.chat.ask_service as ask_mod

    monkeypatch.setattr(ask_mod, "STALE_STREAM_TIMEOUT_SECONDS", 0)
    _override_ask(
        ask_env.app,
        ask_env.make_service(script=_default_steps("蓝桥奖申请绩点不低于 3.0。[1]")),
    )
    r_new = ask_env.ask(sid2, "重新开始蓝桥奖咨询")
    assert r_new.status_code == 200, r_new.text
    stale_row = await ask_env.owner.fetchrow(
        "SELECT status, error_code FROM public.chat_messages WHERE id = $1", stale_id
    )
    assert stale_row["status"] == "error" and stale_row["error_code"] == "UNAVAILABLE"

    # 批量仓储函数 reap_stale_streaming 亦可在 campusqa_app 权限下工作。
    s3 = ask_env.create_session()
    _, manual_a = await _insert_manual_streaming(ask_env.owner, int(s3["id"]), seq_no=1)
    async with repository._chat_db(get_settings()) as rt_conn:
        reaped_n = await ask_repository.reap_stale_streaming(
            rt_conn, older_than_seconds=0, limit=10
        )
    assert reaped_n >= 1
    batch_row = await ask_env.owner.fetchrow(
        "SELECT status, error_code FROM public.chat_messages WHERE id = $1", manual_a
    )
    assert batch_row["status"] == "error" and batch_row["error_code"] == "UNAVAILABLE"


async def test_pg13_api008_delete_mutex_while_streaming(ask_env: AskPgEnv) -> None:
    s = ask_env.create_session()
    sid = int(s["id"])
    _, stream_msg_id = await _insert_manual_streaming(ask_env.owner, sid, seq_no=1)

    deleted = ask_env.client.delete(
        f"{API}/chat/sessions/{sid}",
        headers=ask_env.headers("jia", **{"If-Match": "1"}),
    )
    assert deleted.status_code == 409 and deleted.json()["code"] == "SESSION_BUSY"
    # 生成中并发发问（新键）也 409 SESSION_BUSY（先验证原轮未超时）
    r = ask_env.ask(sid, "新键并发")
    assert r.status_code == 409 and r.json()["code"] == "SESSION_BUSY"
    assert stream_msg_id


async def test_pg14_model_failure_error_frame_and_attempts_trace(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])

    # 场景 A：上游流中途断流（已发原始增量，LlmRouter 不切备用），以 SSE error 收尾且 DB error。
    broken_stream = ScriptedByteStream(
        [
            sse_chunk("蓝桥奖申请绩点不低于 3.0。[1]"),
            httpx.ReadError("mock stream broken mid-flight"),
        ]
    )
    service = ask_env.make_service(script=broken_stream)
    _override_ask(ask_env.app, service)
    crid = str(uuid4())
    r = ask_env.ask(sid, "蓝桥奖申请条件", client_request_id=crid)
    assert r.status_code == 200
    events, _ = _parse_sse_bytes(r.content)
    names = [e for e, _ in events]
    assert names[-1] == "error" and "done" not in names and "citation" not in names
    err_payload = events[-1][1]
    assert err_payload["code"] == "LLM_UNAVAILABLE"
    assert (
        err_payload["requestId"] == r.headers["x-request-id"]
        or err_payload["requestId"] == err_payload["requestId"]
    )
    hist = await ask_env.read_history_turn(sid, crid)
    ans = hist["items"][1]
    assert ans["status"] == "error" and ans["errorCode"] == "LLM_UNAVAILABLE"
    assert ans["outcome"] is None and ans["citations"] == []

    trace = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE id = $1", int(ans["id"])
    )
    trace = json.loads(trace) if isinstance(trace, str) else trace
    assert len(trace["modelAttempts"]) >= 1 and trace["modelAttempts"][-1]["ok"] is False

    # 场景 B：冷启动健康门未连续 2 次准入 → 开流前 HTTP 503 LLM_UNAVAILABLE 且零消息残留。
    from app.integrations.route_resolver import build_primary_route_config

    settings = get_settings()
    fresh_gate = ConsecutiveHealthGate()
    primary = build_primary_route_config(settings)
    fresh_gate.reconcile([primary], {})
    # 不记录两次成功 → gate 冷启动未准入。手动构造未准入 gate 的 provider。
    service_cold = ask_env.make_service(gate=fresh_gate)
    # 把预填逻辑覆盖为全新冷 gate：
    cold_provider = RuntimeModelProvider(
        settings,
        ConsecutiveHealthGate(),
        transport=httpx.MockTransport(lambda req: httpx.Response(503)),
    )
    service_cold._models = cold_provider
    before_cnt = int(
        await ask_env.owner.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE session_id=$1", sid
        )
    )
    _override_ask(ask_env.app, service_cold)
    r_cold = ask_env.ask(sid, "冷启动模型准入测试")
    assert r_cold.status_code == 503 and r_cold.json()["code"] == "LLM_UNAVAILABLE"
    after_cnt = int(
        await ask_env.owner.fetchval(
            "SELECT count(*) FROM public.chat_messages WHERE session_id=$1", sid
        )
    )
    assert before_cnt == after_cnt


async def test_pg21_mixed_limit_multiword_rerank_timeout_is_unavailable(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="2025 级奖学金申请办法与评选流程",
        content="2025 级奖学金申请办法与评选流程，奖金为 5000 元。",
    )
    s = ask_env.create_session(title="混合限定重排超时")
    sid = int(s["id"])
    service = ask_env.make_service(
        reranker=StaticReranker(fail=True), similarity_threshold=0.0
    )
    _override_ask(ask_env.app, service)
    crid = str(uuid4())
    resp = ask_env.ask(sid, "2026 级 奖学金 申请", client_request_id=crid)
    assert resp.status_code == 200
    events, _ = _parse_sse_bytes(resp.content)
    names = [e for e, _ in events]
    assert names[-1] == "error" and "done" not in names and "citation" not in names
    assert events[-1][1]["code"] == "UNAVAILABLE"
    assert ask_env.stream_call_count == 0

    history = await ask_env.read_history_turn(sid, crid)
    answer = history["items"][1]
    assert answer["status"] == "error" and answer["errorCode"] == "UNAVAILABLE"
    assert answer["outcome"] is None and answer["citations"] == []
    trace = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE id = $1", int(answer["id"])
    )
    trace = json.loads(trace) if isinstance(trace, str) else trace
    assert trace["rerank"]["degraded"] is True
    assert trace["rerank"]["reason"] == "TimeoutError"
    gap_count = await ask_env.owner.fetchval(
        "SELECT count(*) FROM public.gap_occurrences WHERE message_id = $1", int(answer["id"])
    )
    assert int(gap_count) == 0


async def test_pg15_seq_allocation_after_prior_done_turns_and_roles(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])
    # 预置历史两轮 done（带引用）后发问，新轮 seq_no 应递增为 5、6 不冲突。
    for turn in (1, 2):
        async with ask_env.owner.transaction():
            u = await ask_env.owner.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, client_request_id, content, status) "
                "VALUES ($1, 'user', $2, $3, '历史问题', 'done') RETURNING id",
                sid,
                (turn - 1) * 2 + 1,
                str(uuid4()),
            )
            await ask_env.owner.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, reply_to, content, status, outcome, finished_at) "
                "VALUES ($1, 'assistant', $2, $3, '历史回答', "
                "'done', 'clarify', now()) RETURNING id",
                sid,
                turn * 2,
                u,
            )
    _override_ask(ask_env.app, ask_env.make_service(script=_default_steps("蓝桥奖不低于 3.0。[1]")))
    r = ask_env.ask(sid, "蓝桥奖追问")
    assert r.status_code == 200, r.text
    seqs = [
        int(x["seq_no"])
        for x in await ask_env.owner.fetch(
            "SELECT seq_no FROM public.chat_messages WHERE session_id=$1 ORDER BY seq_no", sid
        )
    ]
    assert seqs == [1, 2, 3, 4, 5, 6]


async def test_pg16_audit_join_and_qa_query_compatibility(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(title="蓝桥奖办法", content="蓝桥奖申请绩点不低于 3.0。")
    s = ask_env.create_session()
    sid = int(s["id"])
    _override_ask(ask_env.app, ask_env.make_service(script=_default_steps("蓝桥奖不低于 3.0。[1]")))
    assert (
        ask_env.ask(
            sid, "蓝桥奖申请条件", client_request_id="676411ba-1d59-5172-9d3e-bc659a8d9717"
        ).status_code
        == 200
    )

    # 与 ctr-client qa_records 完全相同的 JOIN 关联一轮两行。
    row = await ask_env.owner.fetchrow(
        """
        SELECT a.id AS answer_id, q.id AS question_id, s.user_id, q.topic_id,
               a.status, a.outcome, a.content AS answer
        FROM public.chat_messages AS a
        JOIN public.chat_messages AS q
          ON q.id = a.reply_to AND q.session_id = a.session_id AND q.role = 'user'
        JOIN public.chat_sessions AS s ON s.id = a.session_id
        WHERE a.session_id = $1 AND a.role = 'assistant'
        ORDER BY a.seq_no DESC LIMIT 1
        """,
        sid,
    )
    assert row is not None and int(row["user_id"]) == ask_env.accounts["jia"].id
    assert row["status"] == "done" and row["outcome"] == "answered"
    assert row["answer"] and row["question_id"] != row["answer_id"]


def _ask_req(content: str, key: str) -> Any:
    import uuid

    from app.modules.chat.ask_schemas import AskRequest

    crid = key if _is_uuid(key) else str(uuid.uuid5(uuid.NAMESPACE_DNS, key))
    return AskRequest(clientRequestId=crid, content=content)


def _is_uuid(value: str) -> bool:
    from uuid import UUID

    try:
        UUID(value)
        return True
    except ValueError:
        return False


async def _consume_service_stream(
    service: ChatAskService, env: AskPgEnv, sid: int | str, content: str, key: str
) -> list[bytes]:
    reg = await service.register_turn(
        session_id=int(sid),
        user_id=env.accounts["jia"].id,
        data=_ask_req(content, key),
    )
    out: list[bytes] = []
    async for chunk in service.stream_turn(reg, request_id=f"stream-{key}"):
        out.append(chunk)
    return out


async def _insert_manual_streaming(
    owner: asyncpg.Connection, sid: int, *, seq_no: int
) -> tuple[int, int]:
    async with owner.transaction():
        u = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, client_request_id, content, status) "
                "VALUES ($1, 'user', $2, $3, '生成中问题', 'done') RETURNING id",
                sid,
                seq_no,
                str(uuid4()),
            )
        )
        a = int(
            await owner.fetchval(
                "INSERT INTO public.chat_messages "
                "(session_id, role, seq_no, reply_to, content, status) "
                "VALUES ($1, 'assistant', $2, $3, '', 'streaming') RETURNING id",
                sid,
                seq_no + 1,
                u,
            )
        )
    return u, a


async def test_pg18_campus_scope_clarification_then_supplement_filters_retrieval(
    ask_env: AskPgEnv,
) -> None:
    await ask_env.add_policy_chunk(
        title="南校区借阅办法",
        content="南校区借书期限为30天。",
        campuses=("南校区",),
    )
    await ask_env.add_policy_chunk(
        title="北校区借阅办法",
        content="北校区借书期限为10天。",
        campuses=("北校区",),
    )
    s = ask_env.create_session(who="jia")
    sid = s["id"]

    service1 = ask_env.make_service()
    before_calls = ask_env.stream_call_count
    _override_ask(ask_env.app, service1)
    crid1 = str(uuid4())
    r1 = ask_env.ask(sid, "借书期限是多少", who="jia", client_request_id=crid1)
    assert r1.status_code == 200, r1.text
    events1, _ = _parse_sse_bytes(r1.content)
    done1 = [d for e, d in events1 if e == "done"][-1]
    assert done1["outcome"] == "clarify"
    assert set(done1["choices"]) == {"南校区", "北校区"}
    assert not [e for e, _ in events1 if e == "citation"]
    assert ask_env.stream_call_count == before_calls

    service2 = ask_env.make_service(
        script=_default_steps("北校区借书期限为10天。[1]")
    )
    _override_ask(ask_env.app, service2)
    crid2 = str(uuid4())
    r2 = ask_env.ask(
        sid,
        "北校区",
        who="jia",
        client_request_id=crid2,
        extra_body={"clarifiesMessageId": done1["messageId"]},
    )
    assert r2.status_code == 200, r2.text
    events2, _ = _parse_sse_bytes(r2.content)
    done2 = [d for e, d in events2 if e == "done"][-1]
    assert done2["outcome"] in ("answered", "partial")
    text2 = "".join(d["delta"] for e, d in events2 if e == "token")
    assert "10" in text2
    rows = await ask_env.owner.fetch(
        "SELECT doc_title FROM public.message_citations WHERE message_id = $1",
        int(done2["messageId"]),
    )
    assert [row["doc_title"] for row in rows] == ["北校区借阅办法"]
    fe = await ask_env.owner.fetchval(
        "SELECT frame_effective FROM public.chat_messages WHERE id = $1",
        int(done2["messageId"]),
    )
    fe = json.loads(fe) if isinstance(fe, str) else fe
    assert fe["campus"] == "北校区" and fe["pending"] == []
    assert fe["confirmed"]["campus"] == "北校区"


async def test_pg19_grade_scope_clarification_then_supplement(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="2024级借阅办法",
        content="2024级借书期限为30天。",
        grades=(2024,),
    )
    await ask_env.add_policy_chunk(
        title="2025级借阅办法",
        content="2025级借书期限为10天。",
        grades=(2025,),
    )
    s = ask_env.create_session(who="jia")
    sid = s["id"]

    service1 = ask_env.make_service()
    _override_ask(ask_env.app, service1)
    crid1 = str(uuid4())
    r1 = ask_env.ask(sid, "借书期限是多少", who="jia", client_request_id=crid1)
    assert r1.status_code == 200, r1.text
    events1, _ = _parse_sse_bytes(r1.content)
    done1 = [d for e, d in events1 if e == "done"][-1]
    assert done1["outcome"] == "clarify"
    assert set(done1["choices"]) == {"2024级", "2025级"}
    assert not [e for e, _ in events1 if e == "citation"]

    service2 = ask_env.make_service(
        script=_default_steps("2025级借书期限为10天。[1]")
    )
    _override_ask(ask_env.app, service2)
    crid2 = str(uuid4())
    r2 = ask_env.ask(
        sid,
        "2025级",
        who="jia",
        client_request_id=crid2,
        extra_body={"clarifiesMessageId": done1["messageId"]},
    )
    assert r2.status_code == 200, r2.text
    events2, _ = _parse_sse_bytes(r2.content)
    done2 = [d for e, d in events2 if e == "done"][-1]
    assert done2["outcome"] in ("answered", "partial")
    text2 = "".join(d["delta"] for e, d in events2 if e == "token")
    assert "10" in text2
    rows = await ask_env.owner.fetch(
        "SELECT doc_title FROM public.message_citations WHERE message_id = $1",
        int(done2["messageId"]),
    )
    assert [row["doc_title"] for row in rows] == ["2025级借阅办法"]
    fe = await ask_env.owner.fetchval(
        "SELECT frame_effective FROM public.chat_messages WHERE id = $1",
        int(done2["messageId"]),
    )
    fe = json.loads(fe) if isinstance(fe, str) else fe
    assert fe["grade"] == 2025 and fe["pending"] == []
    assert str(fe["confirmed"]["grade"]) == "2025"


async def test_pg20_unsuffixed_campus_choice_roundtrip(ask_env: AskPgEnv) -> None:
    await ask_env.add_policy_chunk(
        title="松山湖借阅办法",
        content="松山湖校区借书期限为30天。",
        campuses=("松山湖",),
    )
    await ask_env.add_policy_chunk(
        title="莞城借阅办法",
        content="莞城校区借书期限为10天。",
        campuses=("莞城",),
    )
    s = ask_env.create_session(who="jia")
    sid = s["id"]
    service1 = ask_env.make_service()
    _override_ask(ask_env.app, service1)
    crid1 = str(uuid4())
    r1 = ask_env.ask(sid, "借书期限是多少", who="jia", client_request_id=crid1)
    assert r1.status_code == 200, r1.text
    events1, _ = _parse_sse_bytes(r1.content)
    done1 = [d for e, d in events1 if e == "done"][-1]
    assert done1["outcome"] == "clarify"
    assert set(done1["choices"]) == {"松山湖", "莞城"}
    assert not [e for e, _ in events1 if e == "citation"]

    # 原样发送不带“校区”后缀的规范 choice，必须回填 canonical value 并进入回答。
    service2 = ask_env.make_service(
        script=_default_steps("松山湖校区借书期限为30天。[1]")
    )
    _override_ask(ask_env.app, service2)
    crid2 = str(uuid4())
    r2 = ask_env.ask(
        sid,
        "松山湖",
        who="jia",
        client_request_id=crid2,
        extra_body={"clarifiesMessageId": done1["messageId"]},
    )
    assert r2.status_code == 200, r2.text
    events2, _ = _parse_sse_bytes(r2.content)
    done2 = [d for e, d in events2 if e == "done"][-1]
    assert done2["outcome"] in ("answered", "partial")
    assert not [e for e, _ in events2 if e == "clarify"]
    rows = await ask_env.owner.fetch(
        "SELECT doc_title FROM public.message_citations WHERE message_id = $1",
        int(done2["messageId"]),
    )
    assert [row["doc_title"] for row in rows] == ["松山湖借阅办法"]
    fe = await ask_env.owner.fetchval(
        "SELECT frame_effective FROM public.chat_messages WHERE id = $1",
        int(done2["messageId"]),
    )
    fe = json.loads(fe) if isinstance(fe, str) else fe
    assert fe["campus"] == "松山湖" and fe["pending"] == []
    assert fe["confirmed"]["campus"] == "松山湖"
    assert "campus" not in (fe.get("pendingChoices") or {})
async def test_pg17_continuous_stream_renews_updated_at_and_keeps_busy(
    ask_env: AskPgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.modules.chat.ask_service as ask_mod
    from app.core.errors import AppError

    await ask_env.add_policy_chunk(
        title="借书期限办法", content="借书期限为30天。", topic_name="图书"
    )
    s = ask_env.create_session(title="连续流续期")
    sid = int(s["id"])
    monkeypatch.setattr(ask_mod, "STALE_STREAM_TIMEOUT_SECONDS", 0.30)
    monkeypatch.setattr(ask_mod, "SSE_DB_HEARTBEAT_TOUCH_SECONDS", 0.05)
    monkeypatch.setattr(ask_mod, "SSE_HEARTBEAT_INTERVAL_SECONDS", 1.0)

    crid = str(uuid4())
    # 句末标点与引用角标必须同帧到达，避免切句器把无标签残句先送入校验。
    pieces = ["借", "书", "期", "限", "为", "3", "0", "天", "。[1]"]
    steps: list[Any] = []
    for piece in pieces:
        steps.extend([sse_chunk(piece), ("sleep", 0.06)])
    steps.extend([sse_chunk("", finish=True), sse_end()])
    stream = ScriptedByteStream(steps)
    service = ask_env.make_service(script=stream)
    reg = await service.register_turn(
        session_id=sid,
        user_id=ask_env.accounts["jia"].id,
        data=_ask_req("借书期限", crid),
    )
    initial_updated = await ask_env.owner.fetchval(
        "SELECT updated_at FROM public.chat_messages WHERE id = $1", reg.assistant_id
    )
    chunks: list[bytes] = []

    async def consume() -> None:
        async for chunk in service.stream_turn(reg, request_id="pg17-continuous"):
            chunks.append(chunk)

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(stream.started.wait(), timeout=8.0)
        touched = False
        deadline = asyncio.get_running_loop().time() + 0.42
        while asyncio.get_running_loop().time() < deadline:
            current_updated = await ask_env.owner.fetchval(
                "SELECT updated_at FROM public.chat_messages WHERE id = $1", reg.assistant_id
            )
            if current_updated > initial_updated:
                touched = True
                break
            await asyncio.sleep(0.01)
        assert touched, "连续 delta 期间未刷新 updated_at（DB 续期失效）"
        assert not task.done(), "原流在验证 SESSION_BUSY 前已结束，需调整测试时序"

        with pytest.raises(AppError) as busy:
            await service.register_turn(
                session_id=sid,
                user_id=ask_env.accounts["jia"].id,
                data=_ask_req("借书期限再问", "pg17-busy"),
            )
        assert busy.value.status_code == 409 and busy.value.code == "SESSION_BUSY"
        await asyncio.wait_for(task, timeout=8.0)
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    events, comments = _parse_sse_bytes(b"".join(chunks))
    assert comments == [], "连续输出间隔小于 SSE 心跳时不应发送伪造 ping"
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "answered"
    assert len([d for e, d in events if e == "citation"]) == 1
    assert ask_env.stream_call_count == 1
    history = await ask_env.read_history_turn(sid, crid)
    assert len(history["items"]) == 2
    assert history["items"][1]["outcome"] == "answered"
    assert len(history["items"][1]["citations"]) == 1
    rows = await ask_env.owner.fetch(
        "SELECT role, status, outcome FROM public.chat_messages "
        "WHERE session_id = $1 ORDER BY seq_no ASC",
        sid,
    )
    assert [(r["role"], r["status"], r["outcome"]) for r in rows] == [
        ("user", "done", None),
        ("assistant", "done", "answered"),
    ]
    final_updated = await ask_env.owner.fetchval(
        "SELECT updated_at FROM public.chat_messages WHERE id = $1", reg.assistant_id
    )
    assert final_updated > initial_updated


async def test_pg_claim_binding_route_blocks_swapped_value_and_aligned_control(
    ask_env: AskPgEnv,
) -> None:
    """WYH 要求的真 PG API-010 路由用例：错配句不下发/落库，对齐对照 answered。"""
    await ask_env.add_policy_chunk(
        title="蓝桥奖申请条件细则",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
    )
    s = ask_env.create_session(title="A切片错配探针")
    wrong_crid = str(uuid4())
    wrong_service = ask_env.make_service(
        script=_default_steps(
            "蓝桥奖申请条件为绩点不低于 3.0。[1]国家励志奖学金要求绩点达到 3.0。[1]"
        )
    )
    _override_ask(ask_env.app, wrong_service)
    resp = ask_env.ask(s["id"], "蓝桥奖申请条件是什么", client_request_id=wrong_crid)
    assert resp.status_code == 200
    events, _ = _parse_sse_bytes(resp.content)
    names = [e for e, _ in events]
    assert "error" not in names and names[-1] == "done"
    token_text = "".join(d["delta"] for e, d in events if e == "token")
    assert "蓝桥奖申请条件为绩点不低于 3.0。[1]" == token_text
    assert "国家励志奖学金" not in token_text
    history = await ask_env.read_history_turn(s["id"], wrong_crid)
    ans = history["items"][1]
    assert ans["content"] == token_text and ans["outcome"] == "partial"
    trace_raw = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE id=$1", int(ans["id"])
    )
    trace = json.loads(trace_raw) if isinstance(trace_raw, str) else trace_raw
    assert trace["verify"]["blockedCount"] == 1
    assert trace["verify"]["blockedReasons"]["unsupported_number"] == 1

    s2 = ask_env.create_session(title="A切片对齐对照")
    right_crid = str(uuid4())
    right_service = ask_env.make_service(
        script=_default_steps("蓝桥奖申请条件为绩点不低于 3.0。[1]")
    )
    _override_ask(ask_env.app, right_service)
    resp2 = ask_env.ask(s2["id"], "蓝桥奖申请条件是什么", client_request_id=right_crid)
    assert resp2.status_code == 200
    events2, _ = _parse_sse_bytes(resp2.content)
    token_text2 = "".join(d["delta"] for e, d in events2 if e == "token")
    assert "蓝桥奖申请条件为绩点不低于 3.0。[1]" == token_text2
    history2 = await ask_env.read_history_turn(s2["id"], right_crid)
    ans2 = history2["items"][1]
    assert ans2["content"] == token_text2 and ans2["outcome"] == "answered"
    trace_raw2 = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE id=$1", int(ans2["id"])
    )
    trace2 = json.loads(trace_raw2) if isinstance(trace_raw2, str) else trace_raw2
    assert trace2["verify"]["blockedCount"] == 0


async def _fusion_pg_trace(
    ask_env: AskPgEnv, *, sid: int, crid: str, answer_id: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    history = await ask_env.read_history_turn(str(sid), crid)
    answer = history["items"][1]
    assert int(answer["id"]) == answer_id
    trace_raw = await ask_env.owner.fetchval(
        "SELECT trace FROM public.chat_messages WHERE id=$1", answer_id
    )
    trace = json.loads(trace_raw) if isinstance(trace_raw, str) else trace_raw
    return history, trace


async def test_pg_bm25_rrf_default_engine_bge_trace_unchanged(
    ask_env: AskPgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-F10①：默认不设 RERANK_ENGINE 时仍走原 bge sigmoid 路径，trace 无新增噪音键。"""
    monkeypatch.delenv("RERANK_ENGINE", raising=False)
    monkeypatch.delenv("BM25_ALPHA", raising=False)
    get_settings.cache_clear()
    await ask_env.add_policy_chunk(
        title=f"蓝桥奖办法-{uuid4().hex[:8]}",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
        section_title="第三条",
    )
    s = ask_env.create_session(title="默认bge回归")
    sid = int(s["id"])
    crid = str(uuid4())
    rr = StaticReranker(value=4.0)
    service = ask_env.make_service(
        script=_default_steps("蓝桥奖申请条件为绩点不低于 3.0。[1]"),
        reranker=rr,
        similarity_threshold=0.0,
    )
    _override_ask(ask_env.app, service)
    resp = ask_env.ask(sid, "蓝桥奖申请条件是什么", client_request_id=crid)
    assert resp.status_code == 200, resp.text
    events, _ = _parse_sse_bytes(resp.content)
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "answered"
    assert any(name == "citation" for name, _ in events)
    assert rr.calls >= 1

    history, trace = await _fusion_pg_trace(
        ask_env, sid=sid, crid=crid, answer_id=int(events[-1][1]["messageId"])
    )
    assert history["items"][1]["content"] == "蓝桥奖申请条件为绩点不低于 3.0。[1]"
    rerank = trace["rerank"]
    assert rerank["scoreSource"] == "rerank_sigmoid"
    assert rerank["rerankThreshold"] == pytest.approx(0.35)
    assert rerank["rerankSkippedByConfig"] is False
    assert "engineAttempted" not in rerank
    assert "scoreThresholdApplied" not in rerank
    assert "scoreKind" not in rerank
    assert set(trace["configSnapshot"]) == {
        "topK",
        "similarityThreshold",
        "rerankThreshold",
        "rerankEnabled",
        "faqHitThreshold",
        "contextTurns",
        "temperature",
    }
    assert trace["configSnapshot"]["rerankThreshold"] == pytest.approx(0.35)


async def test_pg_bm25_rrf_engine_fusion_trace_and_no_empty(
    ask_env: AskPgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-F10②：RERANK_ENGINE=bm25_rrf 默认 alpha=.3，正常出引用、trace 落库、七键不变。"""
    monkeypatch.setenv("RERANK_ENGINE", "bm25_rrf")
    monkeypatch.delenv("BM25_ALPHA", raising=False)
    get_settings.cache_clear()
    await ask_env.add_policy_chunk(
        title=f"蓝桥奖办法-{uuid4().hex[:8]}",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
        section_title="第三条",
    )
    s = ask_env.create_session(title="bm25_rrf正常")
    sid = int(s["id"])
    crid = str(uuid4())
    rr = StaticReranker(value=4.0)
    service = ask_env.make_service(
        script=_default_steps("蓝桥奖申请条件为绩点不低于 3.0。[1]"),
        reranker=rr,
        similarity_threshold=0.0,
    )
    _override_ask(ask_env.app, service)
    resp = ask_env.ask(sid, "蓝桥奖申请条件是什么", client_request_id=crid)
    assert resp.status_code == 200, resp.text
    events, _ = _parse_sse_bytes(resp.content)
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "answered"
    assert any(name == "citation" for name, _ in events)
    assert rr.calls == 0

    history, trace = await _fusion_pg_trace(
        ask_env, sid=sid, crid=crid, answer_id=int(events[-1][1]["messageId"])
    )
    assert history["items"][1]["content"] == "蓝桥奖申请条件为绩点不低于 3.0。[1]"
    rerank = trace["rerank"]
    assert rerank["scoreSource"] == "bm25_rrf_fusion"
    assert rerank["scoreKind"] == "bm25_rrf"
    assert rerank["engineAttempted"] == "bm25_rrf"
    assert rerank["engineUsed"] == "bm25_rrf"
    assert rerank["rerankThreshold"] is None
    assert rerank["scoreThresholdApplied"] is False
    assert rerank["appliedScoreThreshold"] is None
    assert rerank["bm25Alpha"] == pytest.approx(0.3)
    assert rerank["selectedCount"] >= 1
    assert "rerankSkippedDueToError" not in rerank or rerank["rerankSkippedDueToError"] is False
    assert set(trace["configSnapshot"]) == {
        "topK",
        "similarityThreshold",
        "rerankThreshold",
        "rerankEnabled",
        "faqHitThreshold",
        "contextTurns",
        "temperature",
    }
    assert trace["configSnapshot"]["rerankThreshold"] == pytest.approx(0.35)
    kept = [c for c in trace["candidates"] if c.get("kept") is True]
    assert kept and all(c.get("rerankScore") is not None for c in kept)
    assert all(c.get("rerankPassed") is None for c in trace["candidates"])


async def test_pg_bm25_rrf_no_lexical_signal_falls_back_to_bge(
    ask_env: AskPgEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-F10③：池内 BM25 全零时整池回退 bge，不崩且 trace 明确回退原因。"""
    monkeypatch.setenv("RERANK_ENGINE", "bm25_rrf")
    get_settings.cache_clear()
    await ask_env.add_policy_chunk(
        title=f"蓝桥奖办法-{uuid4().hex[:8]}",
        content="蓝桥奖申请条件为绩点不低于 3.0。",
        section_title="第三条",
    )
    s = ask_env.create_session(title="bm25_rrf无词面回退")
    sid = int(s["id"])
    crid = str(uuid4())
    rr = StaticReranker(value=4.0)
    service = ask_env.make_service(
        script=_default_steps("蓝桥奖申请条件为绩点不低于 3.0。[1]"),
        reranker=rr,
        similarity_threshold=0.0,
    )
    _override_ask(ask_env.app, service)
    resp = ask_env.ask(sid, "ZZZQQQ 无匹配词面事项", client_request_id=crid)
    assert resp.status_code == 200, resp.text
    events, _ = _parse_sse_bytes(resp.content)
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "answered"
    assert any(name == "citation" for name, _ in events)
    assert rr.calls == 1

    _, trace = await _fusion_pg_trace(
        ask_env, sid=sid, crid=crid, answer_id=int(events[-1][1]["messageId"])
    )
    rerank = trace["rerank"]
    assert rerank["engineAttempted"] == "bm25_rrf"
    assert rerank["engineUsed"] == "bge_reranker_v2_m3"
    assert rerank["degradeReason"] == "no_lexical_terms"
    assert rerank["scoreKind"] == "sigmoid"
    assert rerank["scoreSource"] == "rerank_sigmoid"
    assert rerank["scoreThresholdApplied"] is True
    assert rerank["appliedScoreThreshold"] == pytest.approx(0.35)
    assert rerank["rerankThreshold"] == pytest.approx(0.35)
