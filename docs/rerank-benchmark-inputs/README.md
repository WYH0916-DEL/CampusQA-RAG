# 四臂重排本地对比工具包与冻结输入数据集

本目录存放开箱即用的本地四臂重排选型对比所需的**冻结测试题**与**固定共享候选池**，配套脚本：

- 模型下载 + 独立子进程顺序执行 + 报告调度入口：`../../scripts/benchmark_tools/run_rerank_models_local.py`
- 纯标准库指标汇总模块：`../../scripts/rerank_benchmark_metrics.py`
- 纯标准库单元测试：`../../scripts/tests/test_rerank_benchmark_metrics.py`、`../../scripts/tests/test_rerank_models_local_helpers.py`

所有模型推理全部在**本机离线 CPU** 上运行，不连生产服务器、不连生产数据库，与 80 道封存盲题完全无关。

## 1. 冻结输入文件（请勿修改）

| 文件 | 行数 | SHA256（`.gitattributes` 强制 LF，防 Windows checkout 换行污染） |
|---|---|---|
| `dataset.jsonl` | 44 | `8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8` |
| `candidates.jsonl` | 44 | `20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6` |

- `dataset.jsonl` 字段：`itemKey`（`NQ01`…）、`question`、`goldChunkIds`、`goldDocIds`、`goldAnswerFacts`、`sourceTitle`、`docKind`。来源：基于生产已发布的公开制度块用 DeepSeek 改写生成，并机械校验 `answerFacts` 逐字在来源块中出现。
- `candidates.jsonl` 字段：`itemKey`、`question`、`candidates`（每项含 `chunkId`、`documentId`、`content`、`rrfScore`、`rank` 1..20）。候选由生产真实向量+全文+RRF 混合检索在只读事务中跑出，实测 chunk 级 **Recall@20 = 44/44 = 100%**。
- 两个文件均为 **UTF-8 无 BOM、LF 换行**；根目录 `.gitattributes` 含 `docs/rerank-benchmark-inputs/*.jsonl text eol=lf`。汇总模块每次运行都会重算 SHA256 并在报告中断言是否一致。

## 2. 给梁展榕的最短运行命令序列

前提：机器有 `uv` 和 Python 3.12+。模型默认下载到仓库外的临时目录（约 1.7GB，预留 ≥4GB 磁盘），临时虚拟环境建在仓库外或本地目录（**不要提交**，不改动任何 `pyproject.toml` 或 lockfile）。

### Windows（PowerShell / CMD，在仓库根目录执行）

```powershell
# 1. 在仓库外建临时 venv 并安装 3 个运行依赖（固定 tokenizers<1.0：1.0 为不兼容重写版）
uv venv "$env:TEMP\rerank-bench-venv" --python 3.12
uv pip install --python "$env:TEMP\rerank-bench-venv\Scripts\python.exe" numpy onnxruntime "tokenizers<1.0"
$py = "$env:TEMP\rerank-bench-venv\Scripts\python.exe"

# 2. 下载模型（ModelScope 优先，失败自动切 Hugging Face 兜底；断点续传）
& $py scripts/benchmark_tools/run_rerank_models_local.py `
  --download-models --models-dir "$env:TEMP\rerank-bench-models"

# 3. 一键顺序跑完 E1/E2/E3/E4 + 补充观察臂 E4-pool20（每个臂独立子进程，退出后再跑下一臂）
& $py scripts/benchmark_tools/run_rerank_models_local.py `
  --models-dir "$env:TEMP\rerank-bench-models" `
  --runs-dir "$env:TEMP\rerank-bench-runs" `
  --all --threads 4

# 产出的 summary.md / summary.json 就在 %TEMP%\rerank-bench-runs\ 下
```

也可合并成一条命令（下载后直接跑）：`& $py scripts/benchmark_tools/run_rerank_models_local.py --download-models --run-after-download --models-dir "$env:TEMP\rerank-bench-models" --runs-dir "$env:TEMP\rerank-bench-runs" --all --threads 4`。

如果选择在仓库根目录建本地虚拟环境 `.venv-rerank-bench`（记得不要提交进 git）：
- Linux/macOS 安装与解释器路径：`uv venv .venv-rerank-bench && uv pip install --python .venv-rerank-bench/bin/python numpy onnxruntime "tokenizers<1.0"`，运行用 `.venv-rerank-bench/bin/python`。
- Windows 安装与解释器路径：`uv venv .venv-rerank-bench && uv pip install --python .venv-rerank-bench\Scripts\python.exe numpy onnxruntime "tokenizers<1.0"`，运行用 `.venv-rerank-bench\Scripts\python.exe`（或 Git Bash 下 `./.venv-rerank-bench/Scripts/python.exe`）。

### Linux / macOS（在仓库根目录执行）

```bash
uv venv /tmp/rerank-bench-venv --python 3.12
uv pip install --python /tmp/rerank-bench-venv/bin/python numpy onnxruntime "tokenizers<1.0"
PY=/tmp/rerank-bench-venv/bin/python

$PY scripts/benchmark_tools/run_rerank_models_local.py \
  --download-models --models-dir /tmp/rerank-bench-models

$PY scripts/benchmark_tools/run_rerank_models_local.py \
  --models-dir /tmp/rerank-bench-models \
  --runs-dir /tmp/rerank-bench-runs \
  --all --threads 4
```

常用可选参数：
- `--limit N`：只跑数据集前 N 题（smoke 自检用；报告标题自动标注“Smoke 子集验证，非正式全量结果”）。
- `--arms E1,E2`：只跑指定臂子集（默认跑全部 5 个臂，也可显式 `--all`）。
- `--threads 4`：统一设置所有 ONNX 会话的 `intra_op_num_threads`（`inter_op_num_threads=1`，`ORT_ENABLE_ALL`，`CPUExecutionProvider`）。
- `--arm-timeout-seconds 1800`：单臂子进程整体硬超时，超时由父进程 `kill` 并如实把未产出题计为失败（P95 `+∞`），绝不伪造剩余分数。
- 如果只想用已有的 `runs-<ARM>.jsonl` 重新算指标（纯标准库，系统 Python 直接跑）：
  `python scripts/rerank_benchmark_metrics.py --runs-dir <结果目录>`

## 3. 内存安全设计（适配低空闲内存笔记本）

- 父进程通过 `subprocess.Popen(...).wait(timeout=...)` **严格串行**启动臂子进程：同一时刻最多只有 **1 个**加载模型权重的子进程存活；子进程退出后由 OS 回收全部内存，再启动下一臂。
- 禁止在同一进程里循环加载多个 ONNX 会话跑多臂（ONNX Runtime 与 numpy 内存释放不完全由引用计数即时归还）。
- E4 的 passage 多向量离线预计算在子进程内完成（只保留 `(num_tokens, 128)` float32 归一化矩阵，按唯一 chunkId 共享给 E4 / E4-pool20），其耗时单独记录，**不计入在线查询延迟**。

## 4. 五个臂的固定定义（写死在脚本中保证公平）

统一规则：主表 E1/E2/E3/E4 精排池均为 `candidates[:10]`，topK=5，按分数降序（同分按原候选顺序稳定）输出 5 个不同 `chunkId`；每题用 `time.perf_counter()` 包住该臂完整单题处理并记录 `latencyMs`；单题抛异常记 `error`、`latencyMs=None`，统计时按失败进 P95 `+∞`。

| 臂 | 模型 | 候选文本与截断 | 微批与并发 | 分数映射与排序 |
|---|---|---|---|---|
| E1 | `reranker_v2_m3`（bge-reranker-v2-m3 ONNX int8） | 前 300 字符，`max_length=512` | 顺序 4 条微批（4+4+2），`ThreadPoolExecutor(max_workers=2)` | logit → sigmoid `[0,1]`，按原始候选 index 回填后降序 |
| E2 | 同 E1（同权重不重训） | **不截 300 字**，`enable_truncation(256)`，微批内 `enable_padding()` 补最长 | 按每条 `len(ids)` token 长度升序稳定排序后切 4 条微批（4+4+2），并发 2 | 分数按原始 index 映射回原候选（不串位），sigmoid 后降序 |
| E3 | `reranker_base`（bge-reranker-base ONNX int8） | 与 E1 完全一致（300 字、512 token、池 10） | 与 E1 完全一致（微批 4、并发 2） | 与 E1 完全一致（正交“只换模型”对比） |
| E4 | `bge_m3`（Xenova bge-m3 ONNX int8，`last_hidden_state` 三维 1024 维输出） | query / passage 均 `max_length=512` tokenize，跳过位置 0 CLS 与非 attention_mask padding | 离线批量预编码全部唯一 chunk → 投影 `h @ W.T + bias` → 逐 token L2 归一化 | 在线编码 query → 对池内候选算 NumPy MaxSim `sum(Q @ D.T 每行 max)` → 降序取前 5 |
| E4-pool20（补充观察） | 同 E4 | 同 E4 | 复用同份离线预计算向量 | 打分方式同 E4，候选池改为全部 **20** 条；只在“扩展观察：池大小对 Late Interaction 的影响”小节展示，不进主四臂排名 |

E4 的 ColBERT 投影参数来自官方 `BAAI/bge-m3` 的 `colbert_linear.pt`（PyTorch zip 序列化）：
- **实测真实权重规格（已下载核验）**：`data.pkl` 声明 `weight` 为 `torch.HalfStorage`（float16，2 字节/元素）形状 **`(1024, 1024)`**，存储在 `colbert_linear/data/0`（`2,097,152` 字节 = `1024×1024×2`）；另有 `bias` 形状 `(1024,)` 在 `colbert_linear/data/1`（`2,048` 字节）。注意这与常见的“128 维 ColBERT 压缩头、float32 128×1024”假设**不同**——官方 BGE-M3 多向量头实际输出 **1024 维**。
- **纯标准库读取（不引入 torch）**：`zipfile` 解压 `data.pkl` 后用自定义受限 `pickle.Unpickler`（白名单仅放行 `collections.OrderedDict`、`torch.*Storage`、`torch._utils._rebuild_tensor*`，重写 `persistent_load` 不构造 torch 对象）读取真实 `dtype/shape/stride/numel`，按 `itemsize` 对 `data/<key>` 原始字节做精确切片与字节数校验；测试覆盖 float32/float16 两种合成 zip 与真实文件形状断言。
- **投影公式**：runner 内用 `numpy.frombuffer(..., dtype='<f2').astype(np.float32).reshape(1024, 1024)` 还原 `W`（float16 存储转 float32 计算），bias 同理转 float32，计算 `colbert_vec = token_hidden @ W.T + bias` 并逐 token L2 归一化（与官方 FlagEmbedding `_colbert_embedding` + `F.normalize` 一致；参考 `FlagEmbedding/finetune/embedder/encoder_only/m3/modeling.py`）。本工具 MaxSim 采用题目指定的 `sim.max(axis=1).sum()` 求和（官方额外除以 query 有效 token 数与 temperature，二者对同一道题内排序是常数缩放，不影响 topK 顺序）。

## 5. 模型下载 URL（ModelScope 优先，HF 兜底）

下载器使用标准库 `urllib.request` 流式写入 `<文件名>.part`，支持 `.part` 断点续传（HTTP `Range`，服务端不支持 Range 自动回退重写）；已存在且大小达标的文件自动跳过；完成后 `os.replace` 原子改名，并校验非 HTML、大小合理。每个文件旁写 `<文件名>.url.txt` 记录实际来源 URL，汇总在 `<models-dir>/downloaded-sources.json`。加 `--force-download` 可覆盖重来。

| 固定子路径 | ModelScope 主 URL | Hugging Face 兜底 URL |
|---|---|---|
| `reranker_v2_m3/model_int8.onnx` | `https://www.modelscope.cn/models/onnx-community/bge-reranker-v2-m3-ONNX/resolve/master/onnx/model_int8.onnx` | `https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/main/onnx/model_int8.onnx` |
| `reranker_v2_m3/tokenizer.json` | `https://www.modelscope.cn/models/onnx-community/bge-reranker-v2-m3-ONNX/resolve/master/tokenizer.json` | `https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/main/tokenizer.json` |
| `reranker_v2_m3/tokenizer_config.json`（可选备用） | `https://www.modelscope.cn/models/onnx-community/bge-reranker-v2-m3-ONNX/resolve/master/tokenizer_config.json` | `https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/main/tokenizer_config.json` |
| `reranker_base/model_int8.onnx` | `https://www.modelscope.cn/models/onnx-community/bge-reranker-base-ONNX/resolve/master/onnx/model_int8.onnx` | `https://huggingface.co/onnx-community/bge-reranker-base-ONNX/resolve/main/onnx/model_int8.onnx` |
| `reranker_base/tokenizer.json` | `https://www.modelscope.cn/models/onnx-community/bge-reranker-base-ONNX/resolve/master/tokenizer.json` | `https://huggingface.co/onnx-community/bge-reranker-base-ONNX/resolve/main/tokenizer.json` |
| `reranker_base/tokenizer_config.json`（可选备用） | `https://www.modelscope.cn/models/onnx-community/bge-reranker-base-ONNX/resolve/master/tokenizer_config.json` | `https://huggingface.co/onnx-community/bge-reranker-base-ONNX/resolve/main/tokenizer_config.json` |
| `bge_m3/model_int8.onnx` | `https://www.modelscope.cn/models/Xenova/bge-m3/resolve/master/onnx/model_int8.onnx` | `https://huggingface.co/Xenova/bge-m3/resolve/main/onnx/model_int8.onnx` |
| `bge_m3/tokenizer.json` | `https://www.modelscope.cn/models/Xenova/bge-m3/resolve/master/tokenizer.json` | `https://huggingface.co/Xenova/bge-m3/resolve/main/tokenizer.json` |
| `colbert_linear.pt` | `https://www.modelscope.cn/models/BAAI/bge-m3/resolve/master/colbert_linear.pt` | `https://huggingface.co/BAAI/bge-m3/resolve/main/colbert_linear.pt` |

## 6. 指标口径（纯标准库，CI 无第三方包可测）

`scripts/rerank_benchmark_metrics.py` 直接复用 `scripts/g5a_eval_core.py` 的最近秩分位数实现：

- **Hit@5 Chunk**：`topChunkIds` 含任一 `goldChunkIds` 的题数占比（分母为全部对齐题数，失败题计未命中；百分比保留 2 位小数）。
- **Hit@5 Doc**：`topChunkIds` 经 `candidates.jsonl` 的 `chunkId→documentId` 映射后含任一 `goldDocIds` 的占比。
- **MRR@5 Doc**：前 5 条中首个命中 `goldDocIds` 的名次倒数均值（未命中记 0）。
- **top5OverlapWithE1**：逐题 `|Top5(当前臂) ∩ Top5(E1)|` 的均值（0~5 个重合个数），并附平均 Jaccard `mean(|∩|/|∪|)`。
- **延迟**：`totalCount`、`successCount`、`failureCount`（`error != null` 或 `latencyMs is None` 或缺行）、`p50Ms`、`p95Ms`。失败/缺题按 `+∞` 参与升序第 `ceil(q*N)` 个最近秩计算：P95 为 `+∞` 时 JSON 写 `p95Ms: null, p95IsInfinite: true`，Markdown 显示 `+∞`。另附 `successOnlyP50Ms` / `successOnlyP95Ms`，明确标注**“仅成功样本参考，不作主判据”**。
- **itemKey 对齐纪律**：同一臂内重复 itemKey 或出现不在期望题集内的未知 itemKey 直接抛 `ValueError`；缺题自动补 `MISSING_ITEM` 失败行计入 `failureCount`。
- **超时口径**：POSIX 平台单题超 `--timeout-seconds` 用定时信号中断并记失败；Windows 无安全线程强杀机制，采用单题完成后记录实际 `latencyMs`（超过软预算标 `overSoftTimeout: true` 供观察）+ 单臂整体 `--arm-timeout-seconds` 子进程硬超时 kill 的可靠方案，所有慢题均如实报告。

## 7. 局限性说明

本对比在统一测试机的本地 CPU 环境下横向比较重排阶段，候选池为固定前 20/10 条；绝对耗时随硬件变化，**不等同于线上 2 核服务器的端到端延迟**，选型后需在目标线上环境实测复核绝对延迟；E4 为本仓库自实现的原型 Late Interaction 打分，非官方 PLAID 索引。
