# E4 MaxSim + BM25 融合重排详细设计（Issue #192 阶段2）

> 作者：梁展榕（@DGLZR）｜主评：@incc-11（廖沅恒，若忙超 30 分钟按规则顺延 @AEngr-Koria）｜终审：@WYH0916-DEL（王祎豪）
> 日期：2026-12-30｜代码基线：`origin/main = 34b4f2d4a94fe3738d0c2399c31efcf92012ea08`
> 状态：**纯离线研究 + 企业级详细设计，待评审；不含业务实现代码，不改变线上/生产。**
> 红线：不触碰 G5-A 80 封存盲题/金标/runs/组名映射；不调用付费外部 API；不连接生产库；不改线上配置/进程；设计评审通过前不写生产实现代码；不向 main 直推；七键 `configSnapshot`（D-14）不加键；84 个 HTTP 接口不变；混合分不套原 `rerankThreshold=0.35`。

相关文件（本 PR 一并提交，全部为公开非盲数据、纯离线设计/脚本/聚合结果）：

- 实验脚本：[e4_maxsim_local.py](../scripts/research_tools/e4_maxsim_local.py)、[rag_fusion_bench.py](../scripts/research_tools/rag_fusion_bench.py)、纯单测 [test_rag_fusion_bench.py](../scripts/research_tools/test_rag_fusion_bench.py)
- 公开非盲留出集：[holdout.jsonl](rerank-benchmark-inputs/holdout.jsonl)、构造说明 [holdout.md](rerank-benchmark-inputs/holdout.md)
- 结果：[fusion_result.json](rerank-benchmark-results/fusion/fusion_result.json)、[fusion_single_result.json](rerank-benchmark-results/fusion/fusion_single_result.json)、E4 元数据 [e4_maxsim_meta.json](rerank-benchmark-results/fusion/e4_maxsim_meta.json) / [e4_single_meta.json](rerank-benchmark-results/fusion/e4_single_meta.json)
- 承接：[E4 ColBERT 多向量重排工程化详细设计](E4-ColBERT多向量重排工程化详细设计.md)、[RAG 全网/GitHub 优化调研与本机验证报告](RAG全网优化调研与本机验证报告.md)、[企业级软件开发基线 v1.0](CampusQA-RAG-企业级软件开发基线-v1.0.md)

---

## 0. 结论摘要（给评审先看）

1. **实验已跑通，但结论不是“E4 融合一定更好”**。在 44 题公开非盲调参集固定前 10 池上：纯 BM25 `Hit@5 Chunk 100% / MRR .9773`；纯 E4 MaxSim `97.73% / .9508`；E4+BM25 RRF(k=60) `100% / .9621`；原 RRF 基线 `97.73% / .9337`。在 40 题公开非盲留出集（全 386 公开块排序）上：E4 `97.5% / .9708`、BM25 `97.5% / .9875`、E4+BM25 RRF(k=60) `97.5% / 1.0000`；全部方法空证据题数 **0**。
2. **量纲结论**：按预先写定的选权规则（44 题固定池 MRR 为主、平局取更小 E4 权重），加权 rank / min-max / z-score 的最优权重都落在 `w_E4=0`（退化为纯 BM25）；44 题固定池**无法识别正 E4 权重**。留出集上的非零权重（如 min-max `w=.6~.8`）可达 `100% / 1.0`，但权重未参与选权，只能作为后续假设，不能包装成调参收益。
3. **编码口径的重大发现**：E4 int8 的块向量对同批 padding 长度数值敏感。阶段1原型顺序/批次（batch=8）可精确复现 `runs-E4.jsonl`（44/44 top5 一致）；改为**单块独立编码（batch=1，无跨块 padding）**后，84 题中有 66 题全 386 块 top5 发生变化，最大分数差 1.184。由此：RRF(k=60) 在两种口径下都稳健（留出集 MRR 均 1.0）；但 min-max/z-score 的选权从 `w=0` 跳变为 `w=.8/.9`（单条口径下 min-max `w=.8` 调参 MRR .9886、留出集 `100% / 1.0`）。**结论：先锁定 E4 预编码确定性规范（推荐单块独立编码），再谈分数归一权重；RRF(k=60) 作为当前默认融合。**
4. **推荐落地形态：分两阶段，不把 BM25 当最终替代**：
   - **阶段 A（可独立先上、轻量）**：在现有 `apply_rerank` 槽位增加 `bm25_rrf` 引擎（进程级开关，默认关闭）。候选池内局部 BM25 + 原 RRF 线性融合（`alpha=0.3`），无需 E4 模型/缓存/迁移；44 题固定池局部实测 `Hit@5C 100% / MRR .9659`，P50/P95 约 `7.7/8.6 ms`。可作为快速止血、回滚与 E4 不可用时的兜底，**不宣称替代 E4**；其留出集证据仅为纯 BM25 代理（`97.5% / .9875`），因为没有留出集的原始 RRF 分数。
   - **阶段 B（目标形态，等 #168 E4 缓存链）**：复用 #168 PR-2/3 的 8081 查询编码、`chunk_colbert_vectors` 缓存表与预编码 worker、PR-4 的 `RERANK_ENGINE`/整池回退，在 `apply_rerank` 增加 `e4_maxsim_bm25_rrf` 融合分支（E4 MaxSim 与池内 BM25 的 RRF，`k=60`，**无分数阈值**）。该形态不重复造缓存、不新增表/迁移/外部接口。默认仍为 `bge_reranker_v2_m3`，经更大留出集与灰度后再决定是否切换默认。
   - **工程诚实结论**：若目标是“尽快拿到比原 RRF 更高的池内 Hit@5 且成本低”，阶段 A 可独立上线；若目标是“语义+词法互补的最终重排”，必须等 E4 缓存链并接受其预编码/缓存成本，且当前 44+40 题证据只支持把 RRF 作为候选默认，不支持用固定归一权重替换 BM25/默认 bge。
5. **合规**：84 接口不变；`RAG_CONFIG_KEYS` 七键一字不改（`configSnapshot` 不新增键）；新开关/权重/阈值只在进程级 Settings；混合分不套 `0.35`；正常融合路径始终保留 `min(top_k, pool_size)` 条、无分数截断，空证据题数 0；E4 异常按 #168 设计整池原子回退原版 bge，禁止混池；回退开关 `RERANK_ENGINE` 默认 `bge_reranker_v2_m3`。

---

## 1. 范围与当前主链对齐（只读实读，`main=34b4f2d4`）

### 1.1 现状关键事实

- **七键严格白名单**：`Backend/shared/src/campusqa_shared/rag/config.py:10-38`，`RagConfig` 仅 `topK/similarityThreshold/rerankThreshold/rerankEnabled/faqHitThreshold/contextTurns/temperature`，`extra="forbid"`，`parse_rag_config_submission` 以 `set(payload)==set(RAG_CONFIG_KEYS)` 整组校验；`rerank_threshold=0.35` 是 bge-sigmoid 语义（`config.py:17`）。基线 §5.4（`docs/CampusQA-RAG-企业级软件开发基线-v1.0.md:468-480`）与 D-14（`:1309`）禁止扩键。
- **重排同槽位**：`Backend/shared/src/campusqa_shared/rag/rerank.py:416 apply_rerank`；当前 `score_kind` 支持 `sigmoid`（默认）与 `maxsim_raw`（#168 PR-1 已合入，`:443-513`）。`rerank_enabled=false` 走 fusion-only（`:457-470`）；`candidate_limit` 截池（`:455`）；sigmoid 分支 `filtered = ... s >= config.rerank_threshold`（`:541`）；默认/异常/降级行为均有现有测试。`maxsim_raw` 分支**不调用 `_sigmoid`**、要求显式有限阈值、失败抛 `RerankUnavailableError` 由调用方整池回退（`:472-513`）。
- **实际调用点**：`Backend/user-client/app/modules/chat/ask_service.py:1049-1133`：`apply_rerank(...)` 在融合/政策过滤/澄清/空候选处理之后、verify 之前；`rerank_candidate_limit` 从 Settings 读取（`:1052`）；`RerankDegradedFailure` 分支 `:1086-1108`；`trace.rerank` 写于 `:1114-1123`；`build_candidate_snapshots(...)` 于 `:1124-1133`；`configSnapshot` 在 `:1482-1484` 仅输出七键快照。
- **进程级 Settings**：`Backend/user-client/app/core/config.py:59-76` 已有 `embedding_model/reranker_model/reranker_base_url/rerank_timeout_seconds/rerank_candidate_limit/rerank_micro_batch_size/rerank_max_concurrency/rag_rrf_k/rag_fusion_limit` 等，说明“算法开关/预算放 Settings、七键只管 A07”符合现行结构。
- **E4 已有资产**：#168 PR-1 已合入（main 含 `campusqa_shared/rag/colbert.py`：maxsim、fp16 base64 编解码、受限权重读取，行 `131/175/220/241/252`；`apply_rerank` 的 `maxsim_raw` 分支）。**#168 PR-2/3/4 在当前 main 尚未合并**；本设计不重复实现其缓存/8081 客户端/查询编码，只定义边界与融合分支。
- **基线 §5.5**（`:488-525`）：RRF k=60 分只用于选候选；重排后按分数降序取 `≤topK`；故障与主动关闭分离（D-12）。本设计在相同槽位内扩展，不改这些总则。

### 1.2 本阶段非目标

- 不修改任何在线业务代码、`pyproject.toml`/`uv.lock`、迁移、七键、`api-todo.csv`/`requirements-traceability.csv`/`delivery-plan.csv` 或生成物；不部署、不重启、不碰生产库/生产机。
- 不设计/实现 8081 扩展服务、`chunk_colbert_vectors` 迁移、查询缓存（归 #168 PR-2/3/4）；不重复造 E4 缓存。
- 不把 BM25 作为唯一最终答案：BM25 只是轻量独立阶段/词法通道，最终目标仍是 E4 语义 + BM25 词法融合。

---

## 2. 数据、环境与评测口径

### 2.1 公开非盲数据集与留出集

| 数据集 | 规模 | 用途 | SHA-256 |
|---|---:|---|---|
| `docs/rerank-benchmark-inputs/dataset.jsonl`（阶段一冻结） | 44 题 | 调参/选权 | `8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8` |
| `docs/rerank-benchmark-inputs/candidates.jsonl`（阶段一冻结） | 44×前 20，386 个唯一公开块 | 候选池/块正文 | `20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6` |
| `docs/rerank-benchmark-inputs/holdout.jsonl`（本阶段新建） | 40 题 / 31 金标块 / 16 文档 | 留出验证（不参与选权） | `0fa390ed72a6f93eba50a83267d676014121825cb169b5087e79e1be3f7652ad` |

**留出集构造摘要**（全文见 [holdout.md](rerank-benchmark-inputs/holdout.md)）：

- 来源严格限定为 `candidates.jsonl` 中出现的 386 个公开唯一块（来自公开非盲 44 题的原候选池）；**未读取/未复制 G5-A 盲题、金标、runs、组名映射**。
- 人工阅读公开块，选出与 44 题不重叠的 31 个可独立设问块，自写 40 个中文自然问句；每题 1 个金标块/文档；每题的 `sourceQuotes` 去空白后为对应块正文的精确子串（构造脚本逐条断言）。
- 去重：`itemKey` H01–H40 与 NQ01–NQ44 无交集；40 题面与 44 题无精确重复，字符二元组 Jaccard 最大 **0.224**（无 ≥0.30 近似对）；留出金标块与 44 题金标块交集 **0**；题长 14–53 字。
- **口径**：留出集评测候选全集 = 公开 386 块，各方法对 386 块全排序取 Top5。因金标块取自这 386 块，`Recall@386 = 100%` 是构造使然；留出集**只衡量排序**，不衡量召回覆盖率，不能替代真实盲评/线上召回评估。
- **偏置披露**：本集非盲，命题使用了原文术语/数字，对词法 BM25 有字面偏置；40 题每题=2.5pp，微小差异（<1 题）不具统计显著性；需扩大题量、加入同义改写题后再用于默认切换决策。

### 2.2 44 题调参集口径

- **主口径（与阶段一可比）**：固定前 10 候选池（`candidates.jsonl` 每题前 10），Top5；沿用阶段一主表口径。
- **附加全 386 敏感性**：同一 44 题在 386 公开块上排序，仅作口径对照，不用于选权。
- 选权只在 **44 题固定前 10 池** 上进行；随后冻结参数，在留出集评估。留出集全权重网格仅作事后敏感性，标注 `exploratory_on_holdout=true`，不参与选权。
- 选权规则（脚本写死）：`MRR@5 Doc` 优先 → `Hit@5 Chunk%` → `Hit@5 Doc%`；权重平局取更小 E4 权重；RRF k 平局取更接近 60。

### 2.3 E4 模型、文件与运行环境

| 文件 | 大小（字节） | SHA-256 |
|---|---:|---|
| `bge_m3/model_int8.onnx` | 568,456,694 | `a206e10e995aa2a833924bcd725ba5dd6c3425cd34bac3cf2b5677cd2a1c51d6` |
| `bge_m3/tokenizer.json` | 17,082,821 | `6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790` |
| `colbert_linear.pt` | 2,100,674 | `19bfbae397c2b7524158c919d0e9b19393c5639d098f0a66932c91ed8f9abb` |

- 离线实验环境：12 逻辑核 Windows（Intel64 Family 6 Model 165），Python 3.13.12，onnxruntime 1.23.2，tokenizers 0.22.1，numpy 2.6.0；CPUExecutionProvider，intra-op 8 线程，inter-op 1。
- 模型权重未入库；仅记录来源/大小/SHA-256，脚本通过 `--models-dir` 加载本地权重。未调用任何付费外部 API。
- E4 算法与 #168 PR-1 原型一致：`_extract_multi_vec` 去 `[CLS]`（j=0）、保留 `[SEP]` 与非零 attention_mask token，投影 `h @ W.T + b`、逐行 L2 归一化，再用 `MaxSim = Σ_i max_j (q_i·d_j)`（float32 查询×文档，参考 `campusqa_shared/rag/colbert.py` 语义）。本机原型在 `scripts/benchmark_tools/run_rerank_models_local.py` 同源实现。

### 2.4 指标定义

- `Hit@5 Chunk`：Top5 中任一块 ID ∈ 金标块；`Hit@5 Doc`：Top5 中任一块所属文档 ∈ 金标文档；`MRR@5 Doc`：第一个金标文档命中名次的倒数（分题取均值）。
- `P50/P95`：单题耗时，失败计 `+∞` 的口径（同阶段一 `timing_stats`）；本阶段所有运行失败数 0，`p95IsInfinite=false`。
- `空证据题数`：某题 Top5 为空的数量；脚本对每个方法强制断言为 **0**，否则抛错。
- 延迟拆分：BM25 单题实测；E4 含 query ONNX forward + MaxSim；融合含 BM25+融合计算；对于 E4 融合方法，总延迟 = 实测 E4 部分 + BM25 部分 + 融合部分。**均为本机进程内耗时，不含跨机 HTTP RTT、缓存查询/数据库 RTT、SSE 排队；不能直接当线上 SLA**。

---

## 3. 本机离线融合实验

### 3.1 方法定义

**BM25（本阶段）**：

- 分词与生产 `Backend/ctr-client/app/modules/documents/parsing.py::search_tokens` 等价：ASCII/数字/下划线词元整体保留，中文连续串切二元（单字保留）；不额外去停用词（比阶段1 纯中文二元/去停用词口径更贴近生产，因此数值不可直接与阶段1 C 行横比）。
- BM25 `k1=1.5, b=0.75`；主实验为全 386 块 IDF（用于与全 386 留出评估一致）；调参固定池另报**候选池内局部 IDF**（生产零索引可行形态）。
- 所有方法按 `(-score, chunkId)` 稳定排序取 Top5。

**E4 MaxSim**：见 §2.3；`score_kind="maxsim_raw"` 原始分，无 sigmoid、无阈值截断（本实验全部保留 Top5；`empty=0`）。

**融合族**（`e4` 与 `bm25` 均在当前候选池内取原始分/名次）：

| 族 | 定义（每题独立） | 备注 |
|---|---|---|
| `rrf` | `1/(k+rank_e4) + 1/(k+rank_bm25)`，1-based rank；`k∈{10,30,60,100}` | 秩融合、无权重、无阈值 |
| `weighted_rank` | `w·(N-rank_e4)/(N-1) + (1-w)·(N-rank_bm25)/(N-1)`，`w∈{0,.1,…,1}` | 加权秩融合（Borda 归一） |
| `minmax` | 每路先 `(s-min)/(max-min)`（全相等/零跨度记 0），再 `w·e4n+(1-w)·bm25n` | 分数归一 |
| `zscore` | 每路先 `(s-mean)/std`（总体 std，0 记 0），再线性加权 | 分数归一 |
| `bm25_rrf_phase1` | 固定池内 `alpha·norm(BM25)+(1-alpha)·norm(RRF原分)` | 阶段1 C 风格对照（全语料 BM25） |
| `bm25_pool_local` | 池内局部 IDF 的 BM25 + 原 RRF 线性融合 | **生产可行轻量形态**（无全库词索引） |

**不对照项**：E1 原版交叉编码器只在 44 题保留阶段一冻结参考值（`Hit@5C 95.45% / Hit@5D 100% / MRR .9886 / P50 3574.30ms / P95 4162.53ms`），未在留出集重跑（其推理成本约百倍且不属本阶段融合目标）；所有 E4/融合均在同一模型中对照。

### 3.2 主表 A：44 题调参集，固定前 10 候选池（与阶段一对齐口径）

数据来自 `fusion_result.json`（`e4` 为与阶段一参考对齐的 batch=8 预编码；见 §3.5）。P50/P95 为干净单跑（无并发下载），四舍五入到 ms；空证据题均 0。

| 方法 | 参数 | Hit@5C | Hit@5D | MRR@5D | P50 ms | P95 ms | 空证据 |
|---|---|---:|---:|---:|---:|---:|---:|
| 原 RRF Top5（基线） | — | 97.73% | 100% | .9337 | 0.0 | 0.0 | 0 |
| E1 交叉编码器（阶段一冻结参考，非本机复跑） | sigmoid 0.35 | 95.45% | 100% | .9886 | 3574.30 | 4162.53 | 0 |
| 纯 E4 MaxSim（不截断） | — | 97.73% | 100% | .9508 | 90.76 | 121.92 | 0 |
| 纯 BM25（全 386 语料 IDF，池内排序） | k1=1.5,b=.75 | **100%** | 100% | **.9773** | 2.59 | 4.23 | 0 |
| BM25+原 RRF（全语料 BM25） | alpha=.3 | 97.73% | 100% | .9773 | 2.61 | 4.25 | 0 |
| BM25+原 RRF（全语料 BM25） | alpha=.5 | 100% | 100% | .9773 | 2.61 | 4.25 | 0 |
| BM25+原 RRF（全语料 BM25） | alpha=.7 | 100% | 100% | .9773 | 2.61 | 4.25 | 0 |
| BM25+原 RRF（池内局部 BM25，**生产可行**） | alpha=.3 | 100% | 100% | .9659 | 7.67 | 8.56 | 0 |
| BM25+原 RRF（池内局部 BM25） | alpha=.5 | 100% | 100% | .9545 | 7.61 | 8.61 | 0 |
| BM25+原 RRF（池内局部 BM25） | alpha=.7 | 100% | 100% | .9545 | 7.55 | 8.43 | 0 |
| 纯 BM25（池内局部 BM25，**生产可行**） | alpha=1.0 | 100% | 100% | .9508 | 7.56 | 8.44 | 0 |
| **E4+BM25 RRF（预注册选择）** | k=60 | 100% | 100% | .9621 | 93.27 | 124.55 | 0 |
| 加权 rank（预注册选择） | w_E4=0 | 100% | 100% | .9773 | 93.28 | 124.57 | 0 |
| min-max（预注册选择） | w_E4=0 | 100% | 100% | .9773 | 93.28 | 124.56 | 0 |
| z-score（预注册选择） | w_E4=0 | 100% | 100% | .9773 | 93.30 | 124.58 | 0 |

> 读法：在 44 题固定前 10 池里，**BM25 单一词法通道已经非常强**（Hit@5C 100%），纯 E4 和 RRF 在 Hit@5C 上没有超过 BM25；E4 只在 E1 的 MRR 参考（.9886）之下作为语义候选。生产可行的池内局部 BM25 虽 MRR 略低于全语料 IDF 版，但 Hit@5C 同为 100%，证明“零新索引、候选池内重算 BM25”足够作为轻量底座。

### 3.3 主表 B：40 题公开非盲留出集，全 386 公开块（冻结参数）

数据来自 `fusion_result.json` 主表；参数按 §3.2 在 44 题上选择后冻结，不在留出集调参。所有方法 P50/P95 包含全 386 块搜索/打分（比线上仅重排前 10~20 池更重），**仅作横向对照，不代表线上延迟**。

| 方法 | 冻结参数 | Hit@5C | Hit@5D | MRR@5D | P50 ms | P95 ms | 空证据 |
|---|---|---:|---:|---:|---:|---:|---:|
| 纯 E4 MaxSim | 无 | 97.50% | 100% | .9708 | 308.73 | 805.94 | 0 |
| 纯 BM25（全语料 IDF） | k1=1.5,b=.75 | 97.50% | 100% | .9875 | 4.24 | 6.12 | 0 |
| **E4+BM25 RRF** | k=60 | 97.50% | 100% | **1.0000** | 315.10 | 810.30 | 0 |
| 加权 rank | w_E4=0 | 97.50% | 100% | .9875 | 316.14 | 811.35 | 0 |
| min-max | w_E4=0 | 97.50% | 100% | .9875 | 315.05 | 810.25 | 0 |
| z-score | w_E4=0 | 97.50% | 100% | .9875 | 315.58 | 810.71 | 0 |

- 40 题留出集 Top5C 命中数：E4=39、BM25=39、RRF(k=60)=39；**Hit@5C 没有拉开差距**。RRF 的 MRR 1.0000 比 BM25 .9875 仅多约 0.5 题名次（40 题中一题从 rank2→rank1），属微弱差异。
- **互补性案例（可解释）**：
  - `H08`（中期考核“黄牌警告”分数段）：纯 BM25 Top5 漏掉金标块 30；E4 与 RRF 命中；min-max w=.8 也命中。
  - `H09`（两门必修不及格直接定为何等级）：纯 E4 与 RRF(k=60) 漏掉金标块 30；纯 BM25 命中；min-max w=.8 命中。
  - `H25`（公共选修课可否缓考）：BM25 将金标块 69 排第 2，E4/RRF 排第 1，导致 BM25 MRR 损失 0.5/40。
  - 说明语义通道与词法通道确实互补，但当前规模下只体现在 1~2 道题上，不足以证明融合显著优于单一 BM25。

### 3.4 量纲与权重网格（44 题选权，留出集只作敏感性）

**44 题固定前 10 池**（`fusion_result.json`，batch=8）：

| w_E4 | weighted_rank MRR | minmax MRR | zscore MRR | RRF k MRR |
|---:|---:|---:|---:|---:|
| 0.0 | .9773 | .9773 | .9773 | k=10: .9621 |
| 0.1 | .9773 | .9773 | .9773 | k=30: .9621 |
| 0.2 | .9773 | .9773 | .9773 | k=60: .9621 |
| 0.3 | .9773 | .9773 | .9773 | k=100: .9621 |
| 0.4 | .9773 | .9773 | .9773 | |
| 0.5 | .9621 | .9773 | .9773 | |
| 0.6 | .9621 | .9773 | .9773 | |
| 0.7 | .9508 | .9735 | .9773 | |
| 0.8 | .9508 | .9621 | .9621 | |
| 0.9 | .9508 | .9621 | .9621 | |
| 1.0 | .9508 | .9508 | .9508 | |

- 44 题固定池上，**minmax 在 w∈[0,.6] 是平局平台**（MRR .9773 = 纯 BM25）；zscore 在 w∈[0,.7] 平局；weighted_rank 在 w∈[0,.4] 平局。预先写定的“平局取更小 E4 权重”使三者都选 `w=0`。这不是说归一化融合无潜力，而是 **44 题样本对权重不可识别**：任何正权重都没有在调参集上严格超过 BM25；若人为选 w=.3/.5，则不是数据选出的，不能称选优。
- 留出集事后敏感性（`exploratory_on_holdout=true`，**不用于选权**）：
  - min-max：`w=.2~.5 → 97.5% /.9875`，`w=.6~.8 → 100% /1.0`，`w=.9 → 97.5%/1.0`，`w=1.0 → 97.5%/.9708`；z-score 与 min-max 几乎相同。
  - weighted_rank：`w=.3 → 100% /.9875`，`w=.5 → 97.5% /1.0`，其余 .9875 附近。
  - RRF：k=10 `100% /1.0`；k=30/60/100 `97.5% /1.0`。k=10 是事后观察，不能据此改选 k；冻结 k=60 仍得 MRR 1.0。
- **选权依据结论**：秩融合（RRF k=60）跨样本/编码口径稳定（无需校准量纲）；分数归一化对权重选择敏感且 44 题无法稳定识别；**默认选 RRF(k=60)，不把标准化权重写入默认**。若未来扩大留出集（≥100~200 题独立非盲、不参与选权）后 minmax `w=.8` 仍稳定占优，再提配置变更。

### 3.5 关键工程审计：E4 int8 批次/填充敏感性与确定性规范

**现象（本机实测）**：

1. 第一阶段原型 `scripts/benchmark_tools/run_rerank_models_local.py` 对 386 块按 `candidates.jsonl` 首次出现顺序、以 `batch_size=8` 动态 padding 预编码；本阶段按同一顺序/批次复跑得到 `runs-E4.jsonl` 固定前 10 池 top5 **44/44 完全一致**（`e4_maxsim_meta.json`）。若改用 chunkId 排序后按 batch=8 预编码，仅 15/44 top5 一致——说明同一块与不同长度块同批、padding 长度变化会改变向量/分数。
2. 诊断：chunk57 单独编码 MaxSim 8.7499；与 7 个短/中块同批为 8.7466（对齐阶段1参考）；与另一块成对批次为 8.6912；差异来自同批 padding 长度（tokenizer 默认动态 padding；即使 attention_mask 屏蔽，ONNX int8 内核在该导出下仍产生批次相关数值）。
3. 单块确定性复测：`batch_size=1`（每块独立编码、无跨块 padding）预编码 386 块用 170.3s（比 batch=8 的 230.9s 更快，因无填充计算）；84 题全 386 块与 batch=8 参考相比仅 **18/84** 题 top5 相同，最大绝对分数差 **1.184**。`e4_single_meta.json` 的 sanity 为 12/44（相对阶段1 `runs-E4`），这是批次变化导致，不是执行错误。

**对融合选权的影响（`fusion_single_result.json` 对照）**：

| 口径 | 44 题固定池选出的 RRF | 44 题选出 weighted_rank | 44 题选出 minmax | 44 题选出 zscore | 留出集 RRF(k=60) | 留出集 minmax | 留出集 zscore |
|---|---|---|---|---|---|---|---|
| batch=8 复现阶段1 | k=60；MRR .9621 | w=0；.9773 | w=0；.9773 | w=0；.9773 | 97.5% / 1.0 | w=0 → 97.5% /.9875 | w=0 → 97.5% /.9875 |
| batch=1 单块确定性 | k=60；MRR .9773 | w=0；.9773 | **w=.8；.9886** | **w=.9；.9886** | 97.5% / 1.0 | **100% / 1.0** | 97.5% / 1.0 |

**规范结论（必须写进 #168 PR-2/3 实现）**：

- **规范 E4-PRE-01**：块向量预编码必须批次无关。推荐每块独立编码（`batch_size=1`，不补跨块 padding）作为缓存写入的规范；如为吞吐改为批处理，必须固定到统一最大长度（例如 512）并增加“同块单独 vs 批内、不同批伙伴”向量字节/哈希一致测试（先红后绿）；不得使用当前动态 padding batch 结果直接建生产缓存。
- **规范 E4-PRE-02**：缓存键必须包含模型/权重/分词器版本 SHA-256（`model_int8.onnx`、`tokenizer.json`、`colbert_linear.pt`）；批编码规范变更视为缓存版本变更，整体重建/旧缓存失效；不得新旧向量混用。
- **规范 E4-PRE-03**：本阶段以单块确定性口径给出 `e4_single_scores.jsonl` 作为稳健性对照；主表为与阶段一连续的 batch=8 口径。生产上线前需由 #168 PR-2/3 按上述规范重算并冻结新的 E4 基线（届时阶段一 E4 分数参考需同步更新/注明）。
- 该风险同时意味着：在未锁预编码规范前，不应把 `minmax w=.8` / `zscore w=.9` 的偶然占优（由单块编码口径产生）直接用于默认开关。

### 3.6 局限与不能下的结论

- 44 题调参集固定池候选 Recall@10 = 100%（阶段一已验证），留出集全 386 块 Recall 按构造 100%：本实验只说明**池内排序**，不说明线上召回提升。
- 留出集 40 题来自同一批公开块、非盲自写、有词面偏置；31 个金标块/16 文档不能代表全校全部政策问法。结论不能外推为线上整体质量提升。
- 纯 E4/纯 BM25/RRF 在留出集 Hit@5C 都是 39/40；MRR 差异只约半题；不足以宣称统计显著或替换默认 bge 的充分依据。
- 延迟为单机 Python/本机 ONNX；不包含网络 RTT、DB/缓存查找、并发排队、CPU 争用上限；E4 模型 568MB、预编码/缓存成本是真实成本，不能隐形。

---

## 4. 推荐落地形态：两路线诚实对比

### 4.1 可选形态

| 形态 | 描述 | 依赖 | 上线风险 |
|---|---|---|---|
| **A：BM25+原 RRF 轻量重排** | 池内局部 BM25 与当前 `rrf_score` 线性融合（alpha=.3），新增 `bm25_rrf` 引擎 | 无 E4 缓存/模型/迁移；只改 shared 纯函数 + `apply_rerank` 分支 + Settings + trace | 低；默认关闭；可立即开发；但仅有池内重排收益、留出集无原始 RRF 无法完整验证 |
| **B：E4 MaxSim+BM25 RRF 融合** | 复用 E4 query 编码/MaxSim 与池内 BM25，按 RRF(k=60) 融合；`e4_maxsim_bm25_rrf` 引擎 | **必须等 #168 PR-2/3/4**（8081 查询编码、`chunk_colbert_vectors` 缓存与迁移、整池回退、RERANK_ENGINE） | 中；继承 E4 缓存/服务运维复杂度；需先解决批次确定性；默认仍 bge |
| C：纯 BM25 替代 E4/BGE | 只做 BM25 Top5 | 无 | 不推荐作为最终形态；与 WYH 终审“不要仅以 BM25 替代”冲突，且无跨问法语义泛化证据 |

### 4.2 工程量/成本/收益诚实对比

| 维度 | A：BM25+RRF 轻量重排 | B：E4+BM25 RRF 融合 |
|---|---|---|
| 质量证据（44 题固定池） | 池内局部 alpha=.3：100% /.9659；全语料 alpha=.5/.7：100% /.9773 | RRF k=60：100% /.9621（batch8）或 .9773（batch1）；归一化权重不稳定 |
| 质量证据（40 题留出全 386） | 仅纯 BM25 代理：97.5% /.9875；alpha=.3 未在留出验证（无原 RRF 分） | RRF k=60：97.5% / 1.0；minmax w=.8（batch1）100% / 1.0（但权重口径敏感） |
| 在线计算（本机 44 固定前 10 池） | P50 7.67ms / P95 8.56ms（局部 BM25+RRF 融合）；纯 BM25 2.59/4.23ms | P50 93.27ms / P95 124.55ms（查询 ONNX 已 ~94ms + 池内 MaxSim ~2ms + BM25/融合）；**不含跨机 HTTP RTT/DB** |
| 离线预编码/缓存 | 无 | 386 块：单块规范 170.3s（推荐）；批 8 为 230.9s；生产全量需额外时间；沿用 #168 缓存估算（fp16 约 0.329GB / int8 约 0.164GB，NS-386 基准） |
| 新增依赖/迁移 | 无新依赖、无迁移、无新表；纯标准库 BM25 | 需要 #168 PR-2 的 ONNX 查询编码服务、PR-3 的 `chunk_colbert_vectors` 迁移+worker、PR-4 接线；numpy 已在 #168 PR-1 入锁；不重复造缓存 |
| 故障面与回退 | 本地确定性；空/全零词元回退原 RRF（或按 §5.3 规则处理）；无远程超时 | 远程超时/坏包/缓存 miss/熔断 → 整池原子回退原版 bge（sigmoid+0.35+D-12）；bge 也失败按原 D-12；禁止混池 |
| 交付周期/协调 | 一份小 PR 可独立完成；不等 #168 PR-2/3/4 | 排在 #168 PR-2/3/4 之后，跨三个组件/迁移评审；需与 E4 负责人协调 `RERANK_ENGINE`/trace 字段，避免重复/冲突 |
| 回滚 | 进程级 `RERANK_ENGINE` 切回 bge（默认即 bge），无数据残留 | 同左；缓存可保留但不再被读；无需回滚数据 |

### 4.3 推荐顺序与理由（给终审拍板）

**推荐：A 先行（独立开关、默认关闭），B 作为最终目标形态跟在 #168 PR-2/3/4 后落地；不把 A 宣传为 E4 替代，不以当前 40 题结果切换默认。**

理由：

1. **当前证据不支持“必须等 B 才有价值”**：44 题固定池 BM25(池内局部)=100%/.9659、A=100%/.9659；B 的 RRF=100%/.9621（batch8）或 .9773（batch1），在 Hit@5C 上不优于 A；B 在留出集 MRR 1.0 略高于 A 代理（纯 BM25 .9875），但仅约半题，且 A 的留出集 alpha 组合未直接验证。B 的 90~125ms 查询成本与 170~231s/386 块离线编码、缓存表/迁移、运维复杂度是真实代价。
2. **A 的独立上线能力成立**：零新增依赖/迁移/模型/缓存，局部 BM25 仅用候选内容，P95 <10ms（本机），默认关闭可立即回滚；能先解决“RRF 桶内 Hit@5C 97.73%→100%”的池内排序问题并积累线上观测。但它需明确标注为“词法轻量重排”，不宣称语义泛化。
3. **B 是目标形态而非被否**：B 同时提供语义（E4）与词法（BM25）互补；留出集上 E4 命中而 BM25 漏的 H08、以及单块口径下 minmax `w=.8` 的 100%/1.0，说明互补性和潜力存在。等 #168 PR-2/3/4 完成后，用已冻结的批次无关 E4 缓存、RRF(k=60) 灰度；若后续更大留出集（≥100~200 非盲独立题）确认 `minmax w=.8` 稳定，再讨论将分数归一化作为第二阶段默认。**在此之前 `RERANK_ENGINE` 默认必须保持 `bge_reranker_v2_m3`。**
4. 若终审只允许“先等 E4 链完成再上”，本设计仍可直接作为 #168 PR-4 的融合接入设计，A 可延期；但建议不要因为等 E4 缓存而放弃低风险、可独立回滚的阶段 A。

### 4.4 与 #168 E4 PR-2/3/4 边界（不重复造）

- **复用**：PR-2 的 8081 查询多向量接口、fp16 base64 编解码（`colbert.py:241-272` 已有纯函数）；PR-3 的 `chunk_colbert_vectors` 缓存/失效/worker；PR-4 的 E4 HTTP 客户端、`RERANK_ENGINE`、整池 bge 回退、`trace.rerank` 字段；PR-1 的 `maxsim_raw` 与 `maxsim_score` 实现（`rerank.py:472-513`、`colbert.py:220-233`）。
- **本设计新增/修改**（未来实现 PR，不在本 PR）：shared 纯函数 BM25（建议 `campusqa_shared/rag/bm25.py`，纯标准库）；`apply_rerank` 新 `score_kind` 分支（`bm25_rrf`、`e4_bm25_rrf`）；Settings 新开关/常量；ask_service/ trace/ctr mapper 的字段扩展（与 E4 PR-4 同一补丁或紧随其后，避免重复改同一函数）。
- **不新建**：不建第二张向量表、不存 BM25 全库索引（池内即时算即可）、不改 `chunks.embedding`、不加新 HTTP 接口/84 不变、不改 8081 协议（E4 查询编码沿用 PR-2）。
- **依赖冲突提示**：E4 设计文档原预编码描述为“长度分桶批处理”；本阶段实测表明动态 padding 批结果会变。必须按 E4-PRE-01 修订 PR-2/3 的预编码规范（建议单块或定长 padding），否则 E4 缓存会固化批次相关向量，影响可复现与线上一致。

---

## 5. 企业级详细设计（目标状态；评审通过后另开实现 PR）

### 5.1 配置与七键/D-14 合规

新增/使用进程级 Settings（`core/config.py`，环境变量同名大写；**不进 A07 七键、不进 `configSnapshot`**）：

| 设置（建议名） | 类型/默认 | 作用 | 发布/回滚 |
|---|---|---|---|
| `RERANK_ENGINE` | enum：`bge_reranker_v2_m3`（默认）/`bm25_rrf`/`e4_maxsim`/`e4_maxsim_bm25_rrf` | 选择重排引擎（与 #168 PR-4 命名对齐；默认不变） | 改环境变量并重启；默认=零行为变化 |
| `RERANK_ENGINE_FALLBACK`（可选，或固定 bge） | `bge_reranker_v2_m3` | 故障/降级回退目标 | 固定 bge，沿用 PR-4 |
| `BM25_RRF_K` | int，范围建议 10–100，默认 60 | 融合 RRF 平滑常数（`e4_bm25_rrf`） | 仅在 A/B 引擎生效；默认 60；非 A07 |
| `BM25_ALPHA` | float [0,1]，默认 0.3 | 阶段 A 的 `bm25_rrf` 线性融合权重（BM25 权重） | 阶段 A；初值来自 44 题局部实验，非永久锁定 |
| `BM25_K1` / `BM25_B` | 固定常量 1.5 / 0.75 | BM25 参数 | 建议常量，不暴露配置 |
| `BM25_RERANK_MIN_CANDIDATES` | 固定常量 1（规则见 §5.3） | 融合路径最少保留候选 | 写死，不暴露 |
| `E4_RERANK_SCORE_THRESHOLD`（已有 #168 设计） | 仅纯 `e4_maxsim` 用 | 纯 E4 原阈值；**不用于融合路径** | 沿用 PR-4；混合分绝不使用 |

- `RAG_CONFIG_KEYS` 仍为 7 个（`config.py:24-32`）；`RagConfig` 与 `parse_rag_config_submission` 不改；`configSnapshot` 仍仅存储原七键（`ask_service.py:1482-1484`）；A07 的 `rerankThreshold=0.35` 继续按原语义服务 bge-sigmoid，**不会被套到 MaxSim/BM25/RRF 融合分**。
- `rerankEnabled=false`（A07 显式关闭）对所有引擎一视同仁：沿用 `apply_rerank` 现有 fusion-only 返回（`rerank.py:457-470`），不跑 E4/BM25，行为不变。
- 新设置仅用于进程级 Settings，不进数据库快照；审计通过 trace 的引擎/权重/版本字段与部署环境版本复算（见 §5.5）。

### 5.2 `apply_rerank` 同槽位接入设计（伪代码；本次不改代码）

**保持现状不变**：`score_kind="sigmoid"` 默认、`maxsim_raw`、`rerankEnabled=false` 分支、`candidate_limit` 截池、`RerankDegradedFailure`/bge D-12 行为与现有测试全部保留。

**新增 `score_kind`**（建议枚举，命名待主评确认）：

- `"bm25_rrf"`：阶段 A，本地 BM25+原 RRF，不调用远程模型；
- `"e4_bm25_rrf"`：阶段 B，E4 MaxSim + 本地 BM25 的 RRF，调用 `reranker.score_pairs`（E4 客户端端口），不套阈值。

**共享纯函数 BM25**（`campusqa_shared/rag/bm25.py` 建议）：

- `search_tokens(text)`：与生产 `ctr-client/app/modules/documents/parsing.py::search_tokens` 等价（ASCII token 整体 + 中文二元/单字）；在 shared 提供并以单测/性质测试保证与 ctr 版本对随机样例一致（或后续把 ctr 的实现改为导入 shared 并保持 re-export；这属于实现 PR 的适配项，不改变现有接口）。
- `bm25_pool_scores(query, contents, k1=1.5, b=0.75)`：在当前进入重排的 **pool** 内计算 IDF/avgdl/BM25，零数据库、零外网、纯标准库 O(pool_size × avg_tokens)。不在本阶段建全库 BM25 索引（无需迁移/缓存）。

**`apply_rerank` 新分支伪代码（语义）**：

```
async def apply_rerank(query, fused_candidates, *, config, reranker, candidate_limit=0,
                       score_kind="sigmoid", applied_score_threshold=None,
                       fusion_rrf_k=60, bm25_alpha=0.3, ...):
    # 既有校验/默认分支保持：sigmoid / maxsim_raw / rerank_enabled=false 不变
    pool = list(fused_candidates[:candidate_limit] if candidate_limit>0 else fused_candidates)
    top_n = config.top_k
    if not config.rerank_enabled: ... # 原样 fusion-only（不跑 BM25/E4）
    if score_kind == "bm25_rrf":
        bm = bm25_pool_scores(query, [c.content for c in pool])
        # 若全零/无有效查询词元：见 §5.3（不返回空；回退规则）
        fused = {c.chunk_id: alpha*norm(bm[c]) + (1-alpha)*norm(c.rrf_score) for c in pool}
        ordered = sorted(pool, key=lambda c: (-fused[c.chunk_id], c.chunk_id))
        selected = ordered[:min(top_n, len(pool))]  # 无分数阈值；保底 min(top_n,len(pool))
        # 写 rerank_score = fused, rerank_logit=None, candidate_scores_all=fused,
        # score_source="bm25_rrf_fusion", score_kind="bm25_rrf", score_threshold_version="fusion-v1"
    if score_kind == "e4_bm25_rrf":
        raw_e4 = await reranker.score_pairs(query, [c.content for c in pool])  # E4 原始 MaxSim；异常向上抛给调用方整池回退 bge
        validate length/finite (与 maxsim_raw 相同严格性)
        bm = bm25_pool_scores(query, [c.content for c in pool])
        rank_e4 = rank_desc_with_chunk_id(raw_e4)   # 1-based，同分按 chunk_id
        rank_bm = rank_desc_with_chunk_id(bm)
        fused = {cid: 1/(k+rank_e4[cid]) + 1/(k+rank_bm[cid])}
        ordered = sorted(pool, key=lambda c: (-fused[c.chunk_id], c.chunk_id))
        selected = ordered[:min(top_n, len(pool))]  # 无阈值过滤
        # rerank_score=fused, rerank_logit=None, candidate_scores_all=fused, candidate_logits={}
        # score_source="e4_bm25_rrf_fusion", score_kind="e4_bm25_rrf", score_threshold_version="fusion-rrf-v1"
```

- **同槽位**：仍由 `ask_service.py` 的同一个 `apply_rerank(...)` 调用点按 `RERANK_ENGINE` 传 `score_kind` 与对应 reranker 端口；仍在 RRF 融合候选/政策过滤之后、verify/生成之前；`candidate_limit`（上线显式 `RERANK_CANDIDATE_LIMIT=10` 或评审指定）与 `topK` 语义不变。
- **`apply_rerank` 现有测试兼容**：默认 `score_kind="sigmoid"` 路径代码不改（含 `_sigmoid` 一次映射、0.35 过滤、D-12、`rerank_logit` 等）；新增分支不改变任何旧签名默认值；现有 `test_colbert_pr1.py`、`test_rerank_microbatch_breaker_unit.py`、`test_chat_ask_contract.py` 等保持通过。
- **trace 与 admin 展示**：`RerankResult` 可扩展 `fusion_params`/`fallback_*` 可选字段；不改变已有字段语义。`trace.rerank`（建议字段，最终名称由主评/终审定）：
  - 保留 `rerankThreshold`（bge 为 0.35；融合路径为 `null`，**不得填 0.35**）、`scoreSource`、`rerankModelId`、`selectedCount`。
  - 新增可选：`engineAttempted`、`engineUsed`、`scoreKind`、`scoreThresholdApplied`（融合为 false、bge 为 true）、`appliedScoreThreshold`（bge 0.35；纯 E4 为 E4 阈值；融合为 null）、`scoreThresholdVersion`、`fusionK`（若 RRF）、`fusionAlpha`（阶段 A）、`minCandidates`、`degradeReason`、`fallbackEngine`。
  - `build_candidate_snapshots` 的 `rerank_threshold` 对融合路径传 `None` 并在 snapshot 中标注 `scoreThresholdApplied=false`；ctr `qa_trace/mapper.py:829-833` 改为优先读 `trace.rerank.rerankThreshold`（含显式 null 与非空情形）不得回退 0.35；`TraceRerankOut` 增可选字段（`schemas.py:49-60` 附近），兼容旧记录；84 接口数不变。
  - `configSnapshot` 不增任何键；trace 里的引擎/融合参数属于运行态元数据，不是 A07 配置项。

### 5.3 阈值、保底与空证据（写死规则）

| 情形 | 规则（实现必须逐条测试） |
|---|---|
| 融合路径（`bm25_rrf` / `e4_bm25_rrf`） | **不使用任何分数阈值**；不得读取/套用 `config.rerank_threshold` 或 `E4_RERANK_SCORE_THRESHOLD`；按融合分降序取 `min(config.top_k, len(pool))` 条，**至少保留 1 条（只要 pool 非空）**。因此正常融合路径空证据题数恒 0（离线 44+40 所有方法/权重均 0）。 |
| 保底最少候选 | 在完成政策过滤后的 pool 非空时，`keep_n = min(max(1, config.top_k), len(pool))`（`top_k≥1` 由 RagConfig 保证；该式等价于 `min(top_k,len(pool))` 并显式写死 `min_k=1`）。不因低融合分丢弃任何候选；`pool` 为空则由 ask_service 原有 `no_fused_candidates`/`clarify` 路径处理，不归重排。 |
| `rerankEnabled=false` | 原样 fusion-only（不计算 BM25/E4、不截断）；`degraded=true` 语义沿用现有实现与 D-12。 |
| 融合路径 E4 异常（`e4_bm25_rrf`：超时/连接失败/HTTP 错误/坏包/非有限分/缓存 miss/熔断） | **整池原子回退**原版 bge：同一 query/同一 pool 调原 `HttpReranker`，按 `_sigmoid` + `config.rerank_threshold=0.35` 重算并走原 D-12；禁止部分 E4 + 部分 bge 混排；trace 记 `engineAttempted=e4_maxsim_bm25_rrf`、`engineUsed=bge_reranker_v2_m3`、`degradeReason`、`appliedScoreThreshold=0.35`、`scoreThresholdApplied=true`、`scoreSource="e4_bm25_rrf_fallback_bge"`。若 bge 也失败，沿用现有 D-12（独立佐证或 `RerankDegradedFailure`→UNAVAILABLE），行为不新增。 |
| 阶段 A `bm25_rrf` 无有效词元/零 BM25 分 | 纯本地无远程依赖；若 query 清洗后无有效词元或 BM25 全 0，不能返回空、不要静默把 RRF 冒充重排分：**保留原 pool 顺序、`rerank_score=None`、`candidate_scores_all={}`、`score_source="bm25_rrf_no_lexical_signal"`、`rerank_skipped_due_to_error=true`/`degradeReason="no_lexical_terms"`**，并沿用 D-12 对“重排未实际执行”的后续校验/独立佐证要求；或者由评审选择“无词元时直接回退 bge”。**两种方案二选一在实现 PR 中写死并用测试锁定；禁止返回空与禁止填假 rerank 分。** |
| 阶段 A 计算异常（内部 bug/非预期） | 不吞异常为成功；捕获后按 D-12 处理或回退 bge（实现评审确定），trace 记录；不引入空证据和假分。 |
| 排序与 tie-break | 融合分降序，同分按 `chunk_id` 升序（与现有 `apply_rerank` 排序 `(-score, chunk_id)` 一致）；RRF 的 rank 也按 `(-raw_score, chunk_id)` 稳定生成。 |
| 空证据计数 | 离线脚本对每个方法 `empty_evidence_items` 断言为 0；线上融合路径正常时 `selectedCount=min(top_k,pool_len)≥1`，不会因融合而空。若 pool 为空，走原无证据/澄清路径。 |

### 5.4 BM25 实现、性能与安全

- **纯标准库**：tokenizer 用 `re`，Counter/数学；不新增第三方依赖，不需要数据库读取（只用已进入重排的候选块 `content`），无外网。
- **性能**：池 ≤20（E4 设计建议 `RERANK_CANDIDATE_LIMIT=10`）；候选块正文平均数百字；每次请求 O(terms × pool)；本机 Python 实测 44 题固定池局部 BM25（含 RRF）P50 7.67ms/P95 8.56ms（含全部 Python 开销），远低于 E4 查询编码 ~94ms。
- **安全/内容**：只对 query 和候选块正文做词法统计，不执行代码、不调用模型、不记录原文到日志（沿用现有 trace 策略只记录分数/ID/统计）；无 PII/密钥；BM25 结果不作回答置信度，仅排序；仍必须经政策过滤、verify、句级核验与引用链。
- **可复现**：BM25 参数/分词规范/权重固定并记录版本字符串；后续修改分词或默认 alpha 须按新 `score_threshold_version` 标记并重跑离线基线。

### 5.5 观测、审计与限流

- `trace.rerank` 增加引擎/融合参数/保底/降级字段（见 §5.2）；`stageTimingsMs["rerank"]` 继续记录总耗时；`candidate_snapshots` 记录每个候选的融合分/保留原因；ctr QA trace 可选字段透传。
- 不在 A07 `configSnapshot` 写入任何新键；如需对管理员展示当前生效引擎，可由部署配置/只读服务信息提供，或由 trace 字段展示（接口数量不变，评审确认字段级契约同步方式）。
- 监控建议（后续实现/运维）：按引擎分组的重排 P50/P95、空候选率、降级率/原因、E4 缓存命中率、融合后 Hit/引用核对指标；不在本设计阶段编造数值。
- 错误信息沿用现有受控错误码/文案（UNAVAILABLE/LLM 等不新增对外错误码；内部字段只进 trace）。

### 5.6 回滚开关与灰度

- **默认零变化**：合并后 `RERANK_ENGINE` 默认 `bge_reranker_v2_m3`，线上仍走原 bge；`bm25_rrf`/`e4_maxsim_bm25_rrf` 需显式设环境变量并重启才启用。
- **回滚**：任何异常/指标退化，将 `RERANK_ENGINE` 改回 `bge_reranker_v2_m3` 并重启；阶段 A 无数据变更、无迁移；阶段 B 缓存表可保留（不被读即可），无需紧急降级迁移；E4 服务故障自动走整池 bge 回退，不依赖人工。
- **灰度**：先 shadow/离线回放（对同一请求记录两套排序与指标，不改变最终答案）→ 小流量按用户/会话灰度（若现有网关/配置支持；否则按运维手册分时段）→ 观察后再放量。默认/灰度阈值由终审和运维确认，不在本 PR 修改生产配置。
- **取消竞态**：`ask_service.py:1065-1085` 的 `asyncio.wait` 取消逻辑必须同样覆盖新增分支（E4 HTTP 与本地 BM25 都在 task 内；取消时取消任务并保持现有提交语义）；新增 tests 覆盖。

### 5.7 合规红线检查表

- [x] 七键 `RAG_CONFIG_KEYS` 未改、`configSnapshot` 不加键；新设置只在进程级 Settings（或评审指定位置）。
- [x] 84 个 HTTP 接口数不变；不加新 API、不改生成注册表（实现 PR 必须跑 `generate_contracts.py --check`、`check_docs_consistency.py`）。
- [x] 混合分不套 `rerankThreshold=0.35`，也不把 RRF 分/原始分与概率阈值混比；融合路径无阈值、保底规则写死。
- [x] E4 失败整池原子回退 bge；D-12 原行为不变；默认引擎 bge；回滚开关明确。
- [x] 不使用 G5-A 盲题/金标/runs/组名映射；不调付费外部 API；不改生产/线上；设计评审前无业务实现代码。

---

## 6. 先红后绿测试矩阵（实现时执行；本次设计不实现业务测试）

> 红：在未实现/旧代码上先写用例应失败（或断言新字段/新分支缺失）；绿：实现后通过。所有新测试不得依赖真实外部模型/生产库；E4 HTTP 用 mock transport，ONNX 模型仅在需要时用本地/可选测试。

| 编号 | 层级/文件（建议） | 先红断言（旧代码失败点） | 绿后断言（验收） |
|---|---|---|---|
| T-F01 | 纯单测 `test_rag_bm25_unit.py` | shared 无 `bm25_pool_scores`/token 不等价 | token 与生产 `search_tokens` 在 ASCII/数字/下划线/中文单字/多字/空串/混合样例一致；BM25 相关块>不相关块；空/全停用词不崩；局部 IDF 可复算 |
| T-F02 | 纯单测 `test_rag_fusion_rrf_unit.py` | 无 RRF 融合函数/未知 `score_kind` 抛错 | RRF k=60 公式、并列/同分按 chunk_id、rank 1-based、Top5 无阈值；weighted rank/minmax/zscore 仅作研究函数（若进库）数值测试；全零/单候选/池大小 1/3/10 处理 |
| T-F03 | 纯单测（扩 `test_colbert_pr1.py` 或新 `test_rag_fusion_rerank_unit.py`） | `apply_rerank(score_kind="bm25_rrf"/"e4_bm25_rrf")` 旧代码 ValueError | 新分支不调用 `_sigmoid`、不按 0.35/ E4 阈值过滤；`rerank_score` 为融合分、`rerank_logit=None`、`candidate_logits={}`、`candidate_scores_all` 全量；`selectedCount=min(top_k,pool)` 且 ≥1；`empty=0`；`score_source`/`score_kind`/`score_threshold_version` 正确；默认 sigmoid/maxsim_raw 原断言全部保持通过 |
| T-F04 | 纯单测（`test_rag_fusion_rerank_unit.py`） | 旧代码无 `min_k`/无阈值路径，无法满足暗测 | 对 `topK=1,5,20`、池 1/3/5/10/20，融合路径始终返回 `min(topK,pool)` 且不因低分丢候选；`rerankEnabled=false` 仍 fusion-only 且不调用 BM25/E4；候选为空时不由重排造空 |
| T-F05 | 纯单测（扩 `test_chat_ask_contract.py`/新 fusion fallback 测试） | 旧代码无引擎选择/无整池回退 | 阶段 A：无词元/全零按 §5.3 写死方案执行且不空；阶段 B：E4 抛 `RerankUnavailableError`/`TimeoutError`/坏包/坏数量/non-finite → 整池改 bge，结果与纯 bge（同 query/同 pool）逐项一致、无混池；trace 记原因/阈值 0.35/scoreThresholdApplied；bge 也失败沿用 D-12 既有断言（`RerankDegradedFailure` 或联动 bge） |
| T-F06 | 纯单测/契约（`test_colbert_pr1.py::test_t08_seven_keys_unchanged` 扩） | 旧测试无新 Settings 断言 | `RAG_CONFIG_KEYS` 仍 7 键；RagConfig/PUT/快照整组校验不变；`RERANK_ENGINE` 默认 bge；非法枚举值拒绝启动/校验失败；只有允许值可启用；`rerankEnabled` 仍由七键控制 |
| T-F07 | 纯单测（`test_chat_ask_contract.py`/新 trace 测试） | 旧 `trace.rerank` 无 `appliedScoreThreshold`/`scoreThresholdApplied`/`scoreKind` | 融合路径 trace `rerankThreshold=null`、`scoreThresholdApplied=false`、`appliedScoreThreshold=null`、`scoreKind=...`、引擎/融合参数/selectedCount 齐全；bge 路径仍 0.35/true；`configSnapshot` 只含七键；`build_candidate_snapshots` 的 `rerank_threshold` 不硬编码 0.35 |
| T-F08 | 纯单测（`test_qa_trace_unit.py` 扩 + mapper/schema） | 旧 mapper 回退 0.35/旧 schema 丢新字段 | ctr `TraceRerankOut` 可选字段解析/缺省兼容旧记录；mapper 优先 trace 的 `rerankThreshold`（含显式 null 与 scoreThresholdApplied=false 时不得显示 0.35）；bge 记录显示 0.35；字段数/路径不变，84 接口计数不变 |
| T-F09 | 纯单测（`test_rerank_models_local_helpers.py`/新 E4 precompute 测试） | 旧批处理无“同块不同批向量一致”断言 | E4-PRE-01 规范：单块编码/固定 padding 下同一块向量字节或哈希一致；缓存键含模型/tokenizer/weight SHA；新旧批结果不得混写；若批处理用于 E4，则先红后绿证明批次无关 |
| T-F10 | **隔离 PG16 真库**（`test_rag_fusion_postgres.py`，复用 `CAMPUSQA_REQUIRE_DB_TESTS=1`、`campusqa_app` 运行角色） | 旧代码无融合路径真实库闭环 | 真实 PG16 测试数据走 ask 流程/网关 mock LLM，开启 `bm25_rrf` 与 `e4_bm25_rrf`（E4 用可控 stub/mock）；断言回答引用对应、空证据题数为 0（池非空时）、`trace.rerank` 与快照落库/读取可复算；七键快照与 84 契约回归；全文件 **0 skipped**（缺库/缺严格环境变量须失败而非 skip）；测试后清理临时库/角色按现有约定 |
| T-F11 | 契约/文档门禁 | 文档/台账改坏时失败 | `python Backend/scripts/generate_contracts.py --check`、`python Backend/scripts/check_docs_consistency.py`、ruff 全过；若新增文档链接，`check_docs_consistency` 相对链接有效；接口生成文件零变化（若未改 API） |

**运行口径（实现 PR 时）**：

- 纯单测：`uv run --locked pytest Backend/user-client/tests/<新测试>.py Backend/user-client/tests/test_colbert_pr1.py Backend/user-client/tests/test_chat_ask_contract.py Backend/user-client/tests/test_rerank_microbatch_breaker_unit.py -q`（模板，实际以仓库 dev 入口为准）。
- 隔离 PG16：设置 `CAMPUSQA_REQUIRE_DB_TESTS=1` + 隔离测试 DSN（D-24 四套库护栏），测试运行角色 `campusqa_app`，`pytest ...` 必须 **0 skipped / 0 failed**；缺库环境不得用 skip 冒充通过（沿用 D-24 与现有 CI `test-pg`）。
- 本次设计 PR 实际执行的是离线脚本的纯单测/ruff/docs 检查（见 §9），**不宣称**任何业务实现测试已通过。

---

## 7. 台账按 8.4 同步方案（本 PR 不改 CSV；实现收口时由双签执行）

### 7.1 本设计 PR

- 只新增设计文档/离线实验脚本/公开非盲留出集/聚合结果与 `docs/README.md` 一行索引；**不改** `api-todo.csv`、`requirements-traceability.csv`、`delivery-plan.csv`；84 接口、29 FR / 133 AC / 62 TC 计数不变；不触碰生产。
- 门禁：`generate_contracts.py --check`、`check_docs_consistency.py`、离线脚本 ruff/单测（本次已跑，见 §9）。

### 7.2 未来实现后的台账映射（不虚标）

| 台账/对象 | 行/字段 | 是否变更 | 条件/说明 |
|---|---|---|---|
| `docs/Api/api-todo.csv` | 全部 84 行 | **否** | 无新 API；现有 API 的实现状态不因本功能单独改成“已实现”；若 trace 字段为可选增量，仍不加接口行/不改 84；生成物保持零变化或按契约流程更新 |
| `docs/Api/requirements-traceability.csv` | FR-A12（检索过程可视化；负责人王祎豪，当前“通过”） | 状态不变；**实现收口且双签后可追加证据链接** | 新 trace 字段/映射测试证据追加到“证据位置”；不得改“通过”为其他或凭本次设计提前填日期 |
| 同上 | FR-U02（流式回答与中断；王祎豪；当前“未执行”）、FR-U03（引用与证据核对；王祎豪；当前“未执行”） | **不改状态** | 本功能只覆盖检索/重排部分，不等于 FR-U02/U03 全部 AC 完成；仅在全量 AC 达到后再按 8.4 收口，不得虚标“通过” |
| 同上 | FR-A07（检索参数管理；王祎豪；当前“通过”） | **否** | 七键未增删；如改证据位置需独立复核；本设计不改 |
| 新增 FR/AC | — | **默认不新增** | 若要为“混合重排不砍空证据/引擎灰度”新增 AC，需先更新 WorkBook V3.0 与基线并同步 29 FR/133 AC/62 TC 计数（单独评审），不得只在 CSV 里偷偷加数导致一致性校验/工作簿不一致；本设计按现有 FR/AC 证据补强处理 |
| `docs/Api/delivery-plan.csv` | G3-A（流事件、查询改写、混合检索和句级检查；负责人王祎豪、复核人曾谞炫；当前“进行中”）`完成证据` 列 | 实现完成后可追加本功能 PR/测试/复核链接 | 仅追加证据；G3-A 整体状态是否从“进行中”改“待复核/完成”必须按该行全范围（含流事件/改写/混合检索/句级检查）判定，不能因只交付重排就整行改状态；阶段 A/B 可分别附证据并注明范围 |
| `docs/Api/delivery-plan.csv` | 其他行（G1/G2/G4/G4-A13 等） | **否** | 不因重排改动外溢改状态 |
| 基线 §8.4 / D-14 七键 | 条款不变 | **否** | 设计遵循 D-14；若需新增基线决策（如新 D-29 记录融合开关/预编码规范），由终审决定是否另立文档决策，不在本 PR 改基线正文 |

### 7.3 8.4 双签规则（必须照做）

- 依基线 §8.4（`docs/CampusQA-RAG-企业级软件开发基线-v1.0.md:1072-1080`）：解除/收口须三要件：① 代码合并进主干；② 真实契约/鉴权/正反例实测证据（mock 不能替代验收；隔离 PG16 0 skipped）；③ 负责人与复核人**不同人**在 CSV 证据位置/评审记录中签字并注明日期与提交号。不得用 200/页面可打开/设计文档替代。
- 角色建议：实现负责人按 WYH 派工（前端/后端主责）签署；独立复核人由非实现者担任（不能由设计/实验作者自写自批）；FR-A12/G3-A 现有负责人王祎豪签署时，复核人按项目安排（如 @AEngr-Koria/@incc-11/@DGLZR 中未参与该实现者），并由 WYH 终审。
- 本次 #192 只是阶段 2 设计/离线研究，不触发任何 FR/API 的“通过”；不得在 CSV 写“已通过/完成”虚标。阶段 A/B 实现后按各自 PR 分别提供证据；不把留出集 40 题结果当作线上验收或 SLA。

---

## 8. 请主评/终审拍板的事项

1. **E4 预编码确定性规范**（E4-PRE-01/02）：是否同意把“单块独立编码或固定长度 padding、批次无关 + 模型/权重/词表 SHA”为 #168 PR-2/3 的硬前置？同意后需重算/冻结新的 E4 离线参考，并注意阶段1 E4 参考值（batch=8）会变化。可否在 #168 PR-2/3 落地前先由我在设计评审后补一份该规范的补丁到 E4 文档/PR-2？
2. **落地顺序**：是否同意“阶段 A `bm25_rrf` 轻量引擎（默认关）先独立交付 + 阶段 B `e4_maxsim_bm25_rrf`（RRF k=60，默认仍 bge）等 #168 PR-2/3/4 后接入”？若终审要求只走 B，阶段 A 作为可选备份；请明确。
3. **默认融合与权重**：是否同意当前不启用归一化权重（minmax/zscore 在两种 E4 编码口径下选权从 0 跳至 .8/.9，44 题不可识别），仅把 `minmax w=.8` 作为扩大留出集后的候选假设，而将 RRF(k=60) 作为融合默认（`RERANK_ENGINE` 默认仍 bge）？
4. **留出集扩样门槛**：是否同意在切换任何默认前将公开非盲留出集扩到 ≥100~200 题（独立于选权、含同义改写），并保持 G5-A 完全封存不动？
5. **trace 可选字段/ctr mapper 变更**：是否同意按 §5.2（保留 `rerankThreshold` 为 null 不填 0.35、加 `scoreThresholdApplied/scoreKind/engine/fusionK/fusionAlpha/minCandidates/degradeReason`）与 #168 PR-4 的 N1 合并实施；84 接口数不变、七键不变？
6. **阶段 A 无词元回退**：选“保留原 pool 顺序 + 记 skipped/降级并走 D-12 核验”还是“无词元直接整池回退 bge”？请指定一种，实现测试按此锁定。

---

## 9. 复现命令、产物与本次已跑验证

### 9.1 本阶段纯离线复现（无需在线模型即可复跑融合）

```powershell
# 1) 融合评估（用已提交的 E4 分数；仅标准库 Python 即可）
python -X utf8 scripts/research_tools/rag_fusion_bench.py `
  --e4-scores docs/rerank-benchmark-results/fusion/e4_maxsim_scores.jsonl `
  --e4-meta docs/rerank-benchmark-results/fusion/e4_maxsim_meta.json `
  --out <临时输出 fusion_result.json>
# 单条确定性编码口径对照
python -X utf8 scripts/research_tools/rag_fusion_bench.py `
  --e4-scores docs/rerank-benchmark-results/fusion/e4_single_scores.jsonl `
  --e4-meta docs/rerank-benchmark-results/fusion/e4_single_meta.json `
  --out <临时输出 fusion_single_result.json>
```

### 9.2 重算 E4 分数（需要本地模型权重，权重不入库）

```powershell
# 模型目录: models_dir/bge_m3/{model_int8.onnx,tokenizer.json} + models_dir/colbert_linear.pt
python -X utf8 scripts/research_tools/e4_maxsim_local.py `
  --models-dir <本地模型目录> --out-dir <临时目录> --threads 8 --batch-size 8 --tag e4_proto
# 单块确定性规范（推荐生产预编码口径）
python -X utf8 scripts/research_tools/e4_maxsim_local.py `
  --models-dir <本地模型目录> --out-dir <临时目录> --threads 8 --batch-size 1 --tag e4_single
```

- `--batch-size 8` 按 `candidates.jsonl` 首次出现顺序预编码，用于复现阶段一 sanity（44/44）；`--batch-size 1` 用于确定性审计（相对阶段一参考仅 12/44，属批次差异）。
- 本地权重来源为 ModelScope 镜像文件（`Xenova/bge-m3` 的 ONNX 转换文件 `model_int8.onnx`/`tokenizer.json`，以及 `BAAI/bge-m3` 的 `colbert_linear.pt`；文件大小/SHA 见 §2.3）；**权重未提交到仓库**，复核者可用同 SHA 文件自行重算。

### 9.3 本次设计 PR 实际跑过的验证（不是业务实现验收）

- `scripts/research_tools` 全部 ruff：`All checks passed!`
- `pytest -q scripts/research_tools/test_rag_optimization_bench.py scripts/research_tools/test_rag_fusion_bench.py`：通过（见 PR 评论/提交说明；融合脚本含合成 E4 分端到端测试，无外部依赖）。
- `python Backend/scripts/generate_contracts.py --check` 与 `python Backend/scripts/check_docs_consistency.py`：通过（本 PR 仅设计/研究文档、索引、脚本、公开非盲研究数据，不改业务代码/CSV/七键/84 接口）。
- 本机 E4 实验：386 块预编码 + 84 题全 386 MaxSim 打分；模型文件 SHA 已记录；44/44 sanity 与单块 170.3s 对照见元数据。
- 未执行：生产部署、真实线上重排开关、业务实现测试、G5-A 盲题评测、付费外部 API 调用；均不得由本 PR 声称完成。

---

## 10. 参考与溯源（只列已核实/仓库内）

- 阶段一调研与 11 条 HTTP 200 参考：[RAG全网优化调研与本机验证报告](RAG全网优化调研与本机验证报告.md)
- E4 工程化设计（#168，含缓存/回退/阈值约束）：[E4-ColBERT多向量重排工程化详细设计](E4-ColBERT多向量重排工程化详细设计.md)
- 基线：[企业级软件开发基线 v1.0](CampusQA-RAG-企业级软件开发基线-v1.0.md) §5.4/§5.5（`:468-525`）、§8.4（`:1072-1080`）、D-12/D-14（`:1309`）
- 代码（main `34b4f2d4`）：`Backend/shared/src/campusqa_shared/rag/{config.py,rerank.py,colbert.py}`、`Backend/user-client/app/{modules/chat/ask_service.py,core/config.py,rag/turn/rerank.py}`、`Backend/ctr-client/app/modules/{documents/parsing.py,qa_trace/mapper.py,qa_trace/schemas.py}`、`Backend/ctr-client/tests/test_rag_configs_{api,postgres}.py`、`Backend/user-client/tests/test_colbert_pr1.py`
- 数据/实验文件：[holdout.jsonl](rerank-benchmark-inputs/holdout.jsonl)、[holdout.md](rerank-benchmark-inputs/holdout.md)、[fusion_result.json](rerank-benchmark-results/fusion/fusion_result.json)、[fusion_single_result.json](rerank-benchmark-results/fusion/fusion_single_result.json)、[e4_maxsim_meta.json](rerank-benchmark-results/fusion/e4_maxsim_meta.json)、[e4_single_meta.json](rerank-benchmark-results/fusion/e4_single_meta.json)
- 脚本：[rag_fusion_bench.py](../scripts/research_tools/rag_fusion_bench.py)、[e4_maxsim_local.py](../scripts/research_tools/e4_maxsim_local.py)、[test_rag_fusion_bench.py](../scripts/research_tools/test_rag_fusion_bench.py)

*设计止于评审与派工；实现须经评审通过后另开 PR，先红后绿、默认关闭、双签收口。*
