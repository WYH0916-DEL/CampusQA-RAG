"""E4 PR-2 HTTP client contract (query multi-vector endpoint only).

The client is intentionally independent from the existing BGE reranker breaker. It
normalizes transport/payload failures for PR-4's atomic bge fallback and never reads
ambient HTTP proxy/redirect settings.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from typing import Any

import httpx

from campusqa_shared.rag.colbert import decode_fp16_vectors
from campusqa_shared.rag.model_ports import validate_model_service_base_url


class E4UnavailableError(RuntimeError):
    """E4 endpoint unavailable, timed out, or returned an invalid payload."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class E4Client:
    """Minimal async client for the future `/embed_colbert` endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 20.0,
        client: httpx.AsyncClient | None = None,
        api_key: str | None = None,
        max_concurrency: int = 1,
    ) -> None:
        self.base_url = validate_model_service_base_url(base_url, field_label="e4_base_url")
        if not self.base_url:
            raise ValueError("e4_base_url 未配置")
        if not math.isfinite(float(timeout_seconds)) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须为有限正数")
        if (
            isinstance(max_concurrency, bool)
            or not isinstance(max_concurrency, int)
            or max_concurrency < 1
        ):
            raise ValueError("max_concurrency 必须为正整数")
        self.timeout_seconds = float(timeout_seconds)
        self.client = client
        self.api_key = (api_key or "").strip()
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def embed_colbert(self, texts: Sequence[str]) -> list[dict[str, Any]]:
        if not texts:
            return []
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        owns_client = self.client is None
        client = self.client or httpx.AsyncClient(
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )
        try:
            async with self._semaphore:
                try:
                    response = await client.post(
                        f"{self.base_url}/embed_colbert",
                        json={"texts": [str(text) for text in texts]},
                        headers=headers,
                        follow_redirects=False,
                    )
                    response.raise_for_status()
                    data = response.json()
                except (
                    httpx.HTTPError,
                    httpx.InvalidURL,
                    TimeoutError,
                    OSError,
                    ValueError,
                ) as exc:
                    raise E4UnavailableError(type(exc).__name__) from None
        finally:
            if owns_client:
                await client.aclose()

        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise E4UnavailableError("bad_payload")
        items = data["items"]
        if len(items) != len(texts):
            raise E4UnavailableError("count_mismatch")
        for item in items:
            if not isinstance(item, dict):
                raise E4UnavailableError("bad_item")
            shape = item.get("shape")
            if (
                not isinstance(shape, list)
                or len(shape) != 2
                or not isinstance(shape[0], int)
                or not isinstance(shape[1], int)
                or shape[0] < 1
                or shape[1] != 1024
                or not isinstance(item.get("vectors"), str)
                or not isinstance(item.get("weightSha256"), str)
                or not isinstance(item.get("precomputeSpec"), str)
            ):
                raise E4UnavailableError("bad_shape_or_metadata")
            if item["precomputeSpec"] != "e4-pre-batch1-v1":
                raise E4UnavailableError("precompute_spec_mismatch")
            token_count = item.get("tokenCount")
            if token_count != shape[0]:
                raise E4UnavailableError("token_count_mismatch")
            try:
                decode_fp16_vectors(item["vectors"], token_count, dim=shape[1])
            except (TypeError, ValueError, OverflowError):
                raise E4UnavailableError("bad_vector_bytes") from None
        return items
