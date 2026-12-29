"""推理服务 URL 出站校验、白名单与端口工厂纯单测（无库无网络，0 skipped）。"""

from __future__ import annotations

import pytest
from campusqa_shared.rag.embeddings import BgeM3Embedding, LocalHashEmbedding
from campusqa_shared.rag.model_ports import (
    build_embedding_port,
    build_rerank_port,
    configured_embedding_model_id,
    parse_insecure_hosts,
    validate_model_service_base_url,
)
from campusqa_shared.rag.rerank import HttpReranker, UnavailableReranker
from pydantic import ValidationError

from app.core.config import Settings

SECRET = "s" * 40


def _settings(**kw) -> Settings:
    base = {"jwt_secret": SECRET, "database_url": "", "_env_file": None}
    base.update(kw)
    return Settings(**base)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8081",
        "http://localhost:8081/",
        "https://model.example.edu:8443",
        "http://[::1]:8081",
    ],
)
def test_loopback_http_and_non_loopback_https_allowed(url: str) -> None:
    assert validate_model_service_base_url(url) == url.rstrip("/")


def test_non_loopback_http_requires_exact_whitelist_no_wildcard() -> None:
    with pytest.raises(ValueError):
        validate_model_service_base_url("http://129.204.148.252:8081")
    with pytest.raises(ValueError):
        validate_model_service_base_url(
            "http://129.204.148.252:8081", "129.204.148.253,10.0.0.1"
        )
    ok = validate_model_service_base_url(
        "http://129.204.148.252:8081", "10.0.0.1, 129.204.148.252 "
    )
    assert ok == "http://129.204.148.252:8081"
    with pytest.raises(ValueError, match=r"\*"):
        parse_insecure_hosts("*.example.edu")
    with pytest.raises(ValueError):
        parse_insecure_hosts("127.0.0.1:8081")


@pytest.mark.parametrize(
    ("bad_url", "secret_token"),
    [
        ("http://user:canary-secret@127.0.0.1:8081", "canary-secret"),
        ("http://127.0.0.1:8081/embed?api_key=canary-secret", "canary-secret"),
        ("http://127.0.0.1:8081/embed#canary-secret", "canary-secret"),
        ("ftp://127.0.0.1:8081", "ftp"),
        ("http://other.test:8081/embed?canary-secret=1", "canary-secret"),
    ],
)
def test_url_rejects_credentials_query_fragment_and_never_leaks_secret(
    bad_url: str, secret_token: str
) -> None:
    with pytest.raises(ValueError) as ei:
        validate_model_service_base_url(bad_url, "other.test")
    assert secret_token not in str(ei.value)


def test_settings_fail_fast_on_bad_urls_and_secret_masking() -> None:
    with pytest.raises(ValidationError) as ei:
        _settings(embedding_base_url="http://canary-secret-host.example:8081")
    assert "canary-secret-host" not in str(ei.value)
    with pytest.raises(ValidationError):
        _settings(model_service_insecure_hosts="*")

    s = _settings(
        embedding_base_url="http://129.204.148.252:8081",
        reranker_base_url="http://129.204.148.252:8082",
        model_service_insecure_hosts="129.204.148.252",
        model_service_api_key="sk-canary-model-key-40chars-padding!!",
    )
    assert s.model_service_api_key.get_secret_value().startswith("sk-canary")
    assert "sk-canary" not in repr(s) and "sk-canary" not in str(s)
    emb = build_embedding_port(s)
    rr = build_rerank_port(s)
    assert isinstance(emb, BgeM3Embedding) and emb.model_id == "BAAI/bge-m3"
    assert isinstance(rr, HttpReranker)
    assert configured_embedding_model_id(s) == "BAAI/bge-m3"

    local_s = _settings()
    assert isinstance(build_embedding_port(local_s), LocalHashEmbedding)
    assert isinstance(build_rerank_port(local_s), UnavailableReranker)
    assert configured_embedding_model_id(local_s) == "local-hash-v1"


def test_build_rerank_port_timeout_fallback_and_override() -> None:
    s_default = _settings(
        reranker_base_url="http://127.0.0.1:8082", model_service_timeout_seconds=17.0
    )
    rr_default = build_rerank_port(s_default)
    assert isinstance(rr_default, HttpReranker)
    assert rr_default.timeout_seconds == 17.0

    s_override = _settings(
        reranker_base_url="http://127.0.0.1:8082",
        model_service_timeout_seconds=20.0,
        rerank_timeout_seconds=9.0,
        rerank_micro_batch_size=4,
        rerank_max_concurrency=2,
        rerank_max_passage_chars=300,
    )
    rr_override = build_rerank_port(s_override)
    assert isinstance(rr_override, HttpReranker)
    assert rr_override.timeout_seconds == 9.0
    assert (
        rr_override.micro_batch_size == 4
        and rr_override.max_concurrency == 2
        and rr_override.max_passage_chars == 300
    )
