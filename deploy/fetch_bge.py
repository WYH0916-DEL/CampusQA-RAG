"""Download and verify pinned BGE reranker or embedding models into a Compose volume."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import time
from pathlib import Path
from urllib.request import Request, urlopen

MODEL_SPECS = {
    "reranker": {
        "directory": "/data/bge-reranker-v2-m3",
        "repo": "BAAI/bge-reranker-v2-m3",
        "revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
        "files": {
            "config.json": "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
            "tokenizer_config.json": "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
            "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
            "tokenizer.json": "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
            "model.safetensors": "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286",
        },
    },
    "embedding": {
        "directory": "/data/bge-m3",
        "repo": "BAAI/bge-m3",
        "revision": "89f985cb2fe1bfbb76fd16333196e4593a048dbd",
        "files": {
            "config.json": "26159e7ad065073448460117eb24b7a4572f6f4e78eadff65dc0a11c052449fa",
            "tokenizer_config.json": "a62b2b6784f990259fddef5f16388693a8043be4f69179e6a5257eeb3f9abac4",
            "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
            "tokenizer.json": "21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08",
            "model.safetensors": "993b2248881724788dcab8c644a91dfd63584b6e5604ff2037cb5541e1e38e7e",
        },
    },
}

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"


def candidate_urls(repo: str, revision: str, filename: str):
    configured = os.environ.get("BGE_MODEL_SOURCE", "").strip()
    bases = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    bases.extend(["https://www.modelscope.cn", "https://hf-mirror.com", "https://huggingface.co"])
    for base in dict.fromkeys(bases):
        if not base.startswith("https://"):
            raise ValueError("BGE_MODEL_SOURCE 必须使用 HTTPS")
        if "modelscope" in base:
            yield base, f"{base}/models/{repo}/resolve/master/{filename}"
        else:
            yield base, f"{base}/{repo}/resolve/{revision}/{filename}"


def verified(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def fetch(repo: str, revision: str, target: Path, expected: str) -> None:
    if verified(target, expected):
        print("已校验缓存", target.name)
        return
    partial = target.with_suffix(target.suffix + ".part")
    for source, url in candidate_urls(repo, revision, target.name):
        for attempt in range(2):
            print("下载", target.name, source, attempt + 1)
            try:
                req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
                with urlopen(req, timeout=45) as response, partial.open("wb") as output:
                    shutil.copyfileobj(response, output, length=1024 * 1024)
                if not verified(partial, expected):
                    raise ValueError("文件摘要不符")
                partial.replace(target)
                return
            except (OSError, ValueError) as exc:
                print(target.name, type(exc).__name__, getattr(exc, "code", ""))
                time.sleep(2)
    raise RuntimeError(f"{target.name} 下载或 SHA256 校验失败，检查出站网络和卷空间")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=sorted(MODEL_SPECS), default="reranker")
    args = parser.parse_args()
    spec = MODEL_SPECS[args.model]
    directory = Path(str(spec["directory"]))
    directory.mkdir(parents=True, exist_ok=True)
    for filename, digest in dict(spec["files"]).items():
        fetch(str(spec["repo"]), str(spec["revision"]), directory / filename, str(digest))
    print("BGE 模型文件校验通过", args.model, spec["revision"])


if __name__ == "__main__":
    main()
