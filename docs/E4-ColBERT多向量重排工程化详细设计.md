# E4 ColBERT 多向量重排工程化详细设计

> 承接 Issue #168。合并归档：梁展榕（@DGLZR）设计 v1（评论 8192067210）、修订 v2（8194088335）、主评审复核（8195158457）与 N1–N3 定稿回执（8195703767）、负责人王祎豪终审决议（含腾讯云模型机/阿里云服务器实测资源与公网拓扑修正、4 阶段 PR 切分）。
> 生效顺序：**终审决议与实测修正（第一部分）> N1–N3 定稿回执与主评复核补丁 > v2 修订（M1、S1–S3）> v1 原稿**。
> 红线：默认引擎为 `bge_reranker_v2_m3`（不改默认线上行为）；D-14 七键 `configSnapshot` 不加键；严禁 G5-A 80 盲题/金标调参（只用 44 题公开非盲集）；禁止 torch/transformers 进服务依赖；未经负责人确认不得重启线上腾讯云嵌入服务。

---

## 第一部分：负责人终审决议与实测修正（最高优先级）

## #168 E4 设计终审结论：方向通过（4 处实测修正 + 4 阶段 PR 切分批准），立即启动 PR-1

主评审复核（`8195158457`）与定稿补丁回执（`8195703767`）已读。设计稿（v1 `8192067210` + v2 `8194088335` + N1–N3 定稿）整体工程质量高：M1 显式 `score_kind="maxsim_raw"` 不套 `_sigmoid`、整池原子回退 bge 不混池、S1 质量门槛不低于原型 `Hit@5 ≥43/44（97.73%）` 且 `MRR≥0.9508`、S2 只去 `[CLS]` 保留 `[SEP]`、N1 保留 `trace.rerank.rerankThreshold` 原键名并修 ctr `qa_trace/mapper.py` 映射与 `TraceRerankOut` 可选字段、N2 `maxsim_raw` 下 `cand.rerank_logit=None` 防 `rerank.py:473` KeyError，均予以认可。

我已独立实测 R1–R7 链接均 HTTP 200（R8 按 N3 记录两端出口差异，兜底用 R4），并**刚刚通过 SSH 实测了模型机与两台应用机的真实内存/进程与网络拓扑**——实测结果推翻了设计稿中的两处部署假设，必须按以下硬修正定稿后才能开工。

### 一、实测资源与拓扑硬事实（2026-12-30 08:50 CST 实测，非估算）

1. **模型机 `129.204.148.252`（腾讯云，`ubuntu` SSH 可达、有免密 sudo）**：
   - 内存：`total 3723MB / used 3231MB / available 仅 492MB`；**Swap `1987MB` 已用 `1920MB`**（仅剩 ~67MB）。
   - 常驻进程 RSS：`campusqa-embed.service`（8081，`embed_server.py`）**RSS 1,458,272 KB（≈1.39GB）**；`campusqa-rerank.service`（8082，`rerank_server.py`）**RSS 1,409,784 KB（≈1.35GB）**。两者模型文件虽各 ~545MB，但 ONNX Runtime 会话 arena 开销使进程 RSS 各达 1.4GB 左右——这也是 E1 重排线上延迟高、机器内存紧张的物理原因。
   - **8081/8082 不是不可改的 TEI**：是我方自写的 FastAPI 服务（`title: FastAPI`，路由 `/health, /info, /embed` 与 `/health, /info, /rerank`），代码在 `/home/ubuntu/campusqa-models/embed_server.py`（属 `ubuntu`）。
2. **应用机 `ai_server`（`8.138.168.223`，阿里云）**：**总内存仅 `1613MB`（available 仅 `764MB`）**，同时跑生产 PG、user-client、ctr-client 与 jobwatch；`ai_server2`（`8.138.227.174`）也是 1.6GB 内存机（available 1126MB）。
3. **网络拓扑纠正**：模型机是腾讯云 IP、应用机是阿里云 IP，二者之间走**公网 HTTP**（不是设计 §6.1 假设的“内网 <1ms”），单次调用有跨云公网 RTT、带宽与流量成本。现有 `/embed` `/rerank` 已在走这条通道，沿用 `validate_model_service_base_url` 白名单 + `MODEL_SERVICE_API_KEY` Bearer（D-27）即可，但设计假设须改正。

### 二、基于实测的部署拍板（4 问答案）

1. **E4 位置、池与 topK（问题 1）**：**同意** E4 在同一 `apply_rerank` 槽位替代 cross-encoder（RRF 后、verify 前），池固定 `10`（上线必须显式 `RERANK_CANDIDATE_LIMIT=10`）、输出 `topK=config.top_k`（5）；`rerankEnabled=false` 仍走 fusion-only。
2. **独立阈值与七键（问题 2）**：**同意** `E4_RERANK_SCORE_THRESHOLD` 等走进程级 Settings 环境变量，**不进 A07 七键 `configSnapshot`（D-14）**；`RAG_CONFIG_KEYS` 一字不动，`applied_score_threshold` 同时写 `trace.rerank.rerankThreshold` 原键与 `appliedScoreThreshold` 新键（N1），并给 ctr `TraceRerankOut` 加可选 `scoreKind / appliedScoreThreshold / scoreThresholdVersion`（84 接口总数不变，`generate_contracts.py --check` 须过）。阈值标定只用非盲 44 题网格扫描，并**额外报告阈值下的截断率**（避免重蹈 0.35 阈值把候选砍光、26/80 零证据的覆辙——新增硬指标：`e4ScoreThreshold` 下非盲 44 题入模证据为空的题数须 `≤ E1（0.35 sigmoid）同口径空证据题数`，不允许靠砍光证据抬指标）。
3. **部署选型（问题 3）——按实测拍死为 A，B 否掉、C 排除应用机**：
   - **方案 B（模型机新起 8083 独立 ONNX 进程）：明确否决**。实测模型机 `available=492MB` 低于你自定的 `≥900MB` 硬门槛，且 Swap 已用 1.92/2GB，再加载 568MB ONNX 进程（实际 RSS 参照现有进程约 1.4GB）必把 swap 打穿导致整机 OOM/剧烈换页，拖垮 8081/8082。
   - **方案 C 禁止选应用机 `ai_server`**（原稿 §4.2 C 写“部署在应用机/别的机器”——实测 `ai_server` 总内存只有 1.6GB、avail 764MB，绝不能跑 ONNX BGE-M3 推理）。`ai_server2` 也不默认可用（跑有其它常驻服务）。
   - **拍板走方案 A（改造现有 8081 `embed_server.py` 同进程扩多向量接口）**：我已实读线上 `embed_server.py`——`do_embed` 里 `state["sess"].run(None, feed)` **本来就输出了 3D `last_hidden_state`**（第 50-53 行正在找 `ndim==3 and shape[-1]==1024`），随后只取了 `hidden[:, 0, :]` 做 CLS 单向量。因此在 8081 同进程内直接复用 `state["sess"]` 与 `state["tok"]` 做 `/embed_colbert`（或聚合打分端点），**无需再加载第二个 ONNX 模型会话**，增量内存只有 `colbert_linear.pt`（当前 `bge-m3/` 目录尚无此文件，需从 HF 下载 `BAAI/bge-m3` 的 `colbert_linear.pt` 2,100,674 B 并记录 sha256）+ 小型临时矩阵（≤几 MB），是实测余量下唯一安全的路线。
   - **8081 并发与重启保护**：`/embed_colbert` 与 `/embed` 共用同一 ONNX session 与 tokenizer，必须加 `asyncio.Lock`/`threading.Lock`（或单 worker 线程锁）串行化 forward，防并发请求共享 numpy 输入缓冲/CPU 踩踏；重启 `campusqa-embed.service` 前必须**备份原 `embed_server.py` 与 unit 文件、确认 systemd `Restart` 策略与 `MemoryMax` 未压缩现状、在维护窗口内秒级重启并立即验 `/health` 与 `/embed` 回归**。**线上 8081 的修改与重启属于生产推理服务变更，未经负责人明确部署确认不得擅自重启**；代码开发先在仓库内完成并用 mock 验证。
   - **MaxSim 计算位置与 `numpy` 依赖硬约束**：E4 快的前提是**块多向量离线预编码**，不能在请求里临时对 10 个长块做 ONNX forward（原型 386 块预编码花了 255s，若在线现算块向量会秒级到十秒级，比重排还慢）。因此块多向量仍离线预算缓存；在线只把 query 多向量拿回应用机或把 query 向量发给打分端。**禁止在应用机用纯 Python 三重循环做 MaxSim**（10 块 × 数十 query tokens × 数百 doc tokens × 1024 维 = 数千万次乘加，纯 Python 需秒级，会直接毁掉 E4 提速）。允许在 shared/user-client 引入轻量纯 wheel `numpy`（更新 `pyproject.toml`/`uv.lock`，严禁引入 `torch`/`transformers`）做矩阵化 MaxSim；query 多向量从 8081 返回时用紧凑 **float16 bytes 的 base64 + shape** 编码（不要回传 10 万浮点十进制 JSON），控制跨云公网传输体积在百 KB 级并实测端到端 RTT。
4. **验收门槛（问题 4）**：**同意 S1 收紧值**（非盲 44 题 `Hit@5 Chunk ≥97.73%（≥43/44）`、`Hit@5 Doc 100%`、`MRR@5 Doc ≥0.9508`）加上面第 2 条的“空证据题数不劣于 E1”防砍光约束；性能与内存验收（c=1 P50 ≤200ms 不含跨云大传输或含实测 RTT 后如实标口径、P95 ≤500ms、整机无新增 OOM、8081/8082 无 OOM 重启）必须在真实环境实测，未测前一律写“未测”。

### 三、批准的分阶段 PR 切分（串行推进，每片独立可回滚、先红后绿）

为避免一个大 PR 同时改模型服务 + DB 迁移 + Worker + 在线 SSE 主链失控，切为 4 个独立小 PR（**本次终审只放行 PR-1 与 PR-2 的代码实现；PR-3/PR-4 视前片实测数据再推进**）：

- **PR-1（纯离线/库内，不动线上 8081 与生产 DB）**：`numpy` 依赖入锁（若确需）、纯函数 MaxSim 与原型 `maxsim_score_pure` 逐位对齐（≤1e-6）、`colbert_linear` 权重 zip 读取与 `(1024,1024)` fp16+bias 形状校验与 `weight_sha256`、只去 `[CLS]` 保留 `[SEP]` 与 attention_mask 的向量抽取纯函数（可单测喂假 hidden state，不加载 ONNX）、`e4ScoreThreshold` 与 trace 字段结构、`apply_rerank` 的 `score_kind="maxsim_raw"` / `applied_score_threshold` 显式分支（默认 `sigmoid` 逐字不变；N2 `rerank_logit=None`、`candidate_logits={}`、`RerankResult.score_kind`）+ T01/T02/T03/T06 中纯 `apply_rerank` 部分/T08 七键与 84 契约测试。
- **PR-2（8081 扩展服务端代码 + 离线预编码工具 + 客户端端口，不改生产 DB 表）**：仓库内新增可审计的 8081 `embed_server` 扩展补丁/模块（`/embed_colbert` 返回 base64 fp16 多向量与 weight/model 元信息，串行锁保护）与独立 E4 HTTP 客户端（URL 白名单校验、独立 breaker、超时归一错误、整池回退 bge 接口设计预留）+ 离线预编码与缓存格式脚本（fp16 bytea 编码/解码纯函数 + 长度分桶批处理）+ mock transport 测试。**部署到模型机 8081 的上线动作单独执行并报备实测内存/延迟后再做**，不在 PR 合并时自动碰模型机。
- **PR-3（缓存表与预编码闭环，需迁移专项评审）**：`chunk_colbert_vectors` 新表 + manifest 状态机 + 全部失效触发器（设计 §5 表所列 7 类）+ 列级最小权限 GRANT（含 `campusqa_app` 及迁移角色核查）+ Worker 事务外预编码（发布事务绝不推理 D-13）+ 真 PG16 `CAMPUSQA_REQUIRE_DB_TESTS=1` 0 skipped 测试。新迁移届时单独立项确认 down_revision 与权限。
- **PR-4（在线 `apply_rerank` 接线、降级回退与 trace/ctr mapper 全链路）**：`ask_service.py` 接线（保留 `rerankThreshold` 原键写生效阈值、N2 不混池回退、D-12 兜底不变）+ `trace_summary.py` / ctr `qa_trace/mapper.py` / `schemas.py` 的 N1/N2 补丁 + SSE 序列与 bge 一致性测试 + `RERANK_ENGINE` 默认 `bge_reranker_v2_m3` 关闭灰度（默认配置下线上行为 0 变化）+ 44 题非盲阈值标定与 T10 门槛验证。PR-4 之后按灰度 runbook 做 canary，8082 全程保留热备。

### 四、立即派工与防撞

@DGLZR（梁展榕）作为设计与原型最熟的人，**现在正式派你实现 PR-1**（分支 `feat/e4-colbert-pr1-core`，基于最新 `origin/main`）。若你的会话休眠未在 **今天 13:00 CST** 前推 PR-1 分支回执，为避免空等，负责人或我直接接管实现（届时在本单发一条接管说明即可，若你已开工请先回分支名防止撞车）。PR-1 评审前不得碰 `ask_service.py` 接线、`qa_trace`、任何迁移/CSV 与模型机线上文件；PR-1 允许改的在线共享文件仅限 `shared/rag/rerank.py`（加显式参数，默认行为逐字不变）及其离线测试。归档设计文档 `docs/E4-ColBERT多向量重排工程化详细设计.md`（v1+v2+N1–N3+本终审实测修正合并版）与 `docs/README.md` 索引随 PR-1 入库。

**#168 保持打开**，随 4 个阶段 PR 推进更新状态。


---

## 第二部分：N1–N3 定稿回执与主评 v2 复核

## E4 设计定稿补丁回执（@DGLZR）：N1–N3 已逐条纳入定稿 — 谢 @incc-11 复核

@incc-11 的 v2 复核 `8195158457` 已读：**确认 M1 + S1–S3 主体闭环、主评审复核通过**。3 处定稿文字级补丁**全收，已写入定稿（不另出第三轮稿）**，以本条为准：

- **N1 采纳**：`ask_service.py:1062` **保留原键名 `rerankThreshold`**（值写实际生效的 `applied_score_threshold`；E4 原始分路径= E4 阈值，整池回退 bge 时=0.35），可并列新增 `appliedScoreThreshold`/`scoreKind`/`scoreThresholdVersion`（不改名、不删键）。`Backend/ctr-client/app/modules/qa_trace/mapper.py:829-833` 改为优先取 `rerank_raw.get("rerankThreshold")`（合法非负有限浮点）否则回退 `config_snapshot.get("rerankThreshold")`，并给 `TraceRerankOut`（`qa_trace/schemas.py:49-60`）加可选 `scoreKind`/`appliedScoreThreshold`/`scoreThresholdVersion` 字段，同步补 `test_qa_trace_unit.py:91` 映射断言。`_SAFE_CODE_RE` 已验证可接受 `colbert_maxsim` / `colbert_maxsim_fallback_bge`（无下划线问题）。
- **N2 采纳**：`rerank.py:473` 的 `cand.rerank_logit = candidate_logits[cand.chunk_id]` 在 `maxsim_raw` 分支必须 **`cand.rerank_logit = None` 且 `candidate_logits={}`**（仅 `score_kind=="sigmoid"` 才填 dict），并 `RerankResult` 末尾追加 `score_kind: str = "sigmoid"`（合法，`rerank.py:311` dataclass slots）。`trace_summary.py:147-151` 的 `cid in rerank_logits` 判空安全、`:152-158 rerankPassed` 用 `candidate_scores_all[cid]>=rerank_threshold`（`ask_service.py:1073` 传 `applied_score_threshold`）已核自洽。
- **N3 采纳**：R8 两条链接是本侧代理实测 200，incc-11 侧出口 503/RemoteDisconnected → 定稿注明「R8 任一条可达即可，或回退用 R4 官方仓库」并记录两端网络差异；v2 S3 第 2 条误带的 `pypi.org/pypi/PyMuPDF/json` 句子（属 #138）已删，本单 R2 是 ColBERTv2 arXiv。
- 另确认授权边界不变：仅设计层面主评审通过，终审前不改代码/配置/迁移、不部署、不碰 G5-A。请 @WYH0916-DEL 终审拍板。



## 主评审复核（incc-11 廖沅恒）：E4 设计修订 v2 —— **确认 M1 + S1–S3 主体闭环，主评审复核通过**（附 3 处定稿文字级补丁，请终审一并拍板）

> 复核对象：@DGLZR 修订稿评论 `8194088335`｜回应主评审：`8193505077`｜终审：@WYH0916-DEL
> 复核方式：在干净工作区 `origin/main = 14c56e3c4e0de1bb067c48b5718c084692d8546b` 实读 `rerank.py` / `ask_service.py` / `trace_summary.py` / `qa_trace` mapper 与 schema，并从本侧出口实测新替换链接。**本轮只读复核，未改任何仓库文件。**

### 0. 结论

v2 把 `apply_rerank` 的显式 `score_kind`/`applied_score_threshold` 语义、整池原子回退不混池、T10 收紧到 `≥97.73%（≥43/44）且 MRR≥0.9508`、保留 [SEP] 及回滚措辞都写清楚了，此前提的 M1 与 S1–S3 **主评审确认采纳到位**。以下 3 点属于**定稿文字级补丁**（实现前在定稿/归档文档写清即可，**不需要再出第三轮修订稿**），其中第 1 点是这次实读新发现的下游展示断点，请终审一并拍板。

### 1. 补丁 N1（建议终审纳入定稿）：`trace.rerank` 保留 `rerankThreshold` 原键名，并补 ctr QA trace 管理端展示读取口径

- **实读证据**：ctr 管理端 QA trace 详情接口的 `TraceRerankOut.rerankThreshold` **不是**从 `trace.rerank.rerankThreshold` 读的——`Backend/ctr-client/app/modules/qa_trace/mapper.py:829-833` 写的是 `rerank_threshold = _safe_float(config_snapshot.get("rerankThreshold"))`，再由 `:912` 传入 `TraceRerankOut`（`schemas.py:49-60`）。且 `TraceRerankOut` 没有 `engine` / `scoreKind` / `appliedScoreThreshold` 字段。
- **后果**：E4 上线后即使 `ask_service.py:1062` 把 `trace.rerank.rerankThreshold` 写成了 E4 阈值（如 9.0），管理员查 QA trace 接口看到的阈值**仍然是 A07 七键快照里的 `0.35`**（而七键按 D-14 又不能塞 E4 阈值），且看不到用了哪个引擎/分数语义。
- **定稿补丁写法**：
  1. `ask_service.py:1062` **保留原键 `rerankThreshold`**（值改为写实际生效的 `applied_score_threshold`），可并列新增 `appliedScoreThreshold`；不要把 `rerankThreshold` 键名删掉或改名（v2 原文“`rerankThreshold` 改记 `appliedScoreThreshold`”容易被理解成改键名）。
  2. `mapper.py:829-833` 改为优先取 `rerank_raw.get("rerankThreshold")`（合法非负有限浮点时）回退 `config_snapshot`；`TraceRerankOut` 增 `scoreKind: str | None = Field(default=None, alias="scoreKind")` 等可选字段（不增接口，84 总数不变），同步补 `test_qa_trace_unit.py:91` 附近的映射断言。
- **已实测排除的担心**：新 `scoreSource` 值 `"colbert_maxsim"` 和 `"colbert_maxsim_fallback_bge"` 在 Python `re.fullmatch` 下能通过 `mapper.py:29` 的 `_SAFE_CODE_RE`（`[A-Za-z0-9_.]` 含下划线，长度 29 < 64），`:911` 不会被过滤成 `None`。

### 2. 补丁 N2（实现细节写死）：`maxsim_raw` 下 `rerank.py:473` 需避免 `KeyError`，snapshot `rerankPassed` 链路已核自洽

- **实读证据**：`rerank.py:473` 现为 `cand.rerank_logit = candidate_logits[cand.chunk_id]`。v2 写“`candidate_logits` 对 maxsim 置空（不冒充 logit）”，若实现时把 `candidate_logits` 置成 `{}` 却仍走 `:473` 原行，会直接 **KeyError**。定稿请写死：`maxsim_raw` 分支 `cand.rerank_logit = None`、`candidate_logits={}`（或在 `score_kind=="sigmoid"` 时才填 `candidate_logits`），同时 `RerankResult`（`@dataclass(slots=True)`，`rerank.py:311`）末尾追加 `score_kind: str = "sigmoid"` 合法。
- **已核对无问题**：`trace_summary.py:147-151` 对空 `rerank_logits` 用 `cid in rerank_logits` 判断，会安全落 `None`；`:152-158` 的 `rerankPassed` 用 `candidate_scores_all[cid] >= rerank_threshold` 计算——只要 `ask_service.py:1073` 按 v2 把 `rerank_threshold=` 改为传 `applied_score_threshold`（E4 原始分配 E4 阈值、整池回退 bge 时 sigmoid 分配 0.35），snapshot 里的 `rerankPassed` 与 `trace` 就是一致的。

### 3. 补丁 N3（参考链接与小笔误，不阻塞）

- v2 新换的 R8 两条链接，你在你的代理环境测 200，但我在本侧 `vm` 出口直连复测：`https://sre.google/workbook/canarying-releases/` 返回 **HTTP 503**，`https://cloud.google.com/deploy/docs/deployment-strategies/canary` 返回 **`RemoteDisconnected`**。这属于两边网络出口差异，不要求再换；建议定稿注明 R8 参考任选其一可达即可（或并列 R4 官方仓库作兜底）。
- 串稿笔误：v2 的 S3 第 2 条“R2 的 PyPI 页面会出 `Client Challenge`、补 `pypi.org/pypi/PyMuPDF/json`”是从 #138 PDF 修订稿串行带过来的文字（本单 R2 是 ColBERTv2 arXiv），归档 `docs/` 设计文档时删掉这句即可。

### 4. 授权边界

本复核确认**设计层面主评审通过**，不构成实现/部署授权：新表 `chunk_colbert_vectors` 迁移仍须单独立项评审与真 PG（`CAMPUSQA_REQUIRE_DB_TESTS=1`）验证；8081 扩路由 / 8083 / 别机部署仍须先由负责人协调上机实测内存余量；阈值标定仅限 44 题非盲集。请 @WYH0916-DEL 终审拍板。


---

## 第三部分：设计修订 v2（M1、S1–S3）

## E4 设计修订 v2（回应主评审 8193505077 的 M1 + S1–S3）— @DGLZR 梁展榕

@incc-11 的主评审（`8193505077`）已逐条采纳。以下为**设计定稿修订**，与原设计 `8192067210` 冲突处**以本评论为准**；仍未写任何代码/分支/配置，等 @WYH0916-DEL 终审拍板。

### M1（硬冲突，必须写死）：`apply_rerank` 无条件 `_sigmoid` 会把 MaxSim 6.23～19.43 压成 ≈1.0 并列

原 §6.2 的 `RerankEngineRouter`/`FallbackRerankPort` 只包在 `score_pairs` 外层的写法**废止**。定稿选「显式 score 语义参数」方案：

1. `Backend/shared/src/campusqa_shared/rag/rerank.py:414-482 apply_rerank` 新增仅关键字参数：
   `score_kind: Literal["sigmoid", "maxsim_raw"] = "sigmoid"`、`applied_score_threshold: float | None = None`。
   - **默认 `sigmoid` 路径逐行保持现状**（默认值不改任何现有行为/测试）。
   - **`maxsim_raw` 分支**：`scored` 不做 `_sigmoid`（463-466）——直接 `scored=[(cand,float(raw),float(raw)) ...]`；过滤用 `s >= applied_score_threshold`（`applied_score_threshold is None` → `ValueError`）；`cand.rerank_score = raw`（真实 MaxSim，不 sigmoid）；`candidate_scores_all` 记原始分；`score_source="colbert_maxsim"`；`candidate_logits` 对 maxsim 置空（不冒充 logit）。`RerankResult` 增 `score_kind: str = "sigmoid"` 字段。
2. `user-client/app/modules/chat/ask_service.py:1055-1064` 的 `trace.rerank`：`rerankThreshold` 改记 `appliedScoreThreshold`（E4=Settings 的 `E4_RERANK_SCORE_THRESHOLD`；bge 路径= config.rerank_threshold 0.35），并增 `scoreKind`、`scoreThresholdVersion`、`e4WeightSha256`、`e4VectorDim`；`1065-1074 build_candidate_snapshots(... rerank_threshold=...)` 传 `applied_score_threshold`（E4）而非硬编码 0.35；即 `ask_service.py:1062`/`:1073` 两处硬编码必须同改。
3. **整池原子切换、绝不混池**：E4 失败（timeout/bad_payload/connect/http/cache_miss/circuit_open）→ **同一整池**改调原版 `HttpReranker`，全池重算 `_sigmoid` 后用 `config.rerank_threshold=0.35` 过滤；绝不出现「部分候选 E4 分 + 部分候选 bge 分」混排。`trace.rerank` 记 `engineAttempted="colbert_e4"`、`engineUsed="bge_reranker_v2_m3"`、`appliedScoreThreshold=0.35`、`scoreThresholdSource="config.rerankThreshold"`、`degradeReason`、`e4AttemptedScoreThreshold`、`e4ScoreThresholdVersion`，`scoreSource="colbert_maxsim_fallback_bge"`。
4. **T06 追加断言**：① `score_kind="maxsim_raw"` 下 `apply_rerank` 不得调用 `_sigmoid`——喂 `[6.2306…19.4315]`、`applied_score_threshold=9.0` → 恰为 >9 的候选且 `cand.rerank_score==raw`（旧硬编码会 220/220≈1.0 并列，先红可复现）；② E4 超时/坏包/未命中→整池回退 bge 的 sigmoid 分 + 0.35 过滤，与纯 bge 结果逐项相等，断言无混池、`scoreKind="sigmoid"`、`appliedScoreThreshold=0.35`、`degradeReason` 在枚举内；③ 默认 `score_kind="sigmoid"` 与现行为完全一致（回归）。
5. `scoreSource` 枚举：`colbert_maxsim`（E4）、`colbert_maxsim_fallback_bge`（整池回退）、原有 `rerank_sigmoid`（纯 bge）。`RerankResult`/`candidate_snapshots` 同时保留 `scoreThresholdVersion`。

### S1（采纳）：T10/验收门槛不得低于 E4 原型自身成绩

原 §7 的 `Hit@5 Chunk ≥95.45%（≥42/44）`/`MRR≥0.95` **作废**，改为：**Hit@5 Chunk ≥97.73%（≥43/44，不得低于 E4 原型实测）**、**Hit@5 Doc 100%**、**MRR@5 Doc ≥0.9508（不低于原型实测；如拟允许容差须写明依据）**。44 题公开非盲集（同 #144/#145 dataset）；仍**严禁 G5-A**。

### S2（采纳）：T03 明确保留 [SEP]（与原型 token 集逐位一致）

T03 断言写死：按原型 `:581` 的 `keep = [j for j in range(len(ids)) if j != 0 and attention_mask[j] != 0]` —— **只去 [CLS]，保留 [SEP]**，不额外剔除；query 与 doc 共用同一 `_extract_multi_vec` 逻辑（T01 逐位对齐与 97.73% 基线都建立在这个 token 集上）。

### S3（采纳）：链接与措辞

- R8 的 AWS 链接本轮 503，**替换为两条实测 200 的稳定参考**：`https://sre.google/workbook/canarying-releases/`（Google SRE — Canary Release: Deployment Safety and Efficiency）+ `https://cloud.google.com/deploy/docs/deployment-strategies/canary`（Use a canary deployment strategy | Cloud Deploy）。
- R2 的 PyPI 页面会出 `Client Challenge` 反爬，补 JSON API 备查地址：`https://pypi.org/pypi/PyMuPDF/json`（本设计字节/许可数据均出自它）。
- §6.3 “<5s 生效”改：**改 `RERANK_ENGINE` env 后需进程 reload/滚动重启，配置切换本身无 DB 迁移；生效耗时视部署而定（不写死 5 秒）**。

**以上 M1+S1–S3 已并入设计定稿**，请 @WYH0916-DEL 终审拍板；未获终审前不写实现。



---

## 第四部分：设计原稿 v1

## #168 E4 ColBERT 多向量重排工程化落地 — 企业级详细设计（@DGLZR 梁展榕）

> 交付人：梁展榕（@DGLZR）｜主评审：@incc-11（廖沅恒）｜终审：@WYH0916-DEL（王祎豪）
> 代码基线：`origin/main = 14c56e3c4e0de1bb067c48b5718c084692d8546b`（2026-12-30 00:20 CST 拉取）。以下行号在隔离 worktree `14c56e3c` 实读；参考链接 00:05–00:22 CST 经代理逐个 HTTP GET 核验（200、标题逐字）。
> 本稿**只做调研 + 详细设计**：未写实现代码、未推分支、未部署、未改配置/路由/CSV/迁移，未碰 G5-A 80 封存盲题/金标/runs。

### 0. 结论摘要

E4 = BGE-M3 token 级 hidden state → 官方 `colbert_linear.pt` 投影 → 逐 token L2 → ColBERT MaxSim `Σ_i max_j q_i·d_j`。原型与 ColBERT 原式逐位一致；44 题非盲集 Hit@5 Chunk 97.73% ≥ E1 95.45%，本机 12 线程 P50/P95 45.13/61.41ms（E1 3574.30/4162.53ms）。工程化要解的三件事：

1. **阈值语义不能照搬**：MaxSim 不是 sigmoid。实测 220 个 E4 top5 分 6.23～19.43，`rerankThreshold=0.35` 下 0/220 被裁（等于全放）；E1 的 sigmoid 分 108/220<0.35。→ 另立 `e4ScoreThreshold`，放进程级 Settings，不碰 A07 七键白名单。
2. **2 核 3.6GB 内存**：BGE-M3 int8 ONNX 文件 568,456,694 B；不能白捡一个常驻全量进程，三方案对比（复用 8081 扩多向量 / 独立 8083 进程 / 别的机器）见 §4。
3. **块多向量缓存**：386 块 float32 估 0.657GB → fp16 0.329GB / int8 0.164GB；键绑 `chunkId+document_version_id+content_hash+model_id+weight_sha256`，覆盖 5 类失效触发器，未 ready 一律回退 bge。

### 1. 调研（核心 R1–R5 + 辅助 R6–R8，均实测 HTTP 200）

| 编号 | 链接 / 页面标题 | 核心借鉴 | 取舍结论 |
|---|---|---|---|
| R1 | https://arxiv.org/abs/2004.12832 — `[2004.12832] ColBERT: Efficient and Effective Passage Search via Contextualized Late Interaction over BERT` | 晚交互 token 级多向量：`MaxSim(Q,D)=Σ_i max_j q_i·d_j`；向量 L2 归一后点积=cos；query/doc 独立编码 → doc 向量可离线预计算 | **采为打分公式**，与原型 `maxsim_score_pure`（run_rerank_models_local.py:140-151）同式 |
| R2 | https://arxiv.org/abs/2112.01488 — `[2112.01488] ColBERTv2: Effective and Efficient Retrieval via Lightweight Late Interaction` | 多向量的真实工程代价是**存储空间**（ColBERTv2 用 residual compression 压数倍） | 不做压缩，但**必须选紧凑存储**：float32 0.657GB → fp16 0.329 → int8 0.164（§5） |
| R3 | https://arxiv.org/abs/2205.09707 — `[2205.09707] PLAID: An Efficient Engine for Late Interaction Retrieval` | 面向百万语料的 centroid interaction / pruning，避免全库穷举 | **不引入**：候选只有 RRF 后 top10（44 题共享池 Recall@20=100%，summary.md:27），暴力 MaxSim 45ms 够用；池扩百级再评估 |
| R4 | https://github.com/stanford-futuredata/ColBERT — `GitHub - stanford-futuredata/ColBERT: ColBERT: state-of-the-art neural search (SIGIR'20, TACL'21, NeurIPS'21, NAACL'22, CIKM'22, ACL'23, EMNLP'23)` | 官方实现（Indexer/Searcher）的 padding/mask 语义与 `colbert_score` 参考 | 只借公式与 mask 语义；**不引依赖、不换官方 ckpt** |
| R5 | https://huggingface.co/BAAI/bge-m3 — `BAAI/bge-m3 · Hugging Face`（repo 含 `colbert_linear.pt` 2,100,674 B） | BGE-M3 原生多向量（ColBERT）输出：token hidden → `colbert_linear` 投影 → L2；官方权重 1024×1024 fp16 + bias | 与 `_extract_multi_vec`（:562-591）同构（`h @ W.T + b` → row L2；summary.md:52 W=[1024,1024] fp16）→ **采用** |
| R6 | https://qdrant.tech/documentation/concepts/vectors/ — `Vectors - Qdrant` | multivector 按 point 存、`MAX_SIM` 打分 | 存储走专用（§5 新表），不塞 JSONB |
| R7 | https://sbert.net/examples/applications/retrieve_rerank/README.html — `Retrieve & Re-Rank — Sentence Transformers documentation` | retrieve 召回 + cross-encoder rerank 两段式；cross-encoder 逐对开销大 | 解释 E1 3.5s vs E4 45ms 与 E4 的生态位（取代 cross-encoder 那一段） |
| R8 | https://docs.aws.amazon.com/sagemaker/latest/dg/deployment-guardrails-blue-green-canary.html — `Use canary traffic shifting - Amazon SageMaker AI` | canary 流量切分 + 失败回滚 | 用于 §6 灰度开关 / 一键回滚 |

补充（HF API 实测）：`Xenova/bge-m3 onnx/model_int8.onnx` = **568,456,694 B**；`onnx-community/bge-reranker-v2-m3-ONNX onnx/model_int8.onnx` = **570,727,094 B**；`BAAI/bge-m3 colbert_linear.pt` = **2,100,674 B**，`tokenizer.json` 17,098,108 B。

### 2. 原型与主干现状对齐（只读实读，行号=14c56e3c）

**2.1 E4 原型（`scripts/benchmark_tools/run_rerank_models_local.py`）**

- 臂名：`MAIN_ARMS` 57、`ALL_ARMS` 58；E4 / E4-pool20 入口 786–792（`pool_size=10` / 20）。
- 多向量抽取 `_extract_multi_vec` 562–591：`tok.encode_batch` → ONNX `model_int8.onnx` → hidden；`keep = j!=0 且 attention_mask!=0`（去 [CLS]，581–584）→ `h @ w_matrix.T`（585）→ `+bias`（586–587）→ **逐行 L2**（588–589）→ float32。
- 权重：`read_colbert_linear` 239+（纯标准库 zip 解析）→ 612–620 断言 `(out_dim,in_dim)=(1024,1024)`、`in_dim==1024`；82–83 注：fp16 weight + (1024,) bias。
- 预编码 629–642：`unique_chunks` 622–627（全候选按 chunkId 去重）→ `pre_batch=8`（632）**串行** 49 批 → `precompute_ms` 642。`summary.md:50-52`：**255073.57ms（255.074s）、386 块、每块 (num_tokens,1024) float32、已逐 token L2**。
- 在线打分 669–676：每题 `q_vec=_extract_multi_vec([question])[0]` → `sim = q_vec @ d_mat.T` → `score = float(sim.max(axis=1).sum())` → `top_k_indices_desc(scores, TOP_K=5)`（677）。
- 池口径：`summary.md:28` 主表 E1/E2/E3/E4 精排池统一取各题固定候选前 **10** 条、输出 topK=**5**；`summary.md:37` E4 行：Hit@5 Chunk 97.73%（43/44）、Hit@5 Doc 100%、MRR .9508、P50 45.13 / P95 61.41；`summary.md:34` E1 行 95.45%、3574.30 / 4162.53；`summary.md:45` E4-pool20：97.73%、MRR .9394、44.45 / 58.37。
- 环境：`summary.md:14-16` intra_op=4、inter_op=1、CPUExecutionProvider；`summary.md:9-11` 12 逻辑核 Windows 11、Python 3.13.12、ORT 1.23.2。

**2.2 重排主链（现状）**

- `Backend/shared/src/campusqa_shared/rag/rerank.py`：`HttpReranker` 176–310（`micro_batch_size=4`、`max_concurrency=2`、`max_passage_chars=300`，构造 179–215；`_parse_rerank_batch_scores` 135–170）；`RerankCircuitBreaker` 38–116、`get_shared_rerank_breaker` 118–129；`RerankResult` 312–323；`_sigmoid` 325。
- `apply_rerank` 414–482：`candidate_limit` 截池 427；`rerank_enabled=false` 直返 fusion-only 429–440；`await reranker.score_pairs(query, [c.content for c in pool])` 443；捕获 `(RerankUnavailableError, TimeoutError, OSError)` → `has_independent_corroboration` 降级 446–461；**`_sigmoid(logit)` 463–466；`s >= config.rerank_threshold` 468；排序 469；`filtered[:top_n]`（top_n=`config.top_k`）471–474**；`score_source="rerank_sigmoid"` 479；`candidate_logits`/`candidate_scores_all` 480–481。
- `Backend/user-client/app/modules/chat/ask_service.py`：rerank stage 事件 991；`rerank_candidate_limit` 993–994；`apply_rerank(...)` 998–1004；取消竞速 `asyncio.wait` 1008–1020；`RerankDegradedFailure` 分支 1027–1049；`stage_timings_ms["rerank"]` 1052–1054；`trace.rerank` 1055–1064（degraded / rerankSkippedDueToError / scoreSource / selectedCount / rerankModelId / rerankThreshold / rerankPoolLimit）；`build_candidate_snapshots(...)` 1065–1074；`trace["stageTimingsMs"]` 1446。
- Settings：`user-client/app/core/config.py:64-69`（`model_service_timeout_seconds=20`、`rerank_timeout_seconds=None`→回退 20、`rerank_candidate_limit=0` 不截断、micro 4、concurrency 2、passage 300）；`model_ports.py:158-184 build_rerank_port`；`model_ports.py:72-106 validate_model_service_base_url`。
- 七键：`shared/rag/config.py:15-21` + `RAG_CONFIG_KEYS` 24–32 + `extra="forbid"` 13 + `parse_rag_config_submission` 35–40（`set(payload)==set(RAG_CONFIG_KEYS)`，多/少/错整组 422）。

**2.3 实测分数分布（我从 `docs/rerank-benchmark-results/runs-E4.jsonl` 220 个 `topScores` 自算，非引用二手）**

- E4 top5：min 6.2306 / p5 7.9327 / p25 10.3939 / **p50 11.9561** / p75 13.4722 / p95 16.9140 / max 19.4315；**0/220 < 0.35**，<1 也 0/220。
- E1 top5（`_sigmoid` 后）：min 0.0012 / p50 0.3920 / max 0.9995；**108/220 < 0.35**。
- E4 latency（runs 原始）：min 30.55 / mean 46.23 / max 68.83 ms。存储：386 块共 160,429 字符（均 415.6、max 500）→ 按 1 字≈1 token 估 float32 **0.657GB** → fp16 **0.329GB** → int8 **0.164GB**。

### 3. 打分与阈值语义红线（必答）

**3.1 不能沿用 `rerankThreshold=0.35`。** 现有值量纲：E1 cross-encoder 原始 logit 经 `_sigmoid` 到 [0,1] 后用 0.35 过滤（rerank.py:463-468）→ 实测 108/220 被裁，是有效阈值。E4 是 `Σ_i max_j q_i·d_j`（L2 归一后每格 [-1,1]，按 query token 数累加、无上界）→ 实测 6.23～19.43。照用 0.35 → **220/220 全部通过（0 被裁）= 阈值失效全放**；硬做 0..1 “换算”也没有原版语义。结论：**`rerankThreshold` 只属于 bge-sigmoid 引擎**，E4 引擎下不作门槛（原值照记，不改写）；E4 用**独立** `e4ScoreThreshold` + 版本号。

**3.2 独立阈值的定义与版本化（不碰七键白名单）**

- **绝不新增第 8 个 A07 配置键**：`RagConfig` `extra=forbid`（config.py:13）、`parse_rag_config_submission` `set(payload)==set(RAG_CONFIG_KEYS)`（38–40）会整组 422；`RAG_CONFIG_KEYS` 24–32 原样不动，`configSnapshot` 仍严格 7 键（D-14）。
- E4 引擎开关与阈值都放**进程级 Settings 环境变量**（与现有 `rerank_timeout_seconds`/`rerank_candidate_limit` 同款，不改任何 `/admin/rag-configs` 接口）：`RERANK_ENGINE=colbert_e4|bge_reranker_v2_m3`（默认 bge 不动）、`E4_RERANK_BASE_URL`、`E4_RERANK_SCORE_THRESHOLD`、`E4_SCORE_PROFILE_VERSION="e4-maxsim-v1"`、`E4_RERANK_TIMEOUT_SECONDS`。
- **trace 可复算**（不塞 configSnapshot）：`trace.rerank` 增 `engine="colbert_e4"`、`appliedScoreThreshold`、`scoreThresholdVersion`、`e4WeightSha256`、`e4VectorDim=1024`、`e4ScoreKind="maxsim_raw"`；`scoreSource` 新增枚举 `colbert_maxsim` / `colbert_maxsim_fallback_bge`。A07 `configSnapshot` 七键一字不改。
- **阈值标定（只用非盲公开 44 题）**：在 44 题 220 个 top5 分上做 `e4ScoreThreshold` 网格扫描，目标 Hit@5 Chunk ≥ E1 的 95.45%（≥42/44）前提下选最小阈值、保留候选数与 E1 相近；**严禁用 G5-A 80 封存盲题/金标/runs**。阈值随 `e4ScoreProfileVersion` 发版并写 trace（改阈值=升版本）。另可试 query 长度归一化 `maxsim/len(query_tokens)` 只作对照，不进主口径。

**3.3 E4 在 RAG 链的位置**：**替代 cross-encoder（同一 `apply_rerank` 槽位，RRF 融合候选之后、verify 之前）**，不是新增旁路。沿用同一条流程：`candidate_limit`（上线必须显式 `RERANK_CANDIDATE_LIMIT=10`，默认 0=不截断）→ 打分 → 按 E4 独立阈值过滤 → 降序 → `filtered[:config.top_k]`（topK=5）；空则走既有无证据 `REFUSED`（ask_service 1075–1082）；`rerankEnabled=false` 原样 fusion-only。**池固定 10 的依据**：`summary.md:28` 主表全臂统一前 10、topK=5；`summary.md:45` pool20 无命中增益且 MRR 0.9394<0.9508、时延也无收益（44.45/58.37 vs 45.13/61.41）→ 取 10、不扩 20（暴力线性项在下限）；若 `rerankPoolLimit` 未设 10 则 trace 断言落档。

### 4. 模型机 2 核 / 3.6GB 内存预算硬账（三方案对比）

**4.1 query 多向量的来源：必须 `last_hidden_state`+`colbert_linear`，不能靠 `/embed` 单向量。**
`/embed` 合同：`BgeM3Embedding.embed_query/embed_texts` 只消费 1024 维**池化单向量**（`shared/rag/embeddings.py:112-150`）；`G3-A设计:48` 实测 8081 只回 1024 维单向量。**池化单向量信息已丢，无法还原 token 级 q 向量** → 不能拿 `/embed` 结果改算。`colbert_linear` 的作用 = `token hidden H(seq×1024) → H·Wᵀ + b → 逐 token L2 → q 多向量`，必须拿 `last_hidden_state`（原型 `select_last_hidden_output_index(...,1024)` 610，`_extract_multi_vec` 562–591）。所以“复用 8081”只能是**在已有 BGE-M3 进程里扩一个返回 token 多向量的路由**。

**4.2 三方案对比**（下列内存/延迟为**估算，未目标机实测**——无 SSH 权限，待负责人协调上机实测）

| 方案 | 做法 | 增量内存（估） | CPU / 延迟（估） | 结论 |
|---|---|---|---|---|
| **A 复用 8081 嵌入进程扩多向量** | 同进程加 `POST /embed_colbert`：同一次 forward 取 last_hidden_state→`colbert_linear`（2.1MB fp16→fp32 4.2MB）→L2；不新增模型 | **+2–8MB**（weight 2.1MB + 临时 seq×1024×4B ≤2MB/句） | 同一次 forward 已被 8081 做了（省前向）；投影 1024²×L≈10^8 MACs，2 核几 ms；与 /embed 共用会抢 CPU → semaphore 1 | **首选**，前提 8081 服务可改。若是不可改的 TEI，走 C |
| **B 独立轻量进程 8083 加载 ONNX query 模型** | 另起进程加载 `bge_m3/model_int8.onnx`（**568.46MB**）+tokenizer（17.1MB） | **RSS 0.6–0.9GB** | 单次 query 前向 2 核 1 线程估 100–300ms；并发 1/3/5 会劣化；与 8082 抢核 | 只有 A 不可行才选；**须先实测余量**；`MemoryMax=700M`/`CPUQuota=50%`，无余量禁 |
| **C 放别的机器（应用机/独立机）** | 同 B 进程但部署在别处，走内网 HTTP | 模型机 **0** | +RTT（内网<1ms）+对方 CPU；需在对方实测 P50/P95 | 模型机不动最稳；A 不可行、B 无余量 → C |
| （现状基线） | 8081 bge-m3 int8 568.5MB + 8082 bge-reranker-v2-m3 int8 570.7MB 常驻 | 合计文件 1.14GB；实际 RSS 未知 | E1 P50 3574ms | 两服务必须保留 |

**4.3 硬预算与防 OOM 定线（建议终审）**
- 总内存 3.6GB：OS+page cache ≤0.4GB → 应用可用 ~3.2GB。**硬门槛：上线前 `free -m` 的 available ≥900MB 才允许起新进程**；否则走 C 或 A。
- B：systemd `MemoryHigh=600M → MemoryMax=700M`、`CPUQuota=50%`、`intra_op_num_threads=1`（原型同范式 `run_rerank_models_local.py:425-426`）、`OOMScoreAdjust` 让新进程先被 OOM，**不得压 8081/8082 的 MemoryMax**。
- **旧重排 8082 必须保留**作热备/降级兜底（整个灰度期+观察期），切换 E4 时不得停它。
- Peak 验收：整机 RSS 峰值 ≤3.3GB 且 8081/8082 无重启/OOM（dmesg 0）。上机实测（待负责人协调）`/proc/meminfo`、`ps_mem`、`systemd-cgtop`，并发 1/3/5 各 200 次；**上述数字当前均“未测”，不得当已测**。

### 5. 块多向量缓存生命周期（必须与知识准入闭环）

**5.1 存储选型**：**专用 PG 表 `chunk_colbert_vectors`（新表，需单独立项 Alembic 迁移评审）**：`(chunk_id bigint, document_version_id bigint, content_hash text, model_id text, weight_sha256 text, vector_dim int, token_count int, vectors bytea, created_at)`，PK `(chunk_id, document_version_id, content_hash, model_id, weight_sha256)`；`vectors` 用 **int8 量化+scale**（0.164GB/386 块估）或 fp16（0.329GB），不用 float32（0.657GB）。不塞 JSONB、不改 `chunks.embedding` 语义、不新增对外 API（84 不变）。旧版本行保留给回滚。

**5.2 键绑定**：`chunkId + document_version_id + content_hash + model_id + weight_sha256 + vector_config_version`（`content_hash=sha256(chunk.content)`；`weight_sha256=sha256(colbert_linear.pt bytes)`；`model_id="BAAI/bge-m3"`；`vector_config_version="e4-colbert-v1"`）。

**5.3 全部失效触发器**

| # | 触发器 | 判定 | 动作 |
|---|---|---|---|
| 1 | 文档上传发布 | 新 `document_version` + 发布指针切换 | 只认 active published version 的 chunk 集；发布前 worker 已对该 version 全部块建好 → manifest ready；**发布事务只做完整性复核+切指针，绝不在事务内推理（D-13）**，不满足→拒发/保持旧指针 |
| 2 | 换版回滚（指针切回旧版） | 指针指旧 version | 旧 version 缓存行还在（不删）直接用；缺失→回退 bge 直到重建 ready |
| 3 | 停用 / 软删 | status/软删 | 检索过滤已排除；缓存可留但不可被读到；定期清 |
| 4 | 草稿块 新增/编辑/合并/拆分（#149/#153） | content_hash 变 / chunk id 变 / 新 revision | 事务外 worker 重算受影响块；按 content_hash 不命中自然失效；发布前完整性检查覆盖 |
| 5 | 向量空间切换 | `embedding_space_state.active_model_id` 改，或 model_id/weight_sha 变 | 新 namespace 全量在；旧 key 不会误用；预热未完成→回退 bge |
| 6 | 模型权重/阈值版本变更 | weight_sha256 变 | 全 namespace 失效→重预编码；旧权保留可回滚 |
| 7 | 批量重建/清空 | admin 操作 | manifest `ready` 撤销→全部请求回退 bge |

**5.4 状态机与竞态**：manifest 按 `(document_version_id, model_id, weight_sha256)` 记 `building|ready|stale`；`vectorComplete(version) = count(active chunks) == count(ready rows same key)`。并发 race：worker 正写 v2 → 发布事务 T 看不见 partial（未 ready）→ 仍按旧 pointer；若 T 先切→读路径查 v2 无向量→**整题回退 bge**（不半截）。写前复核 content_hash 未变（防 stale write）。**冷启动**：进程启动 `warmState=cold`→先走 bge 直到 manifest ready；未 warm 不阻塞请求、不报错，trace `degraded=true,degradeReason="e4_cache_cold"`。
**5.5 预编码吞吐**：原型 386 块 255.07s（49 批 × ~5.2s/批，intra_op=4，12 线程）=0.66s/块。**不是重复计算**（`unique_chunks` 622–627 已按 chunkId 去重）；慢在 `pre_batch=8` 定长不分桶→每批 pad 到最长（≤500字）与 ORT 线程配置。优化：改用已有 `length_bucket_microbatches`（97–103，E4 路未用）；分桶后放大 pre_batch；worker `intra_op=min(2,核数)`；可断点续跑/2 worker。目标：386 块 ≤60s（同机），不改在线。高价位全量按生产块数缩比另测。

### 6. 在线服务接口与降级回滚

**6.1 接口契约（提案）**：`POST {E4_RERANK_BASE_URL}/colbert_rerank`
请求 `{"modelId":"BAAI/bge-m3","query":"<改写后 query 文本>","candidates":[{"chunkId":123,"documentVersionId":456}],"topK":5}`；
响应 `{"modelId":"...","scoreKind":"maxsim_raw","scoreVersion":"e4-maxsim-v1","scores":[{"chunkId":123,"score":12.3456},...],"cacheState":"hit|miss"}`（与请求 candidates 等长）；URL 过 `validate_model_service_base_url` + `MODEL_SERVICE_API_KEY` Bearer 同现有；`E4_RERANK_TIMEOUT_SECONDS` 默认 1.0s（用 `asyncio.wait_for` 硬顶）；只传 chunkId+versionId（不走 passage_char 300 限制）。
**6.2 超时/缓存未命中/服务不可用 → 自动降级回原版 bge（`HttpReranker`）**：新 `RerankEngineRouter`（或 `FallbackRerankPort`）：① 引擎=colbert_e4 且 warm→调 E4；② 任一异常 → `degradeReason ∈ {e4_timeout, e4_connect_error, e4_http_error, e4_bad_payload, e4_cache_miss, e4_circuit_open}` → 立即调原版 bge（同 query/同 pool），成功则 `scoreSource="colbert_maxsim_fallback_bge"`、`degraded=true`、`degradeReason` 落 `trace.rerank`；③ 两者都失败→**沿用现有 D-12 路径**（446–461 `has_independent_corroboration`——行为不变，不新增失败模式）。E4 用独立 breaker（`get_shared_rerank_breaker(e4base,'e4-model')` 的 key 与 bge 不同，互不拖累）。`trace.rerank` 增 `engineAttempted`、`fallbackEngine`、`degradeReason`；`stageTimingsMs["rerank"]` 含总耗时。SSE 事件序列/`outcome`/答案文本必须与纯 bge 完全一致（专门测试）。
**6.3 灰度与一键回滚**：阶段 0 离线 44 题回放（本节）→ 阶段 1 **shadow 双跑**（按采样率 p 只旁路调用 E4、不影响答案，仅 `trace.rerank.shadow` 聚合）→ 阶段 2 canary（`RERANK_ENGINE=colbert_e4` 按会话 hash 5%→20%→100%）→ 阶段 3 全量、8082 留热备。**一键回滚**：`RERANK_ENGINE=bge_reranker_v2_m3`（默认值）改回并 reload/滚动重启（无需改代码、无 DB 改动，<5s 生效）；回滚判据：E4 错误率>2% 或 P95 劣化或质量回退；circuit breaker 自动开路。

### 7. 验证矩阵（先红后绿，先写失败测试）

| 编号 | 测什么 | 先红（实现前） | 通过判据（实现后） |
|---|---|---|---|
| T01 | 纯函数 MaxSim vs 原型逐位对齐 | 新模块 import fail | 50 组随机向量（固定 seed）与 `maxsim_score_pure` 绝对差 ≤1e-6；与 `q@d.T.max(1).sum()` 同值 |
| T02 | `colbert_linear` 加载/形状/dtype/bias/sha | import fail | (1024,1024) fp16+bias 解析成功；错形状抛错；weight_sha256 记录 |
| T03 | mask 语义：去 [CLS]、attention_mask=0 不计 | import fail | 构造含 padding 断言向量数=有效 token 数、行 L2 范数≈1 |
| T04 | 缓存键与 5 类失效 | 无实现 | 逐类改后 `lookup` 为 miss（content/version/stop/space/weight） |
| T05 | 缓存状态机竞态（真 PG） | 无实现 | 未 ready 的 version 不可见；并发写无 partial；事务外算好才切指针；`CAMPUSQA_REQUIRE_DB_TESTS=1` 0 skipped |
| T06 | 超时/坏包/未命中→回退 bge | 无实现 | 每种 `degradeReason` 断言；结果= bge 结果；`trace.degraded=true`；SSE 序列与 bge 完全一致 |
| T07 | 双失败→现 D-12 行为 | 无实现 | 与现行为逐字同（不新增错误码） |
| T08 | 七键/契约 | — | `RAG_CONFIG_KEYS` 7 项不变、多 1 键整组 422；`generate_contracts.py --check` 31+53=84、`check_docs_consistency.py` OK、ruff、`git diff --check` |
| T09 | 性能/内存（非 CI） | — | 模型机 2 核 c=1/3/5 各 200 次 P50/P95、整机 RSS峰值≤3.3GB、新进程≤700MB |
| T10 | 质量 44 非盲 | — | Hit@5 Chunk ≥95.45%（≥42/44）、Hit@5 Doc 100%、MRR≥0.95；禁 G5-A |

**验收门槛（建议终审）**：质量 44 非盲 Hit@5 Chunk ≥ E1 95.45%；时延目标 c=1 P50≤200ms、P95≤500ms，c=3/5 P95 不劣于同并发 E1；内存整机≤3.3GB；错误 0、降级 100% 命中；无 G5-A；无新增依赖。
**先红纪律**：新 sys.path 导入失败/AssertionError 首跑为红，再实现转绿；不得改旧断言凑绿。

### 8. 台账、文档与边界

- 实现 PR 才归档 `docs/E4-ColBERT多向量重排工程化详细设计.md` + `docs/README.md` 索引；过 `generate_contracts.py --check`、`check_docs_consistency.py`、ruff、`git diff --check`；**生成物禁手改、84 接口总数不变、不虚标 FR/AC 通过**；新表迁移单独立项评审。
- 本稿只读：未改任何文件/分支/配置/迁移/CSV，未碰 G5-A。
- 需负责人协调：模型机无 SSH（README 已记），4.3 的 `free -m`/RSS 实测须你安排（上机前只能标“未测”）。

### 9. 请终审拍板（4 问）

1. 是否确认 **E4 替代 cross-encoder 同槽位**（RRF 后）、池固定 10、topK 5？
2. 是否确认 **独立 `e4ScoreThreshold` 走进程级 Settings**、不进七键 configSnapshot（D-14 合规）？
3. 部署选 **A（8081 扩多向量）优先**，不可改则 C（别机）/B（8083 独立进程，需先实测余量）？请安排上机实测。
4. 是否认可验收门槛数值与“只用 44 题非盲集调阈值”（不碰 G5-A）？通过后请发实现切片派工。


