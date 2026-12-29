"""用户端模型服务 Settings 字段与环境变量防回归纯单测（0 skipped）。"""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings

SECRET_KEY = "s" * 40
MODEL_ENV_KEYS = (
    "EMBEDDING_MODEL",
    "RERANKER_MODEL",
    "EMBEDDING_BASE_URL",
    "RERANKER_BASE_URL",
    "MODEL_SERVICE_API_KEY",
    "MODEL_SERVICE_TIMEOUT_SECONDS",
    "MODEL_SERVICE_INSECURE_HOSTS",
    "RERANK_TIMEOUT_SECONDS",
    "RERANK_CANDIDATE_LIMIT",
    "RERANK_MICRO_BATCH_SIZE",
    "RERANK_MAX_CONCURRENCY",
    "RERANK_MAX_PASSAGE_CHARS",
)


@pytest.fixture(autouse=True)
def clean_model_env(monkeypatch: pytest.MonkeyPatch):
    for key in MODEL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _settings(**kw) -> Settings:
    base = {"jwt_secret": SECRET_KEY, "database_url": "", "_env_file": None}
    base.update(kw)
    return Settings(**base)


def test_model_fields_defaults_and_unique_names() -> None:
    s = _settings()
    assert Settings.model_fields["embedding_model"].default == "BAAI/bge-m3"
    assert Settings.model_fields["reranker_model"].default == "BAAI/bge-reranker-v2-m3"
    assert s.embedding_model == "BAAI/bge-m3"
    assert s.reranker_model == "BAAI/bge-reranker-v2-m3"
    assert s.embedding_base_url == ""
    assert s.reranker_base_url == ""
    assert isinstance(s.model_service_api_key, SecretStr)
    assert s.model_service_api_key.get_secret_value() == ""
    assert s.model_service_timeout_seconds == 20.0
    assert s.rerank_timeout_seconds is None
    assert s.rerank_candidate_limit == 0
    assert s.rerank_micro_batch_size == 4
    assert s.rerank_max_concurrency == 2
    assert s.rerank_max_passage_chars == 300


def test_model_service_env_parsing_and_secret_masking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://embed.example:8081")
    monkeypatch.setenv("RERANKER_BASE_URL", "http://rerank.example:8082")
    monkeypatch.setenv("MODEL_SERVICE_INSECURE_HOSTS", "embed.example,rerank.example")
    monkeypatch.setenv("RERANKER_MODEL", "custom-reranker")
    monkeypatch.setenv("MODEL_SERVICE_API_KEY", "tok-secret-canary")
    monkeypatch.setenv("MODEL_SERVICE_TIMEOUT_SECONDS", "12.5")
    s = _settings()
    assert s.embedding_base_url == "http://embed.example:8081"
    assert s.reranker_base_url == "http://rerank.example:8082"
    assert s.reranker_model == "custom-reranker"
    assert s.model_service_api_key.get_secret_value() == "tok-secret-canary"
    assert s.model_service_timeout_seconds == 12.5
    for text in (repr(s), str(s), repr(s.model_service_api_key), str(s.model_service_api_key)):
        assert "tok-secret-canary" not in text


@pytest.mark.parametrize("seconds", ["0", "-1", "120.01"])
def test_model_service_timeout_bounds(monkeypatch: pytest.MonkeyPatch, seconds: str) -> None:
    monkeypatch.setenv("MODEL_SERVICE_TIMEOUT_SECONDS", seconds)
    with pytest.raises(ValidationError):
        _settings()


def test_rerank_timeout_pool_and_microbatch_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RERANK_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("RERANK_CANDIDATE_LIMIT", "10")
    monkeypatch.setenv("RERANK_MICRO_BATCH_SIZE", "4")
    monkeypatch.setenv("RERANK_MAX_CONCURRENCY", "2")
    monkeypatch.setenv("RERANK_MAX_PASSAGE_CHARS", "300")
    s = _settings()
    assert s.rerank_timeout_seconds == 10.0
    assert s.rerank_candidate_limit == 10
    monkeypatch.setenv("RERANK_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValidationError):
        _settings()


@pytest.mark.parametrize(
    ("env_name", "value"),
    [
        ("RERANK_TIMEOUT_SECONDS", "-1"),
        ("RERANK_TIMEOUT_SECONDS", "120.01"),
        ("RERANK_CANDIDATE_LIMIT", "-1"),
        ("RERANK_MICRO_BATCH_SIZE", "0"),
        ("RERANK_MAX_CONCURRENCY", "0"),
        ("RERANK_MAX_PASSAGE_CHARS", "-1"),
    ],
)
def test_rerank_field_bounds(monkeypatch: pytest.MonkeyPatch, env_name: str, value: str) -> None:
    monkeypatch.setenv(env_name, value)
    with pytest.raises(ValidationError):
        _settings()


def test_model_service_insecure_hosts_env_and_wildcard_reject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODEL_SERVICE_INSECURE_HOSTS", "129.204.148.252")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://129.204.148.252:8081")
    s = _settings()
    assert s.model_service_insecure_hosts == "129.204.148.252"
    assert s.embedding_base_url == "http://129.204.148.252:8081"
    monkeypatch.setenv("MODEL_SERVICE_INSECURE_HOSTS", "*")
    with pytest.raises(ValidationError):
        _settings()
