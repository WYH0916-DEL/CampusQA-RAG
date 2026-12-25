"""兼容层：唯一实现已下沉 campusqa_shared.rag.retrieve（Q1 共享内核）。"""

from __future__ import annotations

from campusqa_shared.rag.retrieve import (
    FULLTEXT_TOP_K,
    RRF_K,
    RRF_LIMIT,
    VECTOR_TOP_K,
    AsyncSession,
    EvidenceCandidate,
    fulltext_search,
    fulltext_search_sa,
    rrf_fuse,
    sql_to_asyncpg,
    text,
    tokenize_lexical,
    tokenize_query,
    vector_search,
    vector_search_sa,
)

__all__ = [
    "text",
    "AsyncSession",
    "EvidenceCandidate",
    "tokenize_lexical",
    "VECTOR_TOP_K",
    "FULLTEXT_TOP_K",
    "RRF_K",
    "RRF_LIMIT",
    "sql_to_asyncpg",
    "vector_search",
    "fulltext_search",
    "vector_search_sa",
    "fulltext_search_sa",
    "tokenize_query",
    "rrf_fuse",
]
