"管理端服务的类型化运行时配置。"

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

    app_name: str = "CampusQA-RAG 管理端 API"
    service_name: str = "ctr-client"
    environment: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = 8002
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    jwt_secret: SecretStr = SecretStr("")
    jwt_algorithm: Literal["HS256"] = "HS256"

    database_url: SecretStr = SecretStr("")
    # 进程级 asyncpg 共享连接池；池上限需与 user 进程共同预留
    # 在 PostgreSQL max_connections 预算内。
    db_pool_min_size: int = Field(default=2, ge=0, le=50)
    db_pool_max_size: int = Field(default=20, ge=1, le=100)
    db_pool_acquire_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    db_pool_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    db_pool_command_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    db_pool_max_inactive_seconds: float = Field(default=300.0, ge=30, le=3600)
    file_root: str = str(Path(__file__).resolve().parents[2] / "storage")
    index_worker_poll_seconds: int = 2
    max_upload_bytes: int = 52428800
    max_upload_files: int = 10
    libreoffice_binary: str = "soffice"
    office_preview_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    office_preview_max_bytes: int = Field(
        default=50 * 1024 * 1024, gt=0, le=100 * 1024 * 1024
    )
    pdf_parser_engine: Literal["pymupdf", "pypdf"] = "pymupdf"

    embedding_model: str = "BAAI/bge-m3"
    embedding_dimension: int = 1024
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    embedding_base_url: str = ""
    reranker_base_url: str = ""
    model_service_api_key: SecretStr = SecretStr("")
    model_service_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    embedding_ingest_batch_max_items: int = Field(default=8, ge=1, le=32)
    embedding_ingest_batch_max_chars: int = Field(default=1500, ge=64, le=32000)
    embedding_ingest_timeout_seconds: float = Field(default=75.0, gt=0, le=300)
    rerank_timeout_seconds: float | None = Field(default=None, gt=0, le=120)
    rerank_candidate_limit: int = Field(default=0, ge=0)
    rerank_micro_batch_size: int = Field(default=4, gt=0)
    rerank_max_concurrency: int = Field(default=2, gt=0)
    rerank_max_passage_chars: int = Field(default=300, ge=0)
    model_service_insecure_hosts: str = ""
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    agnes_api_key: SecretStr = SecretStr("")
    agnes_model: str = "agnes-3.0-flash"
    agnes_base_url: str = "https://api.agnes-ai.cn/v1"
    llm_self_check_timeout_seconds: float = Field(default=20.0, gt=0, le=120)

    # A13 对照实验台后台执行与预算保护配置。
    experiment_worker_enabled: bool = True
    experiment_worker_poll_seconds: float = Field(default=2.0, gt=0, le=30)
    experiment_item_concurrency: int = Field(default=2, ge=1, le=4)
    experiment_item_timeout_seconds: float = Field(default=120.0, gt=10, le=600)
    experiment_lease_seconds: float = Field(default=180.0, ge=60, le=900)
    experiment_daily_llm_call_limit: int = Field(default=500, ge=10, le=100000)
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    llm_read_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    llm_max_retries: int = Field(default=0, ge=0, le=3)
    llm_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    llm_max_tokens: int = Field(default=2048, ge=1, le=65536)
    experiment_llm_input_price_per_million: float | None = Field(default=None, ge=0)
    experiment_llm_output_price_per_million: float | None = Field(default=None, ge=0)
    experiment_llm_price_date: str | None = None

    # 固定算法初值，不是 A07 的七项可编辑配置键。
    rag_vector_candidate_limit: int = 50
    rag_fulltext_candidate_limit: int = 50
    rag_rrf_k: int = 60
    rag_fusion_limit: int = 20
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 80
    rag_vector_dimension: int = 1024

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

    @field_validator(
        "experiment_llm_input_price_per_million", "experiment_llm_output_price_per_million"
    )
    @classmethod
    def check_finite_price(cls, value: float | None) -> float | None:
        import math

        if value is not None and not math.isfinite(value):
            raise ValueError("实验模型单价必须为有限非负数")
        return value

    @field_validator("experiment_llm_price_date")
    @classmethod
    def check_price_date(cls, value: str | None) -> str | None:
        import re
        from datetime import date

        if value is None:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("实验模型单价日期必须为 YYYY-MM-DD")
        date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def check_experiment_lease_budget(self) -> Self:
        if self.experiment_lease_seconds <= self.experiment_item_timeout_seconds:
            raise ValueError("experiment_lease_seconds 必须大于单组执行超时秒数")
        return self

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
