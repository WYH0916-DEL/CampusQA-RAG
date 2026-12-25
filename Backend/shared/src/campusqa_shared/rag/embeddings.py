"""查询嵌入端口：local-hash-v1 同空间实现与 BGE-M3 HTTP 端口骨架。"""

from __future__ import annotations

import hashlib
import math
import re

import httpx

EMBEDDING_DIMENSION = 1024


class EmbeddingUnavailableError(RuntimeError):
    """嵌入模型服务未配置或调用失败。"""


def tokenize_lexical(text: str) -> list[str]:
    """与 G2-C search_text 相同的分词规则：中文二元 bigram + ASCII 词元。

    算法口径与 ctr-client 的 search_tokens 保持一致，在 user-client 侧独立实现，
    不跨服务 import 私有模块。
    """

    features: list[str] = []
    for token in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", text.lower()):
        if ord(token[0]) < 128:
            features.append(token)
        elif len(token) == 1:
            features.append(token)
        else:
            features.extend(token[i : i + 2] for i in range(len(token) - 1))
    return features


def hash_embed_text(text: str) -> list[float]:
    """生成 1024 维 L2 归一化确定性哈希向量（对应库内 embedding_model='local-hash-v1'）。"""

    vector = [0.0] * EMBEDDING_DIMENSION
    features = tokenize_lexical(text) or [text.lower()]
    for feature in features:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSION
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + (digest[5] / 255.0))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]


class LocalHashEmbedding:
    """与 G2-C 现有块向量同空间的确定性嵌入端口（非 BGE-M3，trace 如实标注）。"""

    model_id = "local-hash-v1"

    async def embed_query(self, text: str) -> list[float]:
        return hash_embed_text(text)


class BgeM3Embedding:
    """BGE-M3 推理服务 HTTP 适配骨架：未配置推理服务地址时明确不可用，不混空间。"""

    def __init__(
        self,
        *,
        model_id: str = "BAAI/bge-m3",
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_id = model_id
        self._base_url = (base_url or "").strip().rstrip("/")
        self._client = client

    async def embed_query(self, text: str) -> list[float]:
        if not self._base_url:
            raise EmbeddingUnavailableError("未配置 BGE-M3 推理服务地址")
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=10.0, follow_redirects=False)
        try:
            response = await client.post(f"{self._base_url}/embed", json={"inputs": [text]})
            response.raise_for_status()
            data = response.json()
            vector = data[0] if isinstance(data, list) and data else None
            if not isinstance(vector, list) or len(vector) != EMBEDDING_DIMENSION:
                raise EmbeddingUnavailableError("BGE-M3 推理返回向量维度异常")
            return [float(v) for v in vector]
        except (httpx.HTTPError, ValueError) as exc:
            raise EmbeddingUnavailableError("BGE-M3 推理服务调用失败") from exc
        finally:
            if owns_client:
                await client.aclose()
