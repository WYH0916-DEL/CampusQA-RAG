#!/usr/bin/env python3
"""四臂重排对比本地离线执行脚本（支持一键顺序子进程跑 5 臂，模型下载与 smoke 子集）。

纯运行前准备（下载模型）与父进程调度只用标准库；`numpy` / `onnxruntime` / `tokenizers`
一律在函数内部懒加载 import，模块顶层不 import 任何第三方包。

第三方依赖需安装在仓库外的临时虚拟环境中（严禁改 pyproject.toml / lockfile）。
注意固定 `tokenizers<1.0`（1.0 为不兼容重写版，移除了经典的 enable_truncation/encode_batch 接口）：
- Linux / macOS：
  uv venv .venv-rerank-bench
  uv pip install --python .venv-rerank-bench/bin/python numpy onnxruntime "tokenizers<1.0"
- Windows（Git Bash 或 PowerShell）：
  uv venv .venv-rerank-bench
  uv pip install --python .venv-rerank-bench/Scripts/python.exe numpy onnxruntime "tokenizers<1.0"
  （即 Windows 解释器路径为 `.venv-rerank-bench\\Scripts\\python.exe`）

一键运行示例（下载模型 + 顺序子进程跑全部 5 个臂 + 生成 summary.json/summary.md）：
  <venv_python> scripts/benchmark_tools/run_rerank_models_local.py \
      --download-models --models-dir /path/to/rerank-bench-models \
      --runs-dir /path/to/rerank-runs --all --threads 4

Smoke 测试（只跑前 N 题，正式结果与 smoke 结果请用不同 --runs-dir）：
  <venv_python> scripts/benchmark_tools/run_rerank_models_local.py \
      --models-dir /path/to/rerank-bench-models \
      --runs-dir /path/to/rerank-smoke-runs --all --limit 3
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import io
import json
import math
import os
import pickle
import platform
import signal
import struct
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT_DIR = REPO_ROOT / "docs" / "rerank-benchmark-inputs"
DEFAULT_DATASET = DEFAULT_INPUT_DIR / "dataset.jsonl"
DEFAULT_CANDIDATES = DEFAULT_INPUT_DIR / "candidates.jsonl"

MAIN_ARMS: tuple[str, ...] = ("E1", "E2", "E3", "E4")
ALL_ARMS: tuple[str, ...] = ("E1", "E2", "E3", "E4", "E4-pool20")

_MS_V2 = "https://www.modelscope.cn/models/onnx-community/bge-reranker-v2-m3-ONNX/resolve/master"
_HF_V2 = "https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/main"
_MS_BASE = "https://www.modelscope.cn/models/onnx-community/bge-reranker-base-ONNX/resolve/master"
_HF_BASE = "https://huggingface.co/onnx-community/bge-reranker-base-ONNX/resolve/main"
_MS_M3 = "https://www.modelscope.cn/models/Xenova/bge-m3/resolve/master"
_HF_M3 = "https://huggingface.co/Xenova/bge-m3/resolve/main"
_MS_OFFICIAL_M3 = "https://www.modelscope.cn/models/BAAI/bge-m3/resolve/master"
_HF_OFFICIAL_M3 = "https://huggingface.co/BAAI/bge-m3/resolve/main"

# 相对 models-dir 的固定子路径 -> [首选 URL, 兜底 URL, 是否必需, 最小合理字节数]
MODEL_SPECS: list[tuple[str, str, str, bool, int]] = [
    ("reranker_v2_m3/model_int8.onnx", f"{_MS_V2}/onnx/model_int8.onnx", f"{_HF_V2}/onnx/model_int8.onnx", True, 50_000_000),
    ("reranker_v2_m3/tokenizer.json", f"{_MS_V2}/tokenizer.json", f"{_HF_V2}/tokenizer.json", True, 1000),
    ("reranker_v2_m3/tokenizer_config.json", f"{_MS_V2}/tokenizer_config.json", f"{_HF_V2}/tokenizer_config.json", False, 50),
    ("reranker_base/model_int8.onnx", f"{_MS_BASE}/onnx/model_int8.onnx", f"{_HF_BASE}/onnx/model_int8.onnx", True, 50_000_000),
    ("reranker_base/tokenizer.json", f"{_MS_BASE}/tokenizer.json", f"{_HF_BASE}/tokenizer.json", True, 1000),
    ("reranker_base/tokenizer_config.json", f"{_MS_BASE}/tokenizer_config.json", f"{_HF_BASE}/tokenizer_config.json", False, 50),
    ("bge_m3/model_int8.onnx", f"{_MS_M3}/onnx/model_int8.onnx", f"{_HF_M3}/onnx/model_int8.onnx", True, 50_000_000),
    ("bge_m3/tokenizer.json", f"{_MS_M3}/tokenizer.json", f"{_HF_M3}/tokenizer.json", True, 1000),
    ("colbert_linear.pt", f"{_MS_OFFICIAL_M3}/colbert_linear.pt", f"{_HF_OFFICIAL_M3}/colbert_linear.pt", True, 100_000),
]

# BGE-M3 官方 colbert_linear.pt 实测为 fp16 (1024,1024) weight + (1024,) bias；
# 解析器按 data.pkl 中真实存储类型与 shape 推断，兼容 float16/float32 与任意 out×in 维度。
TOP_K = 5


# ---------------------------------------------------------------------------
# 纯标准库辅助函数（可被无 numpy/onnxruntime 的 CI 直接 import 测试）
# ---------------------------------------------------------------------------

def fixed_size_microbatches(n: int, batch_size: int = 4) -> list[list[int]]:
    if batch_size <= 0:
        raise ValueError("batch_size 必须为正整数")
    return [list(range(s, min(n, s + batch_size))) for s in range(0, n, batch_size)]


def length_bucket_microbatches(lengths: list[int], batch_size: int = 4) -> list[list[int]]:
    """按 token 长度升序稳定排序原始索引并切成连续微批，元素为原始候选下标。"""
    if batch_size <= 0:
        raise ValueError("batch_size 必须为正整数")
    order = sorted(range(len(lengths)), key=lambda i: lengths[i])
    return [order[s:s + batch_size] for s in range(0, len(order), batch_size)]


def merge_microbatch_scores(
    num_items: int,
    batch_results: list[tuple[list[int], list[float]]],
) -> list[float]:
    """按原始候选下标回填各微批分数（微批可乱序完成，不允许串位或漏位）。"""
    scores = [0.0] * num_items
    seen = [False] * num_items
    for orig_indices, values in batch_results:
        if len(orig_indices) != len(values):
            raise ValueError(f"微批索引数 {len(orig_indices)} 与分数数 {len(values)} 不一致")
        for idx, val in zip(orig_indices, values):
            if not (0 <= idx < num_items):
                raise ValueError(f"候选下标越界：{idx}（总数 {num_items}）")
            if seen[idx]:
                raise ValueError(f"候选下标 {idx} 被重复回填")
            seen[idx] = True
            scores[idx] = float(val)
    missing = [i for i, ok in enumerate(seen) if not ok]
    if missing:
        raise ValueError(f"存在未回填分数的候选下标：{missing}")
    return scores


def sigmoid_pure(x: float) -> float:
    if x >= 0.0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


def top_k_indices_desc(scores: list[float], k: int) -> list[int]:
    """分数降序，同分保持原候选顺序（下标升序稳定）。"""
    return sorted(range(len(scores)), key=lambda i: (-scores[i], i))[:k]


def maxsim_score_pure(query_vecs: list[list[float]], doc_vecs: list[list[float]]) -> float:
    """纯列表版 Late Interaction MaxSim：sum_i max_j (q_i · d_j)。"""
    if not query_vecs or not doc_vecs:
        return 0.0
    total = 0.0
    for qv in query_vecs:
        best = max(
            sum(float(a) * float(b) for a, b in zip(qv, dv))
            for dv in doc_vecs
        )
        total += best
    return float(total)


def unpack_float32_le(data: bytes) -> list[float]:
    if len(data) % 4 != 0:
        raise ValueError(f"float32 数据字节数必须是 4 的倍数，实际 {len(data)}")
    return [v[0] for v in struct.iter_unpack("<f", data)]


_STORAGE_DTYPES: dict[str, tuple[str, int, str]] = {
    "HalfStorage": ("<f2", 2, "float16"),
    "FloatStorage": ("<f4", 4, "float32"),
    "DoubleStorage": ("<f8", 8, "float64"),
}


class _StorageRef:
    def __init__(self, storage_type_name: str, key: str, numel: int) -> None:
        self.storage_type_name = storage_type_name
        self.key = key
        self.numel = numel


class _TensorRef:
    def __init__(self, storage: _StorageRef, offset: int, size: tuple[int, ...], stride: tuple[int, ...]) -> None:
        self.storage = storage
        self.offset = offset
        self.size = size
        self.stride = stride


def _rebuild_tensor_stub(storage: _StorageRef, offset: int, size: Any, stride: Any, *_args: Any) -> _TensorRef:
    return _TensorRef(storage, int(offset), tuple(int(s) for s in size), tuple(int(s) for s in stride))


class _SafeTorchZipUnpickler(pickle.Unpickler):
    """只允许 OrderedDict 与 tensor/storage 重建元数据的受限 Unpickler，绝不执行任意类构造。"""

    def find_class(self, module: str, name: str) -> Any:
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module.startswith("torch") and name.endswith("Storage"):
            return name
        if module == "torch._utils" and name in ("_rebuild_tensor_v2", "_rebuild_tensor"):
            return _rebuild_tensor_stub
        raise pickle.UnpicklingError(f"拒绝反序列化非白名单类：{module}.{name}")

    def persistent_load(self, pid: Any) -> Any:
        if not isinstance(pid, tuple) or len(pid) < 5 or pid[0] != "storage":
            raise pickle.UnpicklingError(f"非预期 persistent id：{pid!r}")
        _tag, storage_cls, key, _location, numel = pid[:5]
        sname = storage_cls if isinstance(storage_cls, str) else getattr(storage_cls, "__name__", str(storage_cls))
        return _StorageRef(str(sname), str(key), int(numel))


def _read_storage_entry_bytes(
    zf: zipfile.ZipFile,
    pkl_prefix: str,
    storage: _StorageRef,
) -> bytes:
    if storage.storage_type_name not in _STORAGE_DTYPES:
        raise ValueError(f"不支持的存储类型：{storage.storage_type_name}（支持 HalfStorage/FloatStorage/DoubleStorage）")
    entry_name = f"{pkl_prefix}data/{storage.key}"
    if entry_name not in zf.namelist():
        raise ValueError(f"zip 内找不到存储条目 {entry_name}（现有：{zf.namelist()}）")
    raw = zf.read(entry_name)
    _fmt, itemsize, _name = _STORAGE_DTYPES[storage.storage_type_name]
    expected = storage.numel * itemsize
    if len(raw) < expected:
        raise ValueError(f"存储条目 {entry_name} 字节数 {len(raw)} 小于声明 numel×itemsize={expected}")
    return raw


def _tensor_slice_bytes(ref: _TensorRef, pkl_prefix: str, zf: zipfile.ZipFile) -> tuple[list[int], str, str, bytes]:
    fmt, itemsize, dtype_name = _STORAGE_DTYPES[ref.storage.storage_type_name]
    shape = list(ref.size)
    numel = 1
    for s in shape:
        numel *= s
    raw_storage = _read_storage_entry_bytes(zf, pkl_prefix, ref.storage)
    start = ref.offset * itemsize
    end = start + numel * itemsize
    chunk = raw_storage[start:end]
    if len(chunk) != numel * itemsize:
        raise ValueError(f"张量切片字节数不符：{len(chunk)} != {numel * itemsize}")
    return shape, fmt, dtype_name, chunk


def read_colbert_linear(pt_path: Path | str) -> dict[str, Any]:
    """纯标准库读取 `colbert_linear.pt`（PyTorch zip）的 weight/bias 形状、dtype 与原始字节。

    真实 BAAI/bge-m3 文件含两个存储条目：`data/0`（HalfStorage weight, 1024×1024）与
    `data/1`（HalfStorage bias, 1024）。按 `data.pkl` 中声明的 shape/dtype 精确切片与校验。
    """
    with zipfile.ZipFile(pt_path) as zf:
        pkl_names = [n for n in zf.namelist() if n.endswith("/data.pkl") or n == "data.pkl"]
        if len(pkl_names) != 1:
            raise ValueError(f"{pt_path} 期望唯一 data.pkl，实际 {pkl_names}")
        pkl_name = pkl_names[0]
        pkl_prefix = pkl_name[: -len("data.pkl")]
        state = _SafeTorchZipUnpickler(io.BytesIO(zf.read(pkl_name))).load()
        if not isinstance(state, dict) or "weight" not in state or not isinstance(state["weight"], _TensorRef):
            raise ValueError(f"{pt_path} 的 state_dict 中未找到合法的 weight 张量引用")

        w_shape, w_fmt, w_dtype, w_bytes = _tensor_slice_bytes(state["weight"], pkl_prefix, zf)
        if len(w_shape) != 2:
            raise ValueError(f"weight 形状应为二维 [out, in]，实际 {w_shape}")
        out_dim, in_dim = w_shape
        expected_w = out_dim * in_dim * _STORAGE_DTYPES[state["weight"].storage.storage_type_name][1]
        if len(w_bytes) != expected_w:
            raise ValueError(f"weight 字节数 {len(w_bytes)} 与 {w_shape}×itemsize={expected_w} 不符")

        bias_shape: list[int] | None = None
        bias_dtype: str | None = None
        bias_bytes: bytes | None = None
        if "bias" in state and isinstance(state["bias"], _TensorRef):
            bias_shape, _bfmt, bias_dtype, bias_bytes = _tensor_slice_bytes(state["bias"], pkl_prefix, zf)
            if bias_shape != [out_dim]:
                raise ValueError(f"bias 长度 {bias_shape} 与 weight out_dim={out_dim} 不一致")

        return {
            "weightShape": w_shape,
            "outDim": out_dim,
            "inDim": in_dim,
            "weightFormat": w_fmt,
            "weightDtype": w_dtype,
            "weightBytes": w_bytes,
            "weightByteCount": len(w_bytes),
            "biasShape": bias_shape,
            "biasDtype": bias_dtype,
            "biasBytes": bias_bytes,
        }


def extract_colbert_weight_bytes(
    pt_path: Path | str,
    rows: int | None = None,
    cols: int | None = None,
) -> bytes:
    """返回 weight 张量的原始存储字节，并按真实 shape（或显式 rows×cols）校验字节数。

    注意：真实 BAAI/bge-m3 的 weight 是 float16（itemsize=2），形状 (1024,1024)；
    若显式传 rows/cols 会与真实形状严格比对，不匹配即抛 ValueError。
    """
    info = read_colbert_linear(pt_path)
    actual_rows, actual_cols = info["weightShape"]
    if rows is not None and cols is not None and (actual_rows != rows or actual_cols != cols):
        raise ValueError(
            f"colbert_linear.pt 权重形状校验失败：实际 ({actual_rows}, {actual_cols})，"
            f"期望 ({rows}, {cols})"
        )
    expected_bytes = info["weightByteCount"]
    if len(info["weightBytes"]) != expected_bytes or expected_bytes == 0:
        raise ValueError("colbert_linear.pt 权重字节数为空或校验失败")
    return info["weightBytes"]


def select_last_hidden_output_index(
    outputs: list[tuple[str, list[Any]]],
    expected_dim: int = 1024,
) -> int:
    """从 (name, shape) 列表中挑选三维 [batch, seq, 1024] 的 last_hidden_state 输出下标。"""
    candidates = [
        idx for idx, (_name, shape) in enumerate(outputs)
        if len(shape) == 3 and shape[-1] == expected_dim
    ]
    if not candidates:
        raise ValueError(f"未找到形状为 3 维且末维为 {expected_dim} 的输出：{outputs}")
    named = [i for i in candidates if "last_hidden_state" in str(outputs[i][0])]
    return named[0] if named else candidates[0]


def filter_feeds(input_names: list[str], available: dict[str, Any]) -> dict[str, Any]:
    return {name: available[name] for name in input_names if name in available}


def validate_top_ids(top_ids: list[int], pool_ids: list[int], k: int = TOP_K) -> None:
    expected_n = min(k, len(pool_ids))
    if len(top_ids) != expected_n:
        raise ValueError(f"topChunkIds 数量 {len(top_ids)} 与预期 {expected_n} 不符")
    if len(set(top_ids)) != len(top_ids):
        raise ValueError(f"topChunkIds 含重复 chunkId：{top_ids}")
    pool_set = set(pool_ids)
    if any(cid not in pool_set for cid in top_ids):
        raise ValueError(f"topChunkIds 含候选池之外的 chunkId：{top_ids}")


# ---------------------------------------------------------------------------
# 模型下载（标准库 urllib，流式写 .part，Range 断点续传，原子改名）
# ---------------------------------------------------------------------------

def _looks_like_html(path: Path) -> bool:
    with open(path, "rb") as f:
        head = f.read(512).lstrip().lower()
    return head.startswith(b"<!doctype") or head.startswith(b"<html") or b"<head>" in head[:256]


def _download_one_url(url: str, dest: Path, timeout: float = 60.0) -> None:
    part = Path(str(dest) + ".part")
    existing = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "CampusQA-RerankBench/1.0"}
    mode = "wb"
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if existing > 0 and status == 206:
            out_mode = "ab"
        else:
            out_mode = "wb"
            existing = 0
        downloaded = existing
        with open(part, out_mode) as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
        print(f"  下载中 {dest.name}: {downloaded / 1e6:.1f} MB（来自 {url}）", flush=True)
    if _looks_like_html(part):
        raise RuntimeError(f"下载内容疑似 HTML 页面而非模型文件：{url}")
    os.replace(part, dest)
    sidecar = Path(str(dest) + ".url.txt")
    sidecar.write_text(url + "\n", encoding="utf-8")


def download_models(models_dir: Path | str, force: bool = False) -> dict[str, str]:
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    sources: dict[str, str] = {}
    for rel_path, primary_url, fallback_url, required, min_bytes in MODEL_SPECS:
        dest = models_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if force and dest.exists():
            dest.unlink()
        if dest.exists() and dest.stat().st_size >= min_bytes:
            src_file = Path(str(dest) + ".url.txt")
            recorded = src_file.read_text(encoding="utf-8").strip() if src_file.exists() else primary_url
            sources[rel_path] = recorded
            print(f"[跳过已存在] {rel_path} ({dest.stat().st_size / 1e6:.2f} MB)", flush=True)
            continue
        errors: list[str] = []
        ok_url: str | None = None
        for url in (primary_url, fallback_url):
            try:
                print(f"[开始下载] {rel_path}\n  URL: {url}", flush=True)
                _download_one_url(url, dest)
                if dest.stat().st_size < min_bytes or _looks_like_html(dest):
                    raise RuntimeError(f"文件大小 {dest.stat().st_size} 小于下限 {min_bytes} 或内容为 HTML")
                ok_url = url
                break
            except Exception as exc:  # noqa: BLE001 - 切换兜底源需捕获网络/HTTP/校验错误
                errors.append(f"{url} -> {type(exc).__name__}: {exc}")
                print(f"  [警告] 该源失败，尝试下一源：{exc}", flush=True)
        if ok_url is not None:
            sources[rel_path] = ok_url
        elif required:
            raise RuntimeError(f"必需模型文件下载失败：{rel_path}\n  " + "\n  ".join(errors))
        else:
            print(f"  [提示] 可选文件 {rel_path} 下载失败，tokenizers 直接读 tokenizer.json 不依赖它，继续。", flush=True)
    return sources


# ---------------------------------------------------------------------------
# 模型子进程执行（以下函数内部才懒加载 numpy / onnxruntime / tokenizers）
# ---------------------------------------------------------------------------

def _make_session(model_path: Path, threads: int) -> Any:
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])


def _make_tokenizer(tokenizer_path: Path, max_length: int, with_padding: bool = True) -> Any:
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(tokenizer_path))
    tok.enable_truncation(max_length)
    if with_padding:
        tok.enable_padding()
    return tok


def _rerank_scores_from_pairs(
    sess: Any,
    tok: Any,
    pairs: list[tuple[str, str]],
) -> list[float]:
    """encode_batch 对单微批补到微批内最长，运行 ONNX 并返回该微批 logits 列表。"""
    import numpy as np

    encs = tok.encode_batch(pairs)
    ids = np.array([e.ids for e in encs], dtype=np.int64)
    mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
    types = np.array([e.type_ids for e in encs], dtype=np.int64)
    input_names = [i.name for i in sess.get_inputs()]
    feeds = filter_feeds(input_names, {"input_ids": ids, "attention_mask": mask, "token_type_ids": types})
    outs = sess.run(None, feeds)
    arr = np.asarray(outs[0], dtype=np.float32)
    if arr.size == len(pairs):
        flat = arr.reshape(-1)
    else:
        flat = arr.reshape(len(pairs), -1)[:, 0]
    return [float(v) for v in flat]


def _sigmoid_list(values: list[float]) -> list[float]:
    return [sigmoid_pure(v) for v in values]


def _run_reranker_pool(
    model_dir: Path,
    arm: str,
    items: list[dict[str, Any]],
    cand_map: dict[str, dict[str, Any]],
    threads: int,
    pool_size: int,
    max_length: int,
    char_limit: int | None,
    use_length_bucket: bool,
    timeout_seconds: float,
    runs_out: Path,
    environment: dict[str, Any],
) -> dict[str, Any]:
    tokenizer_path = model_dir / "tokenizer.json"
    sess = _make_session(model_dir / "model_int8.onnx", threads)
    score_tok = _make_tokenizer(tokenizer_path, max_length, with_padding=True)
    len_tok = _make_tokenizer(tokenizer_path, max_length, with_padding=False) if use_length_bucket else None

    raw_path = Path(str(runs_out))
    n_done = 0
    n_err = 0
    with open(raw_path, "w", encoding="utf-8", newline="\n") as f:
        for item in items:
            key = item["itemKey"]
            question = item["question"]
            pool = cand_map[key]["candidates"][:pool_size]
            pool_chunk_ids = [int(c["chunkId"]) for c in pool]
            pool_n = len(pool)
            row: dict[str, Any] = {
                "arm": arm,
                "itemKey": key,
                "topChunkIds": [],
                "latencyMs": None,
                "error": None,
            }
            t0 = time.perf_counter()
            if hasattr(signal, "SIGALRM") and hasattr(signal, "setitimer"):
                def _alarm_handler(signum: int, frame: Any) -> None:
                    raise TimeoutError(f"单题超过 {timeout_seconds}s 软超时上限")

                signal.signal(signal.SIGALRM, _alarm_handler)
                signal.setitimer(signal.ITIMER_REAL, timeout_seconds)
            try:
                if use_length_bucket:
                    assert len_tok is not None
                    lengths = [len(len_tok.encode(question, str(c["content"])).ids) for c in pool]
                    batches = length_bucket_microbatches(lengths, batch_size=4)
                else:
                    batches = fixed_size_microbatches(pool_n, batch_size=4)

                def _score_batch(orig_indices: list[int]) -> tuple[list[int], list[float]]:
                    pairs = []
                    for i in orig_indices:
                        text = str(pool[i]["content"])
                        if char_limit is not None:
                            text = text[:char_limit]
                        pairs.append((question, text))
                    logits = _rerank_scores_from_pairs(sess, score_tok, pairs)
                    return orig_indices, logits

                batch_results: list[tuple[list[int], list[float]]] = []
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                    futs = [executor.submit(_score_batch, b) for b in batches]
                    for fut in concurrent.futures.as_completed(futs):
                        batch_results.append(fut.result())

                merged_logits = merge_microbatch_scores(pool_n, batch_results)
                probs = _sigmoid_list(merged_logits)
                top_idx = top_k_indices_desc(probs, TOP_K)
                top_ids = [pool_chunk_ids[i] for i in top_idx]
                validate_top_ids(top_ids, pool_chunk_ids, TOP_K)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                row["topChunkIds"] = top_ids
                row["latencyMs"] = round(elapsed_ms, 3)
                row["topScores"] = [round(probs[i], 6) for i in top_idx]
                row["poolSize"] = pool_n
            except Exception as exc:  # noqa: BLE001 - 单题异常如实记 error，latencyMs=None
                row["error"] = f"{type(exc).__name__}: {exc}"
                row["latencyMs"] = None
                n_err += 1
            finally:
                if hasattr(signal, "SIGALRM") and hasattr(signal, "setitimer"):
                    signal.setitimer(signal.ITIMER_REAL, 0)

            if row["latencyMs"] is not None and row["latencyMs"] > timeout_seconds * 1000.0:
                row["overSoftTimeout"] = True
            n_done += 1
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(f"  [{key}] latencyMs={row['latencyMs']} top5={row['topChunkIds']} err={row['error']}", flush=True)
    return {"itemRows": n_done, "itemErrors": n_err, "precomputeMs": None, "precomputedChunkCount": 0, "colbertWeightShape": None}


def _extract_multi_vec(
    sess: Any,
    tok: Any,
    texts: list[str],
    out_idx: int,
    w_matrix: Any,
    bias_vec: Any = None,
) -> list[Any]:
    import numpy as np

    encs = tok.encode_batch(texts)
    ids = np.array([e.ids for e in encs], dtype=np.int64)
    mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
    input_names = [i.name for i in sess.get_inputs()]
    feeds = filter_feeds(input_names, {"input_ids": ids, "attention_mask": mask})
    outs = sess.run(None, feeds)
    hidden = np.asarray(outs[out_idx], dtype=np.float32)
    result = []
    for b in range(len(texts)):
        keep = [j for j in range(len(encs[b].ids)) if j != 0 and int(encs[b].attention_mask[j]) != 0]
        if not keep:
            keep = [0]
        h = hidden[b, keep, :]
        proj = h @ w_matrix.T
        if bias_vec is not None:
            proj = proj + bias_vec
        norms = np.linalg.norm(proj, axis=1, keepdims=True)
        normed = (proj / np.maximum(norms, 1e-12)).astype(np.float32)
        result.append(normed)
    return result


def _run_colbert_pool(
    model_dir: Path,
    colbert_pt_path: Path,
    arm: str,
    items: list[dict[str, Any]],
    cand_map: dict[str, dict[str, Any]],
    all_candidates: list[dict[str, Any]],
    threads: int,
    pool_size: int,
    timeout_seconds: float,
    runs_out: Path,
) -> dict[str, Any]:
    import numpy as np

    tok = _make_tokenizer(model_dir / "tokenizer.json", 512, with_padding=True)
    sess = _make_session(model_dir / "model_int8.onnx", threads)
    out_idx = select_last_hidden_output_index([(o.name, o.shape) for o in sess.get_outputs()], 1024)

    lin_info = read_colbert_linear(colbert_pt_path)
    out_dim, in_dim = lin_info["weightShape"]
    w_matrix = np.frombuffer(lin_info["weightBytes"], dtype=lin_info["weightFormat"]).astype(np.float32).reshape(out_dim, in_dim)
    bias_vec = (
        np.frombuffer(lin_info["biasBytes"], dtype=lin_info["weightFormat"]).astype(np.float32).reshape(out_dim)
        if lin_info["biasBytes"] is not None else None
    )
    if w_matrix.shape != (out_dim, in_dim) or in_dim != 1024:
        raise RuntimeError(f"ColBERT 权重形状异常：{w_matrix.shape}（BGE-M3 隐藏维应为 1024）")

    unique_chunks: dict[int, str] = {}
    for crow in all_candidates:
        for c in crow["candidates"]:
            cid = int(c["chunkId"])
            if cid not in unique_chunks:
                unique_chunks[cid] = str(c["content"])

    pre_t0 = time.perf_counter()
    passage_vecs: dict[int, Any] = {}
    chunk_items = list(unique_chunks.items())
    pre_batch = 8
    for s in range(0, len(chunk_items), pre_batch):
        batch_chunk_items = chunk_items[s:s + pre_batch]
        vecs = _extract_multi_vec(
            sess, tok, [text for _cid, text in batch_chunk_items], out_idx, w_matrix, bias_vec,
        )
        for (cid, _text), vec in zip(batch_chunk_items, vecs):
            passage_vecs[cid] = vec
        if (s // pre_batch) % 10 == 0 or s + pre_batch >= len(chunk_items):
            print(f"  离线预编码进度 {min(s + pre_batch, len(chunk_items))}/{len(chunk_items)}", flush=True)
    precompute_ms = round((time.perf_counter() - pre_t0) * 1000.0, 3)

    sample_vec = next(iter(passage_vecs.values()))
    if sample_vec.ndim != 2 or sample_vec.shape[1] != out_dim or not np.all(np.isfinite(sample_vec)):
        raise RuntimeError(f"预计算 token 向量形状/数值异常：{sample_vec.shape}")
    row_norms = np.linalg.norm(sample_vec, axis=1)
    if not np.all(np.linalg.norm(sample_vec, axis=1) > 0.5):
        raise RuntimeError("L2 归一化后存在零/异常 token 向量")
    print(f"  ColBERT W.shape={w_matrix.shape} 输出维度={out_dim} 示例向量长度={sample_vec.shape} L2范数范围=[{float(row_norms.min()):.4f},{float(row_norms.max()):.4f}]", flush=True)

    n_done = 0
    n_err = 0
    with open(runs_out, "w", encoding="utf-8", newline="\n") as f:
        for item in items:
            key = item["itemKey"]
            question = item["question"]
            pool = cand_map[key]["candidates"][:pool_size]
            pool_chunk_ids = [int(c["chunkId"]) for c in pool]
            row: dict[str, Any] = {
                "arm": arm,
                "itemKey": key,
                "topChunkIds": [],
                "latencyMs": None,
                "error": None,
            }
            t0 = time.perf_counter()
            try:
                q_vec = _extract_multi_vec(sess, tok, [question], out_idx, w_matrix, bias_vec)[0]
                scores: list[float] = []
                for c in pool:
                    cid = int(c["chunkId"])
                    d_mat = passage_vecs[cid]
                    sim = q_vec @ d_mat.T
                    score = float(sim.max(axis=1).sum())
                    scores.append(score)
                top_idx = top_k_indices_desc(scores, TOP_K)
                top_ids = [pool_chunk_ids[i] for i in top_idx]
                validate_top_ids(top_ids, pool_chunk_ids, TOP_K)
                row["topChunkIds"] = top_ids
                row["latencyMs"] = round((time.perf_counter() - t0) * 1000.0, 3)
                row["topScores"] = [round(scores[i], 6) for i in top_idx]
                row["poolSize"] = len(pool)
            except Exception as exc:  # noqa: BLE001
                row["error"] = f"{type(exc).__name__}: {exc}"
                row["latencyMs"] = None
                n_err += 1
            n_done += 1
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(f"  [{key}] latencyMs={row['latencyMs']} top5={row['topChunkIds']} scores={row.get('topScores')}", flush=True)

    return {
        "itemRows": n_done,
        "itemErrors": n_err,
        "precomputeMs": precompute_ms,
        "precomputedChunkCount": len(passage_vecs),
        "colbertWeightShape": [int(w_matrix.shape[0]), int(w_matrix.shape[1])],
        "colbertVectorDim": int(out_dim),
        "colbertStorageDtype": lin_info["weightDtype"],
        "colbertBiasIncluded": bias_vec is not None,
        "colbertWeightByteCount": lin_info["weightByteCount"],
        "lastHiddenOutputIndex": out_idx,
    }


def _build_environment(threads: int, ort_version: str) -> dict[str, Any]:
    cpu_model = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER") or "未知"
    return {
        "cpuModel": cpu_model,
        "processorIdentifier": os.environ.get("PROCESSOR_IDENTIFIER"),
        "logicalCores": os.cpu_count(),
        "system": f"{platform.system()} {platform.release()}",
        "pythonVersion": platform.python_version(),
        "onnxruntimeVersion": ort_version,
        "intraOpNumThreads": threads,
        "interOpNumThreads": 1,
        "providers": ["CPUExecutionProvider"],
        "graphOptimizationLevel": "ORT_ENABLE_ALL",
        "startedAt": datetime.now().isoformat(timespec="seconds"),
        "finishedAt": None,
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                out.append(json.loads(line))
    return out


def run_worker(args: argparse.Namespace) -> int:
    import onnxruntime as ort

    arm = args.worker_arm
    if arm not in ALL_ARMS:
        raise ValueError(f"未知臂 {arm}")
    threads = args.threads
    runs_dir = Path(args.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    runs_out = runs_dir / f"runs-{arm}.jsonl"
    meta_path = runs_dir / f"meta-{arm}.json"

    environment = _build_environment(threads, ort.__version__)
    meta: dict[str, Any] = {
        "arm": arm,
        "environment": environment,
        "precomputeMs": None,
        "precomputedChunkCount": 0,
        "colbertWeightShape": None,
    }
    t_start = time.perf_counter()
    rc = 0
    try:
        dataset = _read_jsonl(Path(args.dataset))
        all_candidates = _read_jsonl(Path(args.candidates))
        cand_map = {r["itemKey"]: r for r in all_candidates}
        items = dataset[:args.limit] if args.limit is not None else dataset
        for it in items:
            if it["itemKey"] not in cand_map:
                raise RuntimeError(f"题目 {it['itemKey']} 在 candidates.jsonl 中无对应候选")

        if arm == "E1":
            res = _run_reranker_pool(
                Path(args.models_dir) / "reranker_v2_m3", arm, items, cand_map, threads,
                pool_size=10, max_length=512, char_limit=300, use_length_bucket=False,
                timeout_seconds=args.timeout_seconds, runs_out=runs_out, environment=environment,
            )
            res["model"] = "bge-reranker-v2-m3 (reranker_v2_m3)"
        elif arm == "E2":
            res = _run_reranker_pool(
                Path(args.models_dir) / "reranker_v2_m3", arm, items, cand_map, threads,
                pool_size=10, max_length=256, char_limit=None, use_length_bucket=True,
                timeout_seconds=args.timeout_seconds, runs_out=runs_out, environment=environment,
            )
            res["model"] = "bge-reranker-v2-m3 (reranker_v2_m3)"
        elif arm == "E3":
            res = _run_reranker_pool(
                Path(args.models_dir) / "reranker_base", arm, items, cand_map, threads,
                pool_size=10, max_length=512, char_limit=300, use_length_bucket=False,
                timeout_seconds=args.timeout_seconds, runs_out=runs_out, environment=environment,
            )
            res["model"] = "bge-reranker-base (reranker_base)"
        elif arm in ("E4", "E4-pool20"):
            res = _run_colbert_pool(
                Path(args.models_dir) / "bge_m3", Path(args.models_dir) / "colbert_linear.pt",
                arm, items, cand_map, all_candidates, threads,
                pool_size=10 if arm == "E4" else 20, timeout_seconds=args.timeout_seconds, runs_out=runs_out,
            )
            res["model"] = "BGE-M3 ONNX int8 + colbert_linear.pt (128x1024)"
        else:  # pragma: no cover
            raise ValueError(arm)

        meta.update(res)
        meta["armStatus"] = "completed" if res["itemErrors"] == 0 else f"completed_with_{res['itemErrors']}_item_errors"
    except Exception as exc:  # noqa: BLE001 - 子进程整体致命异常记录后返回非零
        rc = 1
        meta["armStatus"] = f"fatal_error: {type(exc).__name__}: {exc}"
        print(f"[FATAL] 臂 {arm} 执行失败：{type(exc).__name__}: {exc}", flush=True)
        print(traceback.format_exc(), flush=True)
    finally:
        environment["finishedAt"] = datetime.now().isoformat(timespec="seconds")
        meta["durationSeconds"] = round(time.perf_counter() - t_start, 3)
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return rc


# ---------------------------------------------------------------------------
# 父进程：严格一次只跑一个臂子进程，超时 kill，最后调用纯标准库指标汇总
# ---------------------------------------------------------------------------

def _tail_text(path: Path, max_chars: int = 3000) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[-max_chars:]


def run_benchmark(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from rerank_benchmark_metrics import summarize_benchmark

    models_dir = Path(args.models_dir)
    required_paths = [
        "reranker_v2_m3/model_int8.onnx", "reranker_v2_m3/tokenizer.json",
        "reranker_base/model_int8.onnx", "reranker_base/tokenizer.json",
        "bge_m3/model_int8.onnx", "bge_m3/tokenizer.json", "colbert_linear.pt",
    ]
    missing = [rel for rel in required_paths if not (models_dir / rel).exists() or (models_dir / rel).stat().st_size == 0]
    if missing:
        print(f"[错误] 缺少模型文件：{missing}。请先加 `--download-models` 下载。", file=sys.stderr)
        return 2

    if args.all:
        arms = list(ALL_ARMS)
    elif args.arms:
        arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    else:
        arms = list(ALL_ARMS)
    bad = [a for a in arms if a not in ALL_ARMS]
    if bad:
        print(f"[错误] 未知臂名：{bad}，可选 {list(ALL_ARMS)}", file=sys.stderr)
        return 2

    runs_dir = Path(args.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    self_script = Path(__file__).resolve()
    overall_t0 = time.perf_counter()

    for arm in arms:
        runs_file = runs_dir / f"runs-{arm}.jsonl"
        meta_file = runs_dir / f"meta-{arm}.json"
        log_file = runs_dir / f"child-{arm}.log"
        for stale in (runs_file, meta_file, log_file):
            if stale.exists():
                stale.unlink()

        cmd = [
            sys.executable, str(self_script),
            "--worker-arm", arm,
            "--models-dir", str(models_dir),
            "--dataset", str(args.dataset),
            "--candidates", str(args.candidates),
            "--runs-dir", str(runs_dir),
            "--threads", str(args.threads),
            "--timeout-seconds", str(args.timeout_seconds),
        ]
        if args.limit is not None:
            cmd.extend(["--limit", str(args.limit)])

        print(f"\n================ 启动臂子进程 {arm}（独立进程，退出后才启动下一臂）================", flush=True)
        t0 = time.perf_counter()
        timed_out = False
        with open(log_file, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT)
            try:
                rc = proc.wait(timeout=args.arm_timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                rc = proc.wait()
        duration_s = round(time.perf_counter() - t0, 3)
        print(_tail_text(log_file, 2500))

        meta: dict[str, Any] = {}
        if meta_file.exists():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta.setdefault("arm", arm)
        meta["returnCode"] = rc
        meta["timedOut"] = timed_out
        meta["durationSeconds"] = duration_s
        meta["armTimeoutSeconds"] = args.arm_timeout_seconds
        meta["timeoutSecondsPerItem"] = args.timeout_seconds
        meta["logTail"] = _tail_text(log_file, 4000)
        if timed_out:
            meta["armStatus"] = f"整体超时失败：子进程超过 {args.arm_timeout_seconds}s 被 kill（未产出题目按失败计入 +∞）"
        elif rc != 0:
            meta["armStatus"] = f"整体失败：子进程非零退出码 {rc}（未产出题目按失败计入 +∞）"
        else:
            meta["armStatus"] = meta.get("armStatus", "completed")
        meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"臂 {arm} 结束：状态={meta['armStatus']}，耗时={duration_s}s，同时存活模型子进程数回到 0。", flush=True)

    summary = summarize_benchmark(
        runs_dir=runs_dir,
        dataset_path=args.dataset,
        candidates_path=args.candidates,
        limit=args.limit,
        output_dir=runs_dir,
    )
    print(f"\n全部请求臂顺序执行完毕（父进程总耗时 {time.perf_counter() - overall_t0:.1f}s）。")
    print(f"报告：{runs_dir / 'summary.md'}")
    print(f"JSON：{runs_dir / 'summary.json'}")
    for m in summary["mainArms"] + summary["extraArms"]:
        p95_text = "+∞" if m["p95IsInfinite"] else f"{m['p95Ms']:.2f}"
        p50_text = "+∞" if m["p50IsInfinite"] else f"{m['p50Ms']:.2f}"
        print(
            f"  {m['arm']}: Hit@5Chunk={m['hitAt5Chunk']}% Hit@5Doc={m['hitAt5Doc']}% "
            f"MRR@5Doc={m['mrrAt5Doc']} P50={p50_text}ms P95={p95_text}ms "
            f"失败={m['failureCount']}/{m['totalCount']}"
        )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="四臂重排本地离线对比工具（模型独立子进程顺序运行）")
    p.add_argument("--models-dir", default=str(Path.home() / "rerank-bench-models"), help="模型根目录")
    p.add_argument("--dataset", default=str(DEFAULT_DATASET))
    p.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    p.add_argument("--runs-dir", default="rerank-benchmark-runs", help="runs-<ARM>.jsonl 与 summary 输出目录")
    p.add_argument("--download-models", action="store_true", help="先用标准库 urllib 下载缺失模型（支持断点续传）；不带 --all/--arms/--limit 时仅下载后退出")
    p.add_argument("--run-after-download", action="store_true", help="下载完成后立即继续执行评测臂")
    p.add_argument("--force-download", action="store_true", help="覆盖已存在模型重新从头下载")
    p.add_argument("--all", action="store_true", help="顺序运行全部 5 个臂（E1/E2/E3/E4 + 补充观察 E4-pool20）")
    p.add_argument("--arms", default=None, help="逗号分隔指定臂子集，如 E1,E2,E3,E4")
    p.add_argument("--limit", type=int, default=None, help="仅跑数据集前 N 题（smoke 测试用）")
    p.add_argument("--threads", type=int, default=4, help="ONNX SessionOptions.intra_op_num_threads（默认 4）")
    p.add_argument("--timeout-seconds", type=float, default=60.0, help="单题软超时参考秒数（POSIX 可中断单题；Windows 以臂总超时硬约束）")
    p.add_argument("--arm-timeout-seconds", type=float, default=1800.0, help="单个臂子进程整体硬超时秒数（超时 kill 并如实记失败）")
    p.add_argument("--worker-arm", default=None, help=argparse.SUPPRESS)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_arg_parser().parse_args(argv)
    if args.worker_arm:
        return run_worker(args)

    sources: dict[str, str] = {}
    if args.download_models or args.force_download:
        sources = download_models(args.models_dir, force=args.force_download)
        manifest_path = Path(args.models_dir) / "downloaded-sources.json"
        manifest_path.write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"模型下载/检查完成，URL 清单写入 {manifest_path}")

    only_download = args.download_models and not (args.all or args.arms or args.run_after_download)
    if only_download:
        return 0
    return run_benchmark(args)


if __name__ == "__main__":
    raise SystemExit(main())
