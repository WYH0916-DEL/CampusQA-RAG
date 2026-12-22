"A07 规范 RAG 配置（仅七项键，整体作为一个对象校验）。"

from __future__ import annotations

from pydantic import ConfigDict, Field

from app.schemas.common import Schema


class RagConfig(Schema):
    "GET/PUT /admin/rag-configs 唯一接受的七个配置键。"

    model_config = ConfigDict(extra="forbid", populate_by_name=True, strict=True)

    top_k: int = Field(default=5, alias="topK", ge=1, le=20)
    similarity_threshold: float = Field(default=0.45, alias="similarityThreshold", ge=0, le=1)
    rerank_threshold: float = Field(default=0.35, alias="rerankThreshold", ge=0, le=1)
    rerank_enabled: bool = Field(default=True, alias="rerankEnabled")
    faq_hit_threshold: float = Field(default=0.92, alias="faqHitThreshold", ge=0, le=1)
    context_turns: int = Field(default=5, alias="contextTurns", ge=0, le=10)
    temperature: float = Field(default=0.2, alias="temperature", ge=0, le=2)


RAG_CONFIG_KEYS: tuple[str, ...] = (
    "topK",
    "similarityThreshold",
    "rerankThreshold",
    "rerankEnabled",
    "faqHitThreshold",
    "contextTurns",
    "temperature",
)
