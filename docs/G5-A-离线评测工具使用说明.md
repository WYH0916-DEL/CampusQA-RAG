# G5-A 离线评测工具使用说明（A～F 跑批、指标与双人盲评统计）

> 适用范围：G5-A 离线 A～F 对照评测、调优集回归与封存盲测统计。规则 SSOT 为 [企业级软件开发基线 v1.1 §5.8、§6.2、附录 B.2 与 D-07/D-18](CampusQA-RAG-企业级软件开发基线-v1.0.md) 及 [07 系统测试与 RAG 评测方案](../archive/main-baseline/Markdown/07%20系统测试与%20RAG%20评测方案.md)。
> 本工具集不新增任何 HTTP 接口（84 接口规模不变）、不注册 FastAPI 路由、不改 `api-todo.csv`/`delivery-plan.csv`/`requirements-traceability.csv` 状态。金标绝不进跑批器、不进模型 Prompt、不进实验三表。

## 1. 交付组成与入口

| 组件 | 路径 | 运行环境 | 职责 |
|---|---|---|---|
| 指标/盲评/报告核心 | `scripts/g5a_eval_core.py` | **纯 Python 标准库**，系统 Python 3.12+ 直接可跑（无第三方包、无网络、无 DB） | A～F 参数常量表、P50/P95（`+∞` 口径）、Hit@5/Hit@20、引用代理与人工引用对指标、盲测输入技术锁、双人盲评/仲裁/Cohen's κ/Wilson 95% CI、解封锁、评分卡导出、Markdown 报告、CLI |
| 离线跑批执行器 | `Backend/ctr-client/app/modules/experiments/offline_eval.py` | 后端 Python 3.13 环境（`uv run --locked --python 3.13`） | B～F 直接复用 `ExperimentArmRunner.run_one`；A 臂复用 `LlmRouter` 纯直答；并发/超时/断点续跑/立即落盘/盲测匿名输出/`kind='offline'` JSON 导出 |
| 单元测试 | `scripts/tests/test_g5a_eval_core.py`、`Backend/ctr-client/tests/test_offline_eval_runner.py` | 全部 synthetic 自构造数据，无 DB/网络/真实模型 | 参数锁定、边界 P95、盲锁、κ/Wilson、并发/超时/续跑/文件锁、真实 B 臂离线复用与 DTO 投影兼容 |

离线回归命令：

```bash
# 纯标准库测试（系统 Python 3.12 即可）
python -m pytest scripts/tests -q
# 后端离线全量回归（剥除全部测试 DSN）
python scripts/dev.py test-offline
# 代码风格与文档一致性
python scripts/dev.py ruff
python scripts/dev.py docs-check
```

## 2. A～F 臂配置与基线 §5.8 对齐

`g5a_eval_core.ARM_CONFIGS` 机器可读参数严格对齐基线 §5.8 六臂表与 `experiments/constants.py` 的 `arm_params_for`（`RagConfig` 默认七键：`topK=5, similarityThreshold=0.45, rerankThreshold=0.35, rerankEnabled=True, faqHitThreshold=0.92, contextTurns=5, temperature=0.2`；跑批默认读取隔离库 `rag_config_versions` 当前激活快照，也可用 `--config-snapshot` 指定固定 JSON 快照）：

| 臂 | 基线定义 | 召回路 / 候选 / 阈值 / 融合 | 入模证据 | 重排 | 句级校验 | 检索指标 |
|---|---|---|---|---|---|---|
| A | 仅 DeepSeek 直接生成，不提供检索资料（只允许离线运行） | 不检索（`retrievalEnabled=false`）；`offlineOnly=true` | 0（无 `<evidence>`） | 否 | 否 | `N/A（无检索基线）`（JSON `null`） |
| B | 仅全文路：候选最多 50，按相关性取前 5 入模 | `fulltext`，候选 ≤50；前 20 单路名次 `single_fulltext` | ≤5 | 否 | 否 | 计算 |
| C | 仅向量路：BGE-M3 最多 50 候选且余弦分 ≥0.45，取前 5 入模（不强凑） | `vector`，候选 ≤50，余弦阈值 0.45；前 20 单路名次 `single_vector` | ≤5 | 否 | 否 | 计算 |
| D | 两路各 ≤50 → RRF（k=60）前 20 → 取前 5 入模（不重排） | 两路各 50，RRF `k=60`，融合前 20 | ≤5 | 否 | 否 | 计算（融合名次） |
| E | 两路 → RRF 前 20 → 重排按 0.35 过滤并最多取 5 入模 | 同 D 融合前 20 → 重排 | ≤5 | 是，`rerankThreshold=0.35` | 否 | 计算 |
| F | E + 服务端句级证据校验、拒答策略与引用快照（完整目标主链） | 同 E | ≤5 | 是，`0.35` | **是**（`verifySentences=true`，`refusalPolicy="full"`） | 计算（离线判定主口径） |

六臂全部强制关闭：`faqDirectEnabled=false`、`faqShortcutEnabled=false`（不走 FAQ 捷径）、`answerCacheEnabled=false`、`sharedCacheEnabled=false`（不读写跨组共享缓存）、`recommendationEnabled=false`（关闭推荐与热榜读取）。

控制变量：六组使用相同 `models`（DeepSeek 模型标识、`maxTokens`）、相同 `temperature`、相同 `asOf`、相同固定前文 `fixedTurns`（A 臂同样接收 `<history>` 固定前文，只不接收证据）；每题内臂执行顺序用 `build_run_order(arms, seed=seed+itemIndex)` 固定种子轮换。检索 SQL 自然继承 `retrieve.py` `_BASE_FILTERS`（含 0015 合入的 `doc_kind IN ('policy','guide','reference')`，`form` 不进检索）与统一政策过滤/查询改写/知识块版本/引用提示格式。

### runner.py 复用与隔离边界

- **B～F**：直接实例化并调用现有 `ExperimentArmRunner`（`runner.py`）的 `run_one`，检索用 `PostgresArmSearcher`（每次短事务 `REPEATABLE READ READ ONLY`），嵌入/重排端口用 `model_ports.build_embedding_port/build_rerank_port`（与 A13 Worker `experiment_worker.py` 同源）。`runner.py` 本身只返回 `ArmRunResult`（含 `citations_snapshot` 与 `stage_metrics`），不写 `chat_sessions/chat_messages/message_citations/feedbacks/knowledge_gaps/notifications` 等任何业务表；本离线执行器也不写这些表，不落正式反馈/热榜/缺口/通知。
- **A**：在线 `runner.py` 对 A 显式拒绝（返回 `UNAVAILABLE`），故按基线 A 定义在 `offline_eval.run_arm_a_direct` 用与 `runner.py` 完全相同的 `LlmRouter` 构造参数（`build_primary_route_config`、`max_retries=0`、`allow_failover=False`、同温度/`max_tokens`/超时）执行纯模型直答。Prompt 版本独立为 `offline-arm-a-direct-v1`（SHA-256 记入 manifest），不含 `<evidence>`，`citations=[]`，`retrieval` 指标全部未执行，`chainMode="baseline_unverified"`。A 直答 `outcome` 记为 `answered`（仅表示非空模型输出，`outcomeBasis=direct_model_completion_no_retrieval`），真实答对/拒答由人工盲评判定。
- 超时双层口径：`runner.run_one` 内部受 `EXPERIMENT_ITEM_TIMEOUT_SECONDS`（默认 120s）约束，内部超时返回 `EXPERIMENT_TIMEOUT`；外层驱动器另有 `--timeout-seconds`（默认 180s）统一兜底，外层先到记 `errorCode="TIMEOUT"`。**两者都是 `status=failed`、在 P95 中记 `+∞` 绝不剔除**。正式跑批建议让外层 `--timeout-seconds` 大于或等于内层 `EXPERIMENT_ITEM_TIMEOUT_SECONDS`（如均设为 120s，或内层 120s、外层 130s）。

## 3. 真实跑批前必须人工准备的环境与参数

跑批器只在**隔离评测库/隔离网络环境**执行。执行前由人工核对并显式提供以下环境变量（`Settings` 也会读取运行目录下的 `.env`，请确保 `.env` 不提交 Git 且不指向生产库）：

| 环境变量 | 说明与缺失后果 |
|---|---|
| `DATABASE_URL` | 隔离评测库 PostgreSQL DSN（用于只读检索、`rag_config_versions` 激活快照和已发布语料清单读取）。绝不指向生产库/共享正式库 |
| `DEEPSEEK_API_KEY` | DeepSeek 密钥；缺失或 `DEEPSEEK_MODEL` 为空时 A/B～F 生成全部 `LLM_UNAVAILABLE` 失败 |
| `DEEPSEEK_MODEL` / `DEEPSEEK_BASE_URL` | 模型名（如团队实际开通的 DeepSeek 版本）与地址（默认 `https://api.deepseek.com`）；正式跑批冻结后不得更换 |
| `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` | 真实 BGE-M3 嵌入服务地址与模型 ID。未配 `EMBEDDING_BASE_URL` 会回退 `LocalHashEmbedding`（`local-hash-v1`）替身；若与库内 `chunks.embedding_model` 不一致，向量臂 C/D/E/F 直接记 `EMBEDDING_MODEL_MISMATCH` 失败，且替身成绩依法不得宣称正式达标 |
| `RERANKER_BASE_URL` / `RERANKER_MODEL` | 真实 bge-reranker 服务。未配时默认 `UnavailableReranker`，E/F 会真实失败为 `RERANK_UNAVAILABLE`（D-12/R-01 预期行为，不是代码 bug） |
| `MODEL_SERVICE_API_KEY` / `MODEL_SERVICE_TIMEOUT_SECONDS` / `MODEL_SERVICE_INSECURE_HOSTS` | 推理服务密钥、超时（默认 20s）与非回环明文 HTTP 精确主机白名单（D-22/D-27：非回环默认强制 HTTPS） |
| `LLM_MAX_TOKENS` / `LLM_READ_TIMEOUT_SECONDS` / `LLM_CONNECT_TIMEOUT_SECONDS` | 输出上限（默认 2048）与模型连接/读取超时 |
| `EXPERIMENT_ITEM_TIMEOUT_SECONDS` | `runner.run_one` 内层单组超时（默认 120，范围 10～600s） |
| `EXPERIMENT_LLM_INPUT_PRICE_PER_MILLION` / `EXPERIMENT_LLM_OUTPUT_PRICE_PER_MILLION` / `EXPERIMENT_LLM_PRICE_DATE` | 每百万 token 输入/输出单价与计价日期。未提供单价时 `costAmount` 输出 `null` 不编造均值 |

同时需人工保证：
1. 隔离库已发布语料非空（`corpus_state.ready=true`，否则跑 B～F 直接拒绝启动），向量空间指针 `embedding_space_state` 与嵌入端口一致；正式盲测期间冻结发布变更（否则 `stageMetrics.corpusDrifted=true` 会计入报告降级表）。
2. 激活 A07 七键配置已冻结（或用 `--config-snapshot rag7.json` 固定），并记录 `configVersionNo`、代码 commit SHA、语料 `snapshotId`。
3. 盲题与金标由保管人（曾谞炫）在隔离区保管（D-07/D-18），**绝不放进仓库目录，也绝不让调参人（王祎豪）在冻结前接触题面、金标或逐题结果**。

## 4. 离线跑批执行器 CLI

在 `Backend/ctr-client` 目录下运行：

```bash
uv run --locked --python 3.13 python -m app.modules.experiments.offline_eval \
  --input /path/to/items.jsonl --output /path/to/runs.jsonl \
  --arms A,B,C,D,E,F --concurrency 5 --timeout-seconds 180 \
  --as-of 2026-12-28 --resume \
  --export-offline-json /path/to/export-offline.json
```

### 4.1 题面输入格式

普通（非盲）JSONL 每行：`{"itemKey": "T001", "question": "题面", ...}`；可选字段 `fixedTurns`（多轮固定前文，元素含 `userSeq/question/answer/outcome`）、`asOf`、`topicId`、`baseFrame`。非盲缺省 `itemKey` 时按序号补 `Q001` 形式编号。

`--blind-sealed` 盲测封存模式 JSONL **只允许白名单字段**（规范化后）：`itemKey`（或 `itemId`）、`question`、`fixedTurns`、`context`、`asOf`、`topicId`、`baseFrame`、`identityMode`。任何 `gold*`、`answer`、`requiredPoints` 等非白名单字段都会直接报错退出（返回码 2）；若 `--input` 指向目录且目录内存在文件名含 `gold`/`金标`/`答案` 的文件同样直接中止。执行器本身**没有 `--gold` 参数**，金标物理上无法被喂给模型。

### 4.2 参数与断点续跑语义

- `--arms`：默认 `A,B,C,D,E,F`，支持子集（如 `--arms B,C,D` 预算有限先试跑；A 可单独离线跑但仍需 DB 读取冻结语料/配置快照）。
- `--concurrency`：默认 5，`asyncio.Semaphore` 限制并发，驱动器统计 `maxActiveObserved` 写入批摘要。运行顺序按固定种子逐题轮换臂顺序（`seed + itemIndex`）。
- `--limit N`：只跑输入前 N 题；所有输出 run 记录与汇总 JSON 标记 `partialSample: true`，报告头部强制红色语义提示“试跑非全量，不得冒充 80×6=480 正式运行”。
- 增量落盘与锁：每条结果立即 `append` 并 `flush`（`asyncio.Lock` 串行写保证不交叉写坏行；JSON 一律 `allow_nan=False`）；全程持有 `<output>.lock` 的 OS 级字节锁，第二个进程/句柄同时写同一文件会被拒绝。
- `runFingerprint`：由六臂参数配置、`modelId`、Prompt 版本、语料 `snapshotId`、嵌入模型 ID、配置快照哈希、`asOf` 计算的 SHA-256。
- `--resume`：读取既有 `runs.jsonl`（若末尾存在上次崩溃未写完的半行 JSON，自动截断该残行，完整历史行绝不删改）：
  - 同 `(runFingerprint, itemKey, arm)` 已有 `succeeded` 记录 → 跳过；
  - 已有失败/超时/取消记录 → **默认同样跳过并保留原失败结果计入 P95（不偷着重跑刷指标）**，只有显式加 `--retry-failed` 才重跑失败/取消项；
  - `--retry-failed` 重跑是**追加新尝试行**而非覆盖历史行。统计模块汇总时按 `(runFingerprint, itemKey, 组)` 取文件顺序最后一条作为当前有效记录（`supersededAttempts` 单独计数，分母不翻倍）。
  - `--blind-sealed` 续跑时自动复用既有 `--alias-map-out` 映射文件，不会重新洗牌导致新旧 `Group-XX` 错位；若映射文件不覆盖本次 `--arms` 会拒绝执行。
- 盲测封存输出：`--blind-sealed` 下 runs JSONL **不写 `arm` 字段**，只写随机置换的匿名 `blindGroup`（`Group-01`～`Group-06`）。`Group-XX -> A～F` 映射单独写入仅保管人持有的 `--alias-map-out`（默认 `<output>.blind-map.keep.json`，POSIX 下尝试 chmod 600），格式同时兼容统计工具 `--unblind-map`（含 `blindGroupToArm` 键）。

### 4.3 `--to-db` 与离线入库支持程度

- 经核实 `experiments/repository.py` 目前只实现了内部 `unlock_offline_run`（满足双人评分/仲裁守卫后的解封），**尚未实现内部离线批次/明细导入方法**；在线 `create_experiment` 强制 `kind='sandbox'` 且拒绝 A 组（422），在线重跑也禁止挂 `offline` 父批次。
- 因此按约束**没有硬改线上仓储或 API 语义**：`--to-db` 参数被显式拒绝（返回码 2，在连接任何数据库之前退出）。
- 已提供 `--export-offline-json <path>`：导出 `kind='offline'` 三表对齐 JSON（`batches[]` 每项含 `experiment_runs`、`experiment_items`、`experiment_ratings` 键）：
  - 每个元素是**一道题**的批次（因为物理表 `UNIQUE(run_id, group_code)` 要求同一 `run_id` 下每组一行，80 题 6 臂对应 80 个 `experiment_runs` 批次行，每批含所选臂的 `experiment_items` 行）；
  - 字段名与 DB 列一致（snake_case），`frozen_spec` 包含 DB `campusqa_valid_experiment_frozen_spec` 要求的全部 17 个键，`blindAliasMap` 用项目自带随机 `方案甲～己` 别名；
  - `status/outcome/error_code/visible_answer` 满足 `0012_experiment_tables` 的 CHECK（`outcome` 仅 succeeded 非空、`error_code` 仅 failed 非空且匹配 `^[A-Z][A-Z0-9_]*$`）；导出脚本已做自检，若 succeeded 无正文会直接报错而不是塞假文本；
  - `experiment_ratings` 恒为 `[]`（评分由管理员后续独立提交，不随跑批伪造）。
- **后续入库步骤（需评审后的运维脚本在隔离评测库执行，本工具不自动执行）**：由迁移账号开启事务，向 `experiment_runs` INSERT（`kind='offline'`，补运维管理员 `created_by`、返回 `id` 作为 `run_id`）并向 `experiment_items` INSERT（写入 `run_id`，`client_item_key` 仅作导入对账参考）；随后评审甲、评审乙、第三仲裁人通过既有 A13 `POST /admin/experiments/{id}/ratings`（内部 `create_rating`，`UNIQUE(item_id, reviewer_id)` 与版本幂等守卫）提交评分；双人评分与分歧仲裁全部完成后由受控内部流程调用 `repository.unlock_offline_run` 写 `unlocked_at` 解封。

## 5. 盲测隔离与双人盲评全流程（命令级操作步骤）

**角色纪律（不可逾越）**：
- **保管人**：曾谞炫（封存副本与解封责任人）；梁展榕仅可在出题与金标交叉复核期间持必要访问权。
- **调参人（王祎豪）**：在代码、模型、提示词、语料、索引、参数冻结前**不得接触盲题题面、金标或逐题结果**；封存跑批与盲评期间**只看匿名聚合输出**，绝不把含逐题 `question`/`visibleAnswer` 的文件（`sealed-runs.jsonl`、评分卡 CSV）发给王祎豪。共享或泄露即保留原记录、换独立新封存批次并如实披露。

### Step 1 保管人准备封存题面并自检（不接触金标字段）

`blind-items.jsonl` 每行形如 `{"itemKey": "B001", "question": "..."}`（多轮题附 `fixedTurns`）。存放于**保管人独占目录**（例如仅曾谞炫可读的系统账户目录）。自检：

```bash
python -c "import sys; sys.path.insert(0, 'scripts'); import g5a_eval_core as g; items = g.load_sealed_items(r'<保管人路径>/blind-items.jsonl'); print('sealed OK, count =', len(items))"
```

### Step 2 保管人在隔离环境执行封存跑批

```bash
cd Backend/ctr-client
uv run --locked --python 3.13 python -m app.modules.experiments.offline_eval \
  --input <保管人目录>/blind-items.jsonl \
  --output <保管人目录>/sealed-runs.jsonl \
  --alias-map-out <保管人目录>/alias-map.json \
  --blind-sealed --arms A,B,C,D,E,F --concurrency 5 \
  --timeout-seconds 130 --as-of <冻结日期> --seed <固定种子> \
  --manifest-out <保管人目录>/freeze-manifest.json
```

产物权限归属：

| 产物 | 内容 | 可否直接发给调参人王祎豪 |
|---|---|---|
| `sealed-runs.jsonl` | 匿名 `blindGroup` + 逐题题面、模型答案、引用快照 | **不可**（含逐题结果） |
| `alias-map.json`（`*.blind-map.keep.json`） | `Group-XX` 与 A～F 真实对应 | **不可**（解封前保密） |
| 评分卡 CSV（Step 4 生成） | 打乱顺序的题面、答案、引用 ID | **不可**（仅评审甲/乙/仲裁人可见） |
| 聚合摘要 JSON（Step 3 `summaryOnly`）与聚合 Markdown 报告 | 各匿名组 P50/P95/失败率/运行计数等聚合 | **可以**（仅匿名聚合，无逐题文本） |

### Step 3 只向调参人开放聚合摘要（`--summary-only`）

由保管人执行，再把输出的 `summary-agg.json` 交给调参人查看：

```bash
python scripts/g5a_eval_core.py summarize \
  --runs <保管人目录>/sealed-runs.jsonl --blind-sealed --summary-only \
  --out <共享目录>/summary-agg.json
```

`--summary-only` 输出只含各匿名组聚合指标、P95 与哈希/模型等元数据，绝不含问题、答案、引用明细或逐题错误列表。`--blind-sealed` 与 `--with-gold`/`--gold` 同时传入会直接返回退出码 2，且在检查阶段就拒绝，绝不会打开金标文件。

### Step 4 导出匿名乱序评分卡（仅授权评审人使用）

```bash
python scripts/g5a_eval_core.py export-scorecards \
  --runs <保管人目录>/sealed-runs.jsonl \
  --out <评审目录>/scorecards.csv --seed <打乱种子>
```

评分卡 CSV 列：`itemId`（`SC-0001` 形式的盲评卡号）、`blindGroup`（`Group-01` 等）、`questionRef`（原题号，仅用于解封后成对转化分析）、`question`、`visibleAnswer`、`outcome`、`status`、`errorCode`、`latencyMs`、`citationsJson`（引用 `rank/chunkId/documentId` 列表）。行顺序已打乱，不含 `arm` 列、不含组名、不含金标。**评分卡 CSV 发给评审甲、评审乙，绝不发给调参人**；评审人按冻结原文核对事实（基线要求 `reason` 1～1000 字说明判分依据，引用对核验另按事实句×来源记录）。

### Step 5 双人评分 CSV 格式与合并

两位评审人**先独立评分、不得互看结论**。各自评分后由统计员合并为一份 CSV（UTF-8，首行表头如下）：

```text
itemId,reviewerId,verdict,reason,ratingType,blindGroup,questionRef,outcome,answerable,citationPairsTotal,citationPairsCorrect
```

| 列 | 必填 | 说明 |
|---|---|---|
| `itemId` | 是 | 评分卡 CSV 的盲评卡号（如 `SC-0001`）；同一卡的两位评审行 `itemId` 必须一致 |
| `reviewerId` | 是 | 评审人唯一标识（评审甲、评审乙、第三人仲裁者三者必须不同） |
| `verdict` | 是 | 严格四值枚举：`correct` / `partial` / `incorrect` / `ungrounded`（与 `experiments/constants.py` `VERDICTS` 完全一致，其他值报错） |
| `reason` | 建议必填 | 判分理由（基线要求 1～1000 字；工具参与幂等比对） |
| `ratingType` | 默认 `review` | 主评填 `review`；第三人仲裁填 `arbitration`（也可在主评行通过 `--arbitrator-ids` 指定仲裁人 ID） |
| `blindGroup` | 强烈建议 | `Group-01` 等匿名组号；跨组复用同一 `itemId` 时**必须**填写以区分不同组卡片 |
| `questionRef` | 可选 | 原题号，用于解封后计算 D 对 B/C、E 对 D、F 对 E 的转化题数 |
| `outcome` / `answerable` | 可选 | 运行终态 outcome 与是否可答题（`true/false`）；提供后才计算子集错拒率/无答案拒答率（按已裁定卡片分母，非 68/12 固定分母时不作正式达标判定） |
| `citationPairsTotal` / `citationPairsCorrect` | 可选 | 人工逐句×来源核验的引用对总数与正确对数（非负整数且 correct ≤ total）；汇总时逐卡取最终裁定来源行（仲裁行优先，无仲裁取评审甲行） |

去重与冲突规则（与 B.2/TC59 幂等对齐）：
- 同一 `(itemId, reviewerId)`（在相同 `blindGroup` 下）重复提交**相同 `verdict` 且相同 `reason`** → 视为幂等重放，自动去重不报错；
- 同一复核人对同一卡出现**不同 `verdict` 或不同 `reason`** → 报错退出（提示先按版本规则定稿后再导出 CSV），绝不静默挑一条；
- 同一卡出现超过 2 个主评复核人且未用 `ratingType=arbitration` / `--arbitrator-ids` 标明仲裁人 → 报错退出；
- 不同仲裁人对同一卡给出不一致仲裁 verdict → 报错退出。

### Step 6 盲评汇总、待补第二评与待仲裁跟踪（不解封）

```bash
python scripts/g5a_eval_core.py blind-review \
  --ratings <评审目录>/merged-reviews.csv \
  --expected-cards 480 \
  --out <评审目录>/blind-progress.json
```

输出内容（`groups` 键仍是 `Group-01` 等匿名组号）：
- `pendingSecondRating`：只有 0 或 1 位主评的卡单独计数并列出匿名卡号，不强行出双人结论；
- `pendingArbitration`：双人 verdict 不一致且无仲裁的卡，列出匿名清单（`itemId`、`blindGroup`、两个分歧 verdict，**不含复核人身份**）；
- 第三人核对冻结原文后提交 `ratingType=arbitration` 行，重新执行上述命令：采用仲裁 verdict 作为该卡单标签 `finalVerdict`，`pendingArbitrationCount` 归零后才完成判分闭环；
- 双人原始一致率（`agreement.rawAgreementRate`）与 **Cohen's κ**（基于全部完成双人配对的卡片，四分类固定标签，不受后续仲裁覆盖；若边际分布退化为 `1-pe=0` 则 `kappa=null` 并注明数学原因）；
- 各组已裁定卡片的 `correctRate`（`verdict='correct'` 占比，分母为**已裁定卡片数**，`partial` 不算答对）及 **Wilson 95% 置信区间**（z=1.95996）；
- 完成度恒等式：`notCoveredCards`（完全无评分卡）+ `pendingSecondRatingCount` + `pendingArbitrationCount` + `decidedCards`（在卡片总数=预期卡片数且无异常重叠时相互衔接，报告逐项明示）。

### Step 7 判完解封与正式指标计算（保管人显式执行）

只有**同时传 `--unblind-map` 且 `--allow-unblind`** 才会把匿名组映射回 A～F；只传 map 不传 flag 仍输出 `Group-XX`。若 `unblind-map` 未覆盖输入中出现的所有匿名组会直接拒绝（防止部分泄露）；若盲评尚未完成就解封，JSON 与 Markdown 会显著输出 `unblindWarning`。

```bash
# 1) 盲评解封汇总（得到 A～F 的真实人工正确率、Wilson CI、κ、pairwiseTransitions）
python scripts/g5a_eval_core.py blind-review \
  --ratings <评审目录>/final-reviews.csv \
  --unblind-map <保管人目录>/alias-map.json --allow-unblind \
  --out <报告目录>/blind-final.json

# 2) 解封后的 runs 指标汇总（注意：这里不加 --blind-sealed，而是显式 --unblind-map + --allow-unblind；
#    只有此授权解封阶段才允许 --with-gold 读金标算 Hit@5）
python scripts/g5a_eval_core.py summarize \
  --runs <保管人目录>/sealed-runs.jsonl \
  --unblind-map <保管人目录>/alias-map.json --allow-unblind \
  --with-gold --gold <保管人目录>/gold.jsonl \
  --out <报告目录>/summary-final.json
```

金标 JSONL（**仅解封后评分阶段读取，绝不入库/入模型**）字段：
- `itemKey`（必填，与跑批题号一致）；
- `answerable`（布尔；无答案 12 题设为 `false`，或用 `questionType: "no_answer"`；未提供时按是否含证据组推断）；
- `goldEvidenceGroups`（推荐，基线“必要证据组”结构：`[["chunkId_a","chunkId_a_eq"], ["chunkId_b"]]`，内层为等价来源块 ID 组，组间代表不同必要依据）；
- 或简化 `goldChunkIds`（字符串数组，等价于每个块自成一个必要组）/ `goldDocIds`（文档级匹配，仅在块号不可用/文档级金标时使用）。

解封后指标口径：
- **Hit@5**：可答且有证据组的题数作分母（基线盲测为 68），送入模型的 ≤5 条证据至少命中一组必要证据组即计分子 1；失败/超时保留分母计 0；A 组恒为 `null` + `N/A（无检索基线）`。整数与未舍入比例对照基线目标（≥85% 且 ≥58/68）。
- **Hit@20**：候选前 20 是否至少命中一组（分母同上；B 注明 `single_fulltext`、C 注明 `single_vector`、D～F 注明 `fusion_rrf`；目标 ≥92% 且 ≥63/68，属诊断指标）。另输出辅助诊断 `evidenceRecallAt5`（必要组召回均值）与 `fullEvidenceHitRateAt5`（完整证据命中率），不与 Hit@5 混用。
- **引用指标**：自动 `citationSourcePrecision`（引用块/文档落在金标来源集合内的比例，为零引用时输出 `null` 并单列 `zeroCitationItemCount`）和 `citationGoldHitRate` 只是金标来源重合度代理；**基线“引用准确率”（全量逐事实句×来源人工核验正确引用对/全部引用对 ≥90%，零引用不可判通过）** 以盲评 CSV 的 `citationPairsCorrect`/`citationPairsTotal` 汇总（`manualCitationAccuracy`，`zeroCitationCannotPass` 标记）及人工核验记录为准。金标未提供/未解锁时以上金标指标全部 `null` 且 `goldStatus="locked"`。

### Step 8 生成 Markdown 报告

```bash
python scripts/g5a_eval_core.py report \
  --summary <报告目录>/summary-final.json \
  --blind-summary <报告目录>/blind-final.json \
  --freeze <保管人目录>/freeze-manifest.json \
  --notes "本次为冻结后正式隔离环境实测说明……" \
  --out <报告目录>/g5a-report.md
```

报告包含：运行环境/模型/配置哈希/语料版本/时间窗/通用开关、A～F 指标总表（P95 `+∞` 或数值、Hit@5/Hit@20、`N/A（无检索基线）`、`locked`）、成功样本参考延迟表（明确标注非主口径）、基线目标对照（目标与实测严格分列）、失败与降级计数（errorCode 分布、语料漂移、重排失败、句级拦截数）、人工盲评完成度与未覆盖/未仲裁匿名清单、κ 与人工引用对准确率、限制与外部阻塞小节。未提供的实测项一律写 **`未执行/未提供实测数据`**，绝不填示例假数；若输入含 `synthetic=true` 记录会自动加 SYNTHETIC 横幅。
默认报告只放聚合计数；在非盲、非 `--summary-only` 且 `summarize --include-item-details` 与 `report --include-item-details` **同时显式开启**时才附逐题状态表（仍只含 itemKey/status/outcome/errorCode/latency，不含答案正文）。

## 6. P50/P95 与统计实现精确口径

- 分位数算法：**nearest-rank**，升序排序后取第 `rank = max(1, ceil(q * N))` 个（1-indexed）。N=100、q=0.95 时取第 95 个，与基线 PT02“100 个耗时升序取第 95 个”逐字一致；N=20 时取第 19 个。
- 延迟字段：默认 `latencyMs`（跑批总耗时），`summarize --latency-field firstSentenceMs` 可切换主延迟字段；报告同时列出 `firstSentenceLatency`（`firstSentenceMs` 的 P50/P95 主口径）供首句观察。注意空入模受控拒答（B～E 无证据不调模型）无 `firstSentenceMs`，在 `firstSentenceMs` 延迟统计中按无首句正文计入 `+∞`（主表默认仍用 `latencyMs` 避免混淆）。
- 失败/`cancelled`/缺失或非数值延迟一律记 `+∞`（绝不剔除）：升序数组为 `[有限成功耗时...] + [+∞] * failureCount`。当第 `ceil(0.95*N)` 位落入 `+∞` 区间时：`p95Ms = null`、`p95IsInfinite = true`（JSON 标准合法，无 `Infinity` 字面），Markdown 渲染 `+∞`。例：N=100 时 5 次失败（第 95 位为第 95 个成功值）P95 有限，6 次失败（第 95 位为 `+∞`）P95 为 `+∞`。
- 同时给出 `failureCount`、`failureRate`、`sampleCount`、`successSampleCount` 以及仅成功样本的 `successOnlyP50Ms`/`successOnlyP95Ms`（报告第 2.1 节单独成表并明确标注“仅供参考、非主口径”）。
- token/费用：从 `usage`（或 `stageMetrics.usage`）与 `costAmount`（或 `stageMetrics.cost.amount`）聚合，逐项给 `total`/`mean`/`validCount`/`missingCount`；有效样本为 0 时 `total` 与 `mean` 均为 `null`，不拿 0 冒充均值。

## 7. 本工具不能替代的人工与外部实测项（必须人工闭环）

1. **真实模型与推理资源（D-05/R-01/R-02）**：真实 DeepSeek API 额度/费用上限审批、真实 BGE-M3 与 bge-reranker 推理服务在线可用且向量空间与库内块一致。用 `LocalHashEmbedding`、假 callable、`httpx.MockTransport` 或任何 synthetic 替身得出的数字**不得**写入正式验收达标结论。
2. **公开语料与金标闭环（D-07/D-18/R-03）**：≥30 份核验公开语料登记、120+80 题金标双人复核与无答案题两人独立检索确认、封存哈希记录；盲题/金标不入全员仓库。未集齐前对应指标只能记未执行/阻塞。
3. **人工双人独立盲评与第三人仲裁**：工具只做技术锁（拒绝金标混题、匿名组号、拒绝未授权解封、幂等去重/冲突报错）和统计，不能替人判 `correct/partial/incorrect/ungrounded`，也不能替第三人核对原文裁决。
4. **逐句×逐来源人工引用准确率与漏引统计**：基线要求全量核验每事实句与每个来源对应关系并另报漏引/无引用事实句数与事实句总数，自动金标源精度不替代该人工结论。
5. **在线首响 P95 专用测试（PT01/PT02/PT03）**：基线要求 100 条有据普通题、10 条独立预热（不计样本）、5 个独立会话各连续 20 次、从 POST 发送前同一单调时钟计至解析出首个已校验正文整句、P95 ≤8s，并报失败数/拒答数/重排降级数/吞吐。离线跑批的 `--concurrency`（默认 5）只是跑批限流并发，**离线 `latencyMs` 或批内 `firstSentenceMs` P95 均不等同于在线 PT01 首响验收成绩**。
6. **FT/ST 故障与安全测试**：FT01（重排超时无独立佐证记技术 error、D-12）、FT02（首句后断流不转成功）、ST01（跨账号隔离）、ST02（PII/密钥出口检查）、ST03（提示注入与 HTML 安全）须按 07 与既有测试/演练单独执行并留证。
