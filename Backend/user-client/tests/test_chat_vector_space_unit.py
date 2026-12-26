"""用户端向量空间解析、指针读取 SQL 与推理 URL 白名单纯单测（0 skipped）。"""

from __future__ import annotations

import pytest
from campusqa_shared.rag.embeddings import BgeM3Embedding, LocalHashEmbedding
from campusqa_shared.rag.model_ports import build_embedder_resolver
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.chat.ask_repository import load_active_embedding_model_id

SECRET = "u" * 40


def _settings(**kw) -> Settings:
    base = {"jwt_secret": SECRET, "database_url": "", "_env_file": None}
    base.update(kw)
    return Settings(**base)


def test_user_settings_model_service_whitelist_validation() -> None:
    with pytest.raises(ValidationError):
        _settings(reranker_base_url="http://10.1.2.3:8082")
    ok = _settings(
        reranker_base_url="http://10.1.2.3:8082",
        model_service_insecure_hosts="10.1.2.3",
    )
    assert ok.reranker_base_url == "http://10.1.2.3:8082"
    with pytest.raises(ValidationError):
        _settings(model_service_insecure_hosts="10.1.2.*")


def test_build_embedder_resolver_maps_db_model_id_without_cross_space() -> None:
    bge = BgeM3Embedding(model_id="BAAI/bge-m3", base_url="http://m.test:8081")
    resolver = build_embedder_resolver(_settings(), bge_embedder=bge)
    local = resolver("local-hash-v1")
    assert isinstance(local, LocalHashEmbedding) and local.model_id == "local-hash-v1"
    chosen = resolver("BAAI/bge-m3")
    assert chosen is bge and chosen.model_id == "BAAI/bge-m3"
    assert resolver("unknown-model-id") is None

    empty_resolver = build_embedder_resolver(_settings(), bge_embedder=None)
    assert isinstance(empty_resolver("local-hash-v1"), LocalHashEmbedding)
    assert empty_resolver("BAAI/bge-m3") is None


async def test_load_active_embedding_model_id_uses_fetchval_and_fallback() -> None:
    class _Conn:
        def __init__(self, value) -> None:
            self.value = value
            self.sql = ""

        async def fetchval(self, sql: str):
            self.sql = sql
            return self.value

    c1 = _Conn("BAAI/bge-m3")
    assert await load_active_embedding_model_id(c1) == "BAAI/bge-m3"
    assert "to_regclass('public.embedding_space_state')" in c1.sql
    c2 = _Conn(None)
    assert await load_active_embedding_model_id(c2) == "local-hash-v1"
