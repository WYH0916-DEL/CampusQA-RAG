"""云端 BGE-M3 embedding 部署配置与固定模型摘要契约测试。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
FETCH_SCRIPT = DEPLOY / "fetch_bge.py"


def _load_fetch_module():
    spec = importlib.util.spec_from_file_location("deploy_fetch_bge_test", FETCH_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bge_models_are_pinned_with_sha256() -> None:
    module = _load_fetch_module()
    reranker = module.MODEL_SPECS["reranker"]
    embedding = module.MODEL_SPECS["embedding"]
    assert reranker["repo"] == "BAAI/bge-reranker-v2-m3"
    assert reranker["revision"] == "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
    assert embedding["repo"] == "BAAI/bge-m3"
    assert embedding["revision"] == "89f985cb2fe1bfbb76fd16333196e4593a048dbd"
    assert embedding["directory"] == "/data/bge-m3"
    assert embedding["files"]["model.safetensors"] == (
        "993b2248881724788dcab8c644a91dfd63584b6e5604ff2037cb5541e1e38e7e"
    )
    for model in (reranker, embedding):
        assert {
            "config.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "tokenizer.json",
            "model.safetensors",
        } <= set(model["files"])
        for digest in model["files"].values():
            assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_embedding_model_urls_pin_revision_and_support_fallback(
    monkeypatch,
) -> None:
    module = _load_fetch_module()
    monkeypatch.setenv("BGE_MODEL_SOURCE", "https://www.modelscope.cn")
    urls = list(
        module.candidate_urls(
            "BAAI/bge-m3",
            "89f985cb2fe1bfbb76fd16333196e4593a048dbd",
            "config.json",
        )
    )
    assert urls[0][1].endswith("/models/BAAI/bge-m3/resolve/master/config.json")
    assert any(
        url
        == "https://huggingface.co/BAAI/bge-m3/resolve/"
        "89f985cb2fe1bfbb76fd16333196e4593a048dbd/config.json"
        for _, url in urls
    )


def test_compose_declares_bge_embedding_on_loopback_port_8081() -> None:
    compose = (DEPLOY / "docker-compose.yml").read_text(encoding="utf-8")
    assert "bge-embedding-model:" in compose
    assert '["python", "-u", "/fetch_bge.py", "--model", "embedding"]' in compose
    assert "bge-embedding:" in compose
    assert "- /data/bge-m3" in compose
    assert "- --pooling" in compose and "- cls" in compose
    assert '"${BGE_EMBEDDING_BIND_ADDR:-127.0.0.1}:${BGE_EMBEDDING_PORT:-8081}:80"' in compose
    assert "bge-embedding-model:" in compose and "service_completed_successfully" in compose


def test_deploy_docs_point_local_backends_to_embedding_tunnel() -> None:
    readme = (DEPLOY / "README.md").read_text(encoding="utf-8")
    assert "EMBEDDING_BASE_URL=http://127.0.0.1:18081" in readme
    assert "-L 18081:127.0.0.1:8081" in readme
    assert "http://127.0.0.1:8081/embed" in readme
