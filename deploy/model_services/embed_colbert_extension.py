"""E4 PR-2 可审计的 8081 ColBERT 扩展核心。

本模块只提供服务端扩展所需的纯 Python/NumPy 适配层。它不启动线上进程，
不修改生产模型机。调用方把已有 BGE-M3 ONNX session/tokenizer 注入
`ColbertEmbedder`，并用 `make_payload` 返回紧凑 fp16 base64 多向量。
预编码规范固定为 `e4-pre-batch1-v1`，生产块必须逐块调用，禁止跨块动态 padding。
"""

from __future__ import annotations

import base64
import hashlib
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from campusqa_shared.rag.colbert import ColbertLinearWeights, extract_token_multi_vec

PRECOMPUTE_SPEC = "e4-pre-batch1-v1"
VECTOR_ENCODING = "float16-le-base64"


@dataclass(frozen=True, slots=True)
class ColbertVectorPayload:
    vectors: str
    shape: tuple[int, int]
    token_count: int
    model_id: str
    weight_sha256: str
    precompute_spec: str = PRECOMPUTE_SPEC
    encoding: str = VECTOR_ENCODING

    def as_dict(self) -> dict[str, Any]:
        return {
            "vectors": self.vectors,
            "shape": list(self.shape),
            "tokenCount": self.token_count,
            "modelId": self.model_id,
            "weightSha256": self.weight_sha256,
            "precomputeSpec": self.precompute_spec,
            "encoding": self.encoding,
        }


def encode_fp16_base64(vectors: np.ndarray) -> str:
    """Encode a token×1024 float matrix as little-endian fp16 base64."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[1] != 1024:
        raise ValueError(f"vectors must have shape (tokens, 1024), got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("vectors must contain only finite values")
    return base64.b64encode(arr.astype("<f2", copy=False).tobytes()).decode("ascii")


def weight_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class ColbertEmbedder:
    """Reuse an existing ONNX session and tokenizer for serialized token vectors."""

    def __init__(
        self,
        *,
        session: Any,
        tokenizer: Any,
        weights: ColbertLinearWeights,
        model_id: str,
        weight_sha256_value: str,
        lock: threading.Lock | None = None,
    ) -> None:
        self.session = session
        self.tokenizer = tokenizer
        self.weights = weights
        self.model_id = model_id
        self.weight_sha256 = weight_sha256_value
        self.lock = lock or threading.Lock()
        self.output_index = self._select_hidden_output_index()

    def _select_hidden_output_index(self) -> int:
        outputs = list(self.session.get_outputs())
        for index, output in enumerate(outputs):
            shape = output.shape
            if len(shape) == 3 and shape[-1] == 1024:
                return index
        raise ValueError("ONNX session has no last_hidden_state output with dimension 1024")

    def encode(self, texts: Sequence[str]) -> list[ColbertVectorPayload]:
        if not texts:
            return []
        # Lock covers tokenizer + ONNX forward because the existing 8081 session is shared.
        with self.lock:
            input_names = {item.name for item in self.session.get_inputs()}
            vectors = []
            # E4-PRE-01: encode each text independently. Never stack variable
            # sequence lengths or add cross-text dynamic padding.
            for text in texts:
                encoded = self.tokenizer.encode_batch([str(text)])
                item = encoded[0]
                ids = np.asarray([item.ids], dtype=np.int64)
                mask = np.asarray([item.attention_mask], dtype=np.int64)
                feeds = {"input_ids": ids, "attention_mask": mask}
                feeds = {key: value for key, value in feeds.items() if key in input_names}
                outputs = self.session.run(None, feeds)
                hidden = np.asarray(outputs[self.output_index], dtype=np.float32)
                vectors.append(
                    extract_token_multi_vec(
                        hidden[0], item.ids, item.attention_mask, self.weights
                    )
                )
        return [
            ColbertVectorPayload(
                vectors=encode_fp16_base64(vector),
                shape=(int(vector.shape[0]), int(vector.shape[1])),
                token_count=int(vector.shape[0]),
                model_id=self.model_id,
                weight_sha256=self.weight_sha256,
            )
            for vector in vectors
        ]


def make_payload(embedder: ColbertEmbedder, texts: Sequence[str]) -> dict[str, Any]:
    """Build the JSON body for a future `/embed_colbert` route."""
    return {
        "items": [payload.as_dict() for payload in embedder.encode(texts)],
        "modelId": embedder.model_id,
        "weightSha256": embedder.weight_sha256,
        "precomputeSpec": PRECOMPUTE_SPEC,
        "encoding": VECTOR_ENCODING,
    }
