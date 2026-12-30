"""E4 PR-2 pure adapter tests: no ONNX, network, production model, or DB."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from campusqa_shared.rag.colbert import ColbertLinearWeights
from campusqa_shared.rag.e4_client import E4Client, E4UnavailableError

_EXTENSION_PATH = (
    Path(__file__).resolve().parents[3]
    / "deploy"
    / "model_services"
    / "embed_colbert_extension.py"
)
_EXTENSION_SPEC = importlib.util.spec_from_file_location("embed_colbert_extension", _EXTENSION_PATH)
assert _EXTENSION_SPEC is not None and _EXTENSION_SPEC.loader is not None
_EXTENSION = importlib.util.module_from_spec(_EXTENSION_SPEC)
sys.modules["embed_colbert_extension"] = _EXTENSION
_EXTENSION_SPEC.loader.exec_module(_EXTENSION)
PRECOMPUTE_SPEC = _EXTENSION.PRECOMPUTE_SPEC
VECTOR_ENCODING = _EXTENSION.VECTOR_ENCODING
ColbertEmbedder = _EXTENSION.ColbertEmbedder
make_payload = _EXTENSION.make_payload


class _Tokenizer:
    def encode_batch(self, texts: list[str]):
        return [
            SimpleNamespace(
                ids=[101, *([11] * max(1, len(text))), 102],
                attention_mask=[1] * (len(text) + 2),
            )
            for text in texts
        ]


class _Session:
    def __init__(self, hidden: np.ndarray) -> None:
        self.hidden = hidden

    def get_inputs(self):
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def get_outputs(self):
        return [SimpleNamespace(shape=["batch", "sequence", 1024])]

    def run(self, _names, feeds):
        seq = feeds["input_ids"].shape[1]
        hidden = np.zeros((1, seq, 1024), dtype=np.float32)
        hidden[:, 1, 0] = 1.0
        hidden[:, -1, 1] = 1.0
        return [hidden]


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


def test_embed_colbert_handles_variable_token_lengths_without_cross_padding() -> None:
    payload = make_payload(_embedder(), ["x", "a much longer text"])
    assert [item["shape"][0] for item in payload["items"]] == [2, 19]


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
                            "tokenCount": 2,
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
