"""跨服务共享的推理端点 URL 安全校验与嵌入/重排端口装配（基线 D-22 / D-27）。"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit

from campusqa_shared.rag.contracts import EmbeddingPort, RerankPort
from campusqa_shared.rag.embeddings import BgeM3Embedding, LocalHashEmbedding
from campusqa_shared.rag.rerank import HttpReranker, UnavailableReranker

__all__ = [
    "build_embedder_resolver",
    "build_embedding_port",
    "build_rerank_port",
    "configured_embedding_model_id",
    "parse_insecure_hosts",
    "validate_model_service_base_url",
    "validate_model_service_urls",
]


def _normalize_host_token(token: str) -> str:
    value = token.strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value


def parse_insecure_hosts(raw: str | None) -> frozenset[str]:
    """解析逗号分隔的精确主机/IP 白名单：禁止 * 通配、协议、端口、路径或凭据。"""

    hosts: set[str] = set()
    for item in (raw or "").split(","):
        token = item.strip()
        if not token:
            continue
        if "*" in token:
            raise ValueError("MODEL_SERVICE_INSECURE_HOSTS 禁止 * 通配符")
        if any(ch in token for ch in ("://", "/", "@", "?", "#")) or any(
            ch.isspace() for ch in token
        ):
            raise ValueError(
                "MODEL_SERVICE_INSECURE_HOSTS 只能填写精确主机名或 IP（不含协议/端口/路径）"
            )
        host = _normalize_host_token(token)
        if not host or ":" in host and not _is_ip(host):
            raise ValueError("MODEL_SERVICE_INSECURE_HOSTS 主机格式非法或误带端口")
        hosts.add(host)
    return frozenset(hosts)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _is_loopback_host(host: str) -> bool:
    lowered = host.strip().lower()
    if lowered == "localhost":
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def validate_model_service_base_url(
    url: str | None,
    insecure_hosts_raw: str | None = None,
    *,
    field_label: str = "model_service_url",
) -> str:
    """校验推理服务基础 URL；返回去掉末尾斜杠的地址，空串原样返回。"""

    raw = str(url or "").strip()
    if not raw:
        return ""
    if any(ch.isspace() for ch in raw):
        raise ValueError(f"{field_label} 不得包含空白字符")
    try:
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        host = parts.hostname
    except ValueError:
        raise ValueError(f"{field_label} URL 格式非法") from None
    if scheme not in {"http", "https"} or not host:
        raise ValueError(f"{field_label} 仅支持 http/https 且必须含主机名")
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            f"{field_label} 禁止在 URL 内嵌账号或密码（密钥请用 MODEL_SERVICE_API_KEY）"
        )
    if parts.query or parts.fragment:
        raise ValueError(f"{field_label} 禁止携带 query 或 fragment")
    host_norm = _normalize_host_token(host)
    if scheme == "http" and not _is_loopback_host(host_norm):
        allowed = parse_insecure_hosts(insecure_hosts_raw)
        if host_norm not in allowed:
            raise ValueError(
                f"{field_label} 非回环 HTTP 须列入 MODEL_SERVICE_INSECURE_HOSTS 精确白名单"
            )
    return raw.rstrip("/")


def validate_model_service_urls(settings: Any) -> None:
    """在 Settings 构造期对模型推理 URL 与白名单做 fail-fast 校验（不回显敏感原文）。"""

    insecure_hosts = getattr(settings, "model_service_insecure_hosts", "")
    parse_insecure_hosts(insecure_hosts)
    embedding_base_url = validate_model_service_base_url(
        getattr(settings, "embedding_base_url", ""),
        insecure_hosts,
        field_label="embedding_base_url",
    )
    reranker_base_url = validate_model_service_base_url(
        getattr(settings, "reranker_base_url", ""),
        insecure_hosts,
        field_label="reranker_base_url",
    )
    if embedding_base_url and not str(getattr(settings, "embedding_model", "")).strip():
        raise ValueError("配置 embedding_base_url 时 embedding_model 不得为空")
    if reranker_base_url and not str(getattr(settings, "reranker_model", "")).strip():
        raise ValueError("配置 reranker_base_url 时 reranker_model 不得为空")


def configured_embedding_model_id(settings: Any) -> str:
    """按当前环境变量配置解析默认嵌入模型标识（与入库/查询默认回退一致）。"""

    if str(getattr(settings, "embedding_base_url", "") or "").strip():
        return str(settings.embedding_model).strip()
    return LocalHashEmbedding.model_id


def build_embedding_port(settings: Any, *, client: Any | None = None) -> EmbeddingPort:
    """按 Settings 构造嵌入端口；未配置远程地址时回退本地确定性哈希。"""

    base_url = validate_model_service_base_url(
        settings.embedding_base_url,
        getattr(settings, "model_service_insecure_hosts", ""),
        field_label="embedding_base_url",
    )
    if not base_url:
        return LocalHashEmbedding()
    api_key = settings.model_service_api_key.get_secret_value().strip() or None
    return BgeM3Embedding(
        model_id=str(settings.embedding_model).strip(),
        base_url=base_url,
        client=client,
        api_key=api_key,
        timeout_seconds=float(getattr(settings, "model_service_timeout_seconds", 20.0)),
    )


def build_rerank_port(
    settings: Any, *, client: Any | None = None, breaker: Any | None = None
) -> RerankPort:
    """按 Settings 构造重排端口；未配置远程地址时明确不可用（配合 D-12）。"""

    base_url = validate_model_service_base_url(
        settings.reranker_base_url,
        getattr(settings, "model_service_insecure_hosts", ""),
        field_label="reranker_base_url",
    )
    if not base_url:
        return UnavailableReranker()
    api_key = settings.model_service_api_key.get_secret_value().strip() or None
    timeout_seconds = getattr(settings, "rerank_timeout_seconds", None) or getattr(
        settings, "model_service_timeout_seconds", 20.0
    )
    return HttpReranker(
        base_url=base_url,
        model_id=str(settings.reranker_model).strip(),
        api_key=api_key,
        timeout_seconds=float(timeout_seconds),
        client=client,
        micro_batch_size=int(getattr(settings, "rerank_micro_batch_size", 4)),
        max_concurrency=int(getattr(settings, "rerank_max_concurrency", 2)),
        max_passage_chars=int(getattr(settings, "rerank_max_passage_chars", 300)),
        breaker=breaker,
    )


def build_embedder_resolver(settings: Any, *, bge_embedder: Any | None = None):
    """返回按 DB 激活模型标识解析查询 embedder 的纯函数闭包。"""

    local_embedder = LocalHashEmbedding()
    configured_bge = bge_embedder
    if configured_bge is None and configured_embedding_model_id(settings) != "local-hash-v1":
        configured_bge = build_embedding_port(settings)
    bge_model_id = str(getattr(settings, "embedding_model", "")).strip()

    def resolve(model_id: str) -> EmbeddingPort | None:
        if model_id == LocalHashEmbedding.model_id:
            return local_embedder
        if configured_bge is not None and model_id == bge_model_id:
            return configured_bge
        return None

    return resolve
