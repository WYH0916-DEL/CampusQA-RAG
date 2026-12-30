"""#185 PR-1 嵌入查询/入库超时解耦、小批自适应与失败分类纯单测（无数据库，0 skipped）。"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from campusqa_shared.rag.config import RAG_CONFIG_KEYS
from campusqa_shared.rag.embeddings import (
    BgeM3Embedding,
    EmbeddingUnavailableError,
    plan_embedding_batches,
)
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.documents.parsing import DocumentParseError, embed_texts_async

SECRET_KEY = "s" * 40
CANARY = "canary-secret-should-never-leak"


def _settings(**kw) -> Settings:
    base = {
        "jwt_secret": SECRET_KEY,
        "database_url": "",
        "embedding_base_url": "http://m:8081",
        "reranker_base_url": "",
        "model_service_insecure_hosts": "m,model.test",
    }
    base.update(kw)
    return Settings(**base)


def _ok_vectors(inputs: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * 1023 for _ in inputs]


def test_plan_embedding_batches_long_and_oversize_exact() -> None:
    long_texts = ["字" * 420 for _ in range(30)]
    batches = plan_embedding_batches(long_texts, max_items=8, max_chars=1500)
    assert len(batches) == 10
    assert all(0 < len(b) <= 3 for b in batches)
    assert all(sum(len(t) for t in b) <= 1500 for b in batches)
    assert [t for b in batches for t in b] == long_texts

    oversize = "超" * 2000
    mixed = ["短句甲", oversize, "短句乙"]
    mixed_batches = plan_embedding_batches(mixed, max_items=8, max_chars=1500)
    assert mixed_batches == [["短句甲"], [oversize], ["短句乙"]]
    assert [t for b in mixed_batches for t in b] == mixed
    assert plan_embedding_batches([], max_items=8, max_chars=1500) == []
    with pytest.raises(ValueError):
        plan_embedding_batches(["a"], max_items=0, max_chars=100)


async def test_ingest_vs_query_timeout_extensions_on_injected_client() -> None:
    read_timeouts: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        read_timeouts.append(req.extensions["timeout"]["read"])
        n = len(json.loads(req.content.decode())["inputs"])
        return httpx.Response(200, json=_ok_vectors(["x"] * n))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        emb = BgeM3Embedding(
            base_url="http://m:8081", client=client, timeout_seconds=20.0
        )
        await emb.embed_query("在线问题")
        await embed_texts_async(
            ["入库块"],
            _settings(embedding_ingest_timeout_seconds=75.0),
            client=client,
        )
    assert read_timeouts == [20.0, 75.0]


async def test_direct_bge_embed_texts_default_batches_stay_32_32_6() -> None:
    sizes: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        batch = json.loads(req.content.decode())["inputs"]
        sizes.append(len(batch))
        return httpx.Response(200, json=_ok_vectors(batch))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        emb = BgeM3Embedding(base_url="http://m:8081", client=client)
        out = await emb.embed_texts([str(i) for i in range(70)])
    assert sizes == [32, 32, 6]
    assert len(out) == 70


async def test_ingest_batch_budget_applied_to_embed_texts_async() -> None:
    batches: list[list[str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        batch = json.loads(req.content.decode())["inputs"]
        batches.append(batch)
        return httpx.Response(200, json=_ok_vectors(batch))

    texts = ["文" * 420 for _ in range(30)]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await embed_texts_async(
            texts, _settings(), client=client
        )
    assert all(len(b) <= 3 for b in batches)
    assert [t for b in batches for t in b] == texts
    assert len(out) == 30


async def test_ingest_wall_clock_timeout_cancels_slow_batch(monkeypatch) -> None:
    cancelled: list[bool] = []

    async def slow_handler(req: httpx.Request) -> httpx.Response:
        try:
            await asyncio.sleep(0.3)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return httpx.Response(200, json=[[1.0] + [0.0] * 1023])

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(slow_handler)
    ) as client:
        with pytest.raises(DocumentParseError) as ei:
            await embed_texts_async(
                ["超时块"],
                _settings(embedding_ingest_timeout_seconds=0.05),
                client=client,
            )
    assert ei.value.code == "EMBEDDING_FAILED"
    assert "超时" in ei.value.message
    assert CANARY not in ei.value.message
    assert cancelled == [True]


async def test_second_batch_timeout_and_http_status_no_partial_no_leak(caplog) -> None:
    # 1) 第二批 ReadTimeout：零部分结果返回，message 与日志不含 canary
    calls = {"n": 0}

    def timeout_second(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=_ok_vectors(["a", "b"]))
        raise httpx.ReadTimeout(f"timeout {CANARY}", request=req)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(timeout_second)
    ) as client:
        with caplog.at_level(logging.WARNING):
            with pytest.raises(DocumentParseError) as ei:
                await embed_texts_async(
                    ["a", "b", "c", "d", "e"],
                    _settings(
                        embedding_ingest_batch_max_items=2,
                        embedding_ingest_timeout_seconds=10.0,
                    ),
                    client=client,
                )
    assert calls["n"] == 2
    assert ei.value.code == "EMBEDDING_FAILED"
    assert "超时" in ei.value.message
    assert CANARY not in ei.value.message and CANARY not in caplog.text

    # 2) 第二批 HTTP 503（body 含 canary）：http_status 分类且状态码为整数
    calls["n"] = 0

    def http503_second(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=_ok_vectors(["a", "b"]))
        return httpx.Response(503, text=f"upstream body {CANARY}")

    caplog.clear()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(http503_second)
    ) as client:
        with caplog.at_level(logging.WARNING):
            with pytest.raises(DocumentParseError) as ei2:
                await embed_texts_async(
                    ["a", "b", "c", "d", "e"],
                    _settings(embedding_ingest_batch_max_items=2),
                    client=client,
                )
    assert calls["n"] == 2
    assert ei2.value.code == "EMBEDDING_FAILED"
    assert "503" in ei2.value.message
    assert CANARY not in ei2.value.message and CANARY not in caplog.text


async def test_failure_reason_kind_mapping() -> None:
    def conn_error(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"dial {CANARY}", request=req)

    def bad_dim(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[[0.1] * 10])

    for handler, expected in ((conn_error, "连接"), (bad_dim, "异常")):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(DocumentParseError) as ei:
                await embed_texts_async(
                    ["x"], _settings(), client=client
                )
            assert ei.value.code == "EMBEDDING_FAILED"
            assert expected in ei.value.message
            assert CANARY not in ei.value.message

    # 直接调端口时 EmbeddingUnavailableError 携带 reason_kind 且向后兼容位置参数
    legacy = EmbeddingUnavailableError("旧文案")
    assert legacy.reason_kind is None
    with pytest.raises(EmbeddingUnavailableError) as ei3:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(conn_error)
        ) as client:
            await BgeM3Embedding(base_url="http://m:8081", client=client).embed_texts(["a"])
    assert ei3.value.reason_kind == "connect_error"


async def test_on_batch_done_callback_accumulates_and_propagates_loss() -> None:
    sent: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        batch = json.loads(req.content.decode())["inputs"]
        sent.append(len(batch))
        return httpx.Response(200, json=_ok_vectors(batch))

    done_calls: list[int] = []

    class _LostOwnership(RuntimeError):
        pass

    async def on_batch_done(cumulative: int) -> None:
        done_calls.append(cumulative)
        if cumulative == 4:
            raise _LostOwnership("lease lost")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(_LostOwnership):
            await embed_texts_async(
                [f"t{i}" for i in range(10)],
                _settings(embedding_ingest_batch_max_items=2),
                client=client,
                on_batch_done=on_batch_done,
            )
    assert sent == [2, 2]
    assert done_calls == [2, 4]


def test_ingest_settings_bounds_and_seven_keys_intact() -> None:
    s = _settings()
    assert s.embedding_ingest_batch_max_items == 8
    assert s.embedding_ingest_batch_max_chars == 1500
    assert s.embedding_ingest_timeout_seconds == 75.0
    for bad in (
        {"embedding_ingest_batch_max_items": 0},
        {"embedding_ingest_batch_max_items": 33},
        {"embedding_ingest_batch_max_chars": 63},
        {"embedding_ingest_timeout_seconds": 0},
        {"embedding_ingest_timeout_seconds": 301},
    ):
        with pytest.raises(ValidationError):
            _settings(**bad)
    assert len(RAG_CONFIG_KEYS) == 7
