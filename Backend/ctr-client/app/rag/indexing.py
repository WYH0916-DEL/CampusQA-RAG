"文档处理骨架。以下各阶段均为 TODO，目前不产生副作用。"

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ParsedDocument:
    "TODO：替换为包含标题层级、页码与警告信息的类型化解析结果。"

    text: str
    pages: list[dict[str, Any]]


async def extract_text(file_path: Path, media_type: str) -> ParsedDocument:
    "TODO：提取文本及版式元数据；拒绝加密或不支持的文件。"

    raise NotImplementedError("TODO(extract_text): see RAG 5.1")


def split_into_chunks(text: str, *, heading_path: list[str] | None = None) -> list[Any]:
    "TODO：目标切片 500 个中文字符、重叠不超过 80，保留表格与标题上下文。"

    raise NotImplementedError(
        "TODO(split_into_chunks): see RAG 5.2; tokenizer limit still to confirm"
    )


async def embed_chunks(chunks: list[Any]) -> list[list[float]]:
    "TODO：调用 EmbeddingProvider（BGE-M3，1024 维），校验向量维度并归一化。"

    raise NotImplementedError("TODO(embed_chunks): see RAG 5.3")


async def replace_active_index(document_id: str, version_id: str) -> None:
    "TODO：原子启用解析后的切片与向量，绝不暴露半索引状态的版本。"

    raise NotImplementedError("TODO(replace_active_index): see RAG 5.4")


async def process_next_index_job() -> bool:
    "TODO：认领一个 PostgreSQL 任务租约，执行解析→切片→向量化→建索引，失败时重试或标记失败。"

    raise NotImplementedError("TODO(process_next_index_job): worker has no DB connection yet")
