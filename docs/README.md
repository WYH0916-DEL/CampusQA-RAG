# CampusQA-RAG 文档中心

本目录是项目开发、接口契约、任务追踪与验收证据的文档入口。项目执行**单一事实源（SSOT）**分层治理，禁止多套并行规范各自漂移。

## 1. 权威文档与职责

| 层级 | 文档 / 目录 | 作用与维护规则 |
|---|---|---|
| 规范总纲（唯一开发入口） | [企业级软件开发基线 v1.1](CampusQA-RAG-企业级软件开发基线-v1.0.md) | 架构、模块、RAG 方案、阶段与分工、接口通则与开发规范；与历史资料冲突时按附录 C 的 D-xx 台账执行（已顺序追加至 D-26） |
| 工程化护栏与演进决策 | [工程化护栏与契约优先演进ADR](工程化护栏与契约优先演进ADR.md) | 统一工程入口、安全 worktree 依赖隔离、一次性 PG 测试沙箱、前端契约枚举穷尽映射的本期落地说明，以及包名/RAG 原语下沉、OpenAPI 契约优先与远端门禁的分期 ADR |
| 接口契约清单（生成器输入源） | [api-todo.csv](Api/api-todo.csv) | 84 个唯一“方法+路径”接口的唯一 CSV 源；修改后须运行代码生成器同步后端注册表与前端契约 |
| 任务计划与证据 | [delivery-plan.csv](Api/delivery-plan.csv) | 25 项任务牵头人/复核人、交付边界、优先级、窗口与状态（前九列与基线 6.3 机器同步） |
| 需求追踪矩阵 | [requirements-traceability.csv](Api/requirements-traceability.csv) | 29 项 FR（14 P0/15 P1）、133 条 AC、TC01～TC62（62 个回归场景）映射与整项验收结论 |
| 模型连通与适配契约记录 | [G1-A 模型脱敏连通记录](G1-A-模型脱敏连通记录.md) | G1-A 脱敏自检与首句前主备切换实测证据；模型环境变量、重试边界与 `attempts` 口径说明；含 PR #8 复核复验记录（2026-12-23 代码与替身测试复核通过并签署，任务正式关闭待 G1 阶段门禁及当前提交真实模型自检重放闭环） |
| G1-C 认证与工程基础复核记录 | [G1-C 验收记录](G1-C-验收记录.md) | PR #6（已合入 `main`，`d30b3c4`）的认证/健康探针、模型路由修正、测试库护栏、隔离测试记录与 TC03/U02/真实备用资源/签字阻塞；2026-12-23 合并前树 `e00cb12`（含 PR #7、PR #8）隔离实测：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 12 passed（3 test files），ruff/type-check/build 通过 |
| G1-D 个人中心与纠错契约及隔离样例 | [G1-D 契约与隔离样例](G1-D-个人中心与纠错契约及隔离样例.md) | 个人中心/纠错/通知（API-015、API-019～024）请求与响应 DTO、校验口径、库表字段映射、9 个 mock 样例与两账号隔离用例清单；PR #9 已于 2026-12-24 合入主干（`8cc146f`），第 5 节 6 项口径在 `44004ec` 的历史评审中逐项确认；业务落库后跨账号 404 用例待 G3-D/G4-D 补测 |
| G2-C 文档入库与发布实施记录 | [G2-C-入库与发布实施记录](G2-C-入库与发布实施记录.md) | 本轮 G2-C 整改：候选稿/发布指针分离、发布前必填元数据、If-Match 必填、8 个 POST operation_keys 幂等、chunks 全文/向量字段、独立后台 Worker 与租约回收、约束错误映射、存储忽略；G2-D 已接真实 PostgreSQL 仓储；真实模型/语料/FAQ 联动与复核签字待闭环；隔离实测管理端 96 passed、用户端 179 passed、平台 96 passed/17 subtests，全部 0 skipped |
| G3-C 反馈与问答审计实施记录 | [G3-C-反馈与问答审计实施记录](G3-C-反馈与问答审计实施记录.md) | 反馈投票与问答只读审计 API-014/049/050、0006 迁移、真实库 98/181 passed 与 G3-A/B/P1/前端/签字未闭环 |
| G3-B 标准问与推荐实施记录 | [G3-B-标准问与推荐实施记录](G3-B-标准问与推荐实施记录.md) | PR #28 新增 API-012/013 热榜与推荐、API-062～064 管理端标准问与 `0009_standard_questions`（顺接 `0008_knowledge_gaps` 单 head，补 `chat_messages.standard_question_id` 外键）、12 条幂等种子；已合入主干并在隔离 PG16 完成真库升降级与全量实测（用户 536/0、管理 193/0）；与 API-011 合并后全局口径 `55+4+25=84`，CSV 仍 TODO |
| G3-D 收藏全栈与隔离测试说明 | [G3-D-收藏全栈与隔离测试说明](G3-D-收藏全栈与隔离测试说明.md) | API-016/017/018 收藏模块、0007 迁移与 D-26 权限裁决、`FavoriteButton.vue` 与收藏页改造、ISO-09/10/15/16 测试矩阵及真 PG16 全量 0 skip 实测证据；FavoriteButton 在途竞态与 DocumentReaderView 路由切换防误删已修复并有延迟回归（接口仍 TODO，按复核要求暂记进行中，待复审签署） |
| G4-A03 版本恢复与差异实施记录 | [G4-A03 实施记录](G4-A03-版本恢复与差异实施记录.md) | API-048 复制历史人工块快照为新候选、资产不完整 409 NOT_READY、Worker 校验收尾不重切原件、跨文档同键按完整 path 独立作用域；API-079 正文/位置/政策差异（`changedFields`、from/to 必填 422 + `VersionDiffOut`）及基准版本未归档关联 FAQ 计数（已随 `0014_faqs` 接入）；回滚确认弹窗展示块、政策差异与受影响 FAQ 数、409 后作废旧 diff 并在重取成功前禁用确认、失败保留原因重试 |
| 会话与消息表迁移设计 | [会话消息表迁移工程设计](会话消息表迁移工程设计.md) | `0004_chat_core`（`chat_sessions/chat_messages/message_citations`）字段/约束/触发器/列级权限/并发事务与跨表 FK 分期补建设计说明；规则 SSOT 仍为基线 B.2/B.3/8.3 |
| 会话管理与历史接口详细设计 | [会话管理与历史接口详细设计](会话管理与历史接口详细设计.md) | API-005～009 企业级详细设计（Q1～Q7 已确认按推荐默认值执行，5 接口已实现挂载（PR #19）、CSV 仍 TODO）：字段 DTO、同事务幂等指针协议、锁顺序与 SQL 模板、错误码矩阵、为 API-010/011 预留内部接口、测试矩阵与 G2-A/G3-A 边界；规则 SSOT 仍为基线/CSV/04/05 |
| SSE 发问接口详细设计 | [SSE 发问接口详细设计](SSE发问接口详细设计.md) | API-010 企业级详细设计（Q1～Q10 已确认按推荐默认值执行，API-010 已随 PR #21 合入主干实现挂载、CSV 仍 TODO）：clientRequestId 去重与锁顺序、SSE 五帧字段与时序（引用同事务持久化后发送）、用户行不可变与引用触发器兼容、取消/断流/迟到覆盖竞态、FrameResolver/RRF/D-12 重排降级/句级校验与重编号、A07 与健康门现状适配、测试矩阵与 7.2 分工交接接口；规则 SSOT 仍为基线/CSV/04/05 |
| 取消接口与断流恢复联调详细设计 | [取消接口与断流恢复联调详细设计](取消接口与断流恢复联调详细设计.md) | API-011 与 FR-U02 取消/断流恢复联调企业级详细设计（D1～D8 默认值已实现，分支 feat/chat-cancel-recovery 待独立测试与评审）：两段短事务不持连接等待、本进程信号优先+非破坏式 CAS 兜底、status 三终态枚举、跨 worker 兜底；前端 chatRecovery 纯函数轮询与状态快照合并、防串会话与响应式引用守卫、不自动重发模型；测试矩阵与竞态验收；规则 SSOT 仍为基线/CSV/04/05 |
| API-029 PDF 预览实施记录 | [API-029-PDF预览实施记录](API-029-PDF预览实施记录.md) | 分支 `feat/g3b-kb-pdf-preview` 实现用户端 API-029 文档 PDF 流式预览（鉴权可见性、`versionNo` 409、单段 Range 206/416、受控文件卷与路径穿越防护）与前端 PDF.js 异步分包阅读器、目录/页码联动；无新增迁移；合并 #31 后本分支运行态 `58+4+22=84`；离线用户端 585 passed/74 skipped、管理端 159 passed/34 skipped、前端 26 files/164 passed，隔离 PG 未在本机复跑，CSV 仍 TODO、G4-B 进行中 |
| 检索参数管理接口详细设计 | [检索参数管理接口详细设计](检索参数管理接口详细设计.md) | API-070/071 企业级详细设计（Q1～Q7 按推荐默认值执行）：D-03 两表快照与字典迁移（部分唯一激活索引、不可变触发器、列级最小权限）、`If-Match` 对应集合 `version_no`、`pg_advisory_xact_lock` 事务级咨询锁防并发丢失更新、七键 strict 与缺键防默认值补齐、每次合法提交必写审计、用户端运行时快照在途不变/下轮生效联动与 `/admin/settings` 接线；规则 SSOT 仍为基线/CSV |
| 对照实验台接口详细设计 | [对照实验台接口详细设计.md](对照实验台接口详细设计.md) | G4-A13（API-081～085、FR-A13）企业级详细设计（Q1～Q13 推荐默认值已定稿直接执行）：查询侧 RAG 原语下沉 `campusqa_shared` 与原路径薄兼容层、`0012_experiment_tables` 三表物理 DDL/CHECK/触发器/列级权限与降级、隔离执行器零业务表写入与 TC58 指纹矩阵、`snapshotId` 规范哈希与 A07 七键冻结、单列重跑 `parentRunId`/`rerunGroups`、状态归并唯一公式与租约 CAS/取消竞态、盲测匿名别名/解封守卫/双人评分隔离与第三人仲裁、五个接口 DTO/SQL/错误码、前端接线与测试同步清单；接口与任务/需求 CSV 状态以台账为准，规则 SSOT 仍为基线/CSV |
| 运行统计与检索过程接口详细设计 | [运行统计与检索过程接口详细设计](运行统计与检索过程接口详细设计.md) | API-072～074 运行统计与 API-052 检索过程诊断企业级详细设计（Q1～Q12 按推荐默认值执行）：北京时区左闭右开时间窗、软删会话排除与一轮一行 `rounds` 基座、EXISTS 有据覆盖率与最新票满意度（分母 0 回 null 页面显示 `—`）、日历脊柱 `day/week` 补零趋势、历史 trace 白名单投影与固定 5 阶段跳过/降级/真实零结果/未采集区分、候选与不可变引用快照双向对齐、`qa_record.trace` 同事务访问审计；用户端 `chat_messages.trace` 增量补齐候选名次/RRF/淘汰原因与阶段耗时（零新增迁移）；规则 SSOT 仍为基线/CSV |
| G3-A 真实检索主链切换与向量空间迁移详细设计 | [G3-A 真实检索主链切换与向量空间迁移详细设计](G3-A-真实检索主链切换与向量空间迁移详细设计.md) | G3-A / FR-U01/U02/U03/U14 与 API-010 真实 BGE-M3/reranker 切量企业级详细设计（Q1～Q12 定稿直接执行）：共享端口工厂与推理 URL 非回环 HTTPS 默认/精确白名单（D-27）、迁移 `0013_embedding_space_switch` 影子向量列与 `embedding_space_state` 单行激活指针、单事务原子列互换与一层即时回滚、非盲公开标题探针门禁、用户端按 DB 指针选编码器与 MVCC 复核、草稿 CRUD 事务外脏向量 Worker 回填与发布只复核完整性、单路降级佐证过滤与原始重排 logit 入 trace/API-052 白名单、实验端口同源；接口与任务状态以 CSV 为准 |
| 知识库归口与准入解耦 ADR | [知识库归口与准入解耦ADR](知识库归口与准入解耦ADR.md) | ADR-KB-01 / D-28 已定稿：上传责任人/归口标签/原文发文机构三者解耦、部门字典开放、doc_kind 内容准入与发布元数据门禁的权衡与决策 |
| 知识库领域模型与语料准入演进详细设计 | [知识库领域模型与语料准入演进详细设计](知识库领域模型与语料准入演进详细设计.md) | ADR-KB-01 配套施工设计：expand-only DDL/迁移、API-025/027/028/031～035/037 向后兼容契约、RAG doc_kind 过滤与引用快照、回滚矩阵与 77 份重核/补采计划 |
| API-031 全文检索实施记录 | [API-031-全文检索实施记录](API-031-全文检索实施记录.md) | 分支 `feat/g4b-kb-search` 实现用户端 API-031 `GET /kb/search`：查询清洗（2～100 字）、可见已发布有效块过滤、部门/主题筛选、`ts_rank_cd` 相关度与 chunkId 稳定排序、20 条上限分页、纯文本命中片段与码点高亮区间；无新增迁移；离线用户端 608 passed/74 skipped、管理端 213 passed/49 skipped、前端 29 files/172 passed；CSV 仍 TODO、G4-B 进行中 |
| API-021 头像上传实施记录 | [API-021-头像上传实施记录](API-021-头像上传实施记录.md) | 分支 `feat/g4d-avatar-upload` 实现用户端 API-021 头像 multipart 上传（≤2MB 413、魔数+Pillow 完整解码与容器尾校验 415、24h 幂等回放不重写文件、内容寻址并发安全落盘与失败保留旧图、≤1600 万像素上限、OpenAPI 200 `AvatarOut`）与 Bearer 鉴权头像读取路由，前端 ProfileView 幂等上传、同源拉图与 IN_PROGRESS 核对回退；零新增迁移、补 pillow/python-multipart；合并最新主干后运行态 `66+4+14=84`；合并树真 PG16 实测用户 762 / 管理 267 / 平台 113 passed（0 skipped），前端 30 files/182 passed，CSV 仍 TODO |
| API-054～056 治理复核实施记录 | [API-054-056-治理复核实施记录](API-054-056-治理复核实施记录.md) | 分支 `feat/g4c-review-decision` 实现管理端 API-054 质量标记流转、API-055 纠错列表与 API-056 纠错裁决：If-Match 乐观锁、状态机与 409 错误码、同事务审计、按 notifyEnabled/event_key 去重写入站内通知（固定脱敏摘要）；无新增迁移；离线管理端 217 passed/49 skipped；CSV 仍 TODO、G4-C 进行中 |
| G4-B FAQ 审核工作区实施记录 | [G4-B-FAQ审核工作区实施记录](G4-B-FAQ审核工作区实施记录.md) | 分支 `feat/g4b-faqs` 实现 API-065～069 与迁移 `0014_faqs`：FAQ 审核状态机、来源版本/知识块/[n] 角标校验、幂等草稿、If-Match 乐观锁、审计、`chat_messages.faq_id` 外键及文档发布/停用/删除触发关联 FAQ 转 `review`；云端隔离 PG16 实测 `test_faqs_postgres.py` 1 passed、迁移升降级 1 passed、ORM schema 1 passed；前端 FAQ 工作区真实联调 2 passed；CSV 仍 TODO、G4-B 进行中 |
| G4-C 治理与知识缺口实施记录 | [G4-C-知识缺口实施记录](G4-C-知识缺口实施记录.md) | PR #14 实现 API-051/053/057/058～061（API-054～056 按 D-11 归曾谞炫）：标记/审计/缺口规则、字符串内容级脱敏、稳定 claimed_at 与复测审计绑定、标题脱敏与并发原子归并；0008_knowledge_gaps 迁移（挂 0007_favorites）；前端 AdminReview/AdminGaps 对齐 |
| G4-D 站内通知消费端实施记录 | [G4-D-站内通知消费端实施记录](G4-D-站内通知消费端实施记录.md) | API-023/024 本人通知查询/未读筛选/保留首次已读、0010_notifications 迁移（顺接已合入的 0009_standard_questions）与列级权限、ProfileView DTO 修复与 AC-U10-09 本人纠错区定位（不含 API-056 触发源） |
| 知识块原文与引用核对接口详细设计 | [知识块原文与引用核对接口详细设计](知识块原文与引用核对接口详细设计.md) | API-030 企业级详细设计（Q1～Q6 按推荐默认值执行）：当前线上可用原文与本人合法引用降级快照双模式、365 天快照保留期 SQL 硬过滤、FK `ON DELETE SET NULL` 后防越权匹配规则、`staleReason` 与 `policy` 边界、前端阅读页/引用跳转接线与真库测试矩阵；规则 SSOT 仍为基线/CSV |
| 项目运行与启动说明 | [根 README.md](../README.md) | 本地依赖安装、开发预览、三个进程启动命令、质量检查命令与四套测试库配置 |
| 历史资料归档 | [archive/main-baseline/](../archive/main-baseline/) | 01～07 Markdown（`Markdown/` 子目录，已按 v1.1 基线与 D-22～D-24 同步相关条款）；08 Word、V3.0 工作簿与课程要求 PDF **只读保留**；开发统一以基线与 CSV 为准 |
| G5-C 迁移备份恢复演练 | [G5-C-迁移备份恢复演练记录](G5-C-迁移备份恢复演练记录.md) | `pg_export_snapshot` 同一快照 dump 与四表清单/独立空白库恢复/`cleanup-restore.sh` 护栏；并发写入实测备份与恢复 rc0、快照/恢复各 56 文档而源库当前 111；清理 DROP 受本地沙箱 signal 限制如实记录；文件卷、人工抽样引用、金标与生产 RPO 未完成 |
| G5-A 离线评测工具使用说明 | [G5-A-离线评测工具使用说明](G5-A-离线评测工具使用说明.md) | A～F 离线跑批执行器（复用 `ExperimentArmRunner`、A 臂离线直答、断点续跑/五并发/超时 `TIMEOUT`/`partialSample`/`kind='offline'` 导出）、纯标准库指标与盲评统计（P95 `+∞`、Hit@K 金标锁、双人独立评分+第三人仲裁、Cohen's κ 与 Wilson 95% CI、匿名组号解封锁）与盲测隔离操作步骤；不含正式盲题或金标 |
| G5-B 前端交互回归与验收记录 | [G5-B-前端交互回归与验收记录](G5-B-前端交互回归与验收记录.md) | Issue #110（UI-1/UI-2/UI-3）合入后的前端回归与实机验收证据：`935153b` 上 Vitest 45 files/275 passed、vue-tsc/build/ESLint/oxlint 通过；1440×900 与 390×844 走查草稿保护、角标定位与焦点回归、残稿折叠重试、引用直达及手机布局；隔离 PG16 本地真实登录双合成账号验证未读徽标隔离与清零；G5-B 仍进行中，盲测封存/管理演示/终稿归档未完成 |
| 后端核心风险治理设计（Issue #112） | [后端核心风险治理设计](后端核心风险治理设计-Issue112.md) | 数值核验语义绑定、混合 PDF 逐页状态与发布门禁、已发布 FAQ 接入问答主链、出站 PII 统一守卫、跨会话用户额度/全站并发/费用熔断的企业级设计草案；先评审后分行实施，不改当前接口状态/CSV |
| PDF 解析 PyMuPDF 与逐页缺页门禁设计 | [PDF解析PyMuPDF双栏与逐页缺页门禁详细设计](PDF解析PyMuPDF双栏与逐页缺页门禁详细设计.md) | #138 Top 4 / #112 B 合并定稿归档（终审决议与强制约束、B1–B3、P1–P3、v2、v1）；PR-A 落地 PyMuPDF + XY-cut + `page_report` 存储/展示，发布门禁与确认字段留 PR-B |
| 切片丁 NLI Shadow 评测详细设计 | [切片丁-非数值事实蕴含NLI-SHADOW评测详细设计](切片丁-非数值事实蕴含NLI-SHADOW评测详细设计.md) | 非数值开放域语义蕴含 shadow 双路线调研、独立 NLI HTTP `/nli` 客户端契约、严格字符串标签与独立熔断、hypothesis 优先 token 预算截断、离线回放 `--premise-mode` 与 Wilson 95% CI 口径；仅批准离线 PR-1，PR-2 在线旁路暂缓，不改 CSV 与七键 |
| E4 ColBERT 多向量重排工程化设计 | [E4-ColBERT多向量重排工程化详细设计](E4-ColBERT多向量重排工程化详细设计.md) | 多向量 MaxSim 与 colbert_linear 投影契约、独立 e4ScoreThreshold 与进程级 Settings（七键不动）、实测腾讯云/阿里云内存硬约束下方案 A 8081 同进程扩路由、fp16 紧凑传输、整池原子回退 bge 与四阶段 PR 切分；默认引擎保持 bge 不改线上行为 |
| [切片甲：义务/豁免极性、时间先后方向与上下限方向核验详细设计](切片甲-义务与时间方向核验详细设计.md) | 已合并（PR #151；Issue #139 切片甲与 #112 方向残留，WYH 终审 8177564440） | #139 / #112 极性、时间方向与至少/最多核验规则契约；实现以代码与测试为准 |
| [切片乙：非数值限定条件核验详细设计](切片乙-非数值限定条件核验详细设计.md) | 已合并（PR #157；Issue #139 切片乙，WYH 终审 8179254459） | #139 Top 2 显式资格限制短语抽取与单证据块数值共现绑定契约；实现以代码与测试为准 |
| [切片丙：尾随例外条件核验详细设计](切片丙-尾随例外条件核验详细设计.md) | 实现已交付（Issue #139 切片丙，负责人终审并收口） | #139 Top 4 收窄：绝对化省略尾随例外核验契约；已知边界见 §5 |
| [检索全文词元绑定与文档防霸榜止血切片详细设计](检索全文短语与文档防霸榜止血切片设计.md) | 实现已交付（Issue #138 Top 2+Top 3 第一步零迁移切片） | #138 检索防霸榜与二元短语绑定契约；已知边界见 §4 |
| [正文句边界切分 D-13 合规切片详细设计](正文句边界切分D13合规切片设计.md) | 实现已交付（Issue #138 Top 1 正文切分切片） | #138 正文句边界切分与完整句重叠契约；已知边界见 §4 |
| [流式主备切换未发正文判定切片详细设计](流式主备切换未发正文判定切片设计.md) | 实现已交付（Issue #140 Top 3 主备切换边界切片） | #140 以首条已核验 token 为切换边界与残片清理契约 |
| [当前时间问句 asOf 继承优先级切片详细设计](当前时间问句asOf继承优先级切片设计.md) | 实现已交付（Issue #140 Top 5 asOf 继承优先级切片） | #140 当前时间指示词优先于历史 asOf 契约 |
| [取消竞态与模型启动前闸门切片详细设计](取消竞态模型启动前闸门切片设计.md) | 实现已交付（Issue #140 Top 2 取消竞态切片） | #140 重排取消竞速与模型启动前 DB/内存双查闸门契约 |
| [独立问句与省略追问检索词改写边界切片详细设计](独立问句与省略追问检索词改写边界切片设计.md) | 实现已交付（Issue #140 Top 4 检索词改写边界切片） | #140 自带主语独立问句与上下文依赖追问改写契约 |

| 四臂重排本地对比冻结输入与工具说明 | [四臂重排本地对比工具包与冻结输入](rerank-benchmark-inputs/README.md) | 44 题公开制度非盲测试题（SHA256 固定）与固定前 20 RRF 候选池（Recall@20=100%），配套本地离线 E1/E2/E3/E4 + E4-pool20 独立子进程顺序对比脚本、纯标准库指标模块与临时 venv 最短运行命令 |
| RAG 全网/GitHub 优化调研与本机验证报告（#192 阶段 1） | [RAG全网优化调研与本机验证报告](RAG全网优化调研与本机验证报告.md) | 11 条 HTTP 200 参考、3 候选本机公开 44 题对照（自适应截断/同文档多样性负结果；BM25/RRF 混合 Hit@5 Chunk 97.73%→100%、MRR 0.9337→0.9659），纯标准库脚本与单测，零在线 LLM/付费 API |
| E4 MaxSim + BM25 融合重排详细设计（#192 阶段2） | [E4-MaxSim-BM25融合重排详细设计](E4-MaxSim-BM25融合重排详细设计.md) | 40 题公开非盲留出集与 386 公开块 E4 MaxSim+BM25 本机离线融合（RRF/加权秩/min-max/z-score、P50/P95、空证据 0）、E4 预编码批次确定性审计、两路线成本对比、同槽位/七键/84 接口合规、先红后绿 PG16 测试矩阵与 8.4 双签方案 |
| 分块新增/合并/拆分前端接线详细设计（#149） | [分块新增合并拆分前端接线详细设计](分块新增合并拆分前端接线详细设计.md) | API-034 可选只读 `includeExtractedText`（仅候选草稿返回原文，默认不变）、API-041/044/045 三按钮交互（码点选区/相邻多选合并/滑块拆分）、三类 revision 与幂等键策略、409 冲突手动重试、错误矩阵与测试清单；API-040～045 仍 TODO，待 8.4 双签 |

## 2. 按角色的阅读顺序

- **全体新成员**：根 README（跑通脚手架与开发预览） → 本基线第 0～2 章（范围、术语、架构） → 第六章与第七章（计划与本人任务/代码分片） → 附录 C（哪些历史口径已被正式取代）。
- **前端开发**：`Frontend/src/router/index.ts`（已冻结路由）与本基线 2.2、3.2～3.3、4.1～4.3、8.1、8.3（SSE 与幂等/取消协议）。
- **后端开发**：本基线 2.3、2.5～2.7、3.5～3.6、第五章（RAG 规则）、8.1～8.6 与附录 B（字段/约束/状态机/保留期），以及 `Backend/shared` 已实现的 LLM 适配与模型路由规则（D-22/D-23）。
- **测试与评测**：本基线 5.8～5.9、8.4～8.5、9.5、附录 B/C，加上 `requirements-traceability.csv`、07 的测试夹具与 TC01～TC62 步骤（FT01 已按 D-12 同步为技术 error 断言，未决项查附录 C），以及 D-24 测试库隔离护栏。

## 3. 状态与完成口径（防虚报）

- **接口 `实现状态`**：在“代码合并 + 契约/权限正反向实测证据 + 负责人和复核人签字”三者闭环前统一为 `TODO`。当前 [api-todo.csv](Api/api-todo.csv) **36 项 `实现状态` 为 `已实现`、48 项为 `TODO`**（收口 PR #35 后 31 项，PR #55 按基线 8.4 签署再解除 API-081～085 共 5 项）。当前主干运行态（PR #55 已合入 main `f4b642f`，API-081～085 对照实验台真实实现已挂载并按基线 8.4 签署解除 `TODO`）**75 项非仓储实现已挂载真实代码（其中 36 项在 CSV 已标 `已实现`、39 项仍为 `TODO`）**（用户端已挂载 **27 项**：`API-001～020`(20)、`API-021`(1)、`API-022～024`(3)、`API-029～031`(3)；管理端已挂载 **48 项**：`API-032～064`(33)、`API-070～079`(10)、`API-081～085`(5)；27+48=75）；**API-025～028（4 项真实 PostgreSQL 仓储）已接入并可查询，仍为 TODO**（仅未配置或连接失败返回 503 `UNAVAILABLE`，详情对不可见文档 404）；**5 项受保护 501 TODO**（用户端 **0 项**（无）；管理端 **5 项**：`API-065～069`；用户端 31−27−4=0，管理端 53−48=5，0+5=5、全局 **`75+4+5=84`** 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 当前为 **36 项 `已实现`、48 项 `TODO`**（48 项 TODO = 39 项非仓储已挂载未签署 + 4 项仓储 + 5 项 501，API-081～085 已签署解除 `TODO`）；本分支（API-081～085 对照实验台、共享 RAG 下沉与前端接线）独立测试模型实测回填：被测起始 a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过
- **进程探针 vs 契约探针**：`GET /livez` 是已实现的进程存活探针；`GET /api/v1/health`（API-001）是目标就绪契约，代码已挂载真实就绪探测（校验 JWT 配置并检查认证表可读；200 `status=ok` / 503 `status=unavailable`），CSV 已在收口 PR #35 按 8.4 复核签署解除 TODO（标为 `已实现`），不得把 `/livez` 冒充契约就绪能力。
- **任务与需求状态**：任务状态词表为 `未开始 / 进行中 / 待复核 / 已完成 / 阻塞`（定义见基线 6.1）。当前交付计划中 G1-A `待复核`（2026-12-23 复核人已签署，任务正式关闭待 G1 阶段门禁及当前提交真实模型自检重放闭环）、G2-D `待复核`（G2-C 已接 PostgreSQL 仓储、前端真实联调已合入主干，复核签字待完成）、G1-D `待复核`（DTO/样例/隔离测试已随 PR #9 合入主干 `8cc146f`，详见 G1-D 的历史复核记录；G1 阶段门禁未通过）、G3-D `进行中`（PR #20 收藏全栈已实现，原子幂等、FavoriteButton 在途竞态与 DocumentReaderView 路由切换防误删均已修复并有延迟回归，按王祎豪最新复核要求暂记 `进行中`，待王祎豪与曾谞炫复审 Approve 签署，API-016～018 已按基线 8.4 解除 TODO）、G2-C/G3-C/G3-A/G3-B/G1-B/G1-C/G4-A08/G4-A03/G4-C/G5-C 与 G4-B（API-029 PDF 预览已合入，FAQ/标准问维护页等其余部分待继续）共 13 项 `进行中`（与 delivery-plan.csv 一致）；`G4-D` 因资料/通知/头像/纠错代码全部合入主干（头像 PR #39、幂等收尾修复 PR #48 已合入）转 `待复核`，`G4-UX` 因非实验回归（PR #47/#48）与实验不污染真库回归（PR #59，梁展榕已 Approve）全部合入主干转 `待复核`（任务正式关闭待 G4 阶段门禁与复核确认），`待复核` 合计 6 项（G1-A/G1-D/G2-D/G4-D/G4-A13/G4-UX，其中 G4-A13 复核人已改为梁展榕、五接口已随 PR #55 合入并签署解除 `TODO`），`未开始` 6 项（无 `已完成` 任务）。FR 的 `当前结论` 只允许 `未执行 / 通过 / 失败 / 阻塞`；当前为 27 项 `未执行`（含已改回 `未执行` 的 FR-C01）、FR-C02 与 FR-A08 `阻塞`，无 FR 记通过。外部资源缺失或未执行记未执行/阻塞，不计入通过。

## 4. 修改与校验流程（提交前必做）

**推荐统一入口**：在仓库根目录使用纯标准库封装的 `scripts/dev.py`（自动处理 `UV_DEFAULT_INDEX`、Node 24 PATH 前缀校验、`PYTHONIOENCODING=utf-8` 与退出码透传，详细用法见 `scripts/README.md`）：

```bash
python scripts/dev.py doctor        # 只读体检工具链、Docker、node_modules 与 worktree（不读 .env）
python scripts/dev.py ruff          # 后端三处 ruff check
python scripts/dev.py typecheck     # 前端 vue-tsc --build（用 Node 24）
python scripts/dev.py lint          # ruff + 前端 oxlint + eslint
python scripts/dev.py test-offline  # 剥除全部测试 DSN 后跑 ctr/user 无库回归（-- 后可追加 pytest 参数）
python scripts/dev.py test-pg       # 自动拉起一次性隔离 PG 沙箱跑 ctr/user/platform 严格真库回归（0 skipped）
python scripts/dev.py docs-check    # generate_contracts.py --check + check_docs_consistency.py
```

临时自定义命令也可直接用 `pg_sandbox.py run -- <命令...>`（一次性沙箱子进程内自动注入 8 个 DSN 与 `CAMPUSQA_REQUIRE_DB_TESTS=1`，退出码透传、结束自动销毁容器）：

```bash
python scripts/pg_sandbox.py self-check
cd Backend/ctr-client && python ../../scripts/pg_sandbox.py run -- uv run --locked --python 3.13 pytest
```

新建/清理带前端依赖的 worktree 推荐用 `python scripts/worktree_tool.py create --name <目录名> --branch <分支名>`（默认独立离线安装，不建 junction）与 `python scripts/worktree_tool.py remove <路径>`（默认拒绝任何含 junction/symlink 的目录；仅前端 node_modules junction 可显式加 `--prune-junction`）。

以下原有手动命令保留作兼容参考（执行前仍需自行保证环境变量与隔离测试库配置正确）：

在仓库根目录执行（脚本仅用 Python 标准库；运行项目推荐 Python 3.13，文档脚本可由系统 Python 3.14 执行）：

```bash
# 1. 若修改了 docs/Api/api-todo.csv：同步生成两份后端 registry.py 与前端 endpoints.ts，并只读确认
python Backend/scripts/generate_contracts.py
python Backend/scripts/generate_contracts.py --check

# 2. 若接口/任务表字段变化：将 CSV 同步进基线 6.3 与 8.1/8.2 表格，再只读一致性检查（全部检查通过才落盘）
python Backend/scripts/check_docs_consistency.py --fix
python Backend/scripts/check_docs_consistency.py

# 3. 后端代码/生成物变更后运行静态检查与隔离测试（须按 D-24 配置四套测试库；PR #6 历史实测见 G1-C 记录；G2-C 本轮整改（并入 PR #11 前置）隔离实测：管理端 98 passed/0 skipped、用户端 181 passed/0 skipped、平台 96 passed/17 subtests/0 skipped；其中新增文档 API/幂等自动化 2 项、PostgreSQL 仓储 2 项、前端 4 项；前端 type-check/oxlint/eslint/build-only 通过，pnpm 聚合脚本受沙箱 spawn EPERM 限制不写全量 lint/build 成功）
cd Backend/user-client && uv run --locked ruff check app tests && uv run --locked pytest
cd ../ctr-client && uv run --locked ruff check app tests && uv run --locked pytest
cd ../platform && uv run --locked ruff check src tests && uv run --locked --extra migrations pytest

# 4. 前端检查
cd ../../Frontend && pnpm test && pnpm type-check && pnpm build && pnpm lint
```

严格测试模式（缺库配置或集成用例 `skip` 直接失败）：

```powershell
# PowerShell（在对应服务目录执行）
$env:CAMPUSQA_REQUIRE_DB_TESTS = "1"
uv run --locked pytest
```

```bash
# bash
CAMPUSQA_REQUIRE_DB_TESTS=1 uv run --locked pytest
```

四套隔离测试库 DSN 配对（迁移/清理连接 + 运行连接，详见基线 D-24 与各服务 README）：

| 套件 | 迁移/清理连接 | 运行连接 |
|---|---|---|
| user | `A08_USER_DATABASE_URL` | `A08_USER_RUNTIME_DATABASE_URL` |
| ctr | `A08_CTR_DATABASE_URL` | `A08_CTR_RUNTIME_DATABASE_URL` |
| migration | `A08_MIG_DATABASE_URL` | `A08_MIG_RUNTIME_DATABASE_URL` |
| auth | `CAMPUSQA_AUTH_TEST_DATABASE_URL` | `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL` |

规则提醒：

- **测试库护栏（D-24）**：同套两连接须指向同一测试库且账号不同，运行账号必须为 `campusqa_app`；四套测试库目标两两互斥；库名须匹配 `test_*` 或 `*_test`；主机限本机回环或 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 精确白名单（禁止 `*`）；不得与生产目标 `DATABASE_URL`/`CAMPUSQA_MIGRATION_DATABASE_URL` 同 host/port/db。执行破坏性 SQL/downgrade 前校验目标，连接后核对 `current_database()`/`current_user`；`campusqa_app` 无 `TRUNCATE`/`DELETE`（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号）、审计仅 `INSERT`；测试清理使用迁移账号独立 engine。不得把缺少数据库时的 `SKIPPED` 写成全量通过；真实 `PASSED/SKIPPED` 与已完成范围以 [G1-C 验收记录](G1-C-验收记录.md)（2026-12-23 合并前测试树 `e00cb12` 实测）为准。
- 生成文件（两份 `app/api/registry.py`、`Frontend/src/api/generated/endpoints.ts`）**禁止手工编辑**。
- `archive/main-baseline/` 的 08 Word、V3.0 工作簿与课程 PDF **禁止修改**；01～07 Markdown 已按 D-22～D-24 同步密钥命名空间、`/test` 语义与测试库/安全条款。后续改变规则时在本基线正文修改并在附录 C 顺序追加下一个 `D-xx`（当前已用到 D-28，下一个为 D-29），写明原条款与影响的 AC/TC，并同步清理分册旧字面。编号 `API-080` 永久作废不复用。
- 不得提交 `.env`、密钥、个人数据、盲题金标、文件卷产物或临时脚本；`CAMPUSQA_MODEL_ROUTE_KEYS` 与模型密钥只经 Settings 严格校验读取，`apiKeyRef` 仅允许 `LLM_*` 或显式 `DEEPSEEK_API_KEY`/`AGNES_API_KEY`，硬黑名单 `JWT_SECRET`/`DATABASE_URL`/`CAMPUSQA_*`/`A08_*` 绝不读取，所有模型 HTTP 客户端 `follow_redirects=False`。
