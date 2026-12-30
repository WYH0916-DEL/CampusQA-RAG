"""真实嵌入/重排 HTTP 端口与配置回退纯单测（无数据库，0 skipped）。"""

from __future__ import annotations

import json
import traceback

import httpx
import pytest
from campusqa_shared.rag.embeddings import BgeM3Embedding, EmbeddingUnavailableError
from campusqa_shared.rag.rerank import (
    HttpReranker,
    RerankCircuitBreaker,
    RerankUnavailableError,
)

from app.core.config import Settings
from app.modules.documents.parsing import (
    DocumentParseError,
    embed_text,
    embed_text_async,
    embed_texts_async,
    embedding_model_name,
)

SECRET_KEY = "s" * 40


def _settings(**kw) -> Settings:
    base = {
        "jwt_secret": SECRET_KEY,
        "database_url": "",
        "embedding_base_url": "",
        "reranker_base_url": "",
        "model_service_insecure_hosts": "m,model.test",
    }
    base.update(kw)
    return Settings(**base)


def test_embedding_model_name_fallback_and_remote() -> None:
    assert embedding_model_name(_settings()) == "local-hash-v1"
    assert embedding_model_name(_settings(embedding_base_url="http://m:8081")) == "BAAI/bge-m3"


async def test_embed_texts_local_hash_fallback_exact() -> None:
    out = await embed_texts_async(["奖学金", "学籍"], _settings())
    assert len(out) == 2 and out[0] == embed_text("奖学金")
    assert await embed_text_async("奖学金", _settings()) == embed_text("奖学金")


async def test_embed_texts_remote_batch_and_auth_header() -> None:
    captured: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.content.decode())
        return httpx.Response(200, json=[[0.1] * 1024, [-0.2] * 1024])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await embed_texts_async(
            ["文本甲", "文本乙"],
            _settings(
                embedding_base_url="http://model.test:8081/", model_service_api_key="tok-123"
            ),
            client=client,
        )
    assert len(out) == 2
    assert out[0] == pytest.approx([1 / 32] * 1024)
    assert out[1] == pytest.approx([-1 / 32] * 1024)
    assert captured["auth"] == "Bearer tok-123"
    assert captured["body"] == {"inputs": ["文本甲", "文本乙"]}


async def test_embed_remote_failure_mapped_to_parse_error_no_leak() -> None:
    def bad_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="internal secret traceback canary")

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_handler)) as client:
        with pytest.raises(DocumentParseError) as ei:
            await embed_texts_async(
                ["x"], _settings(embedding_base_url="http://model.test:8081"), client=client
            )
    assert ei.value.code == "EMBEDDING_FAILED"
    assert "secret" not in ei.value.message and "canary" not in ei.value.message


async def test_bge_m3_embedder_batch_validation() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[[0.0] * 10])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        emb = BgeM3Embedding(base_url="http://m:8081", client=client)
        with pytest.raises(EmbeddingUnavailableError):
            await emb.embed_texts(["a"])


async def test_http_reranker_dict_index_order_and_float_list() -> None:
    def dict_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"index": 1, "score": 2.5}, {"index": 0, "score": -1.5}])

    async with httpx.AsyncClient(transport=httpx.MockTransport(dict_handler)) as client:
        rr = HttpReranker(base_url="http://r:8082/", client=client)
        scores = await rr.score_pairs("q", ["a", "b"])
        assert scores == [-1.5, 2.5]

    def float_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[0.5, 1.5])

    async with httpx.AsyncClient(transport=httpx.MockTransport(float_handler)) as client:
        rr = HttpReranker(base_url="http://r:8082", client=client)
        assert await rr.score_pairs("q", ["a", "b"]) == [0.5, 1.5]


async def test_http_reranker_failures_raise_clean_error() -> None:
    bad_payloads = [
        [],
        [True, False],
        [{"index": 9, "score": 1}],
        [{"index": 0, "score": "not-a-number"}],
    ]
    for payload in bad_payloads:

        def handler(req: httpx.Request, body=payload) -> httpx.Response:
            return httpx.Response(200, json=body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            rr = HttpReranker(
                base_url="http://r:8082",
                client=client,
                breaker=RerankCircuitBreaker(failure_threshold=100),
            )
            with pytest.raises(RerankUnavailableError):
                await rr.score_pairs("q", ["a"])

    def err_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="password=supersecret")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as client:
        rr = HttpReranker(
            base_url="http://r:8082",
            client=client,
            breaker=RerankCircuitBreaker(failure_threshold=100),
        )
        with pytest.raises(RerankUnavailableError) as ei:
            await rr.score_pairs("q", ["a"])
        assert "supersecret" not in str(ei.value)


async def test_remote_embedding_batches_of_32_in_order() -> None:
    batches: list[list[str]] = []
    texts = [str(i) for i in range(70)]

    def handler(req: httpx.Request) -> httpx.Response:
        batch = json.loads(req.content.decode())["inputs"]
        batches.append(batch)
        rows = []
        for text in batch:
            row = [0.0] * 1024
            row[int(text)] = 2.0
            rows.append(row)
        return httpx.Response(200, json=rows)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await embed_texts_async(
            texts, _settings(embedding_base_url="http://m:8081"), client=client
        )
    assert [len(b) for b in batches] == [8, 8, 8, 8, 8, 8, 8, 8, 6]
    assert [text for batch in batches for text in batch] == texts
    assert [row.index(1.0) for row in out] == list(range(70))


@pytest.mark.parametrize(
    "bad_row",
    [
        None,
        [0.1] * 1023,
        [0.0] * 1024,
        [True] * 1024,
        ["0.5"] * 1024,
        [float("nan")] * 1024,
        [float("inf")] * 1024,
    ],
)
@pytest.mark.parametrize("entrypoint", ["ctr", "query"])
async def test_remote_embedding_rejects_bad_vector_without_partial_results(
    bad_row: object, entrypoint: str
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        inputs = json.loads(req.content.decode())["inputs"]
        if inputs[0] == "bad":
            return httpx.Response(200, json=[bad_row] * len(inputs))
        row = [0.0] * 1024
        row[0] = 3.0
        return httpx.Response(200, json=[row] * len(inputs))

    texts = ["ok"] * 32 + ["bad"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        if entrypoint == "ctr":
            with pytest.raises(DocumentParseError) as ei:
                await embed_texts_async(
                    texts, _settings(embedding_base_url="http://m:8081"), client=client
                )
            assert ei.value.code == "EMBEDDING_FAILED"
            assert "canary" not in ei.value.message
        else:
            emb = BgeM3Embedding(base_url="http://m:8081", client=client)
            with pytest.raises(EmbeddingUnavailableError) as ei:
                await emb.embed_texts(texts)
            assert "canary" not in str(ei.value)


async def test_embed_no_redirect_even_with_injected_follow_client() -> None:
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(307, headers={"Location": "http://evil.test/canary"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        emb = BgeM3Embedding(base_url="http://m:8081", client=client)
        with pytest.raises(EmbeddingUnavailableError) as err:
            await emb.embed_query("a")
        assert len(requests) == 1
        assert not client.is_closed
        assert "canary" not in "".join(traceback.format_exception(err.value))
