"""生产 ChatAskService 按 Settings 注入真实嵌入/重排端口纯单测（0 skipped）。"""

from __future__ import annotations

import secrets

from campusqa_shared.rag.embeddings import BgeM3Embedding, LocalHashEmbedding
from campusqa_shared.rag.rerank import HttpReranker, UnavailableReranker
from fastapi import FastAPI
from starlette.requests import Request

from app.core.config import Settings
from app.modules.chat.ask_service import get_chat_ask_service

SECRET = secrets.token_hex(32)


def _req(app: FastAPI) -> Request:
    scope = {
        "type": "http",
        "app": app,
        "headers": [],
        "method": "GET",
        "path": "/",
        "query_string": b"",
    }
    return Request(scope)


def test_get_chat_ask_service_default_fallback_ports() -> None:
    s = Settings(jwt_secret=SECRET, database_url="", embedding_base_url="", reranker_base_url="")
    app = FastAPI()
    svc = get_chat_ask_service(_req(app), s)
    assert isinstance(svc._embedder, LocalHashEmbedding)
    assert isinstance(svc._reranker, UnavailableReranker)


def test_get_chat_ask_service_real_ports_when_configured() -> None:
    s = Settings(
        jwt_secret=SECRET,
        database_url="",
        embedding_base_url="http://129.204.148.252:8081",
        reranker_base_url="http://129.204.148.252:8082",
        model_service_api_key="optional-token",
    )
    app = FastAPI()
    svc = get_chat_ask_service(_req(app), s)
    assert isinstance(svc._embedder, BgeM3Embedding)
    assert svc._embedder.model_id == "BAAI/bge-m3"
    assert isinstance(svc._reranker, HttpReranker)
