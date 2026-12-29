"""run_rerank_models_local.py 纯 Python 辅助函数单测（标准库 + pytest，不 import 第三方包）。"""

from __future__ import annotations

import ast
import importlib.util
import io
import pickle
import math
import struct
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / "scripts" / "benchmark_tools" / "run_rerank_models_local.py"


def _load_runner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_rerank_models_local_under_test", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = _load_runner()


def test_top_level_imports_stdlib_only_and_lazy_third_party() -> None:
    tree = ast.parse(RUNNER_PATH.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in sys.stdlib_module_names, f"顶层导入了非标准库：{alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:
                root = node.module.split(".")[0]
                assert root in sys.stdlib_module_names, f"顶层 from 导入了非标准库：{node.module}"
    for pkg in ("numpy", "onnxruntime", "tokenizers"):
        assert pkg not in sys.modules, f"加载 runner 模块不应导入第三方包 {pkg}"


def test_length_bucket_stable_sort_and_original_indices() -> None:
    lengths = [300, 20, 150, 20, 500, 80]
    # 长度升序稳定：len=20 的原始下标 1 在 3 前 -> [1,3,5,2,0,4]
    batches = runner.length_bucket_microbatches(lengths, batch_size=4)
    assert batches == [[1, 3, 5, 2], [0, 4]]
    flat = [i for b in batches for i in b]
    assert sorted(flat) == list(range(len(lengths)))
    assert runner.fixed_size_microbatches(10, 4) == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]
    with pytest.raises(ValueError):
        runner.length_bucket_microbatches([1], 0)


def test_merge_microbatch_scores_out_of_order_completion() -> None:
    # 模拟微批按 3、1、2 顺序完成，分数仍必须按原始 index 回填
    out_of_order = [
        ([8, 9], [-3.0, -4.0]),
        ([0, 1, 2, 3], [10.0, 11.0, 12.0, 13.0]),
        ([4, 5, 6, 7], [20.0, 21.0, 22.0, 23.0]),
    ]
    merged = runner.merge_microbatch_scores(10, out_of_order)
    assert merged == [10, 11, 12, 13, 20, 21, 22, 23, -3.0, -4.0]
    with pytest.raises(ValueError, match="未回填"):
        runner.merge_microbatch_scores(2, [([0], [1.0])])
    with pytest.raises(ValueError, match="重复回填"):
        runner.merge_microbatch_scores(2, [([0], [1.0]), ([0], [2.0])])


def test_maxsim_pure_hand_computed() -> None:
    q = [[1.0, 0.0], [0.0, 1.0]]
    d1 = [[2.0, 0.0], [0.0, 3.0], [1.0, 1.0]]
    # q0=(1,0) 与 d1 内积 [2,0,1] max=2；q1=(0,1) 内积 [0,3,1] max=3 -> 总分 5
    assert runner.maxsim_score_pure(q, d1) == pytest.approx(5.0)
    d2 = [[1.0, 0.0], [0.0, 1.0]]
    # q0 max(1,0)=1，q1 max(0,1)=1 -> 总分 2
    assert runner.maxsim_score_pure(q, d2) == pytest.approx(2.0)
    assert runner.maxsim_score_pure(q, []) == 0.0


class _EvilDummy:
    pass


def _write_synthetic_torch_pt(
    pt_path: Path,
    weight_shape: tuple[int, int],
    storage_name: str = "FloatStorage",
    with_bias: bool = True,
) -> dict:
    """纯标准库生成 PyTorch zip 布局的 data.pkl 与 data/0(/data/1) 二进制存储。"""
    import collections
    import io
    import pickle
    import types

    out_dim, in_dim = weight_shape
    torch_mod = types.ModuleType("torch")
    torch_utils = types.ModuleType("torch._utils")
    storage_cls = type(storage_name, (), {"__module__": "torch", "__qualname__": storage_name})
    setattr(torch_mod, storage_name, storage_cls)

    def _rebuild_tensor_v2(storage, offset, size, stride, *_a):
        return (storage, offset, size, stride)

    _rebuild_tensor_v2.__module__ = "torch._utils"
    _rebuild_tensor_v2.__qualname__ = "_rebuild_tensor_v2"
    torch_utils._rebuild_tensor_v2 = _rebuild_tensor_v2

    class _StorageMarker:
        def __init__(self, key: str, numel: int) -> None:
            self.key = key
            self.numel = numel

    class _FakeTensor:
        def __init__(self, marker: _StorageMarker, shape: tuple[int, ...], stride: tuple[int, ...]) -> None:
            self.marker = marker
            self.shape = shape
            self.stride = stride

        def __reduce__(self):
            return (_rebuild_tensor_v2, (self.marker, 0, self.shape, self.stride))

    old_torch = sys.modules.get("torch")
    old_utils = sys.modules.get("torch._utils")
    sys.modules["torch"] = torch_mod
    sys.modules["torch._utils"] = torch_utils
    try:
        fmt_code = "e" if storage_name == "HalfStorage" else "f"
        numel_w = out_dim * in_dim
        w_vals = [0.5 + i * 0.25 for i in range(numel_w)]
        w_bytes = struct.pack(f"<{numel_w}{fmt_code}", *w_vals)

        class _StatePickler(pickle.Pickler):
            def persistent_id(self, obj):
                if isinstance(obj, _StorageMarker):
                    return ("storage", storage_cls, obj.key, "cpu", obj.numel)
                return None

        state = collections.OrderedDict()
        state["weight"] = _FakeTensor(_StorageMarker("0", numel_w), (out_dim, in_dim), (in_dim, 1))
        b_bytes = None
        if with_bias:
            b_vals = [0.1 * (i + 1) for i in range(out_dim)]
            b_bytes = struct.pack(f"<{out_dim}{fmt_code}", *b_vals)
            state["bias"] = _FakeTensor(_StorageMarker("1", out_dim), (out_dim,), (1,))

        buf = io.BytesIO()
        _StatePickler(buf, protocol=2).dump(state)
        with zipfile.ZipFile(pt_path, "w") as zf:
            zf.writestr("colbert_linear/data.pkl", buf.getvalue())
            zf.writestr("colbert_linear/byteorder", b"little")
            zf.writestr("colbert_linear/version", b"3")
            zf.writestr("colbert_linear/.data/serialization_id", b"abc")
            zf.writestr("colbert_linear/data/0", w_bytes)
            if b_bytes is not None:
                zf.writestr("colbert_linear/data/1", b_bytes)
        return {"w_bytes": w_bytes, "b_bytes": b_bytes, "w_vals": w_vals}
    finally:
        if old_torch is not None:
            sys.modules["torch"] = old_torch
        else:
            sys.modules.pop("torch", None)
        if old_utils is not None:
            sys.modules["torch._utils"] = old_utils
        else:
            sys.modules.pop("torch._utils", None)


def test_colbert_zip_extract_float32_and_shape_bytes_validation(tmp_path: Path) -> None:
    pt = tmp_path / "small_f32.pt"
    made = _write_synthetic_torch_pt(pt, (3, 4), "FloatStorage", with_bias=False)
    raw = made["w_bytes"]
    assert len(raw) == 3 * 4 * 4
    info = runner.read_colbert_linear(pt)
    assert info["weightShape"] == [3, 4] and info["inDim"] == 4 and info["outDim"] == 3
    assert info["weightDtype"] == "float32" and info["biasBytes"] is None
    assert runner.unpack_float32_le(info["weightBytes"]) == made["w_vals"]
    assert runner.extract_colbert_weight_bytes(pt) == raw
    assert runner.extract_colbert_weight_bytes(pt, rows=3, cols=4) == raw
    with pytest.raises(ValueError, match="形状校验失败"):
        runner.extract_colbert_weight_bytes(pt, rows=128, cols=1024)
    with pytest.raises(ValueError, match="4 的倍数"):
        runner.unpack_float32_le(b"\x00\x01\x02")


def test_colbert_zip_extract_fp16_with_bias_shape_inference(tmp_path: Path) -> None:
    pt = tmp_path / "small_f16.pt"
    made = _write_synthetic_torch_pt(pt, (2, 5), "HalfStorage", with_bias=True)
    assert len(made["w_bytes"]) == 2 * 5 * 2 and len(made["b_bytes"]) == 2 * 2
    info = runner.read_colbert_linear(pt)
    assert info["weightShape"] == [2, 5] and info["weightDtype"] == "float16"
    assert info["weightFormat"] == "<f2" and info["weightByteCount"] == 20
    assert info["biasShape"] == [2] and info["biasBytes"] == made["b_bytes"]
    # 显式按 float32 128*1024 的预期去校验会失败，证明字节数校验确实生效
    with pytest.raises(ValueError):
        runner.extract_colbert_weight_bytes(pt, rows=128, cols=1024)


def test_colbert_safe_unpickler_rejects_arbitrary_class(tmp_path: Path) -> None:
    evil = tmp_path / "evil.pt"
    buf = io.BytesIO()
    pickle.Pickler(buf, protocol=2).dump({"weight": _EvilDummy})
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("m/data.pkl", buf.getvalue())
    with pytest.raises(Exception):
        runner.read_colbert_linear(evil)


def test_real_colbert_file_if_downloaded_shape_and_bytes() -> None:
    pt = Path.home().parent / "AppData" / "Local" / "Temp" / "rerank-bench-models" / "colbert_linear.pt"
    # CI 环境无下载模型，直接跳过（真实文件断言在 smoke 阶段强制执行）
    if not pt.exists():
        return
    info = runner.read_colbert_linear(pt)
    assert info["weightShape"] == [1024, 1024]
    assert info["weightDtype"] == "float16" and info["weightByteCount"] == 1024 * 1024 * 2
    assert info["biasShape"] == [1024] and len(info["biasBytes"]) == 1024 * 2


def test_select_last_hidden_output_index() -> None:
    outs = [("pooled_output", ["b", 1024]), ("last_hidden_state", ["b", "s", 1024]), ("other", [2, 2])]
    assert runner.select_last_hidden_output_index(outs) == 1
    # 盲取 outs[0] 会拿到 2 维池化输出，这里正确跳到 3 维输出
    outs_unnamed = [("dense", [4, 512]), ("hidden", [4, 10, 1024])]
    assert runner.select_last_hidden_output_index(outs_unnamed) == 1
    with pytest.raises(ValueError, match="未找到"):
        runner.select_last_hidden_output_index([("x", [1, 2, 768])])


def test_top_k_indices_desc_tie_stable_and_sigmoid() -> None:
    assert runner.top_k_indices_desc([0.5, 0.9, 0.9, -1.0, 0.9], 5) == [1, 2, 4, 0, 3]
    assert runner.top_k_indices_desc([1.0, 2.0, 3.0], 10) == [2, 1, 0]
    assert runner.sigmoid_pure(0.0) == 0.5
    assert runner.sigmoid_pure(1000.0) == pytest.approx(1.0)
    assert math.isclose(runner.sigmoid_pure(2.0), 1.0 / (1.0 + math.exp(-2.0)), rel_tol=1e-12)
    assert runner.sigmoid_pure(-2.0) < 0.2


def test_validate_top_ids_checks_distinct_count_and_pool() -> None:
    pool = [10, 20, 30, 40, 50, 60]
    runner.validate_top_ids([50, 10, 60, 30, 20], pool, 5)
    with pytest.raises(ValueError, match="数量"):
        runner.validate_top_ids([10, 20], pool, 5)
    with pytest.raises(ValueError, match="重复"):
        runner.validate_top_ids([10, 10, 20, 30, 40], pool, 5)
    with pytest.raises(ValueError, match="候选池之外"):
        runner.validate_top_ids([10, 20, 30, 40, 999], pool, 5)


def test_filter_feeds_only_model_declared_inputs() -> None:
    avail = {"input_ids": [1], "attention_mask": [1], "token_type_ids": [0]}
    assert runner.filter_feeds(["input_ids", "attention_mask"], avail) == {"input_ids": [1], "attention_mask": [1]}
