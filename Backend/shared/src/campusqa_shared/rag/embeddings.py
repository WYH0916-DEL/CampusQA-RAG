"""查询嵌入端口：local-hash-v1 同空间实现与 BGE-M3 HTTP 端口骨架。"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections.abc import Sequence

import httpx

EMBEDDING_DIMENSION = 1024
EMBEDDING_BATCH_SIZE = 32


class EmbeddingUnavailableError(RuntimeError):
    """嵌入模型服务未配置或调用失败；reason_kind/http_status 仅作安全内部分类。"""

    def __init__(
        self,
        message: str,
        *,
        reason_kind: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_kind = reason_kind
        self.http_status = http_status


def plan_embedding_batches(
    texts: Sequence[str], *, max_items: int, max_chars: int | None = None
) -> list[list[str]]:
    """顺序贪心切批：当前批非空且达条数/字符预算才切；单条超 max_chars 自成一批，不截断不死循环。"""

    limit_items = int(max_items)
    if limit_items < 1:
        raise ValueError("max_items must be >= 1")
    limit_chars = None if max_chars is None else int(max_chars)
    batches: list[list[str]] = []
    current: list[str] = []
    current_chars = 0
    for item in texts:
        size = len(item)
        if current and (
            len(current) >= limit_items
            or (limit_chars is not None and current_chars + size > limit_chars)
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(item)
        current_chars += size
    if current:
        batches.append(current)
    return batches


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


_PHRASE_TOKEN_SAFE_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{1,20}$")


def build_phrase_tsquery(tokens: Sequence[str], max_tokens: int = 64) -> str:
    """有序安全词元转 tsquery：1 词元不变、2 词元用 `<->` 绑相邻短语、≥3 词元保 OR 召回。"""

    safe: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if not isinstance(tok, str) or not _PHRASE_TOKEN_SAFE_RE.fullmatch(tok):
            continue
        if tok in seen:
            continue
        seen.add(tok)
        safe.append(tok)
        if len(safe) >= max(1, int(max_tokens)):
            break
    if not safe:
        return ""
    if len(safe) == 1:
        return f"'{safe[0]}'"
    if len(safe) == 2:
        return f"('{safe[0]}' <-> '{safe[1]}')"
    return " | ".join(f"'{t}'" for t in safe)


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


def _normalize_vector(row: object) -> list[float]:
    """按基线 5.3 校验 1024 维有限数值并做 L2 归一化，拒绝零向量。"""
    if not isinstance(row, list) or len(row) != EMBEDDING_DIMENSION:
        raise EmbeddingUnavailableError("BGE-M3 推理返回向量维度异常", reason_kind="bad_payload")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in row):
        raise EmbeddingUnavailableError("BGE-M3 推理返回非数值向量", reason_kind="bad_payload")
    try:
        values = [float(v) for v in row]
    except (TypeError, ValueError, OverflowError):
        raise EmbeddingUnavailableError("BGE-M3 推理返回非数值向量", reason_kind="bad_payload") from None
    if not all(math.isfinite(v) for v in values):
        raise EmbeddingUnavailableError("BGE-M3 推理返回非有限数值", reason_kind="bad_payload")
    scale = max(abs(v) for v in values)
    if scale == 0.0:
        raise EmbeddingUnavailableError("BGE-M3 推理返回零向量", reason_kind="bad_payload")
    scaled = [v / scale for v in values]
    norm = math.hypot(*scaled)
    if not math.isfinite(norm) or norm <= 0.0:
        raise EmbeddingUnavailableError("BGE-M3 推理返回无效范数", reason_kind="bad_payload")
    return [v / norm for v in scaled]


class BgeM3Embedding:
    """BGE-M3 推理服务 HTTP 适配器：分批请求 TEI `/embed`、统一 L2 归一化，不混空间。"""

    def __init__(
        self,
        *,
        model_id: str = "BAAI/bge-m3",
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.model_id = model_id
        self._base_url = (base_url or "").strip().rstrip("/")
        self._client = client
        self._api_key = (api_key or "").strip()
        self._timeout = float(timeout_seconds)

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_texts([text], timeout_seconds=self._timeout)
        return vectors[0]

    async def embed_texts(
        self,
        texts: list[str],
        *,
        timeout_seconds: float | None = None,
        batch_max_items: int = EMBEDDING_BATCH_SIZE,
        batch_max_chars: int | None = None,
    ) -> list[list[float]]:
        """按批大小/字符预算请求 TEI `/embed` 并逐条校验归一化；任一批失败则不返回半截结果。"""

        if not texts:
            return []
        if not self._base_url:
            raise EmbeddingUnavailableError(
                "未配置 BGE-M3 推理服务地址", reason_kind="connect_error"
            )
        effective_timeout = (
            self._timeout if timeout_seconds is None else float(timeout_seconds)
        )
        batches = plan_embedding_batches(
            texts, max_items=batch_max_items, max_chars=batch_max_chars
        )
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=effective_timeout, follow_redirects=False, trust_env=False
        )
        out: list[list[float]] = []
        try:
            for batch in batches:
                response = await asyncio.wait_for(
                    client.post(
                        f"{self._base_url}/embed",
                        json={"inputs": list(batch)},
                        headers=headers,
                        follow_redirects=False,
                        timeout=effective_timeout,
                    ),
                    timeout=effective_timeout,
                )
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, list) or len(data) != len(batch):
                    raise EmbeddingUnavailableError(
                        "BGE-M3 推理返回向量数量与请求不一致", reason_kind="bad_payload"
                    )
                out.extend(_normalize_vector(row) for row in data)
            return out
        except EmbeddingUnavailableError:
            raise
        except (TimeoutError, httpx.TimeoutException):
            raise EmbeddingUnavailableError(
                "BGE-M3 推理服务调用超时", reason_kind="timeout"
            ) from None
        except httpx.HTTPStatusError as exc:
            raise EmbeddingUnavailableError(
                "BGE-M3 推理服务返回错误状态",
                reason_kind="http_status",
                http_status=int(exc.response.status_code),
            ) from None
        except (httpx.TransportError, httpx.InvalidURL):
            raise EmbeddingUnavailableError(
                "BGE-M3 推理服务连接失败", reason_kind="connect_error"
            ) from None
        except httpx.HTTPError:
            raise EmbeddingUnavailableError(
                "BGE-M3 推理服务调用失败", reason_kind="connect_error"
            ) from None
        except (ValueError, TypeError, OverflowError):
            raise EmbeddingUnavailableError(
                "BGE-M3 推理响应数据异常", reason_kind="bad_payload"
            ) from None
        finally:
            if owns_client:
                try:
                    await client.aclose()
                except Exception:  # noqa: BLE001
                    pass
