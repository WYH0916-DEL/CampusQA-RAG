# G3-A 真实检索主链切换与向量空间迁移详细设计（FR-U01 / FR-U02 / FR-U03 / FR-U14）

> - **文档状态**：企业级详细设计定稿。Q1～Q12 推荐默认值全部定稿、直接执行，不留开放决策项。规则口径以[企业级软件开发基线 v1.1](CampusQA-RAG-企业级软件开发基线-v1.0.md)、[api-todo.csv](Api/api-todo.csv)、[delivery-plan.csv](Api/delivery-plan.csv)、[requirements-traceability.csv](Api/requirements-traceability.csv) 为 SSOT；本文件为工程实现详细设计，不擅自把任何接口或需求标为已完成/已实现。
> - **开发分支**：`feat/g3a-real-rag-cutover`（后续代码、迁移与测试实现直接在同一分支推进）。
> - **设计基点**：`origin/main` commit `d434d7008a10a1afba8fbe80380fe284cb752666`（PR #62 合入后主干，已含远程 BGE-M3 嵌入与 HTTP 重排端口配置及生产装配、L2 归一化、32 分批、重排异常收敛）。
> - **负责人**：王祎豪；**复核人**：曾谞炫（以 `delivery-plan.csv` G3-A 行复核人列为准）；**迁移链协调**：梁展榕（基线 7.1.2：梁展榕统一串接跨分支 `down_revision` 并保证单 head，本切片迁移字段与切量协议由王祎豪编写）。
> - **关联接口**：主契约 `API-010 POST /api/v1/chat/sessions/{id}/messages`；一致性收口涉及管理端 `API-037`（发布完整性复核）与 `API-041～045`（草稿块增改删合分后事务外重算，对齐各接口 `api-todo.csv` 既有 `契约备注` 与基线 5.2 H7），**上述 HTTP 接口路径、方法、请求 DTO 与状态码零变更**。
> - **关联需求与回归**：`FR-U01`（TC16/17/23）、`FR-U02`（TC18/19/20）、`FR-U03`（TC14/15）、`FR-U14`（TC21/22），以及 D-12 重排故障 `FT01` 判据、D-13 向量事务外重算。
> - **执行与测试分工**：开发模型完成设计、编码、迁移与测试代码编写；**独立测试由另一个 AI 按用户转交的完整提示词实跑**（纯单测、全量离线、D-24 真 PG 沙箱严格 0 skipped、远端真实 ONNX 联调与 GitHub CI）。本文所有测试矩阵均为待执行验收标准，未实测前不填通过数字。
> - **TODO 与状态红线**：本切片编码完成但未合入主干、未完成 8.4 三要件前，`api-todo.csv` 全部接口 `实现状态` 保持现状（API-010 保持 `TODO`，全局 `36 已实现 / 48 TODO` 不因本切片编码改变）；`G3-A` 在 `delivery-plan.csv` 保持 `进行中`；`requirements-traceability.csv` 各 FR `当前结论` 未闭环验收前保持原值（`未执行`），绝不伪造 `通过`。

---

## 1. 背景、现状核查与问题诊断

### 1.1 G3-A 目标与基线锚点

基线第 0 章与 6.3 将 G3-A 交付物定为“流事件、查询改写、混合检索和句级检查”。基线 5.3 明确向量模型统一 BGE-M3（1024 维、L2 归一化），切换模型须按 `embedding_model` 区分向量集合、分批重算并抽检召回、通过离线验证后整体切换，**不允许在同一有效索引中混用不同模型语义空间的向量**；5.4/5.5 规定向量与全文双路召回、RRF（k=60，取前 20）、bge-reranker-v2-m3 原始 logit 单次 sigmoid 后与 `rerankThreshold`（默认 0.35）比较、降级矩阵（D-12 区分技术故障与业务无据）与句级证据校验。

PR #62 已解决“端口适配器与配置装配缺失”，但其定位是按环境变量可选注入的适配层，**并未完成线上向量空间切换、存量 `local-hash-v1` 块重算、块编辑事务外重算合规化和主链降级/trace 契约闭环**。直接在生产环境配上 `EMBEDDING_BASE_URL` 就切流会触发下文 G-01～G-04 的真实正确性故障，必须先做本切片。

### 1.2 基点 `d434d70` 代码与运行事实（已逐项核实）

1. **查询侧端口注入与主链位置**：`Backend/user-client/app/modules/chat/ask_service.py`
   - `ChatAskService.__init__`（约 300～312 行）接收 `embedding_port`/`rerank_port`，默认 `LocalHashEmbedding()`（`model_id="local-hash-v1"`）与 `UnavailableReranker()`。
   - `get_chat_ask_service`（1215～1237 行）：仅当 `settings.embedding_base_url` 非空时构造 `BgeM3Embedding(model_id=settings.embedding_model, ...)`，仅当 `reranker_base_url` 非空时构造 `HttpReranker`；因此进程一旦配置 `EMBEDDING_BASE_URL`，`self._embedder.model_id` 立即变为 `BAAI/bge-m3`。
   - `_iterate_turn`（约 600～860 行）：先在一个 `isolation="repeatable read", readonly=True` 的 `_chat_db` 连接中读取 `load_base_frame_row` 与 `load_recent_context_rows`，用 `FrameResolver.resolve_turn` 得到 `rewritten_query`；随后 `_vector_route()` 在 **DB 事务外** `await self._embedder.embed_query(rewritten_query)`，再开 `REPEATABLE READ READ ONLY` 短事务 `vconn` 调 `vector_search(vconn, model_id=self._embedder.model_id, ...)`；`_fulltext_route()` 并发执行。
   - `asyncio.gather(..., return_exceptions=True)` 后：两路都异常则 `_finalize_error_frames(code="UNAVAILABLE")`（技术错误）；仅一路异常时用另一路继续，但 `retrieval` trace 只写 `vectorDegraded/fulltextDegraded` 与错误类名，**没有合并整体 `degraded` 标记，也没有对单路降级候选做关键词/条款/实体佐证过滤**。
   - 澄清短路 `decide_clarification`、空候选 `refused`、政策过滤、`apply_rerank`（捕获 `RerankDegradedFailure` 后走 `code="UNAVAILABLE"`，D-12 已正确）以及后续句级校验/引用快照落库均已挂载。
2. **向量 SQL 与索引**：`Backend/shared/src/campusqa_shared/rag/retrieve.py` 的 `_build_vector_query` 使用 `1 - (c.embedding <=> vec)` 余弦相似度，硬过滤 `_BASE_FILTERS`（`publish_status='published'`、`current_version = v.version_no`、`v.status='ready'`、`v.chunk_count>0`、`NOT is_deleted`）并强制 `AND c.embedding IS NOT NULL AND c.embedding_model = :p2`。迁移 `0005_documents.py` 在 `public.chunks` 建有部分 HNSW 索引 `ix_chunks_embedding_hnsw (embedding public.vector_cosine_ops) WHERE NOT is_deleted AND embedding IS NOT NULL`，**无 `(document_id, version_no)` 以外的模型过滤部分索引**，`vector_search` 当前也没有 `ef_search`/过滤后候选不足的扩大重查逻辑。
3. **文档入库与块编辑现状**（`Backend/ctr-client/app/modules/documents/service.py` 与 `parsing.py`）：
   - 文档解析 Worker `process_pending_document`（约 783 行）在 DB 事务外调 `embed_texts_async([item.content for item in drafts], get_settings())`（无 `model_id` 参数，按 `settings.embedding_base_url` 是否为空选远程 BGE 或本地哈希），随后事务内写 `chunks.embedding/embedding_model` 并把版本和文档置 `ready`，`document_versions.embedding_model` 取 `embedding_model_name(settings)`。
   - 草稿块 `add_chunk/edit_chunk/merge_chunks/split_chunk` 在已打开的 `conn.transaction()` **内部**执行 `await embed_text_async(...)` 远程 HTTP；`_after_chunk_change`（1360 行起）还会对 `embedding IS NULL` 的块在事务内逐条 `await embed_text_async`，随后直接把版本 `status` 置 `'ready'`、`stage='ready'` 并递增 `document_versions.revision`。这直接违反基线 5.2 H7/D-13 与 `api-todo.csv` 中 `API-041/042/044/045` 备注“改动块在事务外重新向量化并核验一致后才可发布”以及 `API-037`“发布事务只复核完整性并原子切指针”。
   - 但 `_draft_version`（1283 行）拒绝 `status IN ('pending','processing')` 的版本编辑（409 `PROCESSING`），且 `ChunkOut` 响应字段不含向量或 `status`——因此事务外重算改造**不能简单把版本 `status` 改回 `pending`**（会导致连续编辑块 409 与大量既有测试失败），必须按 Q4 设计保持草稿可编辑性。
   - `publish_document`（1105 行起）已有完整性门禁：要求版本 `status='ready'`、`chunk_count>0`、元数据齐全，并 SQL 复核活动块 `total == chunk_count == 非空非内容空计数` 且 `embedding IS NOT NULL AND embedding_model = document_versions.embedding_model`，不满足返回 `409 NOT_READY`。**但它未核对 `document_versions.embedding_model` 是否等于当前线上激活向量空间**，也缺 `vector IS NULL` 与影子列脏数据的一致性保护。
   - `chunks` 表在 0005 中列：`id bigint GENERATED ALWAYS AS IDENTITY`、`embedding public.vector(1024)`、`embedding_model varchar(100)`、`revision integer` 等，**`chunks` 上没有任何自定义 UPDATE 触发器**，运行角色 `campusqa_app` 被授予表级 `SELECT, INSERT, UPDATE`（无 DELETE/TRUNCATE）。向量空间回滚/复制版本函数 `_finalize_rollback_snapshot` 在 `process_pending_document` 中 `change_type='rollback'` 分支调用。
4. **Worker 与迁移链**：
   - `Backend/ctr-client/app/workers/document_worker.py` 的 `document_worker_loop` 循环调用 `process_next_pending_document()`，`worked=False` 时 sleep `index_worker_poll_seconds`（异常时也置 False 并 sleep）。基线 5.1 快照注明 lifespan 在配置 `DATABASE_URL` 时启动该 Worker。
   - 当前 Alembic 唯一 head 为 `0012_experiment_tables`（`down_revision="0011_rag_configs"`，`alembic_version.version_num` 字符串长度约束要求新 revision ≤32 字符，本设计取 `0013_embedding_space_switch` 共 27 字符）。共享触发器函数 `public.campusqa_maintain_timestamps('updated_at')`（0001 定义，要求表有 `created_at`/`updated_at` 两列且 `created_at` 不可变）可直接复用，**迁移 downgrade 绝不可 DROP 该共享函数**。
5. **实验台同源现状**：
   - `Backend/ctr-client/app/workers/experiment_worker.py` 的 `run_experiment_worker_once` 默认 `embedder=None, reranker=None`，传给 `ExperimentArmRunner` 后默认落为 `LocalHashEmbedding`/`UnavailableReranker`；`ExperimentService.__init__` 默认 `_embedder_model_id = LocalHashEmbedding().model_id`。
   - `freeze.py` 的 `build_corpus_frozen_block` 以 `embedder_model_id` 是否出现在语料 `embeddingModels` 中计算 `embeddingSpaceMatched`，`corpus_state_from_rows` 把 `embedding_models` 列表纳入 `snapshotId` 哈希；`runner.py` 每次 `vector_query` 在只读事务内重算 `_corpus_state` 的 `snapshot_id` 并返回。因此实验侧改造必须保证“冻结时记录的模型 ID”与“Worker 实跑端口模型 ID”来自同一工厂解析。
6. **trace 与 API-052 投影现状**：
   - `apply_rerank` 把 `cand.rerank_score` 覆盖为 sigmoid 后映射分，**原始 logit 未保存在候选或结果对象中**；`RerankResult` 只有 `candidates/ran_rerank_stage/degraded/.../score_source/candidate_scores`。
   - `trace_summary.build_candidate_snapshots` 生成的候选快照只有 `rerankScore`（仅被选中项有值）与 `rerankRank`，未记录原始 logit 和“是否通过阈值”布尔。
   - 管理端 `Backend/ctr-client/app/modules/qa_trace/schemas.py` 的 `TraceRetrievalOut`（无整体 `degraded` 字段）、`TraceRerankOut`（无 `rerankModelId`）、`TraceCandidateOut`（无 `rerankLogit/rerankPassed`）经 `mapper.py` 字段级白名单投影；`docs/运行统计与检索过程接口详细设计.md` Q11 是白名单契约说明，改字段须同步该文档。
7. **远端真实模型服务已实测事实**（引自 PR #62 独立验证评论 `#issuecomment-8087202260`，本切片仍须做端到端联调复核）：
   - `http://129.204.148.252:8081/embed` 返回 1024 维有限向量且服务端已 L2 归一化（客户端二次归一化幂等安全）；`http://129.204.148.252:8082/rerank` 返回 `[{index, score}]`，实测分数 `-11.032664`～`5.439742` 跨正负，确认为**原始 logit**，无服务端预 sigmoid，与 `apply_rerank` 单次 sigmoid 及 `rerankThreshold=0.35` 匹配。
   - 当前该服务为**公网裸 IP、明文 HTTP、未启用 Bearer 鉴权即可访问**，承载政策块正文与用户查询，存在窃听/篡改/滥用风险（见 G-06 与第 7 节加固方案）。

### 1.3 八项核心工程差距与对应基线

| 编号 | 现状缺陷 | 违反/风险条款 | 后果 | 定稿对策（Q） |
|---|---|---|---|---|
| G-01 | 查询模型由本进程 `EMBEDDING_BASE_URL` 决定；若重算直接覆盖主列 `embedding`，重算中途新旧块混杂；若先改库后改 env 则指针与向量不在同一快照 | 基线 5.3“另建向量集合、抽检后整体切换、不混空间” | 漏召回/错误相似度/跨空间查询 | 影子列 + 单行 DB 指针 + 同事务 MVCC 读指针与向量 + 按指针选编码器（Q2/Q3） |
| G-02 | 草稿块 CRUD 在 DB 事务内做远程 HTTP 嵌入并立即标 `ready` | 基线 5.2 H7、D-13、API-037/041~045 CSV 备注 | 长事务持行锁跨网络超时、未向量化草稿被判 ready 语义混乱 | CRUD 短事务置脏，Worker 事务外批量重算，`md5(content)` 防过期写，发布只复核完整性（Q4） |
| G-03 | ctr 入库/回填按进程 env 选嵌入模型，未与 DB 激活空间绑定 | 基线 5.3 模型/修订一致、5.4 完备性 | 切换前或回滚后新入库文档写入非激活空间而查不到 | 所有向量写入按 DB `active_model_id` 显式选编码器，无法匹配则不写错空间（Q5） |
| G-04 | 单路检索失败只写 `vectorDegraded/fulltextDegraded`（`qa_trace/mapper.py` 的 `stages` 已能据此把 retrieve 阶段标为 `degraded`），但 `TraceRetrievalOut` 无汇总 `degraded` 字段，且主链候选未按 5.5 做单路降级佐证过滤 | 基线 5.5 降级表第 2/3 行、5.4“不能静默拼成正常” | 单路故障时摘要缺统一降级布尔，或候选无关键词/条款/实体支撑仍放行生成 | 补 `retrieval.degraded` 汇总投影、单路候选经 `has_independent_corroboration` 过滤，不足走业务 `refused/clarify`（Q10） |
| G-05 | 重排只存选中项 sigmoid 分，原始 logit 与阈值通过布尔未保存 | 基线 5.5“保存原始分、映射方式、阈值通过的布尔与最终名次” | 无法复算重排阈值与 sigmoid 映射正确性 | 保存全量已打分候选 logit 与映射分，补 `rerankLogit/rerankPassed/rerankModelId` 投影（Q11） |
| G-06 | 裸 IP 公网 HTTP 推理端点可被任意环境变量指向非回环明文或带凭据 URL | 基线 8.1 模型出站安全精神、D-22 禁重定向/密钥命名空间 | 中间人窃取/篡改查询与向量、URL 内嵌秘密入库 | Settings 构造期 fail-fast URL 校验 + 非回环 HTTPS 默认 + `MODEL_SERVICE_INSECURE_HOSTS` 精确白名单（禁 `*`）并登记 D-27（Q6/第 7 节） |
| G-07 | 实验 Worker 与 `ExperimentService` 默认端口各自硬编码 `local-hash-v1` | 基线 5.3 模型统一、FR-A13 快照冻结 | 切 BGE 后实验冻结写 `local-hash-v1` 或错配 `space_matched=False` | 冻结 `embedder_model_id` 与 Worker 默认端口统一走共享工厂（Q12） |
| G-08 | FAQ 近似向量匹配上游无 `faqs` 表/接口（API-065～069 为 501，归曾谞炫） | 基线 5.5-3、7.1.2 分工边界 | 越权抢做他人模块或伪造 FAQ 向量联动 | 本切片不实现 FAQ 接口、不宣称 FAQ 指标；共享嵌入端口保持可供 FAQ 直接复用（Q1） |

---

## 2. 关键决策清单（Q1～Q12，推荐默认值定稿直接执行）

### 2.0 速查表

| Q | 决策点 | 定稿结论（一句话） |
|---|---|---|
| Q1 | 切片边界与治理 | 不新增 HTTP 接口（84 接口不变），切量走运维 CLI + 既有 Worker；CSV `TODO` 与 G3-A `进行中` 不动；新增 `0013` 迁移；D-27 登记传输与切换口径；FAQ 接口不在本切片 |
| Q2 | 向量空间隔离载体 | `chunks` 增两列影子向量（`shadow_embedding`/`shadow_embedding_model`），不建影子 HNSW 索引；主列继续复用既有 HNSW；切换/回滚在单事务内互换两列 |
| Q3 | 用户端向量空间一致性 | 每轮从 DB `active_model_id` 经端口解析器选 embedder（`local-hash-v1` 用本地哈希、激活 BGE 用 `BgeM3Embedding`）；搭车首事务读指针、事务外算查询向量、`REPEATABLE READ` 向量事务内复核指针未变；指针瞬态变化至多本轮向量路降级走全文，绝不跨空间查询 |
| Q4 | 草稿脏向量 H7 收口 | CRUD 短事务置 `embedding/shadow_embedding` 双列为 NULL 并更新文本/`revision`/审计；版本保持可编辑的 `ready` 状态（`stage='indexing'` 表脏）；Worker 事务外算好后批量 `unnest` UPDATE（带 `md5(content)` 守卫）且不增 `chunks.revision`；齐整后回写版本统一 `embedding_model` 并置 `stage='ready'`；发布复核 `embedding_model = active_model_id` |
| Q5 | 入库/回滚快照编码器选择 | `embed_texts_async`/`embedding_model_name` 增可选 `model_id` 显式指定目标空间；版本解析与回滚快照复制先读 DB `active_model_id`；复制历史块仅在其 `embedding_model = active_model_id` 时带向量，否则置 NULL 交 Worker 补齐；无法为 `active_model_id` 提供编码器则以既有 `EMBEDDING_FAILED` 失败，绝不写错空间向量 |
| Q6 | 批次与状态机模型 | `embedding_space_state`（单行 `id=1`）+ `embedding_rebuild_batches`（最多一条 `running/ready` 活跃批次，终态触发器禁改）；状态边严格白名单，纯 SQL 条件 + 触发器 + 列级权限三层防护 |
| Q7 | 离线抽检探针（无盲测泄漏） | 仅取已发布当前版本的**公开文档标题**（每文档 1 块、最多 24 篇）作为查询做目标向量空间自检索探针，统计 `docRecallAt1/docRecallAt5`，默认门槛 `docRecallAt5 >= 0.8`（硬下限 0.5），只把文档 ID 与命中布尔写入 `probe_report`；**绝不读取或使用任何盲测题面/金标** |
| Q8 | 原子切换与秒级回滚 | 全局固定 `pg_advisory_xact_lock(741905227)` 串行化所有向量写事务与切换/回滚（HTTP 全部在锁外算完）；Scope S 原子列互换；切换后旧向量留影子列，回滚无需重算（仅切换后新增脏行置 NULL 由主空间 Worker 追补）；全程写 `audit_logs` |
| Q9 | 检索召回与 HNSW 过滤 | 因 `_BASE_FILTERS` 只命中 `ready + current_version` 且切换覆盖全部 `ready` 版本，稳态下线上可检索块 100% 属同一 `embedding_model`；另保留基线 5.4 的兜底扩大重查（首轮不足 `limit` 时以 `ef_search` 扩大重查一次并截断，记 `vectorExpanded`），绝不绕过硬过滤凑数 |
| Q10 | 单路降级与 D-12 区分 | 向量路或全文路单路技术失败 → `retrieval.degraded=true` + 候选经 `has_independent_corroboration` 过滤，剩余不足走业务 `refused/clarify`；仅重排故障无佐证按 D-12 落技术 `UNAVAILABLE`；两路检索均技术故障落 `UNAVAILABLE` |
| Q11 | 重排 logit 留痕与 API-052 | `EvidenceCandidate`/`RerankResult` 末尾追加带默认值字段保存原始 logit 与全量映射分；API-052 三个 DTO 仅追加带 `None`/默认值的可选响应字段（向后兼容），同步 `运行统计...详细设计.md` Q11 与 mapper 消毒投影 |
| Q12 | 共享工厂与实验同源 | 新建 `campusqa_shared.rag.model_ports` 提供 URL 校验、端口工厂与目标模型 ID 解析；user 发问、ctr 入库 Worker、实验 `ExperimentService` 默认模型 ID 与 `run_experiment_worker_once` 默认端口统一经该工厂装配；实验直接构造 runner 的旧默认参数保留兼容单测 |

### 2.1 Q1：切片边界与接口/CSV/基线治理

- **不新增 HTTP 接口、不修改 84 项契约计数、不改 API-010 请求/SSE 事件帧结构与路径**。向量空间迁移属部署/运维动作，通过管理端包内运维 CLI（`python -m app.modules.documents.vector_space <子命令>`）与既有后台 Worker 执行，避免为运维命令扩张 OpenAPI 契约与前端类型。
- **HTTP 契约零破坏面**：
  - `API-010`：SSE 帧类型（`stage/token/citation/done/error`）与字段不变；`API-041～045` 响应 `ChunkOut` 字段不变（本来也不含 `embedding`/`status`），草稿未处理中时仍可连续编辑（不引入 409 `PROCESSING` 新触发场景）；`API-037` 仍在未就绪时返回既有 `409 NOT_READY`。
  - `API-052`：仅向响应 JSON 对象增加可选字段（客户端旧代码忽略未知键），不删除/改名任何现有字段，不改变既有字段语义（特别是 `rerankScore` 保持“最终选中候选的 sigmoid 映射分，未选中/跳过/降级为 null”语义不动，原始分另放 `rerankLogit`）。
- **基线与 D 台账**：本切片对“事务外重算、整体切换、单次 sigmoid、D-12 降级、禁重定向”均为**落实既有基线**；唯一需要正式补充基线正文的是 `EMBEDDING_BASE_URL`/`RERANKER_BASE_URL` 这组 Settings 推理 URL 的非回环 HTTPS 默认与裸 IP 白名单例外（基线原有非回环 HTTPS 字面在 8.1 模型路由登记条款中，未显式覆盖这两个 Settings 键）。按用户“偏离/补充基线必须改基线文档”的要求，**顺序追加 D-27**（不改动 D-01～D-26 原文），基线 5.3 增一条对应 `[基线]` 条款，并同步基线与 `docs/README.md` 中“下一个 D-xx”指针为 D-28。
- **FAQ 边界**：`faqs` 表与 `API-065～069`（负责人曾谞炫，Issue #58）不在本切片实现；共享 BGE 端口可直接被 FAQ 后续切片复用，本切片验收报告不得把 FAQ 向量直答写为已闭环。

### 2.2 Q2：向量空间隔离载体 —— 主列 + 影子列原子互换，不建第二套 HNSW

在 `public.chunks` 追加两列：

- `shadow_embedding public.vector(1024) NULL`
- `shadow_embedding_model varchar(100) NULL`
- CHECK `ck_chunks_shadow_embedding_pair`：`(shadow_embedding IS NULL) = (shadow_embedding_model IS NULL)`，强制影子向量与模型标签同有同无。

**为什么不建影子 HNSW 索引、也不建第二张向量表**：
1. 影子列只在离线预重算、探针精确扫描与切换/回滚互换时使用，**线上查询从不查影子列**。为 Shadow 建 HNSW 会让每次预重算写入都维护 ANN 图并在回滚互换后造成两个 HNSW 索引结构复杂化；不建影子 HNSW，预重算只是普通列 UPDATE，迁移 DDL 毫秒级完成（无需 `CONCURRENTLY` 非事务块）。
2. 切换完成后既有 HNSW `ix_chunks_embedding_hnsw` 建在主列 `embedding` 上，PostgreSQL 对 `UPDATE` 新主列向量自动维护该索引，切换事务提交即可用，无索引重建窗口。
3. 探针阶段对影子列的 Top-K 检索限定在 Scope S（已发布当前版本块，课程公开语料规模为千块量级），无索引时走精确余弦距离计算排序取前 5/10，实测耗时可接受且**结果是精确 Top-K 而非近似**，探针数字更可复现（探针 SQL 记录语句执行耗时 `probeQueryMs` 供容量复核）。

主列 `embedding`/`embedding_model` 既有 CHECK 约束不存在模型值枚举限制（0005 未建 `embedding_model` CHECK），因此允许 `local-hash-v1` 与 `BAAI/bge-m3` 分别存取；空间纯净由 Scope S 完备性 + 事务内互换 + 查询过滤共同保证。

### 2.3 Q3：用户端向量空间一致性协议（零停机、部署顺序自由、不持 DB 连接跨 HTTP）

**核心原则**：查询用哪个向量空间由 **DB 当前 `active_model_id`** 决定，而不是由进程环境变量单独决定。这样先在 user/ctr 进程配好 BGE 地址也不会提前影响线上（`active_model_id` 未切前仍是 `local-hash-v1`，查询继续走本地哈希向量空间正常作答），`switch` 提交后下一轮即切到 BGE，`rollback` 后下一轮自动回到旧空间，**全程无需重启 user 进程**。

`ChatAskService` 保持现有 `embedding_port` 参数用于测试注入固定端口，同时新增可选参数 `embedder_resolver: Callable[[str], EmbeddingPort | None] | None = None`：
- 生产 `get_chat_ask_service` 传入工厂闭包 `resolve_embedder_for_model(settings, model_id, shared_bge_embedder)`：
  - `model_id == "local-hash-v1"` → 返回进程共享的单例 `LocalHashEmbedding()`；
  - `settings.embedding_base_url` 非空且 `model_id == settings.embedding_model` → 返回 `get_chat_ask_service` 启动时预建的 `BgeM3Embedding` 单实例（复用连接/配置，避免每轮新建）；
  - 其它（例如 DB 已切到 BGE 但本进程漏配 `EMBEDDING_BASE_URL`，或配置了不认识的模型 ID）→ 返回 `None`。
- 当 `embedder_resolver is None`（未传 resolver 的既有直接构造单测）时，退化为现有行为：固定使用 `self._embedder`，`model_id` 取 `self._embedder.model_id`，跳过 DB 指针读取——保证既有直接构造 `ChatAskService` 的纯单测零改动通过。生产 DI 路径 `get_chat_ask_service` 必传 resolver，走完整 DB 指针协议。

生产路径 `_iterate_turn` 精确顺序：

1. **搭车现有只读事务读指针（零新增 DB RTT）**：在现有读取 `base_row`/`context_rows` 的 `REPEATABLE READ READ ONLY` 事务内，额外调用 `await ask_repository.load_active_embedding_model_id(conn)`，存入局部变量 `active_model_id_snapshot`（在打开块外写回局部变量，供事务外使用）。
2. **按指针选编码器**：`embedder = self._embedder_resolver(active_model_id_snapshot)`（若 `embedder is None` 抛内部专用异常 `EmbeddingModelNotConfiguredError`）；`model_id` 固定取 `active_model_id_snapshot`，不取 `self._embedder.model_id` 猜空间。
3. **在 DB 事务外计算查询向量**：`query_vec = await embedder.embed_query(rewritten_query)`（BGE 远程 HTTP 或本地哈希计算都不占数据库连接）。
4. **开向量检索短只读事务并复核指针**：新开 `vconn`（`isolation="repeatable read", readonly=True`），在同一事务内再次 `SELECT active_model_id`（调用 `load_active_embedding_model_id(vconn)`）并与 `active_model_id_snapshot` 比对：
   - 相等：调用 `vector_search(vconn, query_vector=query_vec, model_id=active_model_id_snapshot, ...)` —— 该事务的 MVCC 快照与第二次读指针一致，且切换/回滚是单事务列互换，所以**查到的行向量必属于 `active_model_id_snapshot` 空间**（即便并发切换已提交，本 `REPEATABLE READ` 事务在 PG 中首次快照在第一条 SQL 建立，指针 SELECT 与向量 SELECT 都在同一快照内；实现时确保第二次指针 SELECT 是该 `vconn` 事务第一条查询语句，`SET TRANSACTION`/`BEGIN` 语句不算快照语句）。
   - 不相等（恰好在这两次读之间的毫秒级窗口发生了 `switch`/`rollback`）：抛内部 `EmbeddingSpaceChangedDuringTurn` 异常，被 `gather(return_exceptions=True)` 捕获 → 本轮按向量路技术失败降级走全文路（`vectorErrorCategory="EmbeddingSpaceChangedDuringTurn"`，后续 Q10 打 `degraded=true`），**下一轮自动对齐新指针**，绝不用旧向量查新列或新向量查旧列。
5. **trace 如实记录**：`retrieval.embeddingModelId` 写本轮查询实际使用的 `model_id`（本地回退仍为 `'local-hash-v1'`，真实 BGE 写 `'BAAI/bge-m3'`），若发生指针漂移降级写 `activeModelIdAtVectorTx`（新可选内部 trace 键，不必加 API-052 白名单也可留库）。

`load_active_embedding_model_id(conn)` SQL（兼容未执行 `0013` 的库，与 A07 `to_regclass` 回退惯例一致）：
```sql
SELECT CASE
         WHEN to_regclass('public.embedding_space_state') IS NULL THEN 'local-hash-v1'
         ELSE COALESCE((SELECT active_model_id FROM public.embedding_space_state WHERE id = 1), 'local-hash-v1')
       END
```
对旧 `test_chat_ask_contract.py` 中自造 `fake_db` 的用例：因生产路径会调 `ask_repository.load_active_embedding_model_id(conn)`，实现时给对应 fake `conn` 补一个异步 `fetchval`（识别 `embedding_space_state` SQL 时返回 `'local-hash-v1'`，其余原有查询维持原 fake 行为），**只补桩、不放宽任何断言**；测试矩阵中明确断言默认配置下 `embedder` 为 `LocalHashEmbedding` 时不会发出任何远程 HTTP 请求。

### 2.4 Q4：草稿脏向量 H7 收口（CRUD 零 HTTP、Worker 事务外重算、不顶撞 `If-Match`）

**Scope S（向量迁移与完备性统一范围）**：所有满足以下条件的非删除知识块：
- 父文档 `d.publish_status <> 'deleted'`；
- 父版本 `v.status = 'ready'`（`v` 按 `(document_id, version_no)` 与 `c` 连接）；
- `c.is_deleted = false`。

Scope S 覆盖“当前线上正在检索的已发布当前版本”以及“未来一旦执行 `API-037` 发布即可上线的 `ready` 候选稿”，因此只要 Scope S 内所有块的主列向量统一属于 `active_model_id`，线上检索与后续发布都不可能出现跨空间混用。`pending/processing/failed` 的非 ready 版本由入库 Worker 在写主列时按 `active_model_id` 编码、或置脏后由主空间脏块回填 Worker 补齐；它们不满足 `_BASE_FILTERS` 的 `v.status='ready'` 与 `publish_document` 的 `status='ready'`，不可能被检索或发布。

**CRUD 短事务协议**（`add_chunk/edit_chunk/merge_chunks/split_chunk`，`delete_chunk` 软删块不改其它未删块向量，但触发统一齐整性复核）：
1. 进入现有 `_draft_version` 校验（`NOT_DRAFT`/`PROCESSING`/权限/`If-Match` 语义全部不变）与内容边界校验。
2. 对新增或正文/结构变动的行，在同一短事务 SQL 中设置：
   - 正文/全文索引字段按现有逻辑更新（`content/search_text/token_count/edit_reason` 等）；
   - `embedding = NULL, embedding_model = NULL, shadow_embedding = NULL, shadow_embedding_model = NULL`；
   - `chunks.revision = revision + 1`（内容修订版本照常递增，`If-Match` 语义不变），`updated_at` 由语句维护。
   - 合并时被软删的旧块 `is_deleted=true`，主合并行与拆分产生的左右块同样置四个向量字段为 NULL（任何正文变化都不保留旧向量）。`delete_chunk` 软删行本身置 `embedding=NULL, embedding_model=NULL`（清掉软删行向量进一步减小 HNSW 维护负担），其余块向量不动。
3. `_after_chunk_change` 重构为**纯 SQL、零网络调用**（已核实约束：`documents.status` 与 `document_versions.status` CHECK 枚举均为 `('pending','processing','ready','failed')`，`ck_document_versions_ready` 要求 `status='ready'` 时 `chunk_count>0`；`stage` 为无枚举 CHECK 的文本列，既有取值含 `'indexing'/'ready'`；`_DETAIL_SELECT` 中 `row["status"]`/`row["revision"]` 来自 `d.*` 即 `documents.status`/`documents.revision`）：
   - 用一条聚合 SQL 统计版本活动块 `total`、非空且模型匹配数 `matched_count`（与本轮目标模型比较）、`count(DISTINCT embedding_model)`；
   - 当 `total == 0`：沿用现有空块分支把 `document_versions` 与 `documents` 都置 `status='failed', stage='empty', progress=0`，写 `NO_TEXT` 与现有错误文案并递增对应 `revision`；
   - 当 `total > 0`：两表 `status` 均置 `'ready'`（**绝不置 `pending/processing`**，确保 `_draft_version` 允许管理员继续编辑其它块）；`document_versions.stage = 'ready'`（全部活动块向量非空且模型统一）或 `'indexing'`（存在脏块）；仅在齐整时更新 `document_versions.embedding_model = <统一模型>`，脏时不强写；`document_versions.revision = revision + 1` 与 `documents.revision = revision + 1` 保持现有 `_after_chunk_change` 语义不变（因为正文增删改本身就是一次文档修订，应递增文档 `revision`），`progress` 保持不变（0～100 CHECK 恒满足）；写既有 `_audit(...)` 日志（action/target_type='chunk'/detail 结构不变）。
4. **主空间脏块回填 Worker**（新模块 `Backend/ctr-client/app/modules/documents/backfill.py` 中 `process_main_embedding_backfill_once(batch_size: int = 128) -> bool`）：
   - 第一步（短只读事务）：读 `active_model_id`（记为 `target_model`）。查询 Scope S 中 `c.embedding IS NULL OR c.embedding_model IS DISTINCT FROM target_model` 的脏块（按 `c.id ASC LIMIT $n`，取 `c.id, c.document_id, c.version_no, c.content, md5(c.content) AS content_hash`）。Scope S 已覆盖全部 `ready` 已发布版本与 `ready` 候选稿；`pending/processing` 版本由解析 Worker 写完即齐整，`failed` 版本须重新解析不在回填范围。
   - 若无脏行返回 `False`；若有，调用 `embed_texts_async(texts, settings, model_id=target_model)` 在 **DB 事务与 advisory 锁之外**批量计算向量（HTTP 不持锁、不占数据库连接）。
   - 第二步（短写事务，锁顺序固定：先 advisory lock → 再按 id 更新 `chunks` → 最后更新涉及的 `document_versions` 元数据，不碰 `documents`）：
     - 第一句 `SELECT pg_advisory_xact_lock(741905227)`；
     - 单条 `UPDATE ... FROM unnest($1::bigint[], $2::text[], $3::text[], $4::text[])` 批量更新 `chunks.embedding`、`embedding_model` 和 `updated_at = now()`，**绝不修改 `chunks.revision`**（纯派生向量回填不顶撞块 `If-Match`，块编辑的 `If-Match` 核对的是 `chunk.revision`），`WHERE c.id = ids[i] AND NOT c.is_deleted AND md5(c.content) = hash[i]`——HTTP 期间正文被改的行 `md5` 不匹配而 0 更新，过期向量安全丢弃；
     - 在同一事务内对本批涉及的 `(document_id, version_no)` 重新聚合校验：当版本全部活动块 `embedding IS NOT NULL` 且全部 `embedding_model = target_model` 时，执行 `UPDATE public.document_versions SET embedding_model = $target, stage = 'ready', updated_at = now() WHERE ...`——**不修改 `document_versions.revision`，也不修改 `documents.revision`/`documents.status`**（已核实 `document_versions`/`chunks` 无强制 revision 触发器，不增版本/文档 revision 就不会顶撞管理员或发布操作的文档 `If-Match`）。
5. **发布门禁增强（`publish_document`）**：保留现有全部校验（`_fetch_detail` 文档 `revision` 的 `If-Match`、`version_no`、`row["status"]='ready'`（即 `documents.status`）、元数据、日期、`supersedes` 环检查、现有 `stats` SQL 三项计数一致），在同一事务内读取 `active_model_id`，并把 `stats` SQL 的 `embedded` 条件与显式复核强化为：活动块中 `embedding IS NOT NULL AND embedding_model = active_model_id` 的数量等于 `total`（同时保持 `document_versions.embedding_model = active_model_id` 或在齐整时一致）；不满足继续抛**既有原文本** `AppError(409, "NOT_READY", "知识块或向量索引不完整，禁止发布")`，**不在发布事务内做任何嵌入 HTTP 推理**，完全符合基线 5.2 H7 与 CSV `API-037` 备注。

### 2.5 Q5：入库解析与回滚快照向量空间绑定

在 `parsing.py` 对现有签名做**向后兼容的可选参数扩展**：
```python
def embedding_model_name(settings: Any, model_id: str | None = None) -> str: ...
async def embed_texts_async(
    texts: list[str],
    settings: Any,
    *,
    client: httpx.AsyncClient | None = None,
    model_id: str | None = None,
) -> list[list[float]]: ...
```
规则：
- `model_id is None`（旧调用）保持现有行为（`embedding_base_url` 非空走远程，否则本地哈希）——既有纯单测零回归。
- 显式传入 `model_id` 时严格按指定空间编码：
  - `model_id == "local-hash-v1"`：直接 `[embed_text(t) for t in texts]`（**即使配置了 `EMBEDDING_BASE_URL` 也不走远程**，保证切换前解析任务仍产 local-hash 空间向量）；
  - `model_id == settings.embedding_model` 且 `settings.embedding_base_url.strip()` 非空：走远程 `BgeM3Embedding`；
  - 其它组合：抛 `DocumentParseError("EMBEDDING_FAILED", "嵌入推理模型与目标向量空间不一致")`（内部 `error_code` 沿用既有 `'EMBEDDING_FAILED'`，不新造未受控错误码枚举值；具体原因写固定脱敏中文说明，不含 URL/密钥）。

`process_pending_document`（含 `change_type='rollback'` 的 `_finalize_rollback_snapshot` 分支，实现时先阅读该函数代码）：
- 在领取任务后的向量计算前读取 DB `active_model_id`（短只读查询），用 `model_id=active_model_id` 调 `embed_texts_async`；`document_versions.embedding_model` 与所有插入块 `embedding_model` 写该 `active_model_id`（不再直接信 env 推导值，二者在显式 `model_id` 下本来就相等）。
- 回滚快照复制历史块时：仅当源历史块 `embedding IS NOT NULL AND embedding_model = active_model_id` 时连同向量一起复制（无需重算、秒级就绪）；否则只复制文本/全文索引，向量列置 NULL 并置 `document_versions.embedding_model = active_model_id`，随后由 Q4 的主空间脏块回填 Worker 在事务外补齐向量并做齐整标记。若回滚复制直接把版本置 `ready` 且存在 NULL 向量块，发布门禁与检索 `c.embedding IS NOT NULL` 仍会保证未补齐块不被检索/发布，数据绝对安全。

### 2.6 Q6：批次生命周期与 `0013_embedding_space_switch` 迁移设计

迁移文件：`Backend/migrations/versions/0013_embedding_space_switch.py`
- `revision = "0013_embedding_space_switch"`（27 字符）
- `down_revision = "0012_experiment_tables"`（实现与合并前按梁展榕迁移链协调确认单 head；若届时 main 出现新迁移导致双 head，不并行改旧迁移，重挂 `down_revision` 到当时唯一 head 并保持本迁移 DDL 幂等约束名不变）
- 沿用项目 0005/0012 风格：`op.execute` 执行常量 SQL 元组（不用 SQLAlchemy 模型 ORM），**不出现 `SECURITY DEFINER`、不授 `campusqa_runtime`、不 GRANT `DELETE`/`TRUNCATE`/`ALL`**（既有迁移离线测试 `test_upgrade_ddl_safety_and_downgrade_order` 和 `test_chat_core_schema.py` 会正则拦截这些字样，连注释/字符串里都避免写出会触发正则的 GRANT 形式）。

#### 表 A：`public.embedding_space_state`（单行激活空间指针表）

| 列 | 类型/约束 | 说明 |
|---|---|---|
| `id` | `smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1)` | 单行固定主键 |
| `active_model_id` | `varchar(100) NOT NULL` | 当前线上生效向量空间（查询与主列目标空间） |
| `standby_model_id` | `varchar(100) NULL` | 构建期=待切入目标空间；切换完成后=刚换下的旧空间（供秒级回滚）；初始/取消后为 NULL |
| `status` | `varchar(24) NOT NULL DEFAULT 'stable' CHECK (status IN ('stable','building','ready_to_switch'))` | 空间迁移阶段 |
| `revision` | `integer NOT NULL DEFAULT 1 CHECK (revision > 0)` | 乐观锁版本号，每次 UPDATE 必须 `OLD+1` |
| `created_at` / `updated_at` | `timestamptz NOT NULL DEFAULT now()` | 供共享 `campusqa_maintain_timestamps('updated_at')` 使用 |

表级 CHECK：`ck_embedding_space_state_models_distinct`：`standby_model_id IS NULL OR standby_model_id <> active_model_id`。
种子行：`INSERT INTO public.embedding_space_state (id, active_model_id, status) VALUES (1, 'local-hash-v1', 'stable')`——保证迁移后未执行切量前线上行为与迁移前 100% 一致。

触发器（0001/0012 模式）：
1. `maintain_timestamps BEFORE UPDATE`：复用 `public.campusqa_maintain_timestamps('updated_at')`。
2. `guard_embedding_space_state BEFORE UPDATE`（自定义函数 `public.campusqa_guard_embedding_space_state()`，本迁移自建自删）：
   - `NEW.id <> OLD.id` 或 `NEW.revision <> OLD.revision + 1` → `RAISE check_violation`；
   - 允许状态边：`OLD.status = NEW.status`（仅指针互换的 `stable→stable` 回滚、或同状态幂等刷新）、`stable→building`、`building→ready_to_switch`、`ready_to_switch→building`、`building→stable`、`ready_to_switch→stable`；其它边一律 `RAISE check_violation`。
3. `forbid_embedding_space_delete BEFORE DELETE`：自定义函数 `public.campusqa_forbid_embedding_space_change()` 抛异常拒绝 DELETE（`campusqa_app` 本身无 DELETE 权，触发器再防 owner/误操作脚本删除单行指针）。

权限（`TO campusqa_app`）：
- `GRANT SELECT ON public.embedding_space_state TO campusqa_app`；
- `GRANT UPDATE (active_model_id, standby_model_id, status, revision) ON public.embedding_space_state TO campusqa_app`（不授 `id/created_at/updated_at` 写权，`updated_at` 由触发器维护）。

#### 表 B：`public.embedding_rebuild_batches`（空间重算与离线抽检批次表）

| 列 | 类型/约束 | 说明 |
|---|---|---|
| `id` | `bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY` | 批次 ID（`GENERATED ALWAYS` 与 `chunks` 一致；插入时不指定 id） |
| `source_model_id` | `varchar(100) NOT NULL` | 批次开始时激活空间（不可变） |
| `target_model_id` | `varchar(100) NOT NULL` | 目标空间（不可变），表 CHECK `target_model_id <> source_model_id` |
| `status` | `varchar(20) NOT NULL DEFAULT 'running' CHECK (status IN ('running','ready','completed','cancelled'))` | 批次状态；不含自动失败终态（外部模型临时故障可恢复重试），仅人工取消/切量完成终止 |
| `total_chunks` | `integer NOT NULL DEFAULT 0 CHECK (total_chunks >= 0)` | 最近 `start`/`probe` 记录的 Scope S 块数快照 |
| `probe_report` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(probe_report) = 'object')` | 探针报告（非敏感字段白名单） |
| `revision` | `integer NOT NULL DEFAULT 1 CHECK (revision > 0)` | CAS 乐观锁 |
| `created_by` | `bigint NULL REFERENCES public.users(id) ON DELETE RESTRICT` | 可选操作管理员 ID（可空供系统/无种子用户测试） |
| `created_at` / `updated_at` / `completed_at` | `created_at`/`updated_at` 默认 `now()`，`completed_at timestamptz NULL` | 时间戳 |

索引与状态约束：
- 部分唯一索引保证全局最多一个未结束批次：`CREATE UNIQUE INDEX uq_embedding_rebuild_batches_active ON public.embedding_rebuild_batches ((1)) WHERE status IN ('running', 'ready')`（表达式索引双括号是 PG 合法语法，建迁移单测断言 `pg_indexes` 定义存在）。
- 触发器 `guard_embedding_rebuild_batch BEFORE UPDATE`（自建函数 `campusqa_guard_embedding_rebuild_batch`）：
  - `OLD.status IN ('completed','cancelled')` → 任何 UPDATE 拒绝（终态只追加事实保护）；
  - 身份与创建字段不可变（`id/source_model_id/target_model_id/created_by/created_at` 与 OLD 一致）；
  - `NEW.revision = OLD.revision + 1`；
  - 状态边仅允许：`running→running`、`ready→ready`、`running→ready`、`ready→running`、`running→cancelled`、`ready→cancelled`；只有 `ready→running`? **注意切换完成状态是 `running/ready → completed`**：`switch` 要求批次为 `ready` 并直接更新为 `completed`！所以合法边补充 `ready→completed`（禁止 `running→completed` 跳过探针直接完成——用触发器把状态机闭环锁死）。完整允许边集合：`('running','running'), ('ready','ready'), ('running','ready'), ('ready','running'), ('ready','completed'), ('running','cancelled'), ('ready','cancelled')`。
- 时间戳触发器：`maintain_timestamps` 复用 `public.campusqa_maintain_timestamps('updated_at')`（`probe_report` 更新时同样刷新 `updated_at`）。
- 权限（`TO campusqa_app`）：
  - `GRANT SELECT ON public.embedding_rebuild_batches TO campusqa_app`；
  - `GRANT INSERT (source_model_id, target_model_id, status, total_chunks, probe_report, revision, created_by, completed_at) ON public.embedding_rebuild_batches TO campusqa_app`；
  - `GRANT UPDATE (status, total_chunks, probe_report, revision, completed_at) ON public.embedding_rebuild_batches TO campusqa_app`（不授身份列与 `created_at`）；
  - `GRANT USAGE, SELECT ON SEQUENCE` 对应 identity 序列（与 0012 序列授权写法一致，通过 `pg_get_serial_sequence('public.embedding_rebuild_batches','id')` 或直接序列名——PG 中 identity 序列名可用 `SELECT pg_get_serial_sequence(...)::regclass` 动态拼 GRANT 的 DO 块，或直接用表名推导的固定序列名 `public.embedding_rebuild_batches_id_seq`；0005 对 `GENERATED ALWAYS AS IDENTITY` 用的固定序列名是 `chunks_id_seq`，故固定写 `public.embedding_rebuild_batches_id_seq` 一致可靠）。
- **不设 DELETE 权限**；测试清理用 migration 角色或测试专用清理函数，业务运行角色只追加/更新。
- `chunks` 加列与 CHECK：
  - `ALTER TABLE public.chunks ADD COLUMN shadow_embedding public.vector(1024), ADD COLUMN shadow_embedding_model varchar(100)`（一条 ALTER TABLE 两动作）；
  - `ALTER TABLE public.chunks ADD CONSTRAINT ck_chunks_shadow_embedding_pair CHECK ((shadow_embedding IS NULL) = (shadow_embedding_model IS NULL))`；
  - 复用 0005 已授的表级 UPDATE 即可写影子列，无需额外 GRANT `chunks`。

#### Downgrade 规则（逆序完整无残留）

1. `DROP TRIGGER IF EXISTS ... ON` 两张新表与相关表（仅本迁移创建的触发器名）；
2. `DROP TABLE IF EXISTS public.embedding_rebuild_batches`、`DROP TABLE IF EXISTS public.embedding_space_state`（无外键相互依赖，先子后父顺序明确）；
3. `ALTER TABLE public.chunks DROP CONSTRAINT IF EXISTS ck_chunks_shadow_embedding_pair`；
4. `ALTER TABLE public.chunks DROP COLUMN IF EXISTS shadow_embedding, DROP COLUMN IF EXISTS shadow_embedding_model`；
5. `DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_rebuild_batch()`、`DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_space_state()`、`DROP FUNCTION IF EXISTS public.campusqa_forbid_embedding_space_change()`；
6. **绝不** `DROP FUNCTION campusqa_maintain_timestamps` 或 `campusqa_touch_document_timestamp`，不碰 `chunks` 主列 `embedding/embedding_model` 与任何既有表数据。
运维限制写明：迁移 downgrade 只在隔离 migration 测试库或切换前环境执行；生产若已切换空间，先做业务 `rollback` 再评估代码/DDL 回退（代码对 `to_regclass` 缺失有 `local-hash-v1` 回退，但已切到 BGE 的环境回退 DDL 前必须先业务回滚）。

---

## 3. 总体架构与调用时序

### 3.1 模块与依赖方向

新增/修改文件地图（全部在单一 `Backend` 迁移链下）：

| 层 | 文件 | 动作与职责 |
|---|---|---|
| 共享原语 | `Backend/shared/src/campusqa_shared/rag/model_ports.py`（新增） | `validate_model_service_base_url`、`validate_model_service_settings`（供两端 Settings model_validator 复用）、`parse_insecure_hosts`、`configured_embedding_model_id`、`build_embedding_port`、`build_rerank_port`、`resolve_embedder_for_model` 闭包工厂 |
| 共享原语 | `.../rag/contracts.py` | `EvidenceCandidate` 末尾追加 `rerank_logit: float \| None = None` |
| 共享原语 | `.../rag/rerank.py` | `RerankResult` 末尾追加 `candidate_logits: dict[int, float] = field(default_factory=dict)` 与 `candidate_scores_all: dict[int, float] = field(default_factory=dict)`（全量已打分候选的原始 logit 与 sigmoid 映射分；命名避开已有 `candidate_scores` 在 `apply_experiment_rerank` 的含义歧义，统一用 `candidate_logits` 和 `candidate_scores_all`）；`apply_rerank` 填充二者，`apply_experiment_rerank` 可只填既有 `candidate_scores` 不动指标契约 |
| 共享原语 | `.../rag/retrieve.py` | `vector_search` / `vector_search_sa` 末尾追加可选参数 `ef_search: int \| None = None`（默认 `None` 不执行任何额外 `SET LOCAL`，返回类型与 SQL 完全不变，既有测试零影响）；当 `ef_search` 非 None 时在同一 `vconn` 事务内先执行 `SET LOCAL hnsw.ef_search = <int 参数白名单校验 40..1000>` 再执行原向量 SQL。两次查询的编排放在 `ask_service._vector_route`（见 Q9）。 |
| 共享原语 | `.../rag/trace_summary.py` | `build_candidate_snapshots` 增可选 `rerank_logits=None, rerank_scores_all=None, rerank_threshold=None`，候选字典新增 `rerankLogit`、`rerankPassed` 键 |
| 迁移 | `Backend/migrations/versions/0013_embedding_space_switch.py`（新增） | 上述两表 + `chunks` 两影子列 + CHECK/索引/触发器/序列权限/种子行 |
| ctr 文档 | `.../app/modules/documents/parsing.py` | `embed_texts_async`/`embedding_model_name` 可选 `model_id` 参数与严格空间编码 |
| ctr 文档 | `.../app/modules/documents/service.py` | CRUD 去事务内 HTTP、`_after_chunk_change` 纯 SQL 齐整复核、`publish_document` 激活空间门禁、`process_pending_document` 与回滚快照按 DB `active_model_id` 编码/复制 |
| ctr 文档 | `.../app/modules/documents/vector_space.py`（新增） | Scope S 常量 SQL、状态查询、批次 `start/cancel/probe/switch/rollback` 服务函数、CLI `python -m app.modules.documents.vector_space`（argparse 子命令） |
| ctr Worker | `.../app/modules/documents/backfill.py`（新增，或并入 `vector_space.py` 与 `service.py` 分层） | `process_main_embedding_backfill_once` 与 `process_shadow_embedding_backfill_once` 纯 Worker 协程（HTTP 在事务与 advisory 锁外、批量写短事务） |
| ctr Worker | `.../app/workers/document_worker.py` | `document_worker_loop` 每轮依次尝试文档解析任务、主空间脏块回填、影子空间回填；任一失败记录脱敏异常并 sleep，防热循环 |
| user 仓储 | `.../app/modules/chat/ask_repository.py` | 新增 `load_active_embedding_model_id(conn)` |
| user 主链 | `.../app/modules/chat/ask_service.py` | `ChatAskService` 可选 `embedder_resolver`；`_iterate_turn` 指针读取与复核、Q10 单路降级佐证与 `degraded` 合并、`trace_parts["rerank"]` 增补模型与阈值信息、`build_candidate_snapshots` 传 logit 映射；`get_chat_ask_service` 用共享工厂 |
| 管理端 trace | `.../app/modules/qa_trace/schemas.py`、`mapper.py` | 白名单新增可选字段投影与 `retrieve` 阶段 `degraded` 推导 |
| 实验台 | `.../app/modules/experiments/service.py`、`.../app/workers/experiment_worker.py` | 默认 `embedder_model_id` 与默认 `embedder/reranker` 统一走共享工厂（显式传参的单测完全不变） |
| 配置模板 | `Backend/user-client/app/core/config.py`、`.env.example`；`Backend/ctr-client/app/core/config.py`、`.env.example` | 新增 `model_service_insecure_hosts: str = ""` + 共用 URL validator 调用；`.env.example` 补注释示例；根/子 README 补切量 CLI 与部署说明 |

### 3.2 向量空间切换端到端时序（线上查询零中断）

```
操作者(王祎豪/运维)      CLI/Worker(ctr)            PostgreSQL(单一事实源)          user-client(发问进程)
     │  1. 双端配置相同 EMBEDDING_BASE_URL/EMBEDDING_MODEL     │                              │
     │     + MODEL_SERVICE_INSECURE_HOSTS(若用裸IP http)      │                              │
     │  2. start ──────────► 短事务: advisory lock + state FOR UPDATE                      │
     │                     校验 active=local-hash, 清 Scope S shadow                      │
     │                     建 batch(running, source=local-hash,target=BAAI/bge-m3)         │
     │                     state(status=building, standby=BAAI/bge-m3, revision+1)         │
     │                     │◄── active_model_id 仍为 local-hash-v1 ──│                     │
     │                     │                                 │◄── 每轮仍用 LocalHash 正常作答 ──│
     │  3. Worker 循环自动跑影子回填：读脏 shadow 行(只读短事务) │                              │
     │     事务外批量 BGE /embed（32/批，L2 归一化）            │                              │
     │     短写事务: advisory lock → 批量 UPDATE shadow WHERE id+md5 匹配                  │
     │                     │（期间线上主列 embedding 分毫未动，旧空间检索零影响）             │
     │  4. probe ─────────► 锁内复核 Scope S 影子覆盖=100%     │                              │
     │                     每文档公开标题做目标空间精确探针检索  │                              │
     │                     docRecallAt5 达标 → batch=ready, state=ready_to_switch          │
     │  5. switch ────────► 单事务：advisory lock + state FOR UPDATE                        │
     │                     复核批次=ready 且覆盖仍 100%      │                              │
     │                     Scope S 原子互换 (embedding↔shadow, model↔model)                │
     │                     state(active↔standby 互换, status=stable, revision+1)           │
     │                     batch(status=completed, completed_at) + audit_logs INSERT       │
     │                     COMMIT ── MVCC 原子可见 ──┐        │                              │
     │                                               └───────►│ 下一轮：首事务读到 active=BGE     │
     │                                                        │ 事务外用 BGE embedder 编码查询    │
     │                                                        │ vconn 复核 active 未变→查新 BGE 向量│
     │  6. 若指标异常 rollback ──► 同一把 advisory lock 同事务把保留在 shadow 的旧向量换回，   │
     │                             active/standby 再互换回 local-hash-v1；下一轮自动回到旧空间 │
```

### 3.3 草稿块编辑与 Worker 回填时序

```
管理员 PATCH /admin/chunks/{id}          ctr service                     document_worker
  │ If-Match + 新正文                     │                                  │
  │─────────────────────────────────────►│ 短事务：_draft_version/If-Match    │
  │                                      │ 更新 content/search + 四个向量列置 NULL + revision+1
  │                                      │ _after_chunk_change 纯 SQL 更新 chunk_count/审计
  │                                      │ 版本 status 保持 ready, stage='indexing'
  │◄── 200 ChunkOut（毫秒级，无 HTTP 推理）│                                  │
  │                                      │                                  │ 1. 事务外批量 embed_texts(model_id=active_model_id)
  │                                      │◄── 短写事务 advisory lock + UPDATE WHERE md5(content)=读时hash
  │                                      │   （不增 chunks.revision）齐整版本回写 embedding_model 与 stage='ready'
  │  若提前点发布 API-037：publish 检查 embedded==total 且 model==active_model_id，不齐即 409 NOT_READY（零事务内推理）
```

---

## 4. 迁移 `0013_embedding_space_switch` 完整 DDL 与升降级草案

### 4.1 执行顺序与结构清单

`upgrade()` 按 `_UPGRADE_STATEMENTS` 顺序逐条 `op.execute`：

1. `ALTER TABLE public.chunks ADD COLUMN shadow_embedding public.vector(1024), ADD COLUMN shadow_embedding_model varchar(100)`。
2. `ALTER TABLE public.chunks ADD CONSTRAINT ck_chunks_shadow_embedding_pair CHECK ((shadow_embedding IS NULL) = (shadow_embedding_model IS NULL))`。
3. 建表 `public.embedding_space_state`（含 `created_at/updated_at`、全部 CHECK）并 `INSERT` 种子行 `(1, 'local-hash-v1', 'stable')`。
4. 建表 `public.embedding_rebuild_batches`（含全部 CHECK 与 `created_by` FK 到 `public.users(id) ON DELETE RESTRICT`）。
5. `CREATE UNIQUE INDEX uq_embedding_rebuild_batches_active ON public.embedding_rebuild_batches ((1)) WHERE status IN ('running', 'ready')`。
6. 创建三个本迁移私有函数：
   - `public.campusqa_forbid_embedding_space_change() RETURNS trigger`：直接 `RAISE check_violation USING MESSAGE = 'embedding_space_state singleton cannot be deleted'`（仅用于 DELETE 触发器）。
   - `public.campusqa_guard_embedding_space_state() RETURNS trigger`：守 `id` 不变、`revision = OLD.revision + 1`、合法状态边（同状态允许；跨状态仅允许 `stable↔building`、`building↔ready_to_switch` 及 `ready_to_switch→stable`/`building→stable`/`stable→building` —— 精确集合：`('stable','building'), ('building','ready_to_switch'), ('ready_to_switch','building'), ('building','stable'), ('ready_to_switch','stable'), ('stable','stable'), ('building','building'), ('ready_to_switch','ready_to_switch')`）。
   - `public.campusqa_guard_embedding_rebuild_batch() RETURNS trigger`：守终态（`OLD.status IN ('completed','cancelled')` 拒绝 UPDATE）、身份/创建列不变（`id, source_model_id, target_model_id, created_by, created_at`）、`NEW.revision = OLD.revision + 1`、允许状态边仅 `('running','running'), ('ready','ready'), ('running','ready'), ('ready','running'), ('ready','completed'), ('running','cancelled'), ('ready','cancelled')`。
7. 创建触发器（`maintain_timestamps` 全部复用 `public.campusqa_maintain_timestamps('updated_at')`）：
   - `maintain_timestamps BEFORE UPDATE ON public.embedding_space_state`
   - `guard_embedding_space_state BEFORE UPDATE ON public.embedding_space_state`
   - `forbid_embedding_space_delete BEFORE DELETE ON public.embedding_space_state`
   - `maintain_timestamps BEFORE UPDATE ON public.embedding_rebuild_batches`
   - `guard_embedding_rebuild_batch BEFORE UPDATE ON public.embedding_rebuild_batches`
8. 最小权限 GRANT（无 `SECURITY DEFINER`，无 `campusqa_runtime`，不授 DELETE/TRUNCATE）：
   - `GRANT SELECT ON public.embedding_space_state TO campusqa_app`
   - `GRANT UPDATE (active_model_id, standby_model_id, status, revision) ON public.embedding_space_state TO campusqa_app`
   - `GRANT SELECT ON public.embedding_rebuild_batches TO campusqa_app`
   - `GRANT INSERT (source_model_id, target_model_id, status, total_chunks, probe_report, revision, created_by, completed_at) ON public.embedding_rebuild_batches TO campusqa_app`
   - `GRANT UPDATE (status, total_chunks, probe_report, revision, completed_at) ON public.embedding_rebuild_batches TO campusqa_app`
   - `GRANT USAGE, SELECT ON SEQUENCE public.embedding_rebuild_batches_id_seq TO campusqa_app`

注意 `GENERATED ALWAYS AS IDENTITY` 主键：插入时**绝不显式提供 `id` 列**（所以 `INSERT` 列白名单不含 `id` 是正确的，显式插 id 也会被 PG 拒绝除非 `OVERRIDING SYSTEM VALUE`——应用与测试都不需要显式插 id）。

### 4.2 Downgrade 顺序

1. 逐表 `DROP TRIGGER IF EXISTS` 本迁移的 5 个触发器；
2. `DROP TABLE IF EXISTS public.embedding_rebuild_batches`、`DROP TABLE IF EXISTS public.embedding_space_state`；
3. `ALTER TABLE public.chunks DROP CONSTRAINT IF EXISTS ck_chunks_shadow_embedding_pair`；
4. `ALTER TABLE public.chunks DROP COLUMN IF EXISTS shadow_embedding, DROP COLUMN IF EXISTS shadow_embedding_model`；
5. `DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_rebuild_batch()`、`DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_space_state()`、`DROP FUNCTION IF EXISTS public.campusqa_forbid_embedding_space_change()`；
6. **绝不** DROP `public.campusqa_maintain_timestamps()`，不修改 `chunks.embedding`/`chunks.embedding_model` 主列数据。

### 4.3 既有迁移/Schema 测试同步精确清单（只改 head 断言与 head 表集合，不削弱断言）

逐文件核对规则（禁止无脑全局替换 `_EXP_REVISION` 导致把“回退目标 `0012`”也改错）：

| 文件 | 当前引用（基点行号） | 处理规则 |
|---|---|---|
| `Backend/ctr-client/tests/test_chat_core_migration.py` | 123 行 `assert version == "0012_experiment_tables"` | 改为 `0013_embedding_space_switch`，注释同步 |
| `Backend/ctr-client/tests/test_experiments_migration.py` | `_EXP_REVISION = "0012_experiment_tables"`（28 行），用于 95/172/178/198 及 `downgrade(_RAG_REVISION)`（89/170 行） | 保留 `_EXP_REVISION` 作为 `0012` 定义（如需 downgrade 中间步可显式使用 `_EXP_REVISION`）；新增 `_HEAD_REVISION = "0013_embedding_space_switch"`，把“`upgrade('head')` 后版本断言”和 `finally` 中 `if cur != ...`/`version_num ==` 的 **head 断言**改为 `_HEAD_REVISION`；回退到 `_RAG_REVISION` 验证 0012 实验表消失的断言保持不变，并补充一次 `downgrade(_EXP_REVISION)` 验证本迁移影子列/两表消失、`0012` 表仍在的往返断言 |
| `Backend/ctr-client/tests/test_experiments_postgres.py` | 430 行 `== "0012_experiment_tables"` | head 版本断言改 `0013_embedding_space_switch` |
| `Backend/ctr-client/tests/test_g4ux_experiment_isolation_postgres.py` | 655 行 `"0012_experiment_tables"` | 若为 head `version_num` 断言则改为 `0013_embedding_space_switch`（实现前读该行上下文确认非 downgrade 目标） |
| `Backend/ctr-client/tests/test_model_routes_migration.py` | `_EXPERIMENT_REVISION`（41 行）与 `_assert_schema` 精确全表集合比对（53～63 行）；357、436、456 行调用点 | `_EXPERIMENT_REVISION` 保留用于显式回退到 `0012` 的目标；新增 `_HEAD_REVISION` 与 `_HEAD_EXTRA_TABLES = ["embedding_space_state", "embedding_rebuild_batches"]`，仅 **升级 head 后** 的 `_assert_schema(owner, _HEAD_REVISION, all_tables + _HEAD_EXTRA_TABLES)` 使用新集合；任何 downgrade 到中间 revision 的表集合断言原样保留（实现时先读 345～360、425～458 行区分 head 与回退调用点） |
| `Backend/ctr-client/tests/test_rag_configs_api.py` | 426 行 `script.get_heads() == ["0012_experiment_tables"]` | 改 `["0013_embedding_space_switch"]`（纯离线断言） |
| `Backend/ctr-client/tests/test_rag_configs_postgres.py` | 218 行 `version == "0012_experiment_tables"` | head 断言改新 revision |
| `Backend/user-client/tests/test_chat_core_schema.py` | 48 行 `get_heads()`、65 行 revision 有序列表 | `get_heads()` 改新 head；有序列表末尾追加 `"0013_embedding_space_switch"`；保持禁 `SECURITY DEFINER`/DELETE GRANT 正则测试不弱化 |
| `Backend/user-client/tests/test_favorites_postgres.py` | 398 行 `version == "0012_experiment_tables"` | head 断言改新 revision |
| `Backend/ctr-client/app/api/registry.py` 中的历史 `alembic_version=0012...` 字符串 | 生成自历史 `api-todo.csv` 已签署 `契约备注` | **不手工改、不回填改历史实测字符串**（历史证据保留当时事实） |

新增独立迁移测试文件：`Backend/ctr-client/tests/test_embedding_space_switch_migration.py`（离线 SQL 检查 + migration 套件真库升级/降级往返、`campusqa_app` 运行角色权限与触发器负例，跑完清理自有测试行并恢复 head）。

---

## 5. 向量空间切换、CLI 与 Worker 精确协议

### 5.1 常量与 Scope S SQL 片段

- 全局互斥键：`CUTOVER_ADVISORY_LOCK_KEY = 741905227`（bigint 常量，`SELECT pg_advisory_xact_lock($1)` 传入）。
- 主空间回填 Worker 与影子空间回填 Worker 的写事务、CLI `switch`/`rollback` 写事务、`start` 写事务，**都先执行这一句 advisory xact lock 再做任何行写**。所有推理 HTTP 调用一律发生在获取该锁之前。因为所有向量写事务都先拿同一把互斥咨询锁再写行，彼此不会交错，且锁内没有网络 I/O（只有百毫秒级 SQL），不会形成锁堆积或死锁环；`lock_timeout` 显式 `SET LOCAL lock_timeout = '10s'` 防外部 owner 会话持锁卡死。
- Scope S 的 SQL `FROM/WHERE` 模板（用于 `SELECT` 统计；`UPDATE` 时以 `c.id IN (SELECT id FROM scope_s_subquery)` 保证每个 `chunks` 行只被更新一次、不受 join 重复影响）：

```sql
SELECT c.id
FROM public.chunks AS c
JOIN public.document_versions AS v
  ON v.document_id = c.document_id AND v.version_no = c.version_no
JOIN public.documents AS d ON d.id = c.document_id
WHERE v.status = 'ready'
  AND d.publish_status <> 'deleted'
  AND NOT c.is_deleted
```

Scope S 完备性判定 SQL（在持 advisory lock 的事务内执行）：
```sql
SELECT count(*) AS total,
       count(*) FILTER (
           WHERE c.embedding IS NOT NULL AND c.embedding_model = $1::text
       ) AS main_ready,
       count(*) FILTER (
           WHERE c.shadow_embedding IS NOT NULL AND c.shadow_embedding_model = $2::text
       ) AS shadow_ready
FROM public.chunks AS c
JOIN public.document_versions AS v
  ON v.document_id = c.document_id AND v.version_no = c.version_no
JOIN public.documents AS d ON d.id = c.document_id
WHERE v.status = 'ready' AND d.publish_status <> 'deleted' AND NOT c.is_deleted
```

### 5.2 影子向量批量回填 SQL（Worker 在锁外算完向量后执行）

短写事务顺序：
1. `SELECT pg_advisory_xact_lock(741905227)`；`SET LOCAL lock_timeout = '10s'`；
2. 重读 `embedding_space_state`（校验 `standby_model_id` 等于本批影子目标模型且 `status` 属于 `('building','ready_to_switch')`——若期间已 `switch`/`cancel` 导致状态或 standby 不符，直接返回 `0` 回滚/提交空事务，绝不把过期影子写进已换位的列）；
3. 批量更新（`unnest` 四数组，行顺序按 `id ASC`）：
```sql
UPDATE public.chunks AS c
SET shadow_embedding = u.vec::text::vector,
    shadow_embedding_model = u.model,
    updated_at = now()
FROM unnest($1::bigint[], $2::text[], $3::text[], $4::text[])
     AS u(id, vec, model, content_hash)
WHERE c.id = u.id
  AND NOT c.is_deleted
  AND md5(c.content) = u.content_hash
  AND (c.shadow_embedding IS NULL OR c.shadow_embedding_model IS DISTINCT FROM u.model)
```
4. 若该影子批次当前为 `ready` 但本次查出 Scope S 仍有影子脏行（例如有新候选进入 `ready`），同事务把批次 `status` 退回 `'running'`、`revision = revision + 1`，并把 `embedding_space_state.status` 退回 `'building'`、`revision = revision + 1`（触发器允许 `ready→running` 与 `ready_to_switch→building`），重新走 `probe` 门禁后才允许 `switch`——防止“批次 ready 后新增块未建影子向量但绕过校验”（`switch` 本身仍有锁内 100% 覆盖复核双保险）。

### 5.3 运维 CLI 契约（`python -m app.modules.documents.vector_space <子命令>`）

放在 `Backend/ctr-client/app/modules/documents/vector_space.py`（`if __name__ == "__main__":` 调 `main()`）。所有子命令用 `_db()`（与 `service.py` 同一运行时 DSN/角色 `campusqa_app`，尊重 D-24），输出**单行 JSON 到 stdout**（UTF-8、无密钥/无 DSN/无堆栈），失败写 stderr 简短原因并返回非零退出码（`2` = 参数/前置条件冲突，`3` = 配置校验失败，`1` = 未预期异常）。写库操作统一在 `audit_logs` 留痕（`actor_id` 从 `--actor-id` 传入，默认 NULL；`audit_logs.actor_id` 可空，`target_id` 传 `1` 或 batch id——`ck_audit_logs_target_id` 要求 `target_id > 0`）。

| 子命令 | 参数 | 前置校验与事务行为 | 成功输出 JSON 关键字段 |
|---|---|---|---|
| `status` | 无 | 只读：`to_regclass` 判断表是否存在；读 state、当前活跃 batch、Scope S 的 `total/main_ready/shadow_ready` 统计（只读单事务保证同一快照） | `{"activeModelId":..., "standbyModelId":..., "spaceStatus":..., "stateRevision":..., "batch": null 或 {id,status,sourceModelId,targetModelId,revision}, "scope": {"total":N,"mainReady":N,"shadowReady":N}}` |
| `start` | `--model`（默认读 `settings.embedding_model`）、`--actor-id`（可选 int） | 短写事务 + advisory lock + state `FOR UPDATE`：要求 `status='stable'`；目标 `model` 必须非空、非 `'local-hash-v1'`、等于 `settings.embedding_model` 且 `embedding_base_url` 非空（保证目标确实走真实 BGE 端口）；`source_model_id = active_model_id`；`target_model_id = model`；把 Scope S 的 `shadow_embedding/shadow_embedding_model` 全部清 NULL；`INSERT` batch `running`（`total_chunks` 写当前 Scope S count，`created_by=actor_id`）；更新 state `standby_model_id=model, status='building', revision+1`；写 `audit_logs`（action `embedding_space.start`，target_type `embedding_space_state`）。若已有活跃 batch（`running/ready`）或 `status<>'stable'`，因部分唯一索引/前置检查抛冲突退出码 2 | `{"batchId":..., "sourceModelId":..., "targetModelId":..., "scopeTotal":...}` |
| `cancel` | `--actor-id` | 短写事务 + advisory lock：要求 state `status IN ('building','ready_to_switch')` 且存在活跃 batch；把 batch `status='cancelled'`、`completed_at=now()`、`revision+1`；state 回 `status='stable'`、`standby_model_id=NULL`、`revision+1`（主列向量从未被本批次改动，线上检索完全不变；残留影子列数据在下一次 `start` 会被清空重建，不被查询读取）；写审计 `embedding_space.cancel` | `{"cancelledBatchId":..., "activeModelId":...}` |
| `probe` | `--min-doc-recall-at-5`（默认 `0.8`，合法范围 `[0.5, 1.0]`）、`--actor-id` | 分两阶段：① 短只读事务锁外先读 state/batch 要求 `status IN ('building','ready_to_switch')` 且 batch 为当前活跃 batch；读 Scope S 覆盖统计，若不达 100%（`total=0` 或 `shadow_ready != total`），更新 batch `total_chunks` 与 `probe_report={"coverageComplete":false,...}`（若原为 `ready` 同步回 `running`）并以退出码 2 返回未覆盖数字；② 覆盖达 100% 后，在短只读事务取最多 24 篇已发布当前版本且标题非空文档的代表块（每文档 `min(c.id)` 块，`ROW_NUMBER() OVER (PARTITION BY v.document_id ORDER BY c.id)` 取 `rn=1` 按 `document_id ASC LIMIT 24`），对每篇用目标 `BgeM3Embedding.embed_query(v.title)` 在事务外算向量，再对每条查询在短只读事务（或单个大只读事务内完成向量查询——向量已在内存则**整个探针 SQL 阶段放一个只读事务内完成**，保证所有探针共享同一快照）执行影子精确 Top-5 SQL：`SELECT c.document_id FROM public.chunks c JOIN ... Scope S WHERE c.shadow_embedding IS NOT NULL AND c.shadow_embedding_model=$model ORDER BY c.shadow_embedding <=> $vec LIMIT 5`；统计 `docRecallAt1`、`docRecallAt5`；③ 短写事务复核批次仍为活跃且 state 未变：写 `probe_report`（含 `sourceModelId,targetModelId,scopeTotal,shadowReady,probeDocCount,docRecallAt1,docRecallAt5,minDocRecallAt5,passed` 与逐题 `{documentId, topDocumentIds, hitAt1, hitAt5}`，只存数字 ID 和布尔，不存标题文本，序列化 `allow_nan=False`）、`total_chunks`；`passed=True` 则 batch `status='ready'`、state `status='ready_to_switch'`，否则 batch 保持/退回 `'running'`、state `'building'`；`revision+1`，写审计 `embedding_space.probe` | `{"batchId":..., "passed":true/false, "docRecallAt5":..., "docRecallAt1":..., "minDocRecallAt5":..., "probeDocCount":...}`（未达标退出码 2） |
| `switch` | `--actor-id` | 单写事务：advisory lock + state `FOR UPDATE`；要求 state `status='ready_to_switch'` 且当前活跃 batch `status='ready'`、`batch.target_model_id == state.standby_model_id`、`batch.source_model_id == state.active_model_id`；锁内重跑 Scope S 完备性 SQL 确认 `total > 0` 且 `main_ready`（对当前主空间不要求 100%，因为非 Scope S 不管，Scope S 内主空间切换前本来就是激活旧空间，只核对 `shadow_ready == total` 与 `total` 等于批次 `total_chunks` 或在报告中更新实际切换行数）——**核心判定为 `shadow_ready == total AND total > 0`**；执行 Scope S 原子互换 UPDATE（下方 SQL）；state 互换 `active_model_id` 与 `standby_model_id`、`status='stable'`、`revision+1`；batch `status='completed', completed_at=now(), probe_report = probe_report || jsonb_build_object('switchedScopeCount', swapped_count)`、`revision+1`（注意 `completed` 只允许从 `ready` 迁移，触发器已守）；写审计 `embedding_space.switch`（`detail` 含 `batchId/fromModelId/toModelId/swappedCount`，全部数字和模型名字符串，无密钥） | `{"batchId":..., "fromModelId":..., "toModelId":..., "swappedCount":...}` |
| `rollback` | `--actor-id` | 单写事务：advisory lock + state `FOR UPDATE`；要求 state `status='stable'` 且 `standby_model_id IS NOT NULL` 且存在最近一条 `completed` batch（其 `target_model_id == 当前 active_model_id`、`source_model_id == 当前 standby_model_id`，确认回滚方向匹配最近一次切换）；锁内顺序：① **先**对 Scope S 中影子不完备的行（`shadow_embedding IS NULL OR shadow_embedding_model <> standby_model_id`，即切换后新编辑/新增导致缺旧向量的行）把四个向量列全部置 NULL 并置对应版本 `document_versions.stage='indexing'`（不碰任何 revision）；② **再**对剩余 Scope S 行（`shadow_embedding IS NOT NULL AND shadow_embedding_model = standby_model_id`）执行主/影列原子互换（因第①步已清空非备援行的 `shadow_embedding`，互换 SQL 的 `shadow IS NOT NULL` 条件保证只换完备行、绝不误清已换回行）；③ 查询 Scope S 中 `embedding IS NULL` 的版本集合用于日志计数 `reindexPendingCount`（由回滚后的主空间 Worker 按新 `active_model_id` 补齐）；④ state 置 `active_model_id = <原 standby_model_id>`、`standby_model_id = NULL`、`status='stable'`、`revision+1`；写审计 `embedding_space.rollback` | `{"rolledBackFrom":..., "rolledBackTo":..., "swappedCount":..., "reindexPendingCount":...}` |

**指针与备援字段生命周期不变量（三条定稿口径）**：
1. `start` 清空 Scope S 全部影子列从零预建（不继承旧影子缓存），并把 state `standby_model_id` 设为目标模型、`status='building'`，因此开启新批次即关闭上一次切换的即时 `rollback` 入口（须先 `switch` 完成新切换或 `cancel` 回到原状）。
2. `switch` 完成后 `status='stable'`、`standby_model_id = <刚切出的旧模型>`，影子列恰好存有旧向量，满足 CHECK `standby <> active` 且可直接用于一次即时 `rollback`。
3. `rollback` 执行完后 `status='stable'`、`active_model_id = <旧模型>`、`standby_model_id = NULL`：本轮回滚消费完备援快照，一次切换只提供一层即时回滚；再次切入 BGE 必须走新一轮 `start→probe→switch`。回滚后 Scope S 内已置 NULL 的少数变动行在主空间回填 Worker 补齐前不会被 `vector_search`（过滤 `embedding IS NOT NULL` 且 `embedding_model = active_model_id`）检索到，也不会通过发布门禁，因此不存在混空间窗口。

Scope S 互换主 SQL（`switch` 使用；`rollback` 的完备行同理）：
```sql
UPDATE public.chunks AS c
SET embedding = c.shadow_embedding,
    shadow_embedding = c.embedding,
    embedding_model = c.shadow_embedding_model,
    shadow_embedding_model = c.embedding_model,
    updated_at = now()
WHERE c.id IN (
    SELECT c2.id
    FROM public.chunks AS c2
    JOIN public.document_versions AS v
      ON v.document_id = c2.document_id AND v.version_no = c2.version_no
    JOIN public.documents AS d ON d.id = c2.document_id
    WHERE v.status = 'ready' AND d.publish_status <> 'deleted' AND NOT c2.is_deleted
)
```
（PostgreSQL 单条 `UPDATE ... SET a = b, b = a` 右侧全部读取该行**更新前旧值**，天然完成双列互换；独立迁移/集成测试必须真库断言 `new_embedding == old_shadow` 且 `new_shadow == old_embedding`，证明不是复制覆盖。）

`cancel`/`probe`/`switch`/`rollback` 在更新 `embedding_space_state` 后若 `status` 与 `standby_model_id` 变化触发器与 CHECK 校验一致性；`rollback` 把 `standby_model_id` 置 NULL 时 CHECK `standby IS NULL OR standby <> active` 通过。

### 5.4 Worker 主循环整合（`document_worker.py`）

`document_worker_loop` 每轮执行：
1. `worked_doc = await process_next_pending_document()`（既有文档解析/重处理，内部已改按 `active_model_id` 编码）；
2. `worked_main = await process_main_embedding_backfill_once()`（Q4 主空间 Scope S 脏块回填；无影子批次时同样工作）；
3. `worked_shadow = await process_shadow_embedding_backfill_once()`（仅在 state `status IN ('building','ready_to_switch')` 且 `standby_model_id` 非空时处理 `shadow_embedding IS NULL OR shadow_embedding_model IS DISTINCT FROM standby_model_id` 的 Scope S 行；写库锁内复核 `standby_model_id` 未变）；
4. `worked = worked_doc or worked_main or worked_shadow`；若 `worked` 为 False 或发生未捕获异常，sleep `index_worker_poll_seconds`（默认 2s）；若本轮有实际工作则立刻进入下一轮短歇（`await asyncio.sleep(0)` 让出事件循环，并设置最小间隔如 `0.05s` 防 CPU 打满）。
若单次影子/主空间批量嵌入 HTTP 抛 `DocumentParseError`/`EmbeddingUnavailableError`：捕获并记 `logger.warning`（只含异常类型名/数量，不含响应体或密钥），**不更新任何向量行**，返回 False 让循环按 interval sleep 退避后重试——模型短暂抖动不会把整篇文档或批次置死。

---

## 6. 用户端主链与 API-052 / 前端契约改动

### 6.1 `ask_service.py` 精确改动点

1. `ChatAskService.__init__` 末尾追加可选参数 `embedder_resolver: Callable[[str], EmbeddingPort | None] | None = None` 并存 `self._embedder_resolver`（放在参数列表最后，既有位置参数调用不变）。
2. `_iterate_turn` 在现有读取 `base_row`/`context_rows` 的只读块内：
   - 若 `self._embedder_resolver is not None`，调用 `active_model_id_snapshot = await ask_repository.load_active_embedding_model_id(conn)`；否则 `None`。
3. `_vector_route()` 改写为：
   - 若 `self._embedder_resolver is None`：`embedder = self._embedder; model_id = self._embedder.model_id`（完全走旧逻辑，直接构造单测兼容）；
   - 否则：`embedder = self._embedder_resolver(active_model_id_snapshot)`；若为 `None` 抛 `EmbeddingUnavailableError("激活向量空间在当前进程未配置对应推理端口")`；`model_id = active_model_id_snapshot`；
   - 在事务外 `query_vec = await embedder.embed_query(rewritten_query)`；
   - 打开 `vconn`（`isolation="repeatable read", readonly=True`），若 `self._embedder_resolver is not None` 先 `current_model_id = await ask_repository.load_active_embedding_model_id(vconn)` 并与 `model_id` 比对，不等则抛内部 `EmbeddingSpaceChangedDuringTurn`（类定义在 `ask_service.py`，继承 `RuntimeError`，`vectorErrorCategory` 记类名）；一致则调用 `vector_search(vconn, query_vector=query_vec, model_id=model_id, ..., ef_search=...)`。
4. **Q9 HNSW 过滤后候选不足扩大重查（`vectorExpanded`）**：
   - `_vector_route` 首轮以默认 `ef_search=None`（库默认）调 `vector_search`；
   - **首轮**：不传 `ef_search` kwargs（保持旧调用签名），调 `vector_search(vconn, query_vector=..., model_id=model_id, ..., limit=VECTOR_TOP_K)`（`VECTOR_TOP_K` 默认 50）。若 `len(first) >= VECTOR_TOP_K`，直接采用首轮结果，`vectorExpanded=False`。
   - **二段扩大重查**：若 `len(first) < VECTOR_TOP_K`（包含首轮为 0 的情形），在**同一 `vconn` 只读事务内**做第二次 `vector_search(..., limit=VECTOR_TOP_K, ef_search=200)`。`retrieve.py` 在 `ef_search` 非 None 时先把参数校验为 `int` 且夹在 `40..1000` 整数域，再执行 `SET LOCAL hnsw.ef_search = 200`（整数字面量，非外部字符串拼接），随后执行原向量 SQL（`LIMIT` 仍为 50，`ef_search=200` 提高 HNSW 候选扫描广度，减小 `embedding_model` 等过滤条件下 HNSW 返回不足的概率）。两次结果取**候选数更多**的一份（相等时取首轮保持稳定顺序），并令 `vectorExpanded=True`（语义固定为“本轮是否触发了扩大 `ef_search` 重查”）。
   - **测试桩同步**：凡 monkeypatch `ask_service.vector_search` 的纯单测替身函数若未写 `ef_search` 参数，统一给替身签名末尾补 `ef_search=None`（或 `**_`），不改原有返回数据与断言期望；第二次调用带 `ef_search=200` 时替身忽略该可选参数返回同一假列表即可，`vectorExpanded` 断言按“候选不足 50 时触发重查”断言。
5. **trace `retrieval` 字典新增字段**：`"degraded": (not vec_ok or not ft_ok)`（两路都失败也记 true，随后走两路失败 `UNAVAILABLE` 分支）、`"vectorExpanded": bool`、`"activeModelIdAtVectorTx": <第二次读到的 active_model_id 或 None>`。注意既有 `vectorCount/fulltextCount/vectorDegraded/...` 键全部保留原语义。
6. **Q10 单路降级佐证过滤**：在 `fused`（政策过滤后）计算之后、`decide_clarification` 之前插入：
   - 若 `vec_ok and ft_ok`（两路均技术成功）：`corroboration_filtered_count = 0`，候选不动；
   - 若单路失败（`not vec_ok or not ft_ok`，另一路成功）：从 `campusqa_shared.rag.rerank` 导入复用 `has_independent_corroboration`（或移到 `rerank.py` 顶部无关循环依赖——它已在 `rerank.py` 定义并被导出，直接复用），对 `fused` 过滤保留满足 `has_independent_corroboration(rewritten_query, c)` 的候选，记 `corroboration_filtered_count = len(before) - len(after)`；把 `corroborationFilteredCount` 写入 `retrieval` trace，并同步更新 `policy_filter` 统计还是单列？**政策过滤统计保持纯粹政策含义**（`inputCount/excludedCount/excludedReasons.policy_conditions` 不动），佐证过滤单独用 `retrieval.corroborationFilteredCount` 字段记录，避免污染 `policy_filter.excludedCount` 口径（`运行统计` 设计或既有测试可能断言 `policyExcludedCount == policy_filter.excludedCount`）。
   - 过滤后若 `not fused`：走既有无候选分支（输出 `NO_EVIDENCE_REPLY` 并 `_finalize_done_frames(..., outcome=Outcome.REFUSED, ...)`），trace 中 `retrieval.degraded=true`——业务 `refused` 终态，符合 5.5 降级表“证据充分可生成，否则按业务证据结果（clarify/refused）”。注意 5.5 表第 4 行“两路均正常返回但无可信候选”与第 2/3 行单路失败证据不足都落 `refused/clarify`；只有 D-12 重排故障无佐证、两路检索均技术故障才落 `error`/`UNAVAILABLE`——实现注释写清三者区别。
7. **Q11 重排原始分留痕**：
   - `apply_rerank` 正常路径：构造 `logits` 校验后，`scored = [(cand, _sigmoid(logit), logit) ...]`，填 `candidate_logits = {cand.chunk_id: float(lgt) for ...}`、`candidate_scores_all = {cand.chunk_id: float(sig) for ...}`，并把被选中 `cand.rerank_logit` 与 `cand.rerank_score` 都写入（选中 `EvidenceCandidate` 对象上同时带 `rerank_logit` 与 `rerank_score`）；`rerank_model_id` 不需要加进 `RerankResult`（外层直接 `getattr(self._reranker, "model_id", None)` 读取即可，减少 dataclass 字段膨胀——若需加也只加 `candidate_logits`/`candidate_scores_all` 两个带默认 factory 的字段）。
   - `ask_service` 的 `state.trace_parts["rerank"]` 增 `"rerankModelId": getattr(self._reranker, "model_id", None)` 与 `"rerankThreshold": float(config.rerank_threshold)`（`RerankDegradedFailure` 分支也写 `rerankModelId` 与 `rerankThreshold` 便于 D-12 排查）。
   - `build_candidate_snapshots` 新增可选关键字参数 `rerank_logits: Mapping[int, float] | None = None, rerank_scores_all: Mapping[int, float] | None = None, rerank_threshold: float | None = None`；每个候选字典新增：
     - `"rerankLogit"`：`rerank_logits.get(cid)` 经 `_finite_score`（默认 None）；
     - `"rerankPassed"`：当 `rerank_scores_all` 非 None 且 `cid in rerank_scores_all` 且 `rerank_threshold is not None` 时为 `rerank_scores_all[cid] >= rerank_threshold`（float 安全有限比较，阈值已通过），否则 `None`（配置关闭、未跑重排或 D-12 降级未产生真实重排分时一律为 `None`，绝不写假 `False`）。
   - `ask_service` 调用 `build_candidate_snapshots` 的三处（clarify 短路、无融合候选、正常重排后）统一传入当轮 `rr` 的计算结果（前两处短路时传 `None` 默认，正常重排后传 `rerank_logits=rr.candidate_logits, rerank_scores_all=rr.candidate_scores_all, rerank_threshold=config.rerank_threshold`）。

### 6.2 API-052 与管理端白名单投影（向后兼容）

`Backend/ctr-client/app/modules/qa_trace/schemas.py`：
- `TraceRetrievalOut` 追加：`degraded: bool = Field(default=False)`、`vector_expanded: bool = Field(default=False, alias="vectorExpanded")`（`bool` 带默认值不破坏构造；`Schema` 基类检查 `extra` 策略不影响读取，序列化默认含字段——旧消费者忽略新键）；
- `TraceRerankOut` 追加：`rerank_model_id: str | None = Field(default=None, alias="rerankModelId")`；
- `TraceCandidateOut` 追加：`rerank_logit: float | None = Field(default=None, alias="rerankLogit")`、`rerank_passed: bool | None = Field(default=None, alias="rerankPassed")`。

`mapper.py` 白名单投影同步（全部经安全转换，拒绝 NaN/Inf/非有限 float）：
- `TraceRetrievalOut` 构造处传 `degraded=(retrieval_raw.get("degraded") is True or vec_deg or ft_deg)`（兼容历史未写 `degraded` 键的 trace 也能正确推导为降级！）、`vectorExpanded=(retrieval_raw.get("vectorExpanded") is True)`；
- `TraceRerankOut` 传 `rerankModelId=_safe_text(rerank_raw.get("rerankModelId"), 80) if rerank_raw else None`；
- 候选投影构造 `TraceCandidateOut` 处传 `rerankLogit=<有限 float 或 None>`（复用 mapper 现有 float 消毒函数，若无则加私有 `_safe_finite_float(value, min=-1e6, max=1e6)`：非 int/float 或 bool 或 `not math.isfinite` 返回 None，超出 ±1e6 返回 None 防天文数字，**不修改原值只是越界拒绝为 None**）与 `rerankPassed=(raw.get("rerankPassed") if isinstance(raw.get("rerankPassed"), bool) else None)`。
- 同步更新 `docs/运行统计与检索过程接口详细设计.md` 的 Q11 白名单说明（追加这三个新可选字段与 `degraded/vectorExpanded` 说明，不改其它历史实测结论段）。

### 6.3 前端 `statsTrace.ts` 与测试同步（不改 UI 布局）

`Frontend/src/api/statsTrace.ts`（已核实 234 行候选 interface、278 行 retrieval interface、351/371 行解析函数）：
- retrieval interface 新增可选属性 `degraded?: boolean; vectorExpanded?: boolean`（用**可选 `?`** 确保现有测试构造的 retrieval 字面量不触发 TS 缺属性错误）；
- rerank interface 新增可选 `rerankModelId?: string | null`；
- candidate interface 新增可选 `rerankLogit?: number | null; rerankPassed?: boolean | null`；
- 解析函数对应补充：`degraded: raw.degraded === true || retrieval.vectorDegraded === true || retrieval.fulltextDegraded === true`（或严格 `=== true`，与后端一致）、`vectorExpanded: ... === true`、`rerankModelId: asNullableString(...)`（复用文件内现有 nullable string/number 工具函数名，实现时以文件实际工具函数为准）、`rerankLogit: asNullableNumber(...)`、`rerankPassed: typeof item.rerankPassed === 'boolean' ? item.rerankPassed : null`。
- 在既有前端测试文件（如 `Frontend/src/api/__tests__` 对应 trace 测试或 `AdminStatsAndTraceG4.spec.ts`）**追加**一条新字段解析与旧响应缺省字段兼容用例（不删改原有用例期望）；`AdminReviewView.vue` 界面布局本切片不改（trace 原始分已通过 API 留痕可查）。

---

## 7. 模型服务 URL、传输安全与密钥治理设计（D-27 落地）

### 7.1 环境变量清单（两端 Settings 同名同义）

在 `Backend/user-client/app/core/config.py` 与 `Backend/ctr-client/app/core/config.py` 的 `Settings` 中（`embedding_model`/`reranker_model`/`embedding_base_url`/`reranker_base_url`/`model_service_api_key`/`model_service_timeout_seconds` 均已存在，保留不动）新增一个字段：

```python
model_service_insecure_hosts: str = ""
```

`@field_validator("model_service_insecure_hosts")` 或在既有 `model_validator` 中调用共享纯函数：
- 支持逗号分隔的主机名或 IP（允许带或不带端口？**统一只允许裸 hostname 或 IPv4/IPv6 地址字符串，不带端口、不带 scheme、不带空格之外的字符**，端口由 URL 本身决定——避免端口拼写歧义；输入每项 `.strip().lower()`，空项忽略，IPv6 允许裸地址或方括号形式先规范化去掉 `[` `]`）；
- 任一项包含 `*` 或为空白通配 → `ValueError`（Settings 构造期直接失败，与生产 JWT 弱密钥 fail-fast 同风格）；
- 校验共享纯函数 `validate_model_service_base_url(url, insecure_hosts)` 对 `embedding_base_url`（非空时）和 `reranker_base_url`（非空时）执行：
  1. `urlsplit(url)`：scheme 必须严格为 `http` 或 `https`（小写化后比对），`hostname` 非空；
  2. 拒绝 `username`/`password` 非 None（URL 内嵌凭据直接拒绝，密钥只能走 `MODEL_SERVICE_API_KEY` 且 `SecretStr`）；
  3. 拒绝 `query` 或 `fragment` 非空；
  4. 回环判定：`hostname.lower() == "localhost"` 或 `ipaddress.ip_address(hostname).is_loopback`（解析 IPv4/IPv6；非 IP 非 localhost 的域名算非回环）→ 允许 `http`/`https`；
  5. 非回环：若 scheme == `https` → 放行；若 scheme == `http` → 仅当 `hostname.lower()`（IPv6 去括号规范化后）在解析后的 `insecure_hosts` 集合内才放行，否则抛 `ValueError("非回环推理服务地址必须使用 https，或在 MODEL_SERVICE_INSECURE_HOSTS 中显式登记精确主机白名单")`；
  6. 错误消息**绝不包含完整 URL 中的敏感 query/userinfo**（第 1～3 步检查先于拼消息，消息只写字段名如 `embedding_base_url`/`reranker_base_url` 与规则原因，不回显输入原文）。

### 7.2 共享端口工厂 `model_ports.py`

导出纯函数（全部只读 Settings 属性，不 import 任何一端 `app` 包，避免顶层包同名冲突）：
- `parse_insecure_hosts(raw: str | None) -> frozenset[str]`
- `validate_model_service_base_url(url: str, insecure_hosts_raw: str | None = None, *, field_label: str = "model_service_url") -> str`（返回去尾斜杠 `rstrip("/")` 的规范化 URL；空串输入直接返回 `""` 由调用方处理未配置分支）
- `validate_model_service_urls(settings: Any) -> None`（供两端 Settings `@model_validator(mode="after")` 调用——注意两端 `Settings` 已有自己的 `@model_validator` 方法，保留原方法并在其中追加一行调用或新增一个 `@model_validator(mode="after")` 方法均可，Pydantic v2 支持多个 after validator；统一返回 `self`）
- `configured_embedding_model_id(settings: Any) -> str`：`str(settings.embedding_model).strip()` if `str(settings.embedding_base_url or "").strip()` else `LocalHashEmbedding.model_id`
- `build_embedding_port(settings: Any) -> EmbeddingPort`：按 `embedding_base_url` 返回配置好 `model_id/api_key/timeout_seconds` 的 `BgeM3Embedding` 或 `LocalHashEmbedding()`（`api_key` 从 `settings.model_service_api_key.get_secret_value()` 取并 `.strip()`）
- `build_rerank_port(settings: Any) -> RerankPort`：同理返回 `HttpReranker` 或 `UnavailableReranker()`
- `build_embedder_resolver(settings: Any)`：返回 `(resolver_fn, model_id_for_space_fn)` 或直接 `resolve_embedder_for_model(settings, model_id, *, local_embedder, bge_embedder)` 纯函数——供 `ask_service.get_chat_ask_service` 预建 `local = LocalHashEmbedding()` 与 `bge = build_embedding_port(settings)`（若配了 BGE）后传入闭包。`ctr` 入库 Worker 按 DB `active_model_id` 调 `parsing.embed_texts_async(..., model_id=active_model_id)`（其中本地哈希走 `embed_text` 与 `LocalHashEmbedding` 同一 `hash_embed_text` 单源，算法完全一致）。

### 7.3 生产安全基线与当前裸 IP 过渡安排（如实披露）

- 当前 `129.204.148.252` 的 8081/8082 为**未鉴权公网 HTTP**：任何人扫描到端口均可调用推理耗资源或构造对抗输入。本设计侧允许通过 `MODEL_SERVICE_INSECURE_HOSTS=129.204.148.252` 显式过渡接入（符合 D-27 登记），同时要求运维侧做两件事（写进根 README 部署章节，不在代码里伪造已生效）：
  1. 在云安全组/防火墙把 8081/8082 源 IP 限制为**仅应用服务器公网 IP**（如应用机 `8.138.168.223`，另加管理/测试所需精确出口 IP，不开 `0.0.0.0/0`）；
  2. 尽快在模型推理服务前置反向代理/进程参数开启 Bearer Token 鉴权，并在两端 `.env` 配置同一 `MODEL_SERVICE_API_KEY`（代码已支持非空才发 `Authorization: Bearer`，一旦服务端开鉴权即可无代码切换启用）。
- 正式验收报告须写明：未开启服务端鉴权或未限制安全组前，推理链路传输安全依赖白名单过渡口径（D-27），不宣称已达到内网 mTLS 标准。

---

## 8. 实验台（G4-A13）同源装配与快照一致性

1. `Backend/ctr-client/app/modules/experiments/service.py`：`ExperimentService.__init__` 中 `self._embedder_model_id = embedder_model_id or configured_embedding_model_id(self._settings)`（替换 `LocalHashEmbedding().model_id` 硬编码；显式传 `embedder_model_id` 的测试完全不变）。
2. `Backend/ctr-client/app/workers/experiment_worker.py` 的 `run_experiment_worker_once`：函数开头当参数为 `None` 时解析默认端口：
   - `resolved_embedder = embedder if embedder is not None else build_embedding_port(settings)`
   - `resolved_reranker = reranker if reranker is not None else build_rerank_port(settings)`
   - 传给 `ExperimentArmRunner(..., embedder=resolved_embedder, reranker=resolved_reranker, ...)`。生产未传 embedder 时自动用真实 BGE 端口；测试显式传 `_FakeReranker()` 等时 100% 用注入替身。
   - 这样默认 `ExperimentService` 冻结时写入的 `embedder_model_id`（`configured_embedding_model_id(settings)`）与默认 `run_experiment_worker_once` 构造的 `embedder.model_id` 严格相等，冻结 `embeddingSpaceMatched` 不再失真。
3. `ExperimentArmRunner.__init__` 的默认 `embedder or LocalHashEmbedding()` 保留（只保护直接 `ExperimentArmRunner(...)` 不传端口的单测），并在 `runner.py` 核对：当 `vector_query` 返回的实际语料 `snapshot_id` 与 `frozen["corpus"]["snapshotId"]` 不一致时，实现须确认现有分支是否已把明细标为快照不一致/失败——若现有代码只写了 `embeddingSpaceMatched` 而允许跨快照继续跑，本切片补充“语料 `snapshotId` 变化时按既有实验快照失效错误口径终止该明细（不伪造指标）”并在单测覆盖；若已有该保护则只补测试断言确认切量改变 `embeddingModels` 后旧冻结快照不会被误用。

---

## 9. 错误码、失败语义与观测矩阵（防混淆红线）

| 场景 | 对外表现 | DB 终态/向量状态 | trace 关键字段 | 是否计拒答/缺口/覆盖率分母 N |
|---|---|---|---|---|
| 正常双路 + BGE 重排成功 | SSE `done`（按句级校验 `answered/partial/clarify`） | `status=done` | `embeddingModelId=active_model_id`、`rerankModelId`、候选 `rerankLogit/rerankScore/rerankPassed` | 按正常 outcome 口径 |
| 向量路技术失败（远程超时/连接失败/不可用），全文路成功 | SSE 继续，`done`（若候选佐证充分且句级校验过）或 `done(outcome=refused/clarify)` | `status=done`，非 error | `vectorDegraded=true`、`retrieval.degraded=true`、`vectorErrorCategory`、`corroborationFilteredCount`；佐证过滤后无候选则 `refused` | 若 `refused` 按业务拒答口径处理（**不是** D-12 技术 error） |
| 全文路技术失败，向量路成功 | 同上 | 同上 | `fulltextDegraded=true`、`retrieval.degraded=true`、`corroborationFilteredCount` | 同上 |
| 查询嵌入瞬间发生 `switch/rollback` 指针变化（第二次读不一致） | 本轮按向量路降级走全文 + 佐证过滤 | `status=done` | `vectorErrorCategory=EmbeddingSpaceChangedDuringTurn`、`retrieval.degraded=true` | 同上 |
| 两路检索均技术失败 | 开流后 SSE `error` `UNAVAILABLE`（或开流前契约既有 503 路径） | `status=error, error_code='UNAVAILABLE'` | `vectorDegraded=true`、`fulltextDegraded=true`、两路错误类别 | **否**（技术 error，不进 N、不建缺口） |
| 重排服务故障（`rerankEnabled=true`）且无独立佐证 | SSE `error` `UNAVAILABLE`（D-12） | `status=error, error_code='UNAVAILABLE'` | `rerank.degraded=true`、`rerankSkippedDueToError=true`、`reason`、`rerankModelId` | **否**（D-12 明文） |
| 重排服务故障但有独立佐证 | SSE 继续，按降级链校验结果 `done` | `status=done` | `rerankSkippedDueToError=true`、`rerankScore=null`、`rerankLogit=null`、`rerankPassed=null` | 按业务 outcome 口径 |
| `rerankEnabled=false` 主动配置关闭 | SSE 继续，按融合 TopK 与校验输出 | `status=done` | `rerankSkippedByConfig=true`、`degraded=true`、`rerankLogit=null`、`rerankPassed=null` | 按业务 outcome 口径 |
| 草稿块编辑后向量尚未回填就调发布 API-037 | HTTP **409 `NOT_READY`**（原有错误码与 message） | 候选版本仍未发布，线上旧版本不受影响 | 审计记录发布拒绝原有行为 | 与问答统计无关 |
| 入库/回填时进程配置无法提供 DB `active_model_id` 对应编码器 | 解析任务置修订 `failed`，`error_code='EMBEDDING_FAILED'`（沿用既有码） | `document_versions.status='failed'`（仅新解析未发布版本）；主空间脏块回填失败**不改已发布文档状态**只留脏行待重试 | Worker 日志含异常类名与数量，无响应体/密钥 | 不影响历史问答 |

`audit_logs` 约束核对（0003）：`action` 须匹配 `^[a-z][a-z0-9_.]*$`（本设计 `embedding_space.start/cancel/probe/switch/rollback` 全部合法，长度 ≤80）；`target_type` 匹配 `^[a-z][a-z0-9_]*$`（`embedding_space_state` 合法）；`target_id > 0`（传 state id `1` 或正 batch id——统一传 `1` 并在 `detail.batchId` 记批次号最一致）；`detail` 为 JSON 对象，禁止放密钥、完整 URL 凭据或盲测内容。

---

## 10. 测试矩阵（供独立测试 AI 执行；开发模型不预填通过数字）

### 10.1 纯单测（无库、无真实外网，0 skipped）

新增/扩充文件：
- `Backend/ctr-client/tests/test_model_service_url_security_unit.py`（或并入既有 `test_model_settings_unit.py`，推荐独立文件清晰）：URL 校验全矩阵（回环 `127.0.0.1/localhost/::1` http 与 https 放行；非回环 https 放行；非回环 http 未在白名单拒绝；精确主机在 `MODEL_SERVICE_INSECURE_HOSTS` 中放行而**其它主机不连带放行**；白名单含 `*` 在 Settings 构造时抛 `ValidationError`；`http://user:pass@host` 内嵌凭据拒绝且错误文本不含 `pass`；带 `?token=secret`/`#frag` 拒绝且错误文本不含 secret；`ftp://` 拒绝；`MODEL_SERVICE_API_KEY` SecretStr repr/str 不泄露）。ctr 与 user 各参数化跑一遍（可放共享测试辅助在两个服务测试目录各调一次）。
- `Backend/ctr-client/tests/test_embedding_backfill_unit.py`：CRUD/`_after_chunk_change` 不调用 `embed_texts_async`/`embed_text_async`（用 `AsyncMock` 注入并 `assert_not_awaited`）；脏时 `stage='indexing'` 且状态 `ready`；空块走原 `NO_TEXT`；`publish` 在 `active_model_id` 不匹配或存在 NULL 向量时抛 409 `NOT_READY`；主空间/影子回填在推理期间 `md5` 变化时不写入过期向量（对捕获 SQL 参数与 fake conn 行为断言）；回填 UPDATE 语句不含 `revision = revision + 1`。
- `Backend/ctr-client/tests/test_vector_space_cli_unit.py`：批次状态机纯函数/触发器 SQL 常量检查（无 `DELETE`/`TRUNCATE`/`SECURITY DEFINER` 字样于新迁移 upgrade SQL）；`start/cancel/probe/switch/rollback` 前置条件拒绝分支（非 stable 重复 start、model 为 local-hash 拒绝、空 Scope 拒绝 probe、覆盖未满拒绝 switch、无备援拒绝 rollback）；探针报告字段无敏感文本、JSON 序列化无 NaN。
- 共享原语单测（放 ctr 或 user 既有测试目录均可被收集）：
  - `apply_rerank` 正常路径 `candidate_logits` 为原始值、`candidate_scores_all` 为一次 sigmoid、`rerank_logit` 写入候选；阈值相等（`score == rerankThreshold`）保留（代码用 `>=`）；`build_candidate_snapshots` 在传入映射时输出 `rerankLogit/rerankPassed`，不传时默认 `None`（向后兼容）；D-12 降级或关闭配置时 `rerankLogit/rerankPassed` 为 `None`。
  - `vector_search` 默认 `ef_search=None` 时不发 `SET LOCAL`；传 `ef_search=200` 时在同一连接先发合法 `SET LOCAL hnsw.ef_search = 200` 再发查询 SQL（用 fake asyncpg conn 记录调用序列断言）。
- 扩充 `Backend/user-client/tests/test_chat_real_ports_unit.py`（或新文件 `test_chat_vector_space_unit.py`）：
  - `embedder_resolver` 在 `active_model_id='local-hash-v1'` 时选 `LocalHashEmbedding`（即使进程配置了 `EMBEDDING_BASE_URL`，也不发远程 `/embed` HTTP——monkeypatch `httpx.AsyncHTTPTransport.handle_async_request` 计数为 0 断言）；
  - `active_model_id='BAAI/bge-m3'` 时选 BGE 且 `vector_search` 收到的 `model_id == 'BAAI/bge-m3'`、trace `embeddingModelId` 一致；
  - 首事务读 `active='local-hash-v1'`、`vconn` 第二次读变成 `'BAAI/bge-m3'` 时抛 `EmbeddingSpaceChangedDuringTurn` 被捕获 → 本轮走全文降级且 `retrieval.degraded=true`、绝不拿哈希向量查 BGE；
  - 单路降级（向量抛错、全文返回无佐证候选）时候选被 `has_independent_corroboration` 滤掉并走业务 `refused`（不是 `error`/`UNAVAILABLE`）；有佐证候选保留继续走 rerank；`policy_filter.excludedCount` 不被佐证过滤污染；
  - D-12 重排故障无佐证仍走 `error`/`UNAVAILABLE`（既有 FT01 用例不回归）。

### 10.2 真实 PostgreSQL 迁移与集成测试（严格 D-24 沙箱、`CAMPUSQA_REQUIRE_DB_TESTS=1`、运行角色 `campusqa_app`）

1. **`test_embedding_space_switch_migration.py`（migration 套件）**：
   - 从 `0012_experiment_tables` 升到 head（`0013_embedding_space_switch`）再降级回 `0012` 再升回 head：确认两新表、两影子列、CHECK/触发器/部分唯一索引创建与彻底回收；降级后 `0012` 实验表仍在、`0011` 等其余表不受影响；共享 `campusqa_maintain_timestamps` 函数仍存在。
   - `campusqa_app` 权限逐项断言：`has_table_privilege(..., 'SELECT')` 为真，`DELETE`/`TRUNCATE` 为假；`has_table_privilege(..., 'UPDATE')`（表级全列）对新两表为假（列级 UPDATE 授权后 PG 的表级 UPDATE 权限检查 `has_table_privilege` 返回 False——与 0012 迁移测试同一判据），但 `has_column_privilege` 对授权列（如 `active_model_id`）为真、对未授权列（如 `id`、`created_at`）为假。
   - 约束负例：插入两行 `id=1` 主键冲突；`UPDATE state SET id=2` 触发器拒绝；`UPDATE state SET status='building'`（不带 `revision+1`）触发器拒绝；DELETE state 行触发器拒绝；插 batch `target=source` 触发 CHECK 拒绝；手动 SQL 直接把 batch 从 `running` 改为 `completed` 被状态边触发器拒绝（必须经 `ready→completed`）；`ready→completed` 后再 UPDATE 被终态保护拒绝；插入两行活跃 batch 触发部分唯一索引冲突；`shadow_embedding` 非 NULL 而 `shadow_embedding_model` NULL 触发 pair CHECK 拒绝。
   - 清理纪律：测试数据用 migration/owner 连接清理（`campusqa_app` 无 DELETE），最终恢复 `alembic_version` 为 head 且行数回到测试前快照。
2. **向量空间切换端到端 PG 集成（ctr 套件 `test_vector_space_switch_postgres.py`）**：
   - 用独立测试种子部门/主题/管理员/政策文档（必备 `grades/campuses/source_url/issued_on` 满足发布元数据校验）走真实发布流程；注入**确定性假 BGE HTTP `client`（MockTransport）** 或把 Worker 使用的编码函数 monkeypatch 为可控假向量（区分两个向量空间的维度基向量，保证旧空间与新空间向量方向不同）——此测试验证的是**数据库协议与并发正确性**，真实远端模型另在 10.4 联调验证。
   - 覆盖断言：
     a) `start` 后 state=`building`、主列向量逐行未变、`shadow` 被清空；
     b) 跑 `process_shadow_embedding_backfill_once` 后 Scope S 影子覆盖=100%，主列向量仍未变；
     c) 覆盖未满时 `switch` 拒绝且 state/batch 不变；
     d) `probe` 达标后 batch=`ready`、state=`ready_to_switch`；构造探针不命中场景（假向量反向）验证 `probe` 未达标时不进 `ready`；
     e) `switch` 后同一事务原子生效：`active_model_id` 变为目标模型、Scope S 主列 `embedding_model` 全部为 new 且旧向量被原样保存在 `shadow_embedding`（逐行比对主/影互换）；非 Scope S 与软删文档块不被误换；
     f) `rollback` 后 `active_model_id` 回到旧模型、`standby_model_id` 为 NULL，保留的旧向量恢复主列，回滚后再次 `switch` 因非 `ready_to_switch` 被拒；
     g) 并发 MVCC 读者：用两个独立 asyncpg 连接，读者 A 开 `REPEATABLE READ` 事务先读 `active_model_id` 再读一行主列 `embedding_model`，期间另一个连接完成 `switch` 提交，读者 A 后续在**同一事务内**再读 `active_model_id` 与该行 `embedding_model` 仍等于切换前值（证明同事务快照不撕裂），读者 B 新事务读到切换后一致的新值；
     h) 崩溃/重入幂等：模拟两次 `start` 第二次拒绝、`cancel` 后 state 回 `stable` 且主列未变。
3. **草稿 CRUD 事务外重算与 `If-Match` 兼容 PG 集成（扩充或新增 `test_chunk_embedding_async_pg.py`）**：
   - 管理员在 `ready` 候选稿上连续执行 `edit_chunk` → `add_chunk` → `merge_chunks`/`split_chunk`（每次用上次返回的最新 `revision` 作为 `If-Match`），**全程不 409 `PROCESSING`、不触发远程 HTTP**（monkeypatch `embed_texts_async` 计数为 0）；
   - 未跑回填前调 `publish_document` 返回 409 `NOT_READY`；
   - 跑一轮主空间回填后：被改块向量非空且 `embedding_model=active_model_id`，**块 `revision` 等于编辑后值（未被回填二次递增）**，用编辑后返回的旧 `If-Match`（块 revision 未变）再编辑其它块不冲突，版本 `stage='ready'`，随后 `publish_document` 成功切指针；
   - 回填 HTTP 期间模拟另一事务把该行 `content` 改掉并置脏，回填提交后该过期向量**未覆盖**新正文行（行仍保持 NULL/脏待下轮补齐）；
   - 旧迁移测试全部保持通过（含现有 CRUD 同步向量断言——**注意**：`test_documents_unit.py` / `test_documents_api.py` / `test_g4ux` 中如果有测试断言“`add_chunk` 后立即在返回行看到非空 embedding”或“mock 了 `embed_text_async` 期望被调用 N 次”，这些旧断言与新的 H7 异步口径冲突，须按基线 5.2 H7 更新为“CRUD 后向量暂为 NULL 待 Worker 回填，发布前不齐整 409”，**不能为了迁就旧测试而保留事务内 HTTP 嵌入**。实施时 grep `test_documents*` 与 `test_g2` 相关断言列出清单，只改向量时序断言、保留权限/隔离/乐观锁/幂等断言强度）。

### 10.3 全量工程门禁（与 `.github/workflows/ci.yml` 对齐）

在分支 worktree 根目录依次执行并记录精确数字与退出码（全部跑在最终 commit 上）：
1. `python scripts/dev.py docs-check`（`generate_contracts.py --check` + `check_docs_consistency.py`）；
2. `python scripts/dev.py ruff` **加** 显式 shared 检查（因 `dev.py` 的 `RUFF_STAGES` 只扫 ctr/user `app,tests` 与 platform `src,tests`，不含 `Backend/shared`）：在 `Backend/ctr-client` 与 `Backend/user-client` cwd 下执行 `ruff check --no-cache ../shared/src/campusqa_shared/rag/...` 相关改动文件；
3. `python scripts/dev.py test-offline`（剥除全部测试 DSN 全量跑 ctr/user，要求 0 failed，如实写 passed/skipped 数字，本切片新增纯单测自身 0 skipped）；
4. `python scripts/dev.py test-pg`（自动拉起一次性 PG16 沙箱严格跑 ctr/user/platform，要求 **0 skipped / 0 failed / 0 error**，跑后容器自毁、既有业务容器零影响；新迁移 `0013` 使全部迁移至 head 的库自然升级到 `0013_embedding_space_switch`，D-24 四库互异、`campusqa_app` 运行角色）；
5. 前端（因改了 `Frontend/src/api/statsTrace.ts` 与测试）：Node 24 下跑 `vitest run`、`vue-tsc --build`、oxlint、eslint（按 CI 命令原样执行，不改锁文件）；
6. GitHub PR 5 项 CI（`docs-and-lint`、`test-offline`、`test-pg`、`frontend`、`scripts-unit-tests`）全部 `completed success`。

### 10.4 真实远端 ONNX 端到端联调验收（隔离库 + 真实推理服务 + 真实 HTTP 主链）

目的：证明不只是 mock 端口，而是真实 `BAAI/bge-m3` 向量落库、真实 `bge-reranker-v2-m3` logit 参与重排并贯穿 API-010 SSE 与 API-052 trace。

安全前提（必须遵守）：
- **只使用独立隔离测试 PG 沙箱**（如 `pg_sandbox.py` 拉起的临时库或本机 Docker 独立一次性容器 `test_*` 库，迁移到 `0013`），运行角色 `campusqa_app`；**绝不在生产库或他人共享开发库上执行 `switch`**；
- **绝不停止、重启或修改**远端 `129.204.148.252` 的 ONNX 服务；故障注入通过把本地 Settings 的 `RERANKER_BASE_URL` 临时指向本机黑洞/未监听端口（如 `http://127.0.0.1:9` 或临时本地拒连端口，注意 `127.0.0.1` 属回环 http 无需白名单）完成，不碰远端机器。

执行步骤（测试 AI 写一次性验证脚本放系统临时目录，跑完删除，不提交仓库）：
1. 沙箱库迁移至 `0013_embedding_space_switch`，用 owner 种子导入少量公开政策文档（可用仓库 `docs/corpus` 中已核验公开文件 2～3 份或直接 DB 种子 ready/published 块——优先走真实 `parse_document`/`chunk_document` + 真实远程 `embed_texts_async` 产出向量再发布，并补全 `issued_on/source_url/grades/campuses` 发布元数据）；
2. 配置 ctr 与 user 相同的 `EMBEDDING_BASE_URL=http://129.204.148.252:8081`、`EMBEDDING_MODEL=BAAI/bge-m3`、`RERANKER_BASE_URL=http://129.204.148.252:8082`、`RERANKER_MODEL=BAAI/bge-reranker-v2-m3`、`MODEL_SERVICE_INSECURE_HOSTS=129.204.148.252`、`MODEL_SERVICE_API_KEY`（若未启用鉴权可空）；
3. 初始 `active_model_id` 为 `local-hash-v1`（种子初始用本地哈希向量）→ 执行 CLI `start --model BAAI/bge-m3` → 循环跑 Worker 回填直到 Scope S 影子覆盖 100% → CLI `probe`（要求 `passed=true` 且记录真实 `docRecallAt1/docRecallAt5` 数字）→ CLI `switch`；
4. 在 user 服务（真实 ASGI 路由 + 真实 JWT 测试令牌 + 真实沙箱库）发起 `POST /api/v1/chat/sessions/{id}/messages`（API-010 SSE）问一个对应公开政策内容的问题，完整消费 SSE 到终态：
   - 断言收到 `stage`（含 rewrite/retrieve/rerank/generate）、`citation`、`done`，`done` 不是 `error`（若所选问题触发澄清属业务正常，换有明确政策依据问题确保验证主 RAG 检索与引用链）；
   - 读取落库助手行 `chat_messages.trace`：断言 `retrieval.embeddingModelId == "BAAI/bge-m3"`、`retrieval.vectorCount > 0`（真实向量召回非零！）、`rerank.rerankModelId` 为配置 reranker 模型名、`rerank.scoreSource == "rerank_sigmoid"`、候选中至少一条有有限 `rerankLogit` 与 `rerankScore` 且 `rerankScore ≈ sigmoid(rerankLogit)`（误差 `<1e-6`，证明单次 sigmoid 映射真实成立）；
   - 用管理端 token 调 `API-052 GET /api/v1/admin/qa-records/{messageId}/trace`：断言响应 200，`retrieval.embeddingModelId` 为 BGE、`rerank.rerankModelId` 非空、`candidates` 含非空 `rerankLogit` 且白名单外字段未泄露（同时验证 `qa_record.trace` 审计插入）；
5. 故障注入（D-12 实测）：在**不切换库指针**情况下，把 user 本轮 `reranker` 端口 `base_url` 指向本机未监听回环端口（或临时构造依赖指向该端口的测试 app 实例），在 `rerankEnabled=true` 下用无独立条款/短语佐证的问题发问，断言终态为技术 `error` `UNAVAILABLE`（或开流前 503 `UNAVAILABLE`），`chat_messages.status='error'`，且该失败消息**不产生新的知识缺口行、不计为 `refused`**；随后关闭 `rerankEnabled`（经 A07 配置合法 PUT 或测试快照）验证配置关闭路径按融合 TopK 正常工作；
6. 切量后新增一篇真实政策文档走 Worker 解析：断言新文档 `chunks.embedding_model == "BAAI/bge-m3"`（而非 `local-hash-v1`），向量可命中检索——验证 Q5 新入库空间绑定；
7. 测试结束：清理沙箱容器/临时库（仅清理自己创建的容器/库），核对远端服务仍可正常响应一次只读 `/embed` 健康冒烟。

---

## 11. CSV、基线、生成物与文档同步清单（分阶段精确执行）

### 11.1 设计阶段（本设计 commit）

- 新增本文件 `docs/G3-A-真实检索主链切换与向量空间迁移详细设计.md`。
- `docs/README.md`：
  - 第 1 节权威文档表新增一行指向本设计文档（三列格式与相邻行一致）；
  - 文末治理条款中 `（当前已用到 D-26，下一个为 D-27）` 更新为 `（当前已用到 D-27，下一个为 D-28）`。
- 基线 `docs/CampusQA-RAG-企业级软件开发基线-v1.0.md`：
  - 5.3 在 `- **输入构造**` 前插入一条 `- **推理服务端点与空间切换（D-27）**：[基线] ...`（不含任何禁用字符串）；
  - 附录 C 在 `D-26` 行之后、`## 参考资料与交付物` 之前追加 `| D-27 | ... | ... | **已定稿**（...） |`（4 列格式，单元格内不用 `|` 竖线）；
  - 两处“下一个 D”指针由 `D-27` 更新为 `D-28`（第 1174 行附近与第 1284 行附近）。
- **不改** `api-todo.csv`、`delivery-plan.csv`、`requirements-traceability.csv`，因此不触碰生成文件 `registry.py`/`endpoints.ts`；运行 `python Backend/scripts/generate_contracts.py --check` 与 `python Backend/scripts/check_docs_consistency.py` 验证只读一致。
- **基线迁移链文字暂不改**（迁移文件尚未落盘，避免文档写不存在的迁移链），放到实现 commit 与迁移文件同改。

### 11.2 实现阶段（代码 commit，测试 AI 实测后回填证据）

1. 新增迁移 `0013_embedding_space_switch.py` 后，同步基线**两处** `当前合并树迁移链` 描述：
   - 第 5 条长快照中的链尾由 `→ 0012_experiment_tables` 改为 `→ 0012_experiment_tables → 0013_embedding_space_switch`，并把该句中的“全链单 head `0012_experiment_tables`”同步为 `0013_embedding_space_switch`（保留 PR #62 等历史合入描述不动）；
   - B 章附近 `- **当前合并树迁移链**：... → 0011_rag_configs`（原句本身还停在 `0011`）修正为含 `→ 0012_experiment_tables → 0013_embedding_space_switch` 且括号内单 head 写 `0013_embedding_space_switch`，括号说明仅更新版本事实，不篡改历史 PR 归属说明；
   - 同步后运行 `python Backend/scripts/check_docs_consistency.py --fix`（若 6.3/8.x 表格因 CSV 备注变化需要同步，检查 `git diff` 确认只动预期表格/版本行）再跑无参检查。
2. `docs/Api/api-todo.csv`（编码 UTF-8 无 BOM、行尾 CRLF、单元格不含 `|`）：
   - **只改 `契约备注` 列，不改 `实现状态` 列**：`API-010` 备注末尾追加本切片设计文档名、分支/实现挂载情况、默认 `local-hash-v1` 兼容与按 DB `active_model_id` 切换真实 BGE/reranker 的机制说明（实测数字留待测试 AI 实测后追加真实数字，未跑前写“待独立测试模型实测回填”，严禁写假 passed 数）；若 `API-037/041/042/044/045` 的事务外重算代码已合规落地，可在各自 `契约备注` 末尾简要追加“已落实事务外 Worker 回填与发布只复核完整性”，历史签署记录原文不删。
   - 改完 CSV 必须运行 `python Backend/scripts/generate_contracts.py` 重生成两份 `registry.py` 与 `endpoints.ts`，再执行 `--check` 和无参一致性脚本；确认除备注与对应生成文本外无意外 diff，84 接口与 36/48 状态闭合不变。
3. `docs/Api/delivery-plan.csv`：
   - G3-A `状态` 保持 `进行中`（除非 G2 阶段门禁已验收且任务复核人曾谞炫正式签署才流转，按基线 6.1）；仅第 10 列 `完成证据` 末尾追加 `；G3-A 真实模型切量子片 feat/g3a-real-rag-cutover：<设计/代码/测试证据摘要>`，测试数字由测试 AI 实测后如实回填；前九列与基线 6.3 机器同步列绝不动。
4. `requirements-traceability.csv`：本开发阶段不改（`FR-U01/U02/U03/U14` `当前结论` 保持 `未执行`，避免基线 checker 对 `通过` 证据的强校验拦截；正式验收 FR 闭环由测试与复核阶段按规则处理）。
5. README/启动说明：
   - 根 `README.md` 与 `Backend/ctr-client/README.md`（如有部署段落）补一节“真实 BGE/reranker 向量空间切换与回滚运维”：环境变量说明、`MODEL_SERVICE_INSECURE_HOSTS` 精确白名单用法、CLI 五步流程（`status` → `start` → 等 Worker 补齐或 `status` 观察 `shadowReady` → `probe` → `switch`，以及 `rollback`/`cancel`）、切换前安全组/鉴权建议、FAQ 联动仍未闭环的如实声明。
6. `docs/运行统计与检索过程接口详细设计.md` Q11：补 API-052 新增可选白名单字段说明（`retrieval.degraded/vectorExpanded`、`rerank.rerankModelId`、候选 `rerankLogit/rerankPassed`）。

### 11.3 接口解除 TODO 与 G3-A 关闭条件（本切片不提前做）

按基线 8.4 与 6.1，API-010 由 `TODO` 改 `已实现` 必须同时满足：① 本分支代码合入 `main`；② 契约与权限正负例及真实 BGE/reranker 主链实测证据齐全（含隔离 PG 0 skipped 与真实远端推理联调证据）；③ 负责人王祎豪与复核人（按届时 CSV 复核人登记）签字确认。三者未齐前，即便本切片代码已写好，也保持 API-010 `TODO` 与 G3-A `进行中`。

---

## 12. 风险、容量、回滚与交付 DoD

### 12.1 风险与对策表

| 风险 | 触发条件 | 影响 | 设计与运维对策 |
|---|---|---|---|
| 远端 ONNX 公网单点/拥塞 | 远程 `/embed` 或 `/rerank` 超时、5xx、网络抖动 | 向量路降级全文、重排走 D-12 降级或 `UNAVAILABLE` | 超时默认 20s（Settings ≤120s 可配）+ 请求级禁重定向；Worker 失败退避 sleep 不热循环；线上切换前必须先 `probe` 达标；严禁把 BGE 故障静默换成本地哈希向量 |
| 全量预重算耗时与限流 | Scope S 块数大、单服务 ONNX CPU 推理慢 | 迁移准备阶段拉长 | 32 条/批已内建、Worker 每轮 128 块批量读 + 32/批 HTTP + 单条 `unnest` 写；`status` CLI 实时看 `shadowReady/total`；不建影子 HNSW 免去索引写入放大；全程不锁线上主列 |
| 切换事务锁等待或死锁 | 外部会话长事务持 `chunks` 锁 | `switch` 超时失败 | `switch` 仅 1 条批量 UPDATE + 指针 UPDATE（毫秒级），设 `SET LOCAL lock_timeout = '10s'`，失败整事务回滚，线上仍是旧指针旧向量，无任何半切状态；所有向量写方统一 `pg_advisory_xact_lock` 顺序，锁内无 HTTP |
| 切换/回滚瞬态并发在途请求 | HTTP embed 计算中恰逢 `switch` 提交 | 单轮向量路指针复核不一致 | 第二次读指针不一致即本轮向量路降级全文（标 `degraded`），下一轮自动用新空间；不会出现用错向量查错列 |
| 切换后管理员继续编辑草稿块 | 新内容在切换前/中写入 | 个别行主/影向量过期 | CRUD 事务同时清主列与影子列向量并置 NULL；Worker 写库带 `md5(content)` 校验，不一致 0 更新；发布门禁拦住未齐整草稿 |
| 盲测隔离违规 | 用盲测 80 题或金标做切换探针 | 违反基线 7.2 盲测红线 | 探针只用库内已发布**公开文档标题**自检索，绝不读取任何盲题题面、金标或逐题结果；王祎豪全程不接触封存盲题 |
| 新迁移与并行分支双 head | 其他分支同时新增 `0013` | Alembic 多 head 拦截 CI | 合并前 `git fetch` 核对最新 head；若 main 前进，由梁展榕协调把本迁移 `down_revision` 顺接到最新唯一 head，保持迁移内容不变并重跑全部迁移测试 |

### 12.2 交付 Definition of Done（勾选清单）

- [ ] 基线 5.3 D-27 条款、附录 C D-27 行、`D-28` 指针与 `docs/README.md` 同步，`docs-check` 通过；
- [ ] `0013_embedding_space_switch` 迁移实现完整升降级、权限/触发器/CHECK 测试代码齐备，单 head，既有迁移测试按第 4.3 节精确同步且未削弱断言；
- [ ] CRUD 无任何事务内 HTTP 推理；主空间与影子空间 Worker 回填均在事务外算向量、带 `md5(content)` 守卫写库且不递增块 `revision`；
- [ ] 用户端按 DB `active_model_id` 选择编码器并在 `REPEATABLE READ` 内复核指针后检索，跨空间或指针漂移零错查；单路降级合并 `degraded` 并做佐证过滤，与 D-12 技术 `UNAVAILABLE` 严格区分；
- [ ] 原始 `rerankLogit`/`rerankPassed`/`rerankModelId` 落 trace 并在 API-052 白名单安全输出，`statsTrace.ts` 可选类型与解析同步且前端测试通过；
- [ ] 实验 `ExperimentService` 默认模型 ID 与实验 Worker 默认端口同源走共享工厂；
- [ ] 独立测试 AI 完成 10.1～10.4 全部实跑（含真 PG `0 skipped`、远端真实 ONNX SSE 与 API-052 联调、故障注入 D-12 断言、GitHub 5 项 CI 全绿），数字真实回填 CSV 备注/证据列；
- [ ] 全过程未改 `archive/main-baseline/` 只读二进制、未提交 `.env`/密钥、未触碰 `CampusQA-RAG-pr62-fix` 备份分支之外的无关内容；待代码合入 `main` 并经负责人王祎豪与复核人签署后，再按 8.4 解除 `API-010` TODO 与流转 G3-A 任务状态。
