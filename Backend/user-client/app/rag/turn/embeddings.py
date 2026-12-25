"""兼容层：唯一实现已下沉 campusqa_shared.rag.embeddings（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.embeddings import (
    EMBEDDING_DIMENSION,
    BgeM3Embedding,
    EmbeddingUnavailableError,
    LocalHashEmbedding,
    hash_embed_text,
    tokenize_lexical,
)

__all__ = [
    "EMBEDDING_DIMENSION",
    "EmbeddingUnavailableError",
    "tokenize_lexical",
    "hash_embed_text",
    "LocalHashEmbedding",
    "BgeM3Embedding",
]
