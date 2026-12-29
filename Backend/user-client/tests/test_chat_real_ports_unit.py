"""生产 ChatAskService 按 Settings 注入真实嵌入/重排端口纯单测（0 skipped）。"""

from __future__ import annotations

import json
import math
import secrets
import traceback

import httpx
import pytest
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.embeddings import BgeM3Embedding, LocalHashEmbedding
from campusqa_shared.rag.rerank import (
    HttpReranker,
    RerankCircuitBreaker,
    RerankDegradedFailure,
    RerankUnavailableError,
    UnavailableReranker,
    apply_rerank,
)
from fastapi import FastAPI
from starlette.requests import Request

from app.core.config import Settings
from app.modules.chat.ask_service import get_chat_ask_service

SECRET = secrets.token_hex(32)


def _req(app: FastAPI) -> Request:
    scope = {
        "type": "http",
        "app": app,
        "headers": [],
        "method": "GET",
        "path": "/",
        "query_string": b"",
    }
    return Request(scope)


def test_get_chat_ask_service_default_fallback_ports() -> None:
    s = Settings(jwt_secret=SECRET, database_url="", embedding_base_url="", reranker_base_url="")
    app = FastAPI()
    svc = get_chat_ask_service(_req(app), s)
    assert isinstance(svc._embedder, LocalHashEmbedding)
    assert isinstance(svc._reranker, UnavailableReranker)


def test_get_chat_ask_service_real_ports_when_configured() -> None:
    s = Settings(
        jwt_secret=SECRET,
        database_url="",
        embedding_base_url="http://129.204.148.252:8081",
        reranker_base_url="http://129.204.148.252:8082",
        model_service_insecure_hosts="129.204.148.252",
        model_service_api_key="optional-token",
    )
    app = FastAPI()
    svc = get_chat_ask_service(_req(app), s)
    assert isinstance(svc._embedder, BgeM3Embedding)
    assert svc._embedder.model_id == "BAAI/bge-m3"
    assert isinstance(svc._reranker, HttpReranker)


def _rerank_candidates() -> list[EvidenceCandidate]:
    return [
        EvidenceCandidate(1, 1, 1, "守则", None, None, None, "第五条 学籍管理", rrf_score=0.03),
        EvidenceCandidate(2, 1, 1, "守则", None, None, None, "其他条款", rrf_score=0.02),
    ]


async def test_configured_service_query_normalize_and_single_sigmoid(monkeypatch) -> None:
    async def respond(_transport, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer optional-token"
        if request.url.path == "/embed":
            assert body["inputs"] == ["第五条"]
            return httpx.Response(200, json=[[3, 4] + [0] * 1022])
        assert request.url.path == "/rerank"
        assert body == {"query": "第五条", "texts": ["第五条 学籍管理", "其他条款"]}
        return httpx.Response(200, json=[{"index": 1, "score": -11}, {"index": 0, "score": 3.16}])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    s = Settings(
        jwt_secret=SECRET,
        database_url="",
        embedding_base_url="http://embedding.test:8081",
        reranker_base_url="http://reranker.test:8082",
        model_service_insecure_hosts="embedding.test,reranker.test",
        model_service_api_key="optional-token",
        _env_file=None,
    )
    app = FastAPI()
    svc = get_chat_ask_service(_req(app), s)
    vector = await svc._embedder.embed_query("第五条")
    assert vector == pytest.approx([0.6, 0.8] + [0] * 1022)
    result = await apply_rerank(
        "第五条", _rerank_candidates(), config=RagConfig(), reranker=svc._reranker
    )
    assert [c.chunk_id for c in result.candidates] == [1]
    assert result.candidates[0].rerank_score == pytest.approx(1 / (1 + math.exp(-3.16)))


@pytest.mark.parametrize(
    "body",
    [
        b'[{"index":0,"score":1e400},{"index":1,"score":0}]',
        b"[" + b"9" * 400 + b",0]",
        b'[{"index":0,"score":1},{"index":0,"score":2}]',
        b'[{"index":0,"score":"1.5"},{"index":1,"score":0}]',
        b"secret canary: invalid JSON",
    ],
    ids=["inf-score", "overflow-int", "duplicate-index", "string-score", "non-json"],
)
async def test_http_reranker_bad_payload_obeys_d12_no_leak(body: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret-token"
        return httpx.Response(200, content=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rr = HttpReranker(
            base_url="http://r.test",
            api_key="secret-token",
            client=client,
            breaker=RerankCircuitBreaker(),
        )
        with pytest.raises(RerankUnavailableError) as unavailable:
            await rr.score_pairs("第五条", ["第五条 学籍管理", "其他条款"])
        assert "canary" not in "".join(traceback.format_exception(unavailable.value))
        assert "secret" not in str(unavailable.value)

        with pytest.raises(RerankDegradedFailure) as failure:
            await apply_rerank("第八条", _rerank_candidates(), config=RagConfig(), reranker=rr)
        assert failure.value.reason == "RerankUnavailableError"

        result = await apply_rerank(
            "第五条", _rerank_candidates(), config=RagConfig(), reranker=rr
        )
        assert result.degraded and result.rerank_skipped_due_to_error
        assert result.degraded_reason == "RerankUnavailableError"
        assert [c.chunk_id for c in result.candidates] == [1]
        assert result.candidates[0].rerank_score is None


async def test_http_reranker_no_redirect_even_with_injected_follow_client() -> None:
    requests: list[httpx.Request] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(307, headers={"Location": "http://evil.test/elsewhere-canary"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(redirect), follow_redirects=True
    ) as client:
        rr = HttpReranker(
            base_url="http://r.test", client=client, breaker=RerankCircuitBreaker()
        )
        with pytest.raises(RerankUnavailableError) as err:
            await rr.score_pairs("第五条", ["第五条 学籍管理"])
        assert len(requests) == 1
        assert not client.is_closed
        assert "canary" not in "".join(traceback.format_exception(err.value))
