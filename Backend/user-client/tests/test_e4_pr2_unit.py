"""E4 PR-2 pure adapter tests: no ONNX, network, production model, or DB."""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from campusqa_shared.rag.colbert import ColbertLinearWeights
from campusqa_shared.rag.e4_client import E4Client, E4UnavailableError
from deploy.model_services.embed_colbert_extension import (
    PRECOMPUTE_SPEC,
    VECTOR_ENCODING,
    ColbertEmbedder,
    make_payload,
)


class _Tokenizer:
    def encode_batch(self, texts: list[str]):
        return [SimpleNamespace(ids=[101, 11, 102], attention_mask=[1, 1, 1]) for _ in texts]


class _Session:
    def __init__(self, hidden: np.ndarray) -> None:
        self.hidden = hidden

    def get_inputs(self):
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def get_outputs(self):
        return [SimpleNamespace(shape=["batch", "sequence", 1024])]

    def run(self, _names, feeds):
        assert feeds["input_ids"].shape[0] == self.hidden.shape[0]
        return [self.hidden]


def _embedder() -> ColbertEmbedder:
    weights = ColbertLinearWeights(
        weight=np.eye(1024, dtype=np.float32),
        bias=np.zeros(1024, dtype=np.float32),
        weight_sha256="a" * 64,
    )
    hidden = np.zeros((2, 3, 1024), dtype=np.float32)
    hidden[:, 1, 0] = 1.0
    hidden[:, 2, 1] = 1.0
    return ColbertEmbedder(
        session=_Session(hidden),
        tokenizer=_Tokenizer(),
        weights=weights,
        model_id="BAAI/bge-m3",
        weight_sha256_value="a" * 64,
    )


def test_embed_colbert_batch1_payload_is_compact_and_reversible() -> None:
    embedder = _embedder()
    payload = make_payload(embedder, ["a", "b"])
    assert payload["precomputeSpec"] == PRECOMPUTE_SPEC
    assert payload["encoding"] == VECTOR_ENCODING
    assert len(payload["items"]) == 2
    item = payload["items"][0]
    assert item["shape"] == [2, 1024]
    assert item["tokenCount"] == 2
    raw = base64.b64decode(item["vectors"])
    assert len(raw) == 2 * 1024 * 2
    decoded = np.frombuffer(raw, dtype="<f2").reshape(2, 1024).astype(np.float32)
    assert decoded[0, 0] == pytest.approx(1.0)
    assert decoded[1, 1] == pytest.approx(1.0)


def test_e4_client_rejects_bad_shape_without_network() -> None:
    async def run() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "vectors": "x",
                            "shape": [2, 128],
                            "weightSha256": "a",
                            "precomputeSpec": PRECOMPUTE_SPEC,
                        }
                    ]
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            e4 = E4Client(base_url="http://127.0.0.1:8081", client=client)
            with pytest.raises(E4UnavailableError, match="bad_shape_or_metadata"):
                await e4.embed_colbert(["q"])
        finally:
            await client.aclose()

    asyncio.run(run())


def test_e4_client_rejects_count_mismatch() -> None:
    async def run() -> None:
        async def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": []})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            e4 = E4Client(base_url="http://127.0.0.1:8081", client=client)
            with pytest.raises(E4UnavailableError, match="count_mismatch"):
                await e4.embed_colbert(["q"])
        finally:
            await client.aclose()

    asyncio.run(run())
