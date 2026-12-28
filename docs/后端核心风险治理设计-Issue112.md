# 后端核心风险治理设计（Issue #112）

- **状态**：设计评审草案 v2（按 WYH 2026-12-28 09:04 拍板与 09:50 进度同步修订；待 WYH 复核通过后再实施业务代码/迁移/CSV 状态变更）
- **基线**：`origin/main = 5989195` 起（已含 PR #111/D-28 与 PR #114 真库测试；实现 PR 开工前须再同步最新 main 的迁移 head）；初核见 Issue #112 comment `8143359550`
- **范围**：数值核验语义绑定、混合 PDF 漏页、已发布 FAQ 接入问答主链（与 Issue #115 同一实现切片）、出站个人信息保护、跨会话并发租约限流（本期瘦身，不含完整队列/预算熔断）
- **原则**：先取证后设计；先失败测试后修复；expand-only 演进；隔离 PG16 实测；所有降级/拒绝路径可观测、可审计、可追溯；不得以“模型自觉/前端提示/单会话锁”冒充服务端保障；不留两套有效口径。

## 1. 数值核验：从号码集合升级为“主张—证据语义绑定”（A，第一批并行）

### 1.1 已确认事实

`GroundingVerifier.verify_unit`（`Backend/shared/src/campusqa_shared/rag/verify.py`）仅检查句子数字是否在引用证据数字集合出现、同一数字 ±8 字符窗口方向是否冲突、许可词/词项交集。探针已证明“办理周期 5 天，最多借 10 本”可放行“最多借 5 本”，以及“4 年/6 年”互换仍通过（`8143359550`）。

### 1.2 设计（拍板口径）

- 新增独立 `ClaimBinder`（纯函数、无 IO），**抽取白名单收窄为带明确业务单位/量纲的数值主张**：时间（天/月/年）、金额（元/万元）、数量（本/人/个/项）、绩点、比例/百分比等。
- **明确排除**：条款序号（第 X 条/款/轮/项）、文号（莞工〔2023〕57 号等）、纯编号/编号串、日期中的序数等不进入 `ClaimAtom`，不得因白名单外文本被误拒。
- 每个原子事实 `ClaimAtom{subject, action, value, unit, comparator, condition, scope}`；支持中文数字与阿拉伯数字规范化、单位族换算与常见比较词（最多/至少/不超过/不低于/以上/以下等）。核验从“数字出现过”改为**同一原子事实槽位对齐**：值、单位、动作、对象/适用范围、条件/时点必须有绑定；冲突或无法唯一绑定才判不通过，禁止跨句、跨条款挪用数字。
- **失败语义仅作用于含数值/数量比较主张的句子**：绑定冲突/无证据数字 → 既有句级 `blocked` → 业务收敛 `partial`/`refused`，**不得产生技术 `error`**；普通不含数值主张的政策描述句不得因 `ClaimBinder` 解析失败而拒答。`reasonCode` 优先沿用现有契约值（如 `unsupported_number`），确需新增枚举先同步契约文档/生成物并独立评审。被拦截句走既有 `blocked` 收敛公式，不改 SSE 结构。
- 表格/列表型证据允许多个同主体行，但必须同主体同列绑定；歧义时保守判该数值句不通过，不猜。
- **误拒控制**：用当前公开非盲开发集给出正常改写句的误拒率上限作为 A 切片验收门禁（由实现 PR 提案数值并由负责人/评审确认），不允许为拦截错配把正常回答大面积打成 `partial/refused`。

### 1.3 测试与验收

- 纯函数对抗集：金额、天数、单位（万/元、天/月/年）、受益对象、年级/校区、截止日期互换；多引用拼接不得互补；同主体同单位同义改写保留通过；条款序号/文号/纯编号/日期不误伤。
- 真 PG SSE：错误数值结论被既有 `blocked` 拦截为 `partial`/`refused`（非技术 `error`）且不输出错误事实句；正确改写仍 `answered`；不存在的数字仍 `unsupported_number`。
- 先提交当前实现必失败的测试，再实现；全量 contract + 隔离真 PG 0 skipped；报告公开非盲开发集误拒率。

## 2. 混合 PDF：逐页提取状态与发布门禁（B，第三批，与 D-28 发布链合并）

### 2.1 已确认事实

`Backend/ctr-client/app/modules/documents/parsing.py::_parse_pdf` 仅追加有文本的页（L74-75），只有所有页均无文本才抛 `OCR_REQUIRED`；`ParsedDocument` 无总页数/逐页状态。2 页探针（文本页+无文本页）只返回 page1 且无错误（`8143359550`）。

### 2.2 设计（拍板口径）

- 解析结果扩展：`pageCount`、`pages[{pageNo, charCount, status: text|no_text|ocr_supplemented, source: extracted|ocr|manual_confirmed}]`、`missingPageNumbers`；无文本页不再静默丢弃；`chunks` 分块格式不变。
- 持久化：`document_versions` 新增可空 JSONB 解析报告（报告版本、总页数、逐页状态、生成时间、缺页清单哈希），expand-only、旧代码忽略新增列可运行；解析报告不含正文。
- **发布门禁入参（唯一）**：`API-037` 在现有 `If-Match`/`Idempotency-Key` 头不变的前提下，请求 **body** 新增可选字段：
  - `missingPagesConfirmed: bool = false`
  - `missingPagesDigest: string | null`（客户端展示的缺页清单/版本绑定摘要，由解析报告确定）
  - `missingPagesConfirmReason: string | null`（确认原因）
  `missingPagesConfirmed=true` 时必须同时提供与当前版本 `version_no` + `missingPageNumbers` 清单哈希完全一致的 `missingPagesDigest` 与非空原因；不一致视同未确认（防旧确认串/换版后沿用）。实现 PR 同步 OpenAPI/CSV 备注与前端生成物，接口总数 84 与实现状态不变。
- **错误码唯一**：未确认缺页或确认串失配时 `API-037` 返回 **422**，单一业务错误码 **`PUBLISH_PAGES_INCOMPLETE`**，字段明细返回缺页清单；不写“422/409”二选一。无缺页（`missingPageNumbers=[]`）按现有发布链正常执行。
- **事务与审计**：解析器禁止补空文本占位块；有缺页的草稿可保存但不可直接发布（OCR 补齐为后续能力）。校验在发布事务内、获取版本行锁后读取同一版本行的解析报告执行（防 TOCTOU），并与 D-28 的发布元数据门禁合并为**同一发布检查链**；确认人/时间/原因/`version_no`/缺页清单/摘要写入审计与版本确认记录；重解析或新版本自动生成新报告并使旧确认失效。
- OCR 补齐/新版重解析后重新生成报告；任何换版/重解析都需要重走门禁。前端发布前展示缺页状态与确认弹窗（D4 配套）。

### 2.3 测试与验收

- 解析单测：纯文本、纯扫描（全空→`OCR_REQUIRED`）、混合（文本+无文本→报告缺页且不误当成功）、损坏/加密边界。
- 真 PG：混合页文档未确认时 API-037 返回 422 `PUBLISH_PAGES_INCOMPLETE`、`publish_status/current_version` 不变；确认串错误/旧版本摘要/缺原因同样拒绝；合法确认后成功且审计含确认人/时间/原因/清单/摘要；重解析/新版本后旧确认失效；`campusqa_app` 运行角色最小权限。
- 与 D-28 元数据门禁组合测试：两项门禁在发布事务中同链执行、锁后读取同一版本行、失败不动指针；旧代码在 expand schema 上读写兼容。
- 先失败测试后实现，隔离 PG16 0 skipped。

## 3. 已审核 FAQ 接入学生问答主链（C，第二批，与 Issue #115 合并同一实现切片）

### 3.1 已确认事实

`chat/` 与 `shared/rag/` 无 FAQ 读取/匹配代码；`faqHitThreshold` 仅配置定义/校验无消费点；后台 FAQ 审核/发布未进入 `ask_service`。Issue #115 已由 WYH 登记同一缺口（`origin/main=ef766c2`）。

### 3.2 设计（复用既有契约，不另起一套）

- 在 `ChatAskService` 的改写/检索前增加 `FaqMatchStage`（服务层端口 + 仓储），与 API-010 负责人 WYH 共用设计，**本切片即 Issue #115 的实现切片**：
  1. 只匹配 `status='published'`、未删除（软删/停用）、所属来源文档/版本仍为当前有效版本且有效期/适用范围通过的 FAQ；一律不物理 DELETE（`chat_messages.faq_id` 为 `ON DELETE RESTRICT`）。
  2. **匹配路径写死**：精确匹配走 `normalized_key`；近似匹配用 `faqs.embedding vector(1024)` + 现有 BGE 查询向量余弦相似度，阈值消费 `faqHitThreshold`（当前默认 0.92，不为凑命中盲目下调）；真库给出命中分布证据。嵌入服务不可用时只跑精确命中并在内部 trace 记 `skipped`，**不得让 FAQ 故障把主链拖成 503**。
  3. **多轮保护**：`usedTurnSeqs` 非空 / FrameResolver 继承上下文槽位 / clarify 续答（本句 `clarifiesMessageId` 或进行中澄清）时跳过独立 FAQ 直答，防止“那需要什么材料”脱离主题误命中。
  4. **复用既有落库/输出契约**：命中走 `chat_messages.faq_id` + `trace.path='faq_direct'`；对外 API-052 复用既有 `path='faq_direct'`、`faqId`、`reason='faq_direct_answer'`，**不新增平行 `faqMatch{}` 白名单字段、不扩已签署的 API-052 白名单**；排障所需命中明细（score/sourceVersion/skip reason 等）写内部 `trace` JSONB。
  5. **写入时机写死**：在 `FINALIZE_DONE_SQL` 的 `streaming→done` 同事务写入 `faq_id + trace`（推荐、改动最小）；如实现选择在 `INSERT_ASSISTANT_SQL` 预写，则必须先把 FAQ 阶段前移到建行前。二者二选一后在实现 PR 写死；`status='done'` 后绝不再改 `faq_id`/trace。
  6. **引用与护栏闭环**：命中后用 FAQ `chunk_ids` 读取有效块生成标准引用快照，写入 `message_citations` 链路并与 `path='faq_direct'` 的 trace 页一致；FAQ 答案先过数值语义核验（A）与敏感词/安全护栏，若被拦截 → 内部 trace 记录并**回退正常 RAG 生成**，不输出未过校验文本。
  7. **热度 AC-A06-03（含权限与自计数前置条件）**：复用单会话 `SESSION_BUSY` 互斥 + finalize 事务内查询同 `session_id` 是否已有 `status='done' AND faq_id=该值` 的**其他消息**（必须显式 `id <> 当前助手消息id`，或先排除当前消息；否则首命中会把自己判作已计数）再决定 `hit_count+1`；同会话同 FAQ 只加一次，无需新建去重表。**权限前置**：`0014_faqs.py` 中 `campusqa_app` 对 `faqs` 的 UPDATE 是列级清单且**不含 `hit_count`**，直接更新热度会因缺列权限导致整个 finalize 事务回滚；C 切片必须新增一份**可回滚的最小列权限迁移**（仅 `GRANT UPDATE (hit_count) ON public.faqs TO campusqa_app`，不改历史迁移 0014、不授整表 UPDATE；downgrade 仅 `REVOKE UPDATE (hit_count)`），或经评审的等效受控计数入口；仅**条件更新成功**（`UPDATE ... WHERE id=$faq_id AND status='published' ... RETURNING hit_count`，返回行非空）才计入/累加；取消、失败、被回退的 finalize 不增加热度。
  8. 文档换版/停用使旧 FAQ 失效的既有规则继续生效，读取时二次校验当前版本，禁止缓存旧版本答案；接口/配置变更先同步 OpenAPI/CSV 备注/前端生成物（不改 84 接口总数与实现状态）。
- 配置：`faqHitThreshold` 真正消费；若需灰度开关，使用 `RagConfig` 新增可选字段并默认向后兼容，任何新字段先文档/生成物同步与独立评审。

### 3.3 测试与验收

- 真 PG：已发布 FAQ 精确命中 / 近似阈值（等于、低于）命中→SSE 直接返回审核答案、`path=faq_direct`、`faqId` 与 `message_citations` 一致；换版/停用/软删后旧 FAQ 立即 miss 并回退正常 RAG；未审核/draft/不存在当前版本不命中；内部 trace 记录 hit/miss/stale/skipped（embedding 不可用不 503）。
- 多轮/澄清保护：`usedTurnSeqs` 非空或 clarify 续答时跳过 FAQ 直答；`clarifiesMessageId` 场景验证。
- 热度（`campusqa_app` 隔离库）：验证最小列权限迁移对 `hit_count` 的列级 UPDATE 可用、其他系统列/整表 UPDATE 仍被拒（不授整表）；首次命中 +1、同会话再次命中仍为 1、新会话命中为 2；查询排除当前助手消息（首命中不自判已计数）；取消、断流、异常/回滚不增加；核对 `faq_id` 与 `trace.path='faq_direct'`；迁移 upgrade/downgrade 的列级权限回滚测试。
- 安全交叉：FAQ 答案含错误数值被 A 拦截后回退正常 RAG；含用户 PII 的内容受 D 守卫；不输出未过校验文本。
- 与 Issue #115 的 AC-A06-01/02/03 验收归同一实现切片；先失败测试后实现，隔离 PG16 0 skipped。

## 4. 出站个人信息（PII）：服务端统一脱敏守卫（D，第一批并行，隐私止血优先）

### 4.1 已确认事实

`build_prompt_messages` 仅 `html.escape`；探针证明本轮手机号/学号/邮箱/身份证与历史 PII 原样进入出站 messages；重试复用同一 messages（`8143359550`）。

### 4.2 设计（拍板口径：默认脱敏，非整单阻断）

- **统一入口**：在 LLM 端口边界的实际类 **`LlmRouter`（`campusqa_shared/llm/llm_router.py`）与 `OpenAICompatibleChatClient`（`openai_chat.py`）** 请求组装前设唯一 `OutboundContentGuard`；所有出站调用（本轮 question、history、evidence、自动标题生成、查询改写/重试/备用路由、流式/非流式）**全部经过同一守卫入口**，禁止旁路 transport 直连外部端点。
- **策略默认**：确定性**不可逆占位替换（redact）继续服务**，不做整单阻断报错；仅在规则无法覆盖的高风险导出行为才受控拒绝。占位符为不含数字的类型标识（如 `<手机号已脱敏>`），**不得采用 `[n]` 格式，不能干扰引用编号解析/数值核验**。
- **类别与精确规则**（写入实现契约）：
  - 学号：按校方学号长度与上下文（学号/学生编号/“学号：”等）约束，避免误伤普通编号；
  - 手机号：中国大陆手机号加数字边界断言，不匹配更长编号/日期/金额的一部分；
  - 身份证：必须通过 GB 11643 校验位与长度/出生日期合法性；
  - 邮箱、银行卡号：对应格式与 Luhn/长度校验（银行卡按校方规则）；
  - 日期、金额、条款号、文号不误替换。
- **evidence 与公开政策办公电话**：所有出站 messages 统一经过守卫入口；其中 `evidence` 是已审核公开政策片段，其**公开办公/咨询电话作为政策内容保留**（不做手机号类脱敏，避免丢失办事信息、破坏数值核验），但 evidence 中可判定的个人学号/身份证/银行卡/个人邮箱等仍按规则处理；用户来源文本（本轮问题、history 中的用户/助手文本、含用户原文的改写/标题输入）的手机号/学号/身份证/邮箱/银行卡一律脱敏。每次出站以来源标签决定规则表，来源标签由服务端构造，不由模型/用户控制。
- **重试/备用**：守卫位于重试/备用路由之前，重试复用已守卫后的 messages；system 仅限纯固定规则模板不过守卫，凡嵌入用户原文的字段一律过守卫。
- **审计/提示**：审计只记录命中类别、次数、动作（redact/block）、请求 ID 与哈希，不落原值；前端输入附近明示数据去向与敏感信息提示，服务端守卫为最终权威。
- 配置与告警：规则/开关通过受控配置/Settings（不进 CSV），变更审计；命中/阻断/误伤告警指标纳入运维。

### 4.3 测试与验收

- 单测：合成 PII 矩阵（本轮、history、evidence、自动标题、重试、备用路由、流式/非流式）断言出站请求体不含用户来源原值；政策 evidence 的公开办公电话不被误脱敏；日期/金额/条款号/文号不误伤；占位符不破坏 `[n]` 解析与数值核验；无 PII 文本逐字不变。
- 真 PG/契约：题面含 PII 的请求走脱敏后正常服务或受控拒绝，SSE/DB 状态符合约定；审计/trace 无原值；重试/备用只发经守卫的 messages。
- 先失败测试后实现，隔离 PG16 0 skipped。

## 5. 跨会话并发保护：本期仅原子租约槽限流（E，第四批，瘦身）

### 5.1 已确认事实

`ask_service.py:499-509` 仅按 `session_id` 检查 `streaming` 消息并返回 `SESSION_BUSY`；chat 与 RAG 配置无用户跨会话并发/全站并发限制。多会话可绕过单会话 busy。

### 5.2 设计（拍板口径，不做完整公平队列/位置 SSE/预算熔断）

- 新增 `AskCapacityGuard`（服务端强校验；PG 事务内原子预约槽，适配多 worker）：
  - **默认值**：单用户并发 **2**、全站生成并发 **8**；租约 TTL **60s**，复用现有流式心跳续租。
  - **状态/生命周期**：获取前检查单用户+全站槽；成功即持有租约；所有终态（正常完成、用户取消、SSE 断流、异常/超时）在 finally 释放；过期租约由兜底回收（周期清扫或原子过期回收）并计数，保证槽最终可复用、无泄漏。
  - **超限失败语义**：快速失败返回 **429** + `Retry-After`，错误码区分 **`USER_CONCURRENCY_LIMIT`** / **`GLOBAL_CONCURRENCY_LIMIT`**；前端提示“当前咨询人数较多，请稍后重试”并可手动重试；不新增 SSE 排队位置/等待事件，不隐式排队，确保正常连接仍满足 **AC-U02-01 1 秒内显示阶段**。不改变只读/健康检查。
  - **预算熔断本期只留配置项与计量字段，默认关闭**，待有真实 usage 成本数据后另开评审；不实现预算自动熔断。
  - **保留单会话 busy 锁为第一层**；`AskCapacityGuard` 为第二层跨会话/全站保护。预约记录不含正文/PII；单会话 busy 与槽获取顺序/释放需防死锁与重复释放（幂等）。
- 指标：单用户/全站持槽数、拒绝计数（按错误码）、过期回收数、释放失败/重复释放计数；不记录正文。

### 5.3 测试与验收

- 真 PG 多会话并发：同一用户多个 session 第 3 个并发触发 `USER_CONCURRENCY_LIMIT` 429；全站超过 8 个不同用户并发触发 `GLOBAL_CONCURRENCY_LIMIT` 429 带 `Retry-After`；透传单会话 `SESSION_BUSY` 不变；另一正常用户不被永久饿死。
- 取消、断流、异常、完成、租约 TTL 过期：槽最终释放/回收且可再次使用；重复释放幂等、无泄漏；释放竞态测试。
- 正常请求（未超限）阶段首帧时间仍满足 AC-U02-01 的 1 秒要求；不新增 SSE 排队事件；超限不进入生成、不产生消息/费用。
- 先失败测试后实现，隔离 PG16 0 skipped；预算仅配置/计量字段默认关闭的测试。

## 6. 实施顺序与评审门禁（已按 WYH 拍板）

1. **本设计先评审定稿**：负责人拍板口径已在本文写死；请 WYH 复核后合并；PII 隐私策略、预算数值等不再留实现时猜。设计合并后按切片独立 PR 实施，不关闭 Issue #112；FAQ 切片同时承 Issue #115（不另起第二套 FAQ 路径）。
2. **第一批（并行，隐私止血与可信事实优先）**：
   - **D：OutboundContentGuard（脱敏，默认开启）**（`LlmRouter`/`OpenAICompatibleChatClient` 统一入口，含本轮/history/evidence/标题/重试/备用）。
   - **A：ClaimBinder 数值语义绑定**（白名单单位/排除序号文号/仅数值句 blocked→partial/refused/误拒率门禁）。
3. **第二批**：**C：FAQ 主链**（与 Issue #115 合并同一实现切片，复用 `faq_id`/`faq_direct`/`FINALIZE_DONE_SQL`，精确+embedding 近似、多轮保护、安全回退、热度去重）。
4. **第三批**：**B：混合 PDF 缺页门禁**（与 D-28 发布元数据门禁合并为同一发布检查链；422 `PUBLISH_PAGES_INCOMPLETE`；body 确认串绑定 version_no+缺页清单摘要）。
5. **第四批**：**E：原子租约槽限流**（单用户 2/全站 8/租约 60s；429 快速失败；不排队、不扩 SSE；预算默认关闭仅配置/计量）。
6. 每个 PR 必须：先提交当前实现失败的测试、再修复；离线 + 隔离 PG16 严格 0 skipped；不连接生产/共享库、不触碰盲题/金标；接口总数 84、`api-todo.csv` 实现状态与任务状态不在设计阶段变更；DTO/迁移/配置变更先同步 OpenAPI/CSV 备注/生成物并独立评审；trace/审计/可观测指标更新与测试同步。实现开工前同步最新 main 的迁移单 head。

## 7. 不在本设计内自动完成的事项

- 不修改任何代码/迁移/CSV/任务状态；不关闭 Issue #112 或 Issue #115。
- 本设计等同架构与失败语义评审范围，不等同代码实现验收；FAQ 热度/命中、PII 规则、并发阈值与任一实现 PR 仍需各自门禁与隔离真库证据。
