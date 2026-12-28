"""D-28 RAG doc_kind 双路过滤、知识库可见性与引用快照全链路真库测试。"""

from __future__ import annotations

import json
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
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
from app.modules.chat.ask_service import ChatAskService, get_chat_ask_service
from app.rag.turn.contracts import RagConfigSnapshot
from app.rag.turn.embeddings import LocalHashEmbedding, hash_embed_text, tokenize_lexical
from app.rag.turn.retrieve import fulltext_search, vector_search
from app.schemas.rag_config import RagConfig

API = "/api/v1"


@dataclass
class UserEnv:
    suite: TestDatabaseSuite
    app: Any
    client: TestClient
    owner: asyncpg.Connection
    user_id: int
    token: str
    dept_id: int
    topic_id: int
    active_model: str
    doc_ids: list[int]

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", **extra}


class _StaticReranker:
    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        return [4.0] * len(passages)


class _ScriptedStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for item in self._chunks:
            yield item

    async def aclose(self) -> None:
        return None


def _sse_chunk(text: str, *, finish: bool = False) -> bytes:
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


def _parse_sse(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.decode("utf-8").split("\n\n"):
        if not block.strip():
            continue
        name = ""
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((name, json.loads("\n".join(data_lines))))
    return events


def _make_ask_service(answer: str, similarity_threshold: float = 0.0) -> ChatAskService:
    stream_steps = [
        _sse_chunk(answer[: len(answer) // 2]),
        _sse_chunk(answer[len(answer) // 2 :]),
        _sse_chunk("", finish=True),
        b"data: [DONE]\n\n",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if not body.get("stream"):
            return httpx.Response(
                200,
                json={
                    "model": "mock-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream; charset=utf-8"},
            stream=_ScriptedStream(list(stream_steps)),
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
        rerank_port=_StaticReranker(),
    )
    cfg_snap = RagConfigSnapshot(
        config=RagConfig.model_validate({"similarityThreshold": similarity_threshold}),
        version_no=None,
        source="code_default",
    )
    orig_register = service.register_turn

    async def wrapped_register(**kwargs: Any) -> Any:
        reg = await orig_register(**kwargs)
        reg.config_snapshot = cfg_snap
        return reg

    service.register_turn = wrapped_register  # type: ignore[method-assign]
    return service


@pytest.fixture
async def d28_user(
    migrated_user_database: TestDatabaseSuite, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[UserEnv]:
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
    user_id: int | None = None
    topic_id: int | None = None
    env: UserEnv | None = None
    try:
        active_model = str(
            await owner.fetchval(
                "SELECT active_model_id FROM public.embedding_space_state WHERE id=1"
            )
        )
        dept_id = int(
            await owner.fetchval("SELECT id FROM public.departments WHERE name = '研究生院'")
        )
        topic_row = await owner.fetchrow("SELECT id FROM public.topics WHERE name = '教务'")
        if topic_row is not None:
            topic_id = int(topic_row["id"])
            owned_topic = False
        else:
            topic_id = int(
                await owner.fetchval(
                    "INSERT INTO public.topics (name, sort_order) VALUES ('教务', 1) RETURNING id"
                )
            )
            owned_topic = True
        password = f"pw-{uuid4().hex}"
        user_id = int(
            await owner.fetchval(
                "INSERT INTO public.users (username, password_hash, role, identity_type, nickname) "
                "VALUES ($1, $2, 'user', 'undergraduate', 'D28学生') RETURNING id",
                f"d28-user-{suffix}",
                hash_password(password),
            )
        )
        app = create_app()
        app.state.auth_store = AuthStore(suite.runtime_url)
        with TestClient(app) as client:
            login = client.post(
                f"{API}/auth/login",
                json={"username": f"d28-user-{suffix}", "password": password},
            )
            assert login.status_code == 200, login.text
            env = UserEnv(
                suite=suite,
                app=app,
                client=client,
                owner=owner,
                user_id=user_id,
                token=login.json()["accessToken"],
                dept_id=dept_id,
                topic_id=topic_id,
                active_model=active_model,
                doc_ids=[],
            )
            try:
                yield env
            finally:
                env.doc_ids[:] = sorted(set(env.doc_ids))
                async with owner.transaction():
                    await owner.execute(
                        "DELETE FROM public.chat_sessions WHERE user_id = $1", user_id
                    )
                    if env.doc_ids:
                        await owner.execute(
                            "UPDATE public.documents SET current_version=NULL, "
                            "candidate_version=NULL WHERE id = ANY($1::bigint[])",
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
                            "DELETE FROM public.documents WHERE id = ANY($1::bigint[])", env.doc_ids
                        )
                    await owner.execute(
                        "DELETE FROM public.operation_keys WHERE actor_id = $1", user_id
                    )
                    await owner.execute(
                        "DELETE FROM public.login_sessions WHERE user_id = $1", user_id
                    )
                    await owner.execute("DELETE FROM public.users WHERE id = $1", user_id)
                    if owned_topic:
                        await owner.execute("DELETE FROM public.topics WHERE id = $1", topic_id)
    finally:
        await owner.close()
        get_settings.cache_clear()


async def _add_published_doc(
    env: UserEnv,
    *,
    title: str,
    content: str,
    doc_kind: str | None = None,
    issuer: str | None = None,
    valid_from: date | None = None,
    valid_to: date | None = None,
    omit_kind_and_issuer: bool = False,
) -> tuple[int, int]:
    vec_text = f"{title} {content}"
    vec_literal = "[" + ",".join(f"{v:.8f}" for v in hash_embed_text(vec_text)) + "]"
    search_text = " ".join(tokenize_lexical(vec_text)) or title

    async with env.owner.transaction():
        if omit_kind_and_issuer:
            doc_id = int(
                await env.owner.fetchval(
                    "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, "
                    "status, publish_status) VALUES ($1,$2,$3,$4,'ready','published') RETURNING id",
                    title,
                    env.dept_id,
                    env.topic_id,
                    env.user_id,
                )
            )
            await env.owner.execute(
                "INSERT INTO public.document_versions (document_id, version_no, created_by, "
                "title, dept_id, topic_id, file_name, file_type, file_size, file_hash, "
                "storage_path, status, stage, progress, chunk_count, published_at, "
                "valid_from, valid_to) VALUES ($1,1,$2,$3,$4,$5,'p.pdf','pdf',100,$6,'s/p.pdf',"
                "'ready','ready',100,1,now(),$7,$8)",
                doc_id,
                env.user_id,
                title,
                env.dept_id,
                env.topic_id,
                "d" * 64,
                valid_from,
                valid_to,
            )
        else:
            doc_id = int(
                await env.owner.fetchval(
                    "INSERT INTO public.documents (title, dept_id, topic_id, uploaded_by, "
                    "status, publish_status, doc_kind, issuer) "
                    "VALUES ($1,$2,$3,$4,'ready','published',$5,$6) RETURNING id",
                    title,
                    env.dept_id,
                    env.topic_id,
                    env.user_id,
                    doc_kind or "policy",
                    issuer,
                )
            )
            await env.owner.execute(
                "INSERT INTO public.document_versions (document_id, version_no, created_by, "
                "title, dept_id, topic_id, file_name, file_type, file_size, file_hash, "
                "storage_path, status, stage, progress, chunk_count, published_at, "
                "valid_from, valid_to, doc_kind, issuer) VALUES ($1,1,$2,$3,$4,$5,'p.pdf',"
                "'pdf',100,$6,'s/p.pdf','ready','ready',100,1,now(),$7,$8,$9,$10)",
                doc_id,
                env.user_id,
                title,
                env.dept_id,
                env.topic_id,
                "d" * 64,
                valid_from,
                valid_to,
                doc_kind or "policy",
                issuer,
            )
        await env.owner.execute(
            "UPDATE public.documents SET current_version = 1 WHERE id = $1", doc_id
        )
        chunk_id = int(
            await env.owner.fetchval(
                "INSERT INTO public.chunks (document_id, version_no, chunk_index, "
                "section_title, page_no, page_end, char_start, char_end, source_text, "
                "content, search_text, token_count, embedding, embedding_model) "
                "VALUES ($1,1,1,'第一条',1,1,0,$2,$3,$3,$4,$5,$6::text::vector,$7) RETURNING id",
                doc_id,
                len(content),
                content,
                search_text,
                max(1, len(search_text.split())),
                vec_literal,
                env.active_model,
            )
        )
    env.doc_ids.append(doc_id)
    return doc_id, chunk_id


async def test_ac_d28_03_form_excluded_from_rag_but_searchable(d28_user: UserEnv) -> None:
    query = "蓝汐缓考申请表学籍红线"
    form_doc, form_chunk = await _add_published_doc(
        d28_user,
        title=f"{query}模板",
        content=f"{query}填写说明与空白栏位。",
        doc_kind="form",
        issuer="教务处",
    )
    ref_doc, _ = await _add_published_doc(
        d28_user,
        title=f"{query}上级参考细则",
        content=f"{query}参考条款说明。",
        doc_kind="reference",
        issuer="研究生院",
    )
    policy_doc, _ = await _add_published_doc(
        d28_user,
        title=f"{query}本校办法",
        content=f"{query}制度正文条款。",
        omit_kind_and_issuer=True,
    )
    policy_row = await d28_user.owner.fetchrow(
        "SELECT doc_kind FROM public.documents WHERE id=$1", policy_doc
    )
    assert policy_row["doc_kind"] == "policy"
    # form 块与查询同词向（余弦距离最小），排除它只能归因于 doc_kind 过滤

    rt = await asyncpg.connect(
        normalize_database_url(d28_user.suite.runtime_url), timeout=10
    )
    try:
        today = date(2026, 12, 28)
        vec_hits = await vector_search(
            rt,
            query_vector=hash_embed_text(f"{query}模板 {query}填写说明与空白栏位。"),
            model_id=d28_user.active_model,
            similarity_threshold=-1.0,
            effective_date=today,
            limit=100,
        )
        ft_hits = await fulltext_search(
            rt, query_text=query, effective_date=today, limit=100
        )
        assert form_doc not in {h.document_id for h in vec_hits}
        assert form_doc not in {h.document_id for h in ft_hits}
        assert ref_doc in {h.document_id for h in vec_hits}
        assert ref_doc in {h.document_id for h in ft_hits}
        assert policy_doc in {h.document_id for h in ft_hits}

        ref_vec = next(h for h in vec_hits if h.document_id == ref_doc)
        assert ref_vec.doc_kind == "reference" and ref_vec.issuer == "研究生院"

        # 反事实核对：form 块向量与查询向量余弦相似度接近 1，未被召回纯粹因 doc_kind 过滤
        vec_literal = "[" + ",".join(
            f"{v:.8f}" for v in hash_embed_text(f"{query}模板 {query}填写说明与空白栏位。")
        ) + "]"
        sim = await rt.fetchval(
            "SELECT 1 - (c.embedding <=> $2::text::vector) FROM public.chunks c WHERE c.id = $1",
            form_chunk,
            vec_literal,
        )
        assert float(sim) > 0.95
    finally:
        await rt.close()

    # API-031 全文搜索不排除 form，且命中项带 docKind='form'
    search = d28_user.client.get(
        f"{API}/kb/search",
        params={"q": query, "page": 1, "pageSize": 20},
        headers=d28_user.headers(),
    )
    assert search.status_code == 200, search.text
    matched_form = [
        item for item in search.json()["items"] if int(item["documentId"]) == form_doc
    ]
    assert matched_form and all(item["docKind"] == "form" for item in matched_form)

    # API-027 列表与 deptId 新部门筛选、API-028 详情、API-025 部门字典
    listing = d28_user.client.get(
        f"{API}/kb/documents",
        params={"deptId": str(d28_user.dept_id), "page": 1, "pageSize": 100},
        headers=d28_user.headers(),
    )
    assert listing.status_code == 200
    by_id = {int(i["id"]): i for i in listing.json()["items"]}
    assert by_id[form_doc]["docKind"] == "form" and by_id[form_doc]["issuer"] == "教务处"
    assert by_id[ref_doc]["docKind"] == "reference" and by_id[ref_doc]["issuer"] == "研究生院"
    assert by_id[policy_doc]["docKind"] == "policy"

    detail = d28_user.client.get(
        f"{API}/kb/documents/{form_doc}", headers=d28_user.headers()
    )
    assert detail.status_code == 200
    assert detail.json()["docKind"] == "form" and detail.json()["issuer"] == "教务处"

    depts = d28_user.client.get(f"{API}/kb/departments", headers=d28_user.headers())
    assert depts.status_code == 200
    dept_names = {item["name"] for item in depts.json()}
    assert {"研究生院", "国际交流处", "财务处", "学校办公室"} <= dept_names
    assert all(set(i) == {"id", "name", "sortOrder"} for i in depts.json())


async def test_ac_d28_07_expired_material_asof(d28_user: UserEnv) -> None:
    query = "青禾二四学籍异动核验"
    doc_id, _ = await _add_published_doc(
        d28_user,
        title=f"{query}年度规定",
        content=f"{query}仅适用于特定历史年度。",
        valid_from=date(2024, 1, 11),
        valid_to=date(2024, 9, 30),
    )
    rt = await asyncpg.connect(
        normalize_database_url(d28_user.suite.runtime_url), timeout=10
    )
    try:
        vec_now = await vector_search(
            rt,
            query_vector=hash_embed_text(f"{query}年度规定 {query}仅适用于特定历史年度。"),
            model_id=d28_user.active_model,
            similarity_threshold=-1.0,
            effective_date=date(2026, 12, 28),
            limit=100,
        )
        ft_now = await fulltext_search(
            rt, query_text=query, effective_date=date(2026, 12, 28), limit=100
        )
        assert doc_id not in {h.document_id for h in vec_now}
        assert doc_id not in {h.document_id for h in ft_now}

        vec_past = await vector_search(
            rt,
            query_vector=hash_embed_text(f"{query}年度规定 {query}仅适用于特定历史年度。"),
            model_id=d28_user.active_model,
            similarity_threshold=-1.0,
            effective_date=date(2024, 6, 1),
            limit=100,
        )
        ft_past = await fulltext_search(
            rt, query_text=query, effective_date=date(2024, 6, 1), limit=100
        )
        assert doc_id in {h.document_id for h in vec_past}
        assert doc_id in {h.document_id for h in ft_past}
    finally:
        await rt.close()


async def test_ac_d28_09_citation_snapshot_sse_history_and_upgrade(d28_user: UserEnv) -> None:
    sentence = "研究生学位论文开题报告答辩期限为每年三月"
    doc_id, _ = await _add_published_doc(
        d28_user,
        title="研究生学位论文开题答辩管理办法",
        content=f"{sentence}。",
        doc_kind="reference",
        issuer="研究生院",
    )
    session = d28_user.client.post(
        f"{API}/chat/sessions",
        json={"title": "开题咨询"},
        headers=d28_user.headers(**{"Idempotency-Key": str(uuid4())}),
    )
    assert session.status_code == 201, session.text
    sid = session.json()["id"]
    crid = str(uuid4())
    answer = f"{sentence}。[1]"
    service = _make_ask_service(answer)
    d28_user.app.dependency_overrides[get_chat_ask_service] = lambda: service
    try:
        resp = d28_user.client.post(
            f"{API}/chat/sessions/{sid}/messages",
            json={"clientRequestId": crid, "content": sentence},
            headers=d28_user.headers(),
        )
    finally:
        d28_user.app.dependency_overrides.pop(get_chat_ask_service, None)
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.content)
    assert [name for name, _ in events][-1] == "done", [n for n, _ in events]
    done_payload = events[-1][1]
    assert done_payload["outcome"] == "answered", done_payload

    sse_cits = [data for name, data in events if name == "citation"]
    ours = [c for c in sse_cits if int(c["documentId"]) == doc_id]
    assert len(ours) == 1, sse_cits
    assert ours[0]["docKind"] == "reference" and ours[0]["issuer"] == "研究生院"

    # 真库 message_citations 已以 campusqa_app 角色写入新两列
    db_row = await d28_user.owner.fetchrow(
        "SELECT doc_kind, issuer FROM public.message_citations WHERE id = $1",
        int(ours[0]["citationId"]),
    )
    assert db_row["doc_kind"] == "reference" and db_row["issuer"] == "研究生院"

    hist = d28_user.client.get(
        f"{API}/chat/sessions/{sid}/messages",
        params={"clientRequestId": crid},
        headers=d28_user.headers(),
    )
    assert hist.status_code == 200
    assert hist.json()["items"][1]["citations"] == sse_cits

    # 文档升版为新 doc_kind/issuer 后旧答案引用标签不变（不 JOIN 当前版本）
    async with d28_user.owner.transaction():
        await d28_user.owner.execute(
            "INSERT INTO public.document_versions (document_id, version_no, change_type, "
            "created_by, title, dept_id, topic_id, file_name, file_type, file_size, file_hash, "
            "storage_path, status, stage, progress, chunk_count, doc_kind, issuer, published_at) "
            "SELECT document_id, 2, 'upload', created_by, title, dept_id, topic_id, 'v2.pdf', "
            "'pdf', 100, $2, 's/v2.pdf', 'ready', 'ready', 100, 1, 'guide', '教务处', now() "
            "FROM public.document_versions WHERE document_id=$1 AND version_no=1",
            doc_id,
            "e" * 64,
        )
        await d28_user.owner.execute(
            "UPDATE public.documents SET current_version=2, candidate_version=2, "
            "doc_kind='guide', issuer='教务处' WHERE id=$1",
            doc_id,
        )
    hist2 = d28_user.client.get(
        f"{API}/chat/sessions/{sid}/messages",
        params={"clientRequestId": crid},
        headers=d28_user.headers(),
    ).json()
    assert hist2["items"][1]["citations"] == sse_cits

    # 存量/旧代码只写原 11 列的 NULL 引用行：由 campusqa_app 直接 INSERT 并验证回退 policy/null
    rt = await asyncpg.connect(
        normalize_database_url(d28_user.suite.runtime_url), timeout=10
    )
    try:
        async with rt.transaction():
            s2 = await rt.fetchval(
                "INSERT INTO public.chat_sessions (user_id, title) "
                "VALUES ($1, '存量回退') RETURNING id",
                d28_user.user_id,
            )
            legacy_crid = str(uuid4())
            u2 = await rt.fetchval(
                "INSERT INTO public.chat_messages (session_id, role, seq_no, client_request_id, "
                "content, status) VALUES ($1, 'user', 1, $2, '旧问题', 'done') RETURNING id",
                s2,
                legacy_crid,
            )
            a2 = await rt.fetchval(
                "INSERT INTO public.chat_messages (session_id, role, seq_no, reply_to, content, "
                "status, outcome, finished_at) VALUES ($1, 'assistant', 2, $2, '旧回答[1]', "
                "'done', 'answered', now()) RETURNING id",
                s2,
                u2,
            )
            legacy_cid = await rt.fetchval(
                "INSERT INTO public.message_citations (message_id, chunk_id, document_id, "
                "version_no, doc_title, section_title, page_no, page_end, excerpt, rank, score) "
                "VALUES ($1, NULL, $2, 1, '旧政策', '第一条', 1, 1, '旧摘录', 1, NULL) "
                "RETURNING id",
                a2,
                doc_id,
            )
        assert await rt.fetchval(
            "SELECT doc_kind FROM public.message_citations WHERE id = $1", legacy_cid
        ) is None
    finally:
        await rt.close()

    hist_legacy = d28_user.client.get(
        f"{API}/chat/sessions/{s2}/messages",
        params={"clientRequestId": legacy_crid},
        headers=d28_user.headers(),
    )
    assert hist_legacy.status_code == 200, hist_legacy.text
    legacy_cits = hist_legacy.json()["items"][1]["citations"]
    assert len(legacy_cits) == 1
    assert legacy_cits[0]["docKind"] == "policy" and legacy_cits[0]["issuer"] is None
