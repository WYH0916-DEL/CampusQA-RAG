# RAG 全网/GitHub 优化调研与本机验证报告（Issue #192 阶段 1）

> 执行/报告人：梁展榕（@DGLZR）｜主评：@incc-11（廖沅恒）｜终审：@WYH0916-DEL（王祎豪）
> 日期：2026-12-30｜基点 `origin/main = fb284764`（复跑时另核 `b4a865a2`）｜**仅调研 + 本机验证，不含业务实现**
> 脚本：`scripts/research_tools/rag_optimization_bench.py`（纯标准库）；单测：`scripts/research_tools/test_rag_optimization_bench.py`；原始结果：`scripts/research_tools/bench_result.json`

---

## 0. 结论先行

1. **有效的候选（值得进入详细设计）**：**C：纯词法 BM25 / RRF 混合重排**（零 LLM、零新增依赖，复用现有 `search_tokens` 二元切词）。在公开非盲 44 题固定前 10 候选池内，相对原始 RRF top5：
   - `Hit@5 Chunk` **97.73% → 100%**（43/44 → 44/44）；
   - `Hit@5 Doc` 保持 **100%**；
   - `MRR@5 Doc` **0.9337 → 0.9659**（`hybrid_0.3`，BM25 权重 0.3）；
   - 纯打分耗时 P50 **~7.0ms / P95 ~7.6~8.5ms**，峰值内存 **4.55MB**，失败/超时 0。
   - **重要边界**：固定池 `Recall@10 Chunk/Doc = 100%`，所以这是**池内重排收益**，不证明池外召回提升；且 44 题 MRR 仍低于 E1 原版交叉编码器的 0.9886（E1 极慢 3574ms）。BM25 与 E4（`colbert_linear` MaxSim）可互补，需进一步测「E4 分数 + BM25 融合」而非仅 RRF+BM25。
2. **负结果（建议放弃）**：
   - **A：自适应截断**（相对 top1 比例，min_k=1）在 E1/E4 的 top5 上**全面劣化 Hit@5 Chunk**（E1 0.35 固定阈值 88.64% vs 不截断 97.73% 的 top5 集合；E4 相对 top1 ≥0.85 开始掉点至 93.18%）。但 `min_k=1` 的 fail-open 设计使空证据题数恒为 0，可作为「避免砍光证据」的兜底约束写进后续设计，而非独立提速/提质方法。
   - **B：同文档惩罚多样性重排**（Small-to-Big/Parent-Document 视角）在固定池上 `Hit@5 Doc` 恒 100%、但 `Hit@5 Chunk` 随惩罚从 97.73% 单调跌至 72.73%，**无收益，放弃**（Doc 级命中早已饱和，惩罚只挤掉正确块）。
3. **未实测的 LLM 类方法**：HyDE / RAG-Fusion 多查询 / Step-Back 需在线或本地 LLM 推理，按 #192 纪律**未调用付费 API、未实测质量**，仅做延迟/token 成本估算并列入后续独立评估。

---

## 1. 真实参考清单（逐条 HTTP 200 核验，2026-12-30）

| # | 项目/方法 | 链接 | 许可 / 维护状态（GitHub API 实测） | 可借鉴机制与取舍 |
|---|---|---|---|---|
| R1 | HyDE | https://arxiv.org/abs/2212.10496 | 论文（arXiv，2022） | 假设性文档嵌入改善零样本稠密检索；需 LLM 生成假设文档→额外延迟/token，**本期不实测在线 LLM** |
| R2 | Step-Back Prompting | https://arxiv.org/abs/2310.06117 | 论文（arXiv，2023） | 抽象化高层问题再检索；适合复杂政策条件，但需 LLM 抽象，成本同上 |
| R3 | RAG-Fusion | https://github.com/Raudaschl/rag-fusion | MIT，最近 push 2026-11-22，963 stars，未归档 | 多查询生成 + RRF 融合；与现有 RRF 融合同族，多查询需 LLM，**仅作方法对照** |
| R4 | FlashRAG | https://github.com/RUC-NLPIR/FlashRAG | MIT，最近 push 2026-12-28，3636 stars，未归档（WWW2025 Resource） | 模块化 RAG 研究工具包（检索/重排/压缩/评估统一对照）；借鉴其同机同输入公平评测框架 |
| R5 | RAGFlow | https://github.com/infiniflow/ragflow | Apache-2.0，最近 push 2026-12-30，96788 stars，极活跃 | 文档解析+混合检索+引用溯源一体化；借鉴其引用/证据链设计，体量远超本项目**不引入** |
| R6 | Parent-Document Retriever | https://python.langchain.com/docs/how_to/parent_document_retriever/ | 官方文档（LangChain，MIT 项目） | Small-to-Big：小块检索、大父块入模；本机 B 候选验证了同文档惩罚视角，**实测负结果** |
| R7 | Contextual Compression | https://python.langchain.com/docs/how_to/contextual_compression/ | 官方文档（LangChain） | 句子级上下文压缩/提取减少噪声与 token；与 #139 句级核验链方向相关，需 LLM/抽取器 |
| R8 | rank_bm25 | https://github.com/dorianbrown/rank_bm25 | Apache-2.0，最近 push 2026-05-02，1439 stars，未归档 | 纯词法 BM25 算法集；**本单 C 候选按其 BM25 公式纯标准库实现**，许可友好（Apache-2.0） |
| R9 | Self-RAG | https://arxiv.org/abs/2310.11511 | 论文（arXiv，2023） | 自反思检索/批判；与 #139 核验链理念相近，需训练模型，不适用本期 |
| R10 | NeMo-Retriever | https://github.com/NVIDIA/NeMo-Retriever | Apache-2.0，最近 push 2026-12-29，3155 stars，极活跃 | 大规模提取/检索微服务；资源与运维复杂度远超 2 核/3.6GB 现状，**仅参考架构** |
| R11 | ColBERT | https://arxiv.org/abs/2004.12832 | 论文（arXiv，2020）；官方仓 https://github.com/stanford-futuredata/ColBERT MIT | 晚交互 MaxSim；已由 #168 E4 选型，本单不再重复（去重） |

---

## 2. 去重后候选与链路接口匹配

| 候选 | 解决的现有短板 | 与现有链路接口匹配点 | 依赖/许可风险 | 资源约束可行性初判 |
|---|---|---|---|---|
| **A 自适应重排截断** | G5-A 暴露的固定 0.35 阈值砍光证据/0 证据问题（注意：未读取盲题明细，仅引用负责人公示的结论） | `shared/rag/rerank.py::apply_rerank` 的 `threshold` 判定；E4 PR-1 已支持 `applied_score_threshold` | 零新依赖 | 零额外推理开销；本机实测负结果（见 §3），仅「min_k=1 fail-open」可留作兜底约束 |
| **B 同文档惩罚 / Small-to-Big** | RRF 同文档多块霸榜、候选上下文粒度 | `retrieve.py` 融合后候选池 / `EvidenceCandidate.document_id` | 零新依赖 | 纯 CPU 0.03ms；本机实测 Doc 命中已饱和、Chunk 下降，放弃 |
| **C 纯词法 BM25 + RRF 混合重排** | 池内排序质量、术语精确命中（与 `search_tokens` 二元切词同构） | `apply_rerank` 同槽位的独立 `RerankPort` 实现（或融合前轻量重排），输入 `query` + `[c.content]`；不改七键/84 接口，池固定 10 | 纯标准库实现（参考 Apache-2.0 的 rank_bm25），**零新依赖、零付费 API** | 本机 P50 ~7ms / 峰值 4.55MB；在 2 核模型机或应用机均可轻量运行；**须与 E4 MaxSim 分数融合再测**，防止与 ColBERT 语义排序冲突 |

---

## 3. 本机验证环境与复现

- **机器**：Windows 11（10.0.26300），Intel64 Family 6 Model 165（i5-10400），**12 逻辑核**；Python **3.13.12**（`Backend/user-client/.venv`）；仅标准库、零 numpy/torch/外部模型/API。
- **数据 SHA-256**（与 `summary.md` 一致）：
  - `dataset.jsonl` = `8e2d35d3230c96b64d18fb5d301edb9c286427e2300dc1234879433fe8adc8e8`（44 题）
  - `candidates.jsonl` = `20820dd8a5c061bfe511824a422296113f3081396dc74349da25924110f27bb6`（44 题 × 前 20 候选）
  - 固定前 10 池：`Recall@10 Chunk = 100%`、`Recall@10 Doc = 100%`（上限已饱和）
- **随机种子**：`20261230`（实验为确定性排序，无随机采样）。
- **命令**：
  ```powershell
  python -X utf8 scripts/research_tools/rag_optimization_bench.py --dry-run
  python -X utf8 scripts/research_tools/rag_optimization_bench.py --out scripts/research_tools/bench_result.json
  python -X utf8 -m pytest -o addopts= -p no:cacheprovider -q scripts/research_tools/test_rag_optimization_bench.py
  ```
- **分位口径**：耗时 P50/P95 升序取 `ceil(q*N)`；失败/异常计 `+∞` 并写 `p95IsInfinite`；`empty_evidence_items` 为排序后 0 候选被保留的题数。峰值内存由 `tracemalloc` 实测 **4.55MB**。均**未混入线上跨云 HTTP 往返**（#192 明确禁止混口径）。

### 3.1 完整对比表（24 组，节选与结论相关行；全量见 `bench_result.json`）

| 方法 | Hit@5 Chunk | Hit@5 Doc | MRR@5 Doc | 空证据题数 | 平均保留 | 纯阶段 P50/P95 (ms) |
|---|---:|---:|---:|---:|---:|---|
| baseline-RRF-top5（未重排） | 97.73% | 100% | 0.9337 | 0 | 5.00 | — |
| A-E1-fixed_threshold 0.35 | 88.64% | 100% | 0.9886 | 0 | 2.61 | 0（纯阈值） |
| A-E1-top1_ratio_0.35/0.7/0.95 | 90.91% / 84.09% / 79.55% | 100% / 100% / 97.73% | 0.9886 / 0.9886 / 0.9773 | 0 | 2.77 / 2.16 / 1.27 | 0 |
| A-E4-fixed_threshold 0.0 | 97.73% | 100% | 0.9508 | 0 | 5.00 | 0 |
| A-E4-top1_ratio_0.85 / 0.95 | 93.18% / 93.18% | 100% / 100% | 0.9508 | 0 | 3.82 / 1.95 | 0 |
| B-doc-diversity λ=0 / 0.1 / 0.2 / 0.3 / 0.5 / 0.8 | 97.73% / 88.64% / 77.27% / 72.73% / 72.73% / 72.73% | 100% | 0.9337→0.9356 | 0 | 5.00 | 0.028~0.029 / 0.034~0.036 |
| **C-bm25_only** | **100.00%** | **100%** | 0.9508 | 0 | 5.00 | 6.690 / 7.791 |
| **C-hybrid_0.3** | **100.00%** | **100%** | **0.9659** | 0 | 5.00 | 7.026 / 8.535 |
| C-hybrid_0.5 / 0.7 | 100.00% | 100% | 0.9545 | 0 | 5.00 | 6.997 / 7.584；6.964 / 7.990 |
| C-hybrid_0.5_expanded（同义扩展） | 100.00% | 100% | 0.9545 | 0 | 5.00 | 7.536 / 9.947（扩展增耗时但 MRR 未涨） |

补充说明：A-E1 的 MRR 0.9886 高于 A-E4 的 0.9508，是因为两个 arm 的排序本身不同（E1 交叉编码器 vs E4 MaxSim）；A 只做截断，不重排，因此 MRR 不变或随尾部剔除微升/降；E1 固定 0.35 在 top5 上把平均保留降到 2.61、Hit@5 Chunk 掉 9.09 个百分点，**直接印证「固定阈值砍证据」风险**。

### 3.2 权衡结论（耗时 vs 质量）
- C-hybrid_0.3 比原始 RRF top5 多花 ~7ms 纯 CPU、换 +2.27pp Hit@5 Chunk 与 +0.0322 MRR@5 Doc；相对 E1 基线（3574ms）仍是数量级更快，但 MRR@5 Doc 0.9659 仍低于 E1 的 0.9886，需结合 E4 MaxSim 融合后再定。
- 同义扩展（expanded）增加 ~0.5ms 纯计算但 MRR 未提升 → 负结果，放弃。
- A/B 两类均负收益，不进入详细设计；A 的 `min_k=1` fail-open 作为防 0 证据兜底约束移交 E4 后续 PR。

---

## 4. 推荐排序与下一步（阶段 2 入口）

1. **首选进入详细设计：C（BM25/RRF 混合）与 E4 MaxSim 分数融合（E4 + BM25 混合重排）**。理由：本机实测有正收益、纯标准库零依赖、许可友好、与 `apply_rerank` 同槽位零七键/接口变化；下一步需在同一 44 题 + **另建公开非盲留出集**上验证「MaxSim + BM25」融合权重，防止过拟合当前 44 题（当前 44 题既作调参又作验证，**不能宣称泛化提升**）。
2. **备选评估（需负责人批准小样本预算后再测）**：RAG-Fusion / HyDE / Step-Back 的 LLM 在线调用成本与 token 预算；本期仅完成离线估算与参考梳理，未实测。
3. **放弃**：A 独立自适应截断、B 同文档惩罚、C 同义扩展。

### 局限与红线声明
- 仅用公开非盲 44 题固定前 10 池；**未读取、解封或使用 G5-A 80 封存盲题、金标、runs 或组名映射**；未连接生产/共享数据库；未调用任何付费外部模型；未部署、重启或修改任何线上服务器配置/进程/安全组。
- 44 题样本小且池内 Recall@10=100%，结论仅限「池内重排」；上线质量需另建非盲留出集与隔离 PG16 真库回归后再判定。
- 本阶段未改任何在线业务代码、`pyproject.toml`/`uv.lock`、七键、迁移、CSV 结论或 84 接口/生成物；脚本为独立工具目录，配纯单测与 dry-run。
