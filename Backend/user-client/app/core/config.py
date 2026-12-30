"用户端服务的类型化运行时配置。"

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from campusqa_platform.config_rules import validate_jwt_secret
from campusqa_shared.model_route_config import ModelRouteKeySettings
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict


class Settings(ModelRouteKeySettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    app_name: str = "CampusQA-RAG 用户端 API"
    service_name: str = "user-client"
    environment: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = 8001
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    jwt_secret: SecretStr = SecretStr("")
    jwt_algorithm: Literal["HS256"] = "HS256"

    database_url: SecretStr = SecretStr("")
    # 进程级 asyncpg 共享连接池；池上限需与 ctr 进程共同预留
    # 在 PostgreSQL max_connections 预算内。
    db_pool_min_size: int = Field(default=2, ge=0, le=50)
    db_pool_max_size: int = Field(default=20, ge=1, le=100)
    db_pool_acquire_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    db_pool_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    db_pool_command_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    db_pool_max_inactive_seconds: float = Field(default=300.0, ge=30, le=3600)
    # 与 ctr-client 默认文件卷一致（Backend/ctr-client/storage），避免本机无 .env 时读不到上传原件。
    file_root: str = str(Path(__file__).resolve().parents[3] / "ctr-client" / "storage")

    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    agnes_api_key: SecretStr = SecretStr("")
    agnes_model: str = "agnes-3.0-flash"
    agnes_base_url: str = "https://api.agnes-ai.cn/v1"
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    llm_read_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    llm_max_retries: int = Field(default=1, ge=0, le=3)
    llm_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    llm_max_tokens: int = Field(default=2048, ge=1, le=65536)
    llm_self_check_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    embedding_base_url: str = ""
    reranker_base_url: str = ""
    model_service_api_key: SecretStr = SecretStr("")
    model_service_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    rerank_timeout_seconds: float | None = Field(default=None, gt=0, le=120)
    rerank_candidate_limit: int = Field(default=0, ge=0)
    rerank_micro_batch_size: int = Field(default=4, gt=0)
    rerank_max_concurrency: int = Field(default=2, gt=0)
    rerank_max_passage_chars: int = Field(default=300, ge=0)
    # #198 阶段 A：仅允许当前已实现/已审查的引擎；阶段 B 另按 #168 派工扩展。
    rerank_engine: Literal["bge_reranker_v2_m3", "bm25_rrf"] = "bge_reranker_v2_m3"
    bm25_alpha: float = Field(default=0.3, ge=0.0, le=1.0, allow_inf_nan=False)
    model_service_insecure_hosts: str = ""

    # 固定算法初值，不是 A07 的七项可编辑配置键。
    rag_vector_candidate_limit: int = 50
    rag_fulltext_candidate_limit: int = 50
    rag_rrf_k: int = 60
    rag_fusion_limit: int = 20

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator("jwt_secret")
    @classmethod
    def check_signing_secret(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if secret and (not secret.strip() or len(secret.encode("utf-8")) < 32):
            raise ValueError("JWT_SECRET 至少需要 32 字节")
        return value

    @model_validator(mode="after")
    def check_production_signing_secret(self) -> Self:
        from campusqa_shared.rag.model_ports import validate_model_service_urls

        validate_jwt_secret(self.jwt_secret.get_secret_value(), environment=self.environment)
        validate_model_service_urls(self)
        return self

    @model_validator(mode="after")
    def check_database_pool_bounds(self) -> Self:
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("DB_POOL_MIN_SIZE 不能大于 DB_POOL_MAX_SIZE")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
