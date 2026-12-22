"""RAG 各阶段入口。每个函数均为显式 TODO，还不是可工作的实现。

预期顺序（见 05 RAG 实现方案）：
prepare_query → retrieve → rerank → build_context → generate → verify → evaluate。
数据库模型、提示词文件、检索查询与 SSE 事件映射仍待实现。
在这些阶段接通并通过测试前，接口不得报告成功。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from app.rag.contracts import RagTurnInput, StageTrace


async def prepare_query(turn: RagTurnInput, trace: StageTrace) -> Any:
    "TODO：加载会话历史，解析 asOf 与主题，应用安全规则与查询改写规则。"

    raise NotImplementedError("TODO(prepare_query): see API-010 and RAG 5.7")


async def retrieve(query: Any, trace: StageTrace) -> Any:
    "TODO：向量召回 Top 50 与 PostgreSQL 全文召回 Top 50 并行；保留两路分数与名次。"

    raise NotImplementedError("TODO(retrieve): must filter disabled documents and stale versions")


async def rerank(query: Any, candidates: Any, trace: StageTrace) -> Any:
    "TODO：用 RRF（k=60）融合取前 20；启用重排时应用阈值与最终 topK。"

    raise NotImplementedError("TODO(rerank): rerankThreshold default 0.35; never invent evidence")


async def build_context(query: Any, evidence: Any, trace: StageTrace) -> Any:
    "TODO：仅基于证据组装有界上下文，并附带标题、页码与来源元数据。"

    raise NotImplementedError("TODO(build_context): keep context and citation identity aligned")


async def generate(context: Any, trace: StageTrace) -> AsyncIterator[str]:
    "TODO：调用配置的 LLM 路由，输出经校验的句子增量并处理取消。"

    raise NotImplementedError("TODO(generate): OpenAI-compatible DeepSeek streaming adapter")
    yield  # pragma: no cover - 为符合协议，使该函数成为异步生成器


async def verify(answer: Any, context: Any, trace: StageTrace) -> Any:
    "TODO：校验引用及逐句支撑，拒绝无依据断言，并发出最终结果状态。"

    raise NotImplementedError("TODO(verify): cover no-evidence refusal and conflict handling")


async def evaluate(turn: Any, trace: StageTrace) -> None:
    "TODO：记录质量、用量、耗时与离线评估标签，且不得阻塞流式输出。"

    raise NotImplementedError("TODO(evaluate): online metrics and offline gold-set evaluation")
