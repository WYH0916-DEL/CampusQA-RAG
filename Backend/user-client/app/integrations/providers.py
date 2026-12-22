"模型提供商端口定义；具体适配器有意保持 TODO 状态。"

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Protocol


class LlmProvider(Protocol):
    "TODO：为主路由与备用路由实现兼容 OpenAI 的聊天补全流式适配器。"

    def stream(
        self, *, messages: Sequence[dict[str, str]], model: str, temperature: float
    ) -> AsyncIterator[str]: ...


class EmbeddingProvider(Protocol):
    "TODO：实现 BGE-M3 适配器；存入前校验并归一化 1024 维向量。"

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class RerankerProvider(Protocol):
    "TODO：实现 bge-reranker-v2-m3 适配器，返回查询与段落对的相关性分数。"

    async def score(self, query: str, passages: Sequence[str]) -> list[float]: ...
