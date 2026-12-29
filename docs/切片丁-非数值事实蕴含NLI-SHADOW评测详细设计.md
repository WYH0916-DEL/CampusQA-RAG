# 切片丁：非数值事实蕴含 NLI Shadow 评测详细设计

> 来源：Issue #139 切片丁设计稿（廖沅恒 @incc-11，评论 8190060672，2026-12-29）与负责人终审决议（评论 8190825650）合并归档。
> 状态：**离线 PR-1 已批准实现并随本 PR 交付；PR-2 在线旁路本期不批准**。原设计稿中 `premise<=512 字符 / hypothesis<=256 字符`、路线 B 模块归属、PR-2 挂载与误伤门槛数字，均以本文末尾《终审修订与实现落地决议》一节为准。

---

## #139 切片丁（Top 1 一般非数值事实/语义蕴含漏放）双路线调研与 shadow 评测详细设计

> 承接人：廖沅恒（@incc-11）｜轮换主评审：@DGLZR（梁展榕）｜终审：@WYH0916-DEL（王祎豪）
> 派工依据：本单评论 `8188211868`。本文**仅设计留痕**：未改任何实现代码、`pyproject.toml`/`uv.lock`、CSV 台账、迁移，未推实现分支，未触碰模型机 `129.204.148.252` 与 G5-A 80 封存盲题/金标。本期只做 **shadow 观测设计，不接入在线拦截**。
> 代码基线：最新 `origin/main = 4f229fb96cfe9ed612d2f908a4bc289892798157`（已含切片甲/乙/丙、#162 检索切片、#163 句边界切分），以下文件行号均在干净隔离 worktree（`4f229fb`）逐行实读核对。

---

### 0. 结论先行与路线取舍建议（供终审拍板）

1. **漏放空间真实存在且上游已自动收敛掉一部分表面矛盾**：在最新主干上实跑 `GroundingVerifier.verify_unit` 发现：
   - 带“允许/不予”“可以/不予”等许可词的翻转，上游 `permissions()` + `_check_policy_text`（`verify.py:365-396`）已能返回 `permission_mismatch` 拦截（探针 10 例中 1 例已被上游拦下，故影子路线**不得重复算功**）；
   - 真正漏到 `UnitVerification(True, "ok", ...)`（`verify.py:646`）的，是**不含数值与方向词、不命中甲乙丙 cue、但动作状态/办理渠道/时间条件发生反转**的开放域非数值矛盾。自造 10 例非盲目标中 **9 例（90%）被当前主干漏放为 `ok`**（如证据“心理中心晚间咨询周三开放” vs 答案“心理中心晚间咨询周一开放[1]”）。
2. **双路线定位建议**：
   - **路线 A（独立 NLI HTTP 推理服务）作为主 shadow 观测路线**：唯一能对开放域释义、跨句条件反转做语义级泛化的路线，推荐进入后续离线回放 shadow 评测；
   - **路线 B（受控非数值槽位分解）作为零模型依赖的对照基线**：纯 Python 标准库、零外部服务成本，适合**同步离线回放基线**；在线链若未来启用 shadow 也只推荐走路线 A（避免两套 shadow 同时写库放大复杂度）。路线 B 在本轮轻量原型中表现出“命中精确但词表外覆盖明显受限”的特征（见 §4 实测数字）。
3. **安全红线不变**：shadow 全程**旁路异步执行**，绝不改动 `GroundingVerifier.verify_unit`（`verify.py:599-646`）的返回值与 `reason`、不改 SSE `token`/`done` 帧内容与发送时机、不改 `decide_final_outcome`（`verify.py:649-659`）收敛结果，**不触碰 `configSnapshot` 七键白名单（D-14）**，且**严禁用 G5-A 80 封存盲题与金标做任何 shadow 调参/回放**。

---

### 1. 参考链接核验（全部实测 HTTP 200，标题核对一致）

1. `https://www.sbert.net/examples/cross_encoder/training/nli/README.html`
   - 标题：`Natural Language Inference — Sentence Transformers documentation`（curl 实测 HTTP 200）
   - 核心借鉴：NLI 三元标签 `entailment / neutral / contradiction` 的标准语义与 `CrossEncoder.predict` 批处理范式；明确前提句（Premise）与假设句（Hypothesis）成对输入、联合编码，而不是各自编码后算余弦相似度。**注意文档示例中 `cross-encoder/nli-deberta-v3-*` 的索引顺序是 `[contradiction, entailment, neutral]`，不能照抄到其他模型（见下方实测差异）**。
2. `https://huggingface.co/MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（及其 `raw/main/config.json`）
   - 标题：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli · Hugging Face`（curl 实测页面与 config 均 HTTP 200）
   - 核心借鉴：基于 XLM-RoBERTa 蒸馏的 **6 层小参数多语言 NLI 模型**（`hidden_size=384`、`num_hidden_layers=6`、`max_position_embeddings=514`），覆盖含中文在内的 100 种语言（XNLI/MNLI 微调），参数量约为 base 模型的 1/3，适合 2 核 CPU 内网 shadow 推理。**实测 `config.json` 的 `id2label` 为 `{"0":"entailment","1":"neutral","2":"contradiction"}`，与 sbert 示例顺序不同**，故服务端必须按模型自带 `id2label` 把 logits 转成**字符串标签**返回，严禁客户端硬编码裸下标。
3. `https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`（及其 `raw/main/config.json`）
   - 标题页与 `config.json` curl 实测 HTTP 200
   - 核心借鉴：12 层 mDeBERTa-v3-base（`hidden_size=768`），在 XNLI + multilingual-NLI-26lang-2mil7（含 27 种语言共 273 万对，含中文 `zh` 10.5 万对）微调，作为路线 A 的**高精度对照候选模型**；实测其 `id2label` 同样为 `0:entailment, 1:neutral, 2:contradiction`。缺点是 0.3B 参数在 2 核模型机上 CPU 延迟与常驻内存明显高于 6 层 MiniLM，需实测对比后再定主力模型。

---

### 2. 路线 A 详细设计：独立 NLI HTTP 推理服务

#### 2.1 服务拓扑与进程隔离（禁止塞进 FastAPI 主进程）
- **独立进程、独立端口、独立虚拟环境**：在推理侧独立部署轻量推理服务（FastAPI/uvicorn 或纯标准库 `http.server` 多线程封装，独立 venv 安装 `onnxruntime` + `transformers`（仅 tokenizer）或 `optimum`，**不向 `user-client` 的 `pyproject.toml` 引入 `torch`/`transformers` 重型依赖**）。
- 对齐现有内网模型端口范式：
  - 现有 `8081` = BGE-M3 `/embed`、`8082` = `/rerank`（见 `docs/G3-A-真实检索主链切换与向量空间迁移详细设计.md:48`）；NLI 服务规划使用 **`POST http://<host>:8083/nli`**（**本期只设计，未经负责人批准不部署、不改安全组**）。
  - 请求体：`{"modelId": "<固定模型名>", "pairs": [{"premise": "<证据文本>", "hypothesis": "<答案主张句>"}, ...]}`（单批 `pairs` 上限建议 **16**，单句字符上限 `premise <= 512`、`hypothesis <= 256`，超长直接截断并在响应 `truncatedCount` 记账）。
  - 响应体：`{"modelId": "...", "items": [{"label": "entailment"|"neutral"|"contradiction", "probs": {"entailment": 0.97, "neutral": 0.02, "contradiction": 0.01}}]}`。服务端读取模型 `id2label` 映射为字符串，并做 softmax 概率返回；响应条数与请求 `pairs` 严格等长、顺序对齐，否则客户端按服务异常处理（复用 `HttpReranker._parse_rerank_batch_scores`（`rerank.py:126+`）的严格数量校验思路）。
  - **前提/假设方向红线**：`premise = 该答案句被引证据块文本（cited chunk.content）`，`hypothesis = 去引用标签与序数词后的答案主张句`（复用 `verify.py:614` 的 `without_labels` 口径）。**方向绝不能写反**——“证据蕴含答案”与“答案蕴含证据”在逻辑上不等价，方向反了会把“答案比证据更宽泛的概括句”误判为支持。

#### 2.2 多证据聚合与标签判定口径
- 一个答案句在 `verify_unit` 中可能挂多个引用标签（`verify.py:604-611` 的 `unique_indices` / `cited`）。对每个被引证据块 `j` 构造一对 `(premise=cited[j].content, hypothesis=claim_without_labels)`：
  - 只要存在**任一**被引块以较高置信给出 `contradiction`（建议 shadow 初值阈值 `p_contradiction >= 0.80`），记该句 `wouldBlock = true`，同时记录 `bestEvidenceIndex`（**仅记录块序号/本地排名，不落整段证据明文到聚合摘要**）；
  - 若没有任何 `contradiction`，但有任一块 `p_entailment >= 0.70`，记 `wouldBlock = false, supportLabel = "entailment"`；否则记 `wouldBlock = false, supportLabel = "neutral"`（neutral 只说明证据不足以完全推出该句，**本期绝不作为拦截依据**，因为政策咨询中合理归纳/跨句概括常表现为 neutral）。
- 概率阈值（0.80 / 0.70）只用于离线 shadow 打标统计，**调参只用非盲样本**，阈值网格如 `{0.70, 0.75, 0.80, 0.85, 0.90}` 在离线回放脚本中统一扫描对比。

#### 2.3 客户端设计（复用 `HttpReranker` 的安全与韧性范式）
- 在 `Backend/shared/src/campusqa_shared/rag/` 下新增独立 `shadow_nli.py`（纯客户端 + 数据类，不改 `verify.py` 现有逻辑）：
  - 参考 `HttpReranker`（`rerank.py:176-310`）：复用 `httpx.AsyncClient(timeout=..., follow_redirects=False, trust_env=False)`、可选 `Bearer MODEL_SERVICE_API_KEY` 头，以及独立的轻量熔断器（避免与重排共用 `RerankCircuitBreaker` 导致 shadow 故障误触发重排熔断！）。
  - **URL 安全白名单**：复用 `validate_model_service_base_url`（`model_ports.py:72-107`）：非回环 HTTP 必须命中 `MODEL_SERVICE_INSECURE_HOSTS` 精确白名单（`129.204.148.252`），禁止 URL 内嵌账密、禁止 `*` 通配符。新增环境变量 `SHADOW_NLI_BASE_URL` 在 Settings 构造期过同一校验函数。
  - **超时与放弃**：单次 HTTP 连接超时建议 `0.05s`、总读取超时默认 **120ms**（可配范围 50–500ms），外层再套 `asyncio.wait_for` 硬顶。任何 `TimeoutError`、`httpx.HTTPError`、JSON 结构/数量不符、非 2xx 一律捕获归一为 `shadowSkipped`（细分 `timeout` / `connect_error` / `http_error` / `bad_payload` / `circuit_open`），**绝不向外抛异常打断主链**。

#### 2.4 与现有 SSE / 核验链路的精确挂载位置（零阻塞、零干预）

实读 `ask_service.py` 关键路径：
- `_verify_one_unit`（`Backend/user-client/app/modules/chat/ask_service.py:1362-1383`）是**同步方法**，在流式循环 `:1178-1185` 中被逐句调用并立即 `yield encode_sse_event("token", ...)`，`state.verify_elapsed_ms` 在此处计时。
- `trace["verify"]` 在 `_build_trace`（`ask_service.py:1420-1436`）组装，最终经 `finalize_done`（`ask_repository.py:325`）等落库 `chat_messages.trace` JSONB；取消路径也有 JSONB 合并更新先例（`trace = trace || $5::jsonb`，`ask_repository.py:162`）。

**设计决策（4 个“绝不”）**：
1. **绝不在 `_verify_one_unit` 或 SSE 循环里 `await` NLI 请求**。在 `_verify_one_unit` 内 `ver.ok == True` 分支返回前，只做一次**纳秒级非阻塞投递**：`queue.put_nowait(ShadowTask(...))`（队列容量上限 `256`）。`QueueFull` 时静默丢弃并累加 `droppedCount`（绝不阻塞等待队列空位）。`_verify_one_unit` 返回值、`token_frame`、`verify_elapsed_ms` 完全不变。
2. **绝不让 `done` 帧或落库等待 NLI 完成**。`done` 帧按原有时序立即下发；在线 shadow 结果由**流收尾之后**的受控后台任务（`asyncio.create_task`，设置应用级 semaphore 限制全局并发 ≤ 2，任务总生命周期硬超时如 3 秒）汇总本轮已完成观测，写回 `chat_messages.trace` 的独立键 `shadowNli`：
   - 更新 SQL 采用 JSONB 增量合并 `UPDATE public.chat_messages SET trace = trace || $2::jsonb WHERE id = $1 AND (trace->>'shadowNli') IS NULL`，幂等防重复写、不覆盖主链已写入的 `verify`/`outcome` 相关字段；
   - 若流被取消/异常结束（`finalize_cancelled`/`finalize_error`），后台任务同样只尝试合并写 `shadowNli`（或已取消消息直接放弃补写并记日志），不影响原状态字段。
3. **绝不改 `RagConfig` 七键快照（D-14）**。实读 `Backend/shared/src/campusqa_shared/rag/config.py:15-21`，七键为 `topK / similarityThreshold / rerankThreshold / rerankEnabled / faqHitThreshold / contextTurns / temperature`。shadow 开关与参数全部放**进程级 Settings 环境变量**（默认 `shadow_nli_enabled=False`、`shadow_nli_base_url=""`、`shadow_nli_timeout_ms=120`），`trace.shadowNli` 里仅记录 `enabled`、`modelId`、`thresholdVersion`（如 `shadow-nli-v1`）与 `source="env"`，不改 `configSnapshot`、不新增公开接口或 OpenAPI 字段（84 接口总数不变）。
4. **绝不在 `trace.shadowNli` 写题面/整段证据/自由文本长理由**。每条观测明细（为离线核对保留最小必要信息）只写 `{unitIndex, citedChunkIds(内部ID列表或仅本地1-based序号), label, pContradiction(四舍五入4位小数), wouldBlock, latencyMs, skipped}`；聚合字段写 `{observedCount, wouldBlockCount, skippedCount, droppedCount, timeoutCount, byLabel: {entailment, neutral, contradiction}}`。注意 `chat_messages.trace` 落库前确认无明文 PII 扩张（`sentence` 本身已在消息 `content` 中，但 shadow 明细只存 `unitIndex` 与概率标签，不重复存文本，减少 JSONB 膨胀）。

---

### 3. 路线 B 详细设计：受控非数值槽位分解（符号基线）

#### 3.1 抽取结构与边界
- 纯 Python 标准库函数，放独立模块（如未来评审通过再落 `shared/.../shadow_slots.py`），输入 `claim_without_labels` 与 `cited_texts: list[str]`，输出 `{label: "contradiction"|"entailment"|"neutral"|"skipped", wouldBlock: bool, skipReason: str|None, slotTrace: {...}}`。
- 受限四元组 `(事项核心 subjectCore, 动作/极性 verbPolarity, 渠道约束 channel, 时间条件 timeCond)`：
  - **动作/极性**：封闭动词集合（`受理/开放/支持/办理/缴纳/提交/申请` 等）+ 否定前缀掩蔽（`不受理/暂停受理/停办/不支持/不允许/禁止/不接受/停止开放`），注意“暂停/停止/正常受理”这类**状态动词**独立于情态词。
  - **渠道**：封闭枚举 `online ∈ {线上, 网上, 系统, 小程序, 平台}`、`offline ∈ {窗口, 现场, 线下}`。仅当证据明确二选一（不含“或/均可/线上线下”并存表述）时判互斥冲突。
  - **时间条件**：仅匹配星期/节假日等受限槽位（`周[一二三四五六日天]`），排除带“至/~”区间或含具体日期数值的小句。
  - **主体对齐**：剥离句首主语修饰（“学生/申请人/申请/办理”等）后做中心片段重叠，避免跨事项比对（如把 A 奖学金规则套到 B 助学金上）。

#### 3.2 与甲/乙/丙及上游既有规则的“零冲突”隔离规则
- **挂载前提**：只对 `verify_unit` 已经返回 `ok=True` 的句子观测；若上游已返回非 `ok`，shadow 直接记 `skipped="upstream_blocked"`，**绝不覆盖既有 `reason`**（包括 `unsupported_number`、`direction_mismatch`、`permission_mismatch`、`unsupported_text`）。
- **规则域去重（只统计增量贡献，不抢甲乙丙功劳）**：
  1. 数字与大小方向：含 `_NUMBER_RE` 或 `_DIRECTION_RE` 的小句，其数值/方向部分归 `ClaimBinder`（`verify.py:633`）与方向规则管；路线 B 原型本期为保守起见整句 `skip_numeric_dir` 弃权（下文实测披露这一保守自限的影响，并给出后续可选“只跳数字槽位不跳整句谓词”的改进项供评审拍板）。
  2. 义务/豁免翻转：若 claim 命中 `_EXEMPT_RE`（`无需|无须|不必|不用|免于`）且证据命中 `_OBL_RE`（或反向），归**切片甲**（`verify.py:338-360` → `permission_mismatch`），路线 B 记 `skip_slice_a_deontic` 不计独立 `wouldBlock`。
  3. 显式资格限制 cue（`仅限于|仅限|限于|须为`）归**切片乙**（`verify.py:640-641`）；绝对化词（`一律|所有|任何|均|全部`）或含 `除外/但` 的归**切片丙**（`verify.py:643-644`），路线 B 跳过对应子句避免重复计功与互相覆盖。

---

### 4. 本轮原型实测与事实边界（诚实披露，非盲样本）

本轮在 Linux 云主机 `vm`（Python 3.13）用仓库外探针脚本（`~/.campusqa-autopilot/probes_slice_d/run_probe.py`，纯函数、未改仓库文件）实测了路线 B 雏形与真实 `GroundingVerifier.verify_unit` 的交互。**未下载或运行任何 NLI 神经网络模型权重**（路线 A 下文的延迟/内存均为基于模型参数与 ONNX CPU 特性的**工程估算，非实测**，严禁当作已测数字引用）。

**路线 B 实测结果**（`origin/main = 4f229fb`）：
1. **既有回归通过集零误伤**：导入仓库既有测试文件中的回归矩阵（`test_deontic_time_verification.py` 的 `DEONTIC_NO_FALSE_POSITIVE_CASES` 8 条、`NORMAL_48` 48 条、`FAITHFUL_24` 24 条；`test_qualifier_restriction_verification.py` 的 `NORMAL_65` 65 条、`F_24` 24 条；`test_exception_proviso_verification.py` 的 `CASES` 103 条，合计 **272 条**）。其中 `verify_unit` 判 `ok=True` 的共 **197 条**（其余 75 条本就由上游拦截）：
   - 路线 B 在这 197 条上的 `wouldBlock` 误报数为 **0 / 197**；
   - **重要局限说明**：这 197 条通过样本**全部含业务数字**，被保守避重策略 `skip_numeric_dir` 100% 跳过（`route_b_decision_breakdown_all_ok = {"skip_numeric_dir": 197}`）。也就是说“0 误伤”部分得益于严格避让数字域，**不能据此宣称路线 B 在数字句的非数值语义翻转上零误伤**；离线正式评测必须补一批“含数字但考查非数字谓词”的对照样本单独测。
2. **非盲合成目标集（10 例）增量召回**：
   - 10 例自造开放域非数值目标（动作状态、星期条件、线上线下渠道）中，**9 例被当前主干 `verify_unit` 漏放（`ok=True`）**，1 例（“允许 vs 不允许”）已被上游 `permission_mismatch` 拦截；
   - 路线 B 在这 9 例真实漏放中捕获 **8 例（增量召回 8/9 ≈ 88.9%）**，且未把已被上游拦截的那 1 例计入增量（`wouldBlock` 只在 `ver.ok=True` 时生效）；
   - 唯一漏放的 1 例是 **“线上系统提交 vs 向学院教务办提交”**：属于**开放域机构实体/渠道表达替换**，超出封闭渠道词表（`线上/网上` vs `窗口/现场/线下`），符号匹配无法识别“学院教务办”即线下窗口——这正是路线 B 的典型漏放边界，也是必须调研路线 A NLI 的根本原因。
3. **同义改写小样本对照（10 例）**：9 例通过上游 `verify_unit`，路线 B 误报 **0 / 9**（如“线上系统提交 vs 网上系统提交”未误判）。但 9 例规模太小且未覆盖口语化改写/指代/跨句省略，**远不足以满足正式转拦截 ≤1% 误伤门槛的统计置信度**，必须按下文大样本离线评测矩阵验证。

---

### 5. 明确禁止事项（逐条硬约束）

1. **禁止词面重合率冒充语义蕴含**：严禁用 `tokenize_lexical` overlap、Jaccard、bigram 命中率阈值判定“已蕴含”或“矛盾”。路线 B 也只使用**显式槽位与封闭反义对**比对，且仅在主体核心对齐后触发，并承认其对开放域释义的覆盖上限。
2. **禁止重复拦或互相覆盖 reason**：
   - 在线主链：`verify_unit` 的 `reason` 产生顺序完全不动（`missing_label` → `label_out_of_range` → `unsupported_number` → `direction_mismatch` → `ClaimBinder` → `_check_policy_text`（含甲）→ 乙 `_qualifier_restriction_conflict` → 丙 `_exception_proviso_conflict` → `ok`，见 `verify.py:604-646`）；shadow 只旁路追加 `trace.shadowNli` 观测字段，绝不写 `state.blocked_reasons`、不增加 `state.blocked_count`（`ask_service.py:1370-1371`）。
   - 评测归因：统计增量召回时只统计 `verify_unit(...) == ok` 的子集（基线 `passed` 中的漏放），已在上游拦下的样本一律归入 `upstreamBlockedCount` 单列展示，不混入 shadow 召回分子。

---

### 6. Shadow 评测矩阵、数据集纪律与转正式门槛

#### 6.1 样本集构造纪律（严禁碰 G5-A 盲题）
- **绝对禁区**：严禁读取或使用 G5-A 封存的 80 道盲题（`question`/`gold`）、`runs-sealed.jsonl` 中 6 臂答案文本、或 `unblind-map` 做任何路线 A/B 的阈值调优、prompt/规则修改或模型选型对比。
- **允许使用的非盲来源**：
  1. **合成非盲构造集**（人工按校园业务模板编写，与 G5-A 题面去重核对）：
     - 同义改写放行对照集 **≥ 100 对**（派工底线 ≥50 对，本设计建议加倍到 100 对以提升置信度）：动词同义（提交/递交/呈交）、句式倒装（“须于周X前提交”↔“截止日为周X”需注意时间方向）、非数值条件等价改写；
     - 开放域非数值矛盾拦截集 **≥ 100 对**，均匀覆盖 5 类子型（每类 ≥20 对）：①否定/反义动词（支持↔反对/停止）；②主体或对象错换（本科生材料↔研究生材料、A 证明↔B 证明）；③办理渠道/条件翻转（线上↔线下窗口、现场↔邮寄，且不在上游许可词域内）；④时间/星期/学期条件跨句替换（如证据在另一句写截止时间）；⑤部分支持夸大/无中生有的程序步骤（证据只说“可咨询”，答案说“咨询后自动获批”）。
  2. **历史非盲回归集回放**：直接复用并扩充 `test_deontic_time_verification.py`、`test_qualifier_restriction_verification.py`、`test_exception_proviso_verification.py` 及既有问答历史非盲评测集（如 40 道公开调参题，`docs/rerank-benchmark-results/` 口径），验证甲乙丙回归矩阵 **0 冲突**（上游 `ok` 集合与 `reason` 分布前后完全一致）。

#### 6.2 离线回放方法（先离线、后在线 shadow）
- 分两步推进，均独立成最小切片 PR：
  - **第一步（离线批量回放脚本 + 纯函数测试）**：新增 `scripts/shadow_nli_replay.py`（纯标准库 + `httpx` 调用外部已存在或本地临时启动的 NLI 服务，脚本默认 `--dry-run` 无服务时只跑路线 B 基线并明确输出 `nliSkipped`）和单测。批量跑非盲样本，输出混淆矩阵：`TP(wouldBlock & label_contradiction)`、`FP(wouldBlock & 同义改写)`、`FN`、以及按甲乙丙是否已拦分层（`incrementalRecall` vs `totalRecall`）。**先写失败测试（断言无标签映射错配、方向 premise/hypothesis 反序、上游非 ok 不进入 shadow、超时记 skipped 而非抛错）跑红，再实现转绿**。
  - **第二步（在线 shadow 旁路小切片 PR）**：确认离线误伤/延迟达标后，再接 `ask_service.py` 队列旁路投递与 `trace.shadowNli` 合并落库（默认 `shadow_nli_enabled=False` 关闭，灰度环境显式开启）。

#### 6.3 从 shadow 转正式拦截的建议量化门槛（供终审拍板）
建议正式转拦截必须**同时**满足以下硬指标（且经过独立非盲验证集复核、王祎豪终审批准）：
1. **正常同义改写对照误伤率 ≤ 1%**（建议 ≥100 对对照下 FP ≤ 1 且 95% 置信上限经统计核算可接受；如要求严格零事故可设 0 FP 门槛）；
2. **开放域非数值目标矛盾增量召回 ≥ 90%**（在 `verify_unit` 原本漏放的子集上衡量，且 5 类矛盾子型每类召回不低于 80%，避免只靠单一子型拉高均值）；
3. **与甲乙丙及上游既有规则冲突为 0**：既有核验测试全量通过、`reason` 优先级分布锁定测试 0 改动，shadow 观测/转拦截均不覆盖上游 reason；
4. **在线性能与主链隔离达标**：
   - 同步投递路径（`put_nowait`）单次附加耗时 **P95 ≤ 0.05ms**（本地微基准验证），SSE `done` 帧延迟增量 **P95 = 0ms**（不等待 shadow）；
   - 若未来讨论“同步拦截式上线”（非本期目标），则 NLI 单次端到端附加延迟 **P95 ≤ 150ms**（含多证据对微批）才允许评估，且服务不可用/超时必须 100% 走 `shadowSkipped` 或降级放行，对主链回答产出 **0 影响**（当前设计即使转拦截，超时/故障也建议默认 fail-open 放行+记 `trace`，绝不因影子服务故障拒答学生——此默认策略请终审一并拍板）。

---

### 7. 模型机 `129.204.148.252` 资源与端口预估（仅估算，未经批准不部署）

已知现状（来自 `docs/G3-A-真实检索主链切换与向量空间迁移详细设计.md:48,598-599` 与 `docs/CD生产发布与回滚运维手册.md:61`）：
- 模型机 `129.204.148.252` 为 **2 核 CPU、约 3.6GB 内存**小机器；已常驻 `8081` BGE-M3 `/embed` 与 `8082` `bge-reranker-v2-m3` `/rerank`（ONNX 推理，重排单请求本身已有高延迟/超时记录）；
- 8081/8082 当前为**明文 HTTP、无服务端 Bearer 鉴权**，安全组仅放通指定 `/32`（应用机 `8.138.168.223/32`、调试机 `223.104.74.196/32`），且管理机/应用机**当前无免密 SSH key 权限**。

NLI shadow 若获批试部署的资源预估（**以下均为估算值，未在模型机实测**）：
| 模型候选 | 结构规模 | ONNX FP32 权重体积估算 | 推理进程常驻内存估算（含 runtime/tokenizer/激活） | 2 核 CPU 单对（premise≤512 + hypothesis≤256 tokens，max_length 512）延迟估算 | 微批 4 对延迟估算 | 部署建议 |
| --- | --- | --- | --- | --- | --- | --- |
| `MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli` | 6 层 XLM-R，hidden 384，约 118M 参数 | 约 450 MB（FP32）；INT8 量化约 115–130 MB | FP32 约 700–950 MB；INT8 量化约 **400–600 MB** | FP32 约 120–300 ms；INT8 约 **60–150 ms** | INT8 约 180–350 ms | **首选 shadow 候选（建议 INT8 量化）**，但仍可能与 8082 重排争抢 2 核 CPU |
| `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` | 12 层 mDeBERTa，hidden 768，约 278M 参数 | 约 1.05–1.12 GB（FP32） | FP32 约 **1.5–1.9 GB** | 约 350–800 ms | 约 0.8–1.8 s | **不建议部署到 3.6GB 模型机**：与 BGE-M3 + reranker 叠加后极易触发 OOM 挤停现有 8081/8082 |

**硬约束与防挤停设计**：
- 若模型机当前 3.6GB 内存扣除 BGE-M3（FP32/ONNX 常驻估计 0.8–1.3GB）与 reranker（估计 0.6–1.0GB）后**剩余可用内存不足 800MB**，则**禁止在该机加载任何 NLI 模型**，改为放在应用机 CPU 轻量试跑（同样限并发）或申请单独离线回放窗口/其他机器，由运维拍板；
- 即便部署 MiniLM INT8，也**必须不与 8082 重排同时高并发跑**（CPU 争抢会让 reranker 延迟飙升）：shadow 在线推理用独立 `asyncio.Semaphore(1)` 严格串行限流、`SessionOptions.intra_op_num_threads = 1`（参照仓库 `scripts/benchmark_tools/run_rerank_models_local.py:425-426` 已有 `intra_op_num_threads` / `inter_op_num_threads` 配置范式），systemd 单元设置 `MemoryMax=650M`、`CPUQuota=50%` 防 OOM/CPU 挤占；
- **端口与安全组**：建议新端口 `8083`，但上线前必须由负责人批准并**将安全组入站精确收窄为应用机 `/32`**（不开 `0.0.0.0/0`），客户端强制走 `validate_model_service_base_url` 白名单；未获批前绝不新增端口监听、不调外部付费模型 API。

---

### 8. 测试计划（先失败测试跑红 → 实现转绿）与工程纪律

未来评审通过后，按两个独立小 PR 推进（base 均为最新 `main`，分支前缀 `feat/<topic>`，不堆叠未合分支）：
1. **PR-1：纯函数与离线 shadow 客户端/回放脚本（不接在线 SSE）**
   - 文件建议：`Backend/shared/src/campusqa_shared/rag/shadow_nli.py`（HTTP 客户端、标签校验、超时归一）、`shadow_slots.py`（路线 B 对照基线）、`scripts/shadow_nli_replay.py`（离线非盲回放与混淆矩阵导出）；
   - 必写**先跑红**的失败测试（放 `Backend/user-client/tests/test_shadow_nli.py`，运行环境用项目 venv）：
     - 方向测试：`premise` 为证据、`hypothesis` 为答案，断言请求体顺序不被写反；
     - 标签映射测试：mock 返回不同顺序的模型 `id2label` 或非字符串标签 payload，客户端能正确识别字符串标签或对非法结构记 `bad_payload` 而不猜下标；
     - 超时与异常测试：黑洞端口/慢响应（`asyncio.sleep(1)` > 120ms）返回 `skipped="timeout"`，0 未捕获异常；`shadowSkipped` 计数与分类准确；
     - 熔断隔离测试：NLI 连续失败触发自身熔断后，**`HttpReranker` 的共享熔断器状态仍为 `closed`**（证明 shadow 故障不拖累重排）；
     - 上游非 `ok` 跳过与零冲突测试：对甲乙丙全部非 `ok` 用例断言 `wouldBlock` 不计入增量统计、`verify_unit` 返回逐字不变。
   - 性能测试注意纪律：CI 单测**不写易 flaky 的硬墙钟耗时断言**；延迟预算在本地/目标环境用可复现基准脚本（多次 warmup + N 次采样报 P50/P95）实测并在 PR 描述中注明环境，不在 CI 中断言 `elapsed < 150ms`。
2. **PR-2（离线 shadow 指标达标且终审批准后）：在线旁路观测接线**
   - 改 `ask_service.py` 非阻塞投递与后台合并写 `trace.shadowNli`；
   - 用后端集成测试断言：开启 shadow 但 NLI 服务黑洞时，SSE 事件序列（`stage/token/done` 数量、顺序、`outcome`、答案文本、`verify.passedCount/blockedCount/blockedReasons`）与关闭 shadow 时**完全一致**；队列打满时 `droppedCount` 正确累加且无背压阻塞；合并写 `trace` SQL 在隔离真 PG16（`campusqa_app` 最小权限、`CAMPUSQA_REQUIRE_DB_TESTS=1`、测后清理零残留）验证不覆盖原有 `trace.verify` 键。
3. **台账与一致性**：本切片本期仅设计评审，**不改 `api-todo.csv` 与 `requirements-traceability.csv` 状态**；84 接口数不变，`registry.py`/`endpoints.ts` 不手改。实现 PR 归档设计文档到 `docs/` 并加 `docs/README.md` 索引，跑 `generate_contracts.py --check`、`check_docs_consistency.py` 与 `git diff --check`，不虚标 FR/AC 通过。

---

### 9. 请评审重点拍板的 4 个问题

1. **路线取舍**：是否同意“路线 A（NLI HTTP 服务）作为主 shadow 路线、路线 B 仅作离线零依赖对照基线”，避免在线同时跑两套 shadow？
2. **挂载与落库**：是否认可“`put_nowait` 有界队列零背压投递 + 流结束后后台任务 JSONB 合并补写 `trace.shadowNli`（默认环境变量开关关闭、不进 `configSnapshot` 七键）”这一完全不动 SSE/`done` 时序的方案？
3. **模型与部署位置**：首选候选是否锁定 `multilingual-MiniLMv2-L6-mnli-xnli`（优先 INT8 ONNX）？试部署机器是选模型机 `129.204.148.252`（需先核剩余内存与安全组 8083 审批）还是离线回放阶段先在本地/非模型机跑通指标、暂缓任何在线服务部署（我更推荐后者：先离线回放达标再谈部署）？
4. **转拦截默认策略与指标线**：正常对照误伤 ≤1%、增量召回 ≥90%（且各子型 ≥80%）的门槛线是否认可？未来若转正式拦截，服务超时/不可用是否坚持 fail-open 放行并记 `trace`（不拒答学生）？

---
@DGLZR 请梁展榕做主评审；@WYH0916-DEL 请王祎豪终审。评审通过前我不改任何实现代码、CSV 或迁移，也不部署模型服务。


---

## 终审修订与实现落地决议（最终执行口径，优先级高于上文原型稿）

### 一、原终审 4 处微调（评论 8190825650）
## 切片丁设计终审结论：方向通过，仅批准离线 PR-1 进入实现（4 处必修微调）— 派 @incc-11

主评审窗口协调说明：梁展榕今晚被插入 E4 与你（廖）的盲评评分任务，为避免设计评审空挂，本次由负责人合并行使终审，**实现 PR 的正式 Code Review Approve 仍按轮换指派 @DGLZR（梁展榕）负责**（实现 PR 到他名下 Reviewers 后由他独立审代码并出正式 Approve）。廖本人云端会话当前在线（刚交设计），故立即派实现，不等深夜离线环节。

我已逐一实测你 §1 的 3 个链接均 **HTTP 200**，并在线拉取两个 HuggingFace 模型的 `raw/main/config.json` 核对：两个模型的 `id2label` 确实均为 `{"0":"entailment","1":"neutral","2":"contradiction"}`（MiniLM `hidden=384/layers=6`、mDeBERTa `hidden=768/layers=12`），与文档一致；你指出的不同 NLI 模型标签下标顺序不同、必须由服务端按 `id2label` 映射成字符串标签的提醒正确且关键。`premise=证据 / hypothesis=去标签主张` 的方向、`neutral` 不作拦截依据、上游非 `ok` 不进入 shadow、不碰七键 `configSnapshot`（D-14）、不用词面阈值冒充语义蕴含等红线全部核对认可。

### §9 四问拍板（收窄范围，先离线后在线）
1. **路线取舍**：同意**路线 A（独立 NLI HTTP 服务）为主 shadow 路线**，路线 B 仅作**离线零依赖对照基线**。
2. **PR-1 与 PR-2 严格拆分（收窄关键）**：
   - **本期只批准 PR-1（纯离线部分，不接任何在线 SSE/写库链路）**：
     - `Backend/shared/src/campusqa_shared/rag/shadow_nli.py`（独立纯客户端：httpx `trust_env=False, follow_redirects=False`、URL 经 `validate_model_service_base_url` 白名单校验、`id2label` 字符串标签严格校验、独立轻量熔断器**不与 `RerankCircuitBreaker` 共享**、超时/HTTP/坏包全归一为 `shadowSkipped` 分类枚举，绝不向外抛异常）；
     - `scripts/shadow_nli_replay.py`（离线回放脚本，支持 `--dry-run` 与本地 mock/测试 transport 注入；路线 B 对照逻辑**只放在离线回放脚本或测试辅助代码里，不作为 `campusqa_shared` 正式运行库模块发布**——理由：你自己的原型已实测 197 个 `ok` 回归样本被 `skip_numeric_dir` 100% 跳过，路线 B 线上覆盖面过窄，不值得进 shared 运行包）；
     - 离线回放脚本**第一步先不接在线业务进程**，后续真实 MiniLM 模型离线回放在独立隔离环境（Docker 容器/非模型机目录，公开权重记录 SHA，**严禁调外部付费模型 API、严禁碰 G5-A 80 盲题/金标/runs 答案**）另做实测验证，不在本 PR-1 里混入重型依赖下载或 `pyproject.toml`/`uv.lock` 改动（`user-client`/`shared` 的依赖清单保持原样，`torch/transformers` 绝不进服务依赖）。
   - **PR-2（在线 `put_nowait` 旁路队列 + 后台任务合并写 `trace.shadowNli`）本期暂不批准实现**：先让 PR-1 离线回放证明误伤/延迟达标后再单独评审。这里提前记下 PR-2 复审时必须改的两点：① 裸 `asyncio.create_task(...)` 必须存入应用级强引用集合 + `done_callback` 移除（否则存在被 GC 提前回收未完成任务的真实风险）；② 进程退出导致后台任务未完成时按设计允许丢弃（`droppedCount`）且不得产生错误告警或影响正常退出。你设计的幂等 JSONB 合并 SQL（`trace = trace || ... WHERE (trace->>'shadowNli') IS NULL` 不覆盖 `trace.verify`）思路本身正确，留到 PR-2 评审再用。
3. **模型与部署位置**：同意你的推荐——**先离线回放达标，暂缓任何模型机部署**；候选首选 MiniLM 6 层 INT8（mDeBERTa 278M **禁止**部署到 3.6GB 模型机）。本期 PR-1 纯客户端 + 回放脚本单测，不往模型机开 `8083`、不改安全组、不在模型机装新进程。
4. **转拦截指标与 fail-open**：同意未来评估方向（误伤低、增量召回 ≥90% 且各子型 ≥80%、与甲乙丙 0 冲突、未来转拦截默认 fail-open 放行记 trace），但补统计诚实口径：**100 对正常对照下 FP≤1 的 95% Wilson 置信上界约为 4.5%，不等于证明了“误伤率 ≤1%”**——离线回放报告必须同时披露观测误伤率与 Wilson 95% CI（要证明 95% CI 上界 ≤1% 且 0 FP 约需 ≥300 对样本，离线样本矩阵请按此量级规划或如实披露 CI）。

### 本期 PR-1 必须落实的 2 个必修细节（写进代码与测试断言）
1. **token 预算截断顺序红线（防 hypothesis 被截尾）**：设计原文写 `premise<=512 字符、hypothesis<=256 字符` 配 `max_position_embeddings=514` 存在**字符/token 混算**隐患（中文 512+256 字符经 SentencePiece 编码完全可能超过 514 token，导致模型尾部截断掉 hypothesis 假设句）。客户端/离线回放构造输入契约与 `truncatedCount` 说明须明确：**优先完整保留 `hypothesis` 的 token 序列，用剩余 token 预算（`max_len - len(hyp_tokens) - special_tokens`）去截断 `premise`**（服务端返回或离线记录 `premiseTruncated` 布尔值，客户端对超长请求不静默丢句）。
2. **长证据 premise 粒度评估项**：单个 `cited.content` 可达约 500 字多条款，整段喂给短序列 NLI 容易因局部句不一致造成假 `contradiction`。离线回放脚本参数须提供 `--premise-mode full_chunk | sentence`（按句切分证据后取与主张相关的句子或逐句 premise 聚合），使后续离线回放能对比整段与句级 premise 的误报率差异，用数据选定口径，不凭感觉拍死。

### 实现派工（@incc-11 立即开工，严格先红后绿）
- **分支与基线**：基于最新 `origin/main`（当前 `4f229fb`）切独立分支 `feat/shadow-nli-offline-pr1`（干净 worktree，不堆叠未合分支）。**本 PR 只做上述离线文件与测试，不改 `ask_service.py`、不改 `verify.py`、不改 `config.py`/七键、不改 `pyproject.toml`/`uv.lock`、不改 CSV 状态、不新增迁移，84 接口不变。**
- **先红后绿测试清单**（放 `Backend/user-client/tests/test_shadow_nli.py`，用 mock transport 零外部模型调用）：
  1. `premise`/`hypothesis` 方向与 `id2label` 映射测试（含标签下标顺序与预期不同/返回裸下标的非法 payload → `bad_payload` 不猜下标）；
  2. 超时/连接失败/非 2xx/数量不齐/非法 JSON → 全部归一为对应 `shadowSkipped` 分类，**0 未捕获异常**；
  3. shadow 熔断后**不影响重排熔断器状态**（断言两者熔断状态相互独立）；
  4. token 预算截断测试（构造长中文 premise + 长 hypothesis，断言 **hypothesis token 序列完整保留在前**、`premise` 被截短且标记 `premiseTruncated=True`）；
  5. 上游非 `ok` 句子在回放脚本里归入 `upstreamBlockedCount`、不进增量召回统计；`--premise-mode` 两档参数在离线脚本里行为正确（可用桩输入验证）。
- **SLA 与交付**：立即开工，限**今天（12-30）00:30 CST 前**推分支并在本单回 **分支名 + head SHA + 先红后绿测试数字**；因你的 token 建 PR 403，我收到后立即代建 PR（写 `Refs #139`，不写 `Closes`）并正式指派 **@DGLZR（梁展榕）** 为 Reviewer（他做正式代码 Review Approve）。设计正文修订（把上述 4 处微调并入）归档为 `docs/切片丁-非数值事实蕴含NLI-SHADOW评测详细设计.md` 并加 `docs/README.md` 索引，跑 `ruff`、`generate_contracts.py --check`、`check_docs_consistency.py` 与相关离线测试全绿后再推分支。若中途 G5-A 真人有本机可评的盲评任务插入，真人评分优先并可提前说明顺延。



### 二、PR-1 实际交付文件与契约映射
1. `Backend/shared/src/campusqa_shared/rag/shadow_nli.py`（纯离线客户端，零新增依赖，仅用已有 `httpx`）：
   - `fit_pair_to_token_budget(premise, hypothesis, max_length=514, special_tokens=3, encode=None, decode=None)`：先完整保留 `hypothesis` token 序列，剩余预算 `max(0, max_length - special_tokens - len(hyp_tokens))` 截 `premise`，返回 `PairFit(premise, hypothesis, premiseTruncated, premiseTokens, hypothesisTokens)`；支持注入真实 tokenizer `encode/decode`，默认按字符级列表作纯测试编码器。
   - `ShadowNliCircuitBreaker`：独立轻量熔断器（`failure_threshold` / `cooldown_seconds` / 可注入 `clock`），与重排及模型路由熔断器不共享任何状态；单测实测 NLI 熔断开启后 `HttpReranker` 正常返回。
   - `ShadowNliClient(base_url, model_id, api_key, timeout_seconds=0.12, ...)`：URL 经 `validate_model_service_base_url` 白名单校验（禁内嵌账密/非白名单非回环 HTTP），httpx `follow_redirects=False, trust_env=False`，外层 `asyncio.wait_for` 硬顶超时；调用 `POST {base}/nli`（`base` 已以 `/nli` 结尾不重复拼接），请求体 `modelId` + `pairs:[{premise, hypothesis}]`（单批 ≤16）。
   - 严格标签校验：`label` 必须是 `entailment / neutral / contradiction` 小写字符串之一，拒绝裸数字下标或 `"0"` 字符串下标猜测；若返回 `id2label` 其值也须为合法字符串标签；`probs` 三键须为 `[0,1]` 内有限数值且 `len(items)==len(pairs)`，否则归一 `skipped="bad_payload"`。超时归一 `timeout`、`ConnectError` 归一 `connect_error`、非 2xx/HTTP 异常归一 `http_error`、熔断中归一 `circuit_open`，全部不向外抛异常。
   - 聚合规则：`p_contradiction >= 0.80` 任一证据即 `wouldBlock=True, label="contradiction"` 并记最小 `bestEvidenceIndex`；否则有 `p_entailment >= 0.70` 记 `supportLabel="entailment"`，否则 `supportLabel="neutral"`（`neutral` 绝不作拦截依据）。
2. `scripts/shadow_nli_replay.py`（离线回放脚本，路线 B 只作脚本内函数 `route_b_baseline` 对照，不进 `campusqa_shared`）：
   - `--premise-mode full_chunk|sentence`：句级模式按 `。；！？
` 切句后逐句作 premise，并将子句下标映射回原证据序号；`--dry-run` 或 `client=None` 时不发 NLI 请求并标 `nliSkipped=true`、`nliSkippedCount=upstreamOkCount`。
   - 上游 `upstreamOk=False` 或 `upstreamReason != "ok"` 的样本只计 `upstreamBlockedCount`，不进 NLI 调用与增量召回/误伤统计。NLI 异常/超时 skip 在增量召回分母中保守按未拦（FN）处理，不从分母剔除抬分。
   - 输出同时给出 `falsePositiveRate` 与 **Wilson 95% CI**（`falsePositiveWilson95.low/high`，未连续性校正标准 Wilson 公式）：精确数值上 `1/100` 的 Wilson 95% 上界为 **5.45%**（原备忘“约 4.5%”为连续性校正/近似值，未校正精确值更高）、`0/300` 上界 **1.27%**、`0/400` 上界 **0.95%**（要证明 95% Wilson 上界 `<1%` 且 0 FP 至少需约 **385** 对正常对照样本）。样本不足时如实披露宽 CI，不宣称已证误伤 ≤1%。

### 三、明确未做（红线）
- 未改 `ask_service.py`、`verify.py`、`config.py` / 七键 `configSnapshot`（D-14）、`pyproject.toml` / `uv.lock`、任何 CSV、任何迁移、84 接口定义；未接 `torch/transformers`；未往模型机 `129.204.148.252` 部署任何服务或开端口；未触碰 G5-A 80 封存盲题/金标/runs。
