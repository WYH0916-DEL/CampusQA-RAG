"""E4 ColBERT 纯函数核心：受限 colbert_linear 权重读取、多向量投影与 MaxSim 打分。

仅依赖 Python 标准库与 numpy，零网络、零 torch/transformers、零模型加载。
"""

from __future__ import annotations

import base64
import binascii
import collections
import hashlib
import io
import math
import pickle
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

_DIM = 1024
_HALF_ITEMSIZE = 2


@dataclass(frozen=True)
class ColbertLinearWeights:
    """colbert_linear 投影权重：h @ weight.T + bias，以及原始 .pt 文件字节 SHA-256。"""

    weight: np.ndarray
    bias: np.ndarray
    weight_sha256: str


class _StorageRef:
    def __init__(self, storage_type_name: str, key: str, numel: int) -> None:
        self.storage_type_name = storage_type_name
        self.key = key
        self.numel = numel


class _TensorRef:
    def __init__(
        self,
        storage: _StorageRef,
        offset: int,
        size: tuple[int, ...],
        stride: tuple[int, ...],
    ) -> None:
        self.storage = storage
        self.offset = offset
        self.size = size
        self.stride = stride


def _rebuild_tensor_stub(
    storage: _StorageRef,
    offset: int,
    size: Any,
    stride: Any,
    *_args: Any,
) -> _TensorRef:
    return _TensorRef(
        storage,
        int(offset),
        tuple(int(s) for s in size),
        tuple(int(s) for s in stride),
    )


class _SafeTorchZipUnpickler(pickle.Unpickler):
    """仅放行 OrderedDict、Storage 类型引用与 tensor 重建元数据的受限 Unpickler。"""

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
        sname = (
            storage_cls
            if isinstance(storage_cls, str)
            else getattr(storage_cls, "__name__", str(storage_cls))
        )
        return _StorageRef(str(sname), str(key), int(numel))


def _read_half_tensor_bytes(
    ref: _TensorRef,
    pkl_prefix: str,
    zf: zipfile.ZipFile,
    expected_shape: tuple[int, ...],
    label: str,
) -> bytes:
    if ref.storage.storage_type_name != "HalfStorage":
        raise ValueError(
            f"{label} 存储类型必须为 HalfStorage，实际 {ref.storage.storage_type_name}"
        )
    if tuple(ref.size) != expected_shape:
        raise ValueError(f"{label} 形状必须为 {expected_shape}，实际 {tuple(ref.size)}")
    bad_key = "/" in ref.storage.key or "\\" in ref.storage.key or ref.storage.key == ".."
    if ref.offset < 0 or bad_key:
        raise ValueError(f"{label} 存储引用非法：key={ref.storage.key!r}, offset={ref.offset}")

    expected_numel = math.prod(expected_shape)
    entry_name = f"{pkl_prefix}data/{ref.storage.key}"
    if entry_name not in zf.namelist():
        raise ValueError(f"zip 内找不到存储条目 {entry_name}")
    raw_storage = zf.read(entry_name)
    declared_storage_bytes = ref.storage.numel * _HALF_ITEMSIZE
    if ref.storage.numel < 0 or len(raw_storage) != declared_storage_bytes:
        raise ValueError(
            f"{label} 存储条目字节数 {len(raw_storage)} 与声明 numel 字节数 "
            f"{declared_storage_bytes} 不符"
        )
    start = ref.offset * _HALF_ITEMSIZE
    end = start + expected_numel * _HALF_ITEMSIZE
    chunk = raw_storage[start:end]
    if len(chunk) != expected_numel * _HALF_ITEMSIZE:
        raise ValueError(f"{label} 张量切片字节数 {len(chunk)} 与期望字节数不符")
    return chunk


def read_colbert_linear_bytes(pt_bytes: bytes) -> ColbertLinearWeights:
    """从 PyTorch zip 格式 .pt 字节中安全解析 colbert_linear weight 与 bias（fp16→fp32）。"""
    if not isinstance(pt_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("pt_bytes 必须为 bytes")
    raw_bytes = bytes(pt_bytes)
    weight_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("colbert_linear 文件不是合法的 zip") from exc

    with zf:
        pkl_names = [n for n in zf.namelist() if n.endswith("/data.pkl") or n == "data.pkl"]
        if len(pkl_names) != 1:
            raise ValueError(f"期望唯一 data.pkl，实际 {pkl_names}")
        pkl_name = pkl_names[0]
        pkl_prefix = pkl_name[: -len("data.pkl")]
        try:
            state = _SafeTorchZipUnpickler(io.BytesIO(zf.read(pkl_name))).load()
        except (pickle.UnpicklingError, EOFError, AttributeError, ImportError, IndexError) as exc:
            raise ValueError(f"data.pkl 受限反序列化失败：{exc}") from exc

        if (
            not isinstance(state, dict)
            or not isinstance(state.get("weight"), _TensorRef)
            or not isinstance(state.get("bias"), _TensorRef)
        ):
            raise ValueError("state_dict 中缺少合法的 weight/bias 张量引用")

        w_bytes = _read_half_tensor_bytes(
            state["weight"], pkl_prefix, zf, (_DIM, _DIM), "weight"
        )
        b_bytes = _read_half_tensor_bytes(state["bias"], pkl_prefix, zf, (_DIM,), "bias")

    weight = np.frombuffer(w_bytes, dtype="<f2").reshape(_DIM, _DIM).astype(np.float32)
    bias = np.frombuffer(b_bytes, dtype="<f2").reshape(_DIM).astype(np.float32)
    return ColbertLinearWeights(weight=weight, bias=bias, weight_sha256=weight_sha256)


def read_colbert_linear_file(path: str | Path) -> ColbertLinearWeights:
    """读取本地 colbert_linear.pt 文件并解析权重。"""
    return read_colbert_linear_bytes(Path(path).read_bytes())


def extract_token_multi_vec(
    hidden_row: Any,
    token_ids: Any,
    attention_mask: Any,
    weights: ColbertLinearWeights,
) -> np.ndarray:
    """按原型规则只去 j==0 的 [CLS]、保留 [SEP] 与非零 mask token，投影后逐行 L2 归一化。"""
    try:
        hidden = np.asarray(hidden_row, dtype=np.float32)
        seq_ids_len = len(token_ids)
        mask_len = len(attention_mask)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"hidden/token_ids/attention_mask 结构非法：{exc}") from exc

    if hidden.ndim != 2 or hidden.shape[1] != _DIM or hidden.shape[0] == 0:
        raise ValueError(f"hidden_row 形状必须为 (seq_len>0, {_DIM})，实际 {hidden.shape}")
    seq_len = hidden.shape[0]
    if seq_ids_len != seq_len or mask_len != seq_len:
        raise ValueError(
            f"token_ids/mask 长度 ({seq_ids_len}, {mask_len}) 与 hidden 长度 {seq_len} 不一致"
        )
    if weights.weight.shape != (_DIM, _DIM) or weights.bias.shape != (_DIM,):
        raise ValueError(
            f"weights 形状非法：weight={weights.weight.shape}, bias={weights.bias.shape}"
        )

    keep = [j for j in range(seq_len) if j != 0 and int(attention_mask[j]) != 0]
    if not keep:
        keep = [0]
    h = hidden[keep, :]
    proj = h @ weights.weight.T + weights.bias
    norms = np.linalg.norm(proj, axis=1, keepdims=True)
    return (proj / np.maximum(norms, 1e-12)).astype(np.float32)


def _to_2d_float64(vecs: Any, label: str) -> np.ndarray:
    try:
        arr = np.asarray(vecs, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 无法转换为二维数值矩阵") from exc
    if arr.ndim != 2:
        raise ValueError(f"{label} 必须为二维数组，实际维度 {arr.ndim}")
    return arr


def maxsim_score(query_vecs: Any, doc_vecs: Any) -> float:
    """float64 BLAS 矩阵乘计算 sum_i max_j (q_i · d_j)，与纯 Python float64 参考对齐。"""
    try:
        if len(query_vecs) == 0 or len(doc_vecs) == 0:
            return 0.0
    except TypeError as exc:
        raise ValueError("query_vecs/doc_vecs 必须为有长度的序列") from exc

    q = _to_2d_float64(query_vecs, "query_vecs")
    d = _to_2d_float64(doc_vecs, "doc_vecs")
    if q.shape[1] != d.shape[1]:
        raise ValueError(f"向量维度不一致：query dim={q.shape[1]} vs doc dim={d.shape[1]}")
    sim = q @ d.T
    return float(np.max(sim, axis=1).sum())


def maxsim_scores_batch(query_vecs: Any, doc_vecs_list: Any) -> list[float]:
    """对一个 query 多向量与一组候选 doc 多向量批量计算 MaxSim 分数。"""
    return [maxsim_score(query_vecs, doc_vecs) for doc_vecs in doc_vecs_list]


def encode_fp16_vectors(vectors: Any) -> str:
    """将二维多向量编码为小端 float16 字节的 base64 字符串。"""
    try:
        arr = np.asarray(vectors, dtype=np.float32)
    except (TypeError, ValueError) as exc:
        raise ValueError("vectors 无法转换为二维数组") from exc
    if arr.ndim != 2:
        raise ValueError(f"vectors 必须为二维数组，实际维度 {arr.ndim}")
    return base64.b64encode(arr.astype("<f2").tobytes()).decode("ascii")


def decode_fp16_vectors(
    data_b64: str,
    token_count: int,
    dim: int = 1024,
) -> np.ndarray:
    """严格按 token_count×dim×2 字节校验解码 base64 小端 fp16 为 float32 数组。"""
    if isinstance(token_count, bool) or not isinstance(token_count, int) or token_count < 0:
        raise ValueError("token_count 必须为非负整数")
    if isinstance(dim, bool) or not isinstance(dim, int) or dim < 0:
        raise ValueError("dim 必须为非负整数")
    if not isinstance(data_b64, str):
        raise ValueError("data_b64 必须为 base64 字符串")
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("data_b64 不是合法的 base64 编码") from exc

    expected_bytes = token_count * dim * _HALF_ITEMSIZE
    if len(raw) != expected_bytes:
        raise ValueError(f"fp16 字节数 {len(raw)} 与 token_count×dim×2={expected_bytes} 不符")
    return np.frombuffer(raw, dtype="<f2").reshape(token_count, dim).astype(np.float32)
