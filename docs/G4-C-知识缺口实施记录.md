# G4-C 治理与知识缺口实施记录

> 状态：**进行中**（PR #14 已合入 `main`，merge commit `2006629`；PR #33 自动缺口事件聚合已合入 `main`，merge commit `35130c6`；后续 `correction` 自动触发补强在分支 `feat/g4c-correction-gap`（基于 PR #42 head `f2bca70`，待 PR #42 与本补强合入及复核签字））。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，不改变 FR 验收结论。
> 阶段门禁说明：G4-C 计划前置为 `G3 已验收`，当前 G3 尚未验收；本轮属项目负责人要求的并行提前准备，正式阶段放行口径待项目负责人确认。

## 1. 范围与分工边界

本分支实现梁展榕名下 7 个接口（相对主干新增挂载 7 项），按 D-11 分工**不包含** API-054（标记处置）、API-055/056（纠错查询与裁决，归曾谞炫）及 API-052（检索 trace，归王祎豪）。P1 预留表 `corrections/quality_marks` 已在 `0006` 建立，其中 API-051/053 在本分支落地。

- **新增挂载 7 项接口**：`API-051`、`API-053`、`API-057`、`API-058`、`API-059`、`API-060`、`API-061`。
- **迁移 `0008_knowledge_gaps`**：`down_revision=0007_favorites`（按拍板排在 #20 `0007_favorites` 之后），线性链尾部 `0006_feedbacks_quality → 0007_favorites → 0008_knowledge_gaps`，唯一 Alembic head `0008_knowledge_gaps`。`knowledge_gaps` 新增 `claimed_at timestamptz` 稳定认领时间列，运行角色 `campusqa_app` 授 `SELECT/INSERT/UPDATE`；`gap_occurrences` 为只追加发生事实，仅授 `SELECT/INSERT`（无 UPDATE/DELETE/TRUNCATE）；无任何新表 DELETE/TRUNCATE 授权。

## 2. 接口实现要点

- **API-051 `POST /admin/qa-records/{messageId}/mark`**：管理员 UUID `Idempotency-Key` 必填（缺失/非法/重复头 400），走 `operation_keys` 协议幂等（同键同体回放 201、异体/处理中冲突、失败释放）。`reason` 白名单 `inaccurate/incomplete/off_topic/bad_citation`、`note` 选填 ≤1000（非法 422）。仅未软删会话中的助手消息可标记（用户提问、软删会话消息、不存在均 404）。同一回答同一原因存在开放标记返回 409 `MARK_EXISTS`（含并发唯一索引冲突在 `_db` 外层统一捕获转换，杜绝漏出 `CONFLICT`）。写 `quality_mark.create` 审计。
- **API-053 `GET /admin/quality-marks`**：管理员按 `status`（open/resolved）、`reason`（四值白名单）交集筛选分页，按创建时间与 ID 倒序；非法筛选 422；成功查询写 `quality_mark.list` 审计。标记处置 `PATCH`（API-054）由曾谞炫实现，本分支不挂载。
- **API-057 `GET /admin/audit-logs`**：管理员按 `actorId/action/from/to` 交集筛选分页（北京时间日期日界），倒序分页；非法筛选 422。脱敏分两层：① 键名匹配 password/secret/token/authorization/cookie/apiKey/jwt 等替换 `[REDACTED]`；② **字符串内容正则脱敏**：手机号（`1[3-9]` 11 位）、8～10 位连续数字（学号/证件号）、JWT（`eyJ...` 三段）、`Bearer` 令牌、`sk-` 密钥串均替换为占位符，超长文本截断。所有审计行（含 `idempotency.result`）均在列表中保留展示、不隐藏记录；幂等结果行因缓存的是完整业务响应正文，detail 仅返回 `statusCode` 与 `redacted=true` 说明，不直接回显缓存正文。
- **API-058 `GET /admin/gaps`**：按 `status/topicId/from/to` 交集分页，按未删会话有效 done 助手的不同 `message_id` 频次降序、最近触发与 ID 倒序。只返回脱敏摘要、主题、频次、状态、负责人、revision、时间与更新时间，不返回学生身份或完整提问。成功查询写 `gap.list` 审计。
- **API-059 `POST /admin/gaps`**：OpenAPI 显式声明 `201` 成功与 `200` 合并响应模型（均 `GapDetail`）；UUID `Idempotency-Key` 必填。
  - 来源必须是未删会话 `status=done` 的助手消息，否则 404；`topicId` 必须引用启用主题，否则 422。
  - **明确排除 `clarify` 与 `unsupported`**，返回 422（单纯澄清与个人超范围请求不计入知识缺口）；非 `refused/partial` 的回答必须伴随点踩、纠错或开放低质量标记信号之一，否则 422。
  - 标题在入库前执行校验与脱敏（去除控制符、长度 ≤200；手机号/学号/证件号/邮箱/JWT/Bearer/sk- 密钥替换占位符；纯手机号或脱敏后不足 2 个有效字返回 422），归一化键按脱敏后摘要计算（仅手机号不同的同义标题归并为同一缺口）。
  - 并发独立贡献采用 `INSERT ... ON CONFLICT (topic_id, normalized_key) DO UPDATE` 原子行锁归并，结合 `gap_occurrences` 的 `ON CONFLICT DO NOTHING`：同主题同归一键的多并发请求（不同 `Idempotency-Key`）全部自动合并，一个 201、其余 200，不再把唯一冲突（409）抛给客户端手工重试；`revision` 仅在新增有效 occurrence 时递增。原因归为 `down/correction/refused/partial/quality` 之一。写 `gap.create/gap.contribute` 审计。
- **API-060 `GET /admin/gaps/{id}`**：返回脱敏列表字段加 `messageIds`、稳定认领时间 `claimedAt`、`resolution`、`verification`（含复测消息 ID、outcome、引用数、说明与验证时间）、验证/关闭字段，以及由 `audit_logs` 派生的 `history`（含每次状态迁移前 `before` 的 status/resolution/verification 快照，保留前后验证结论与出处）。前端 `AdminGapsView` 选中与状态变更后均调用本接口刷新详情。
- **API-061 `PATCH /admin/gaps/{id}`**：`If-Match`（gap.revision）必填，缺失/非法 400，不符 409 `REVISION_CONFLICT`；`note` 必填 ≤1000。
  - 严格状态机：`open→working`、`working→verified`、`verified→closed` 或 `verified→working`（复测不通过）、`closed→open`（重开）；其余跳转 409 `INVALID_TRANSITION`。
  - **稳定认领时间**：进入 `working`（含 verified 退回 working）时记录 `claimed_at=当前时间`，重开回 `open` 时清空；新贡献（`contribute`）只推进 `last_seen_at/updated_at/revision`，**不会推进 `claimed_at`**。
  - `verified` 必须提供 `verificationMessageId`，且复测回答必须满足：提问与回答均在 `claimed_at` 之后产生（`q.created_at > claimed_at` 且 `m.created_at > q.created_at`）、提问主题与缺口一致、`status=done`、`outcome='answered'` 且有 ≥1 条引用；同时要求复测提问与原问题最长公共子串 ≥4 且与缺口摘要最长公共子串 ≥4（证明重放了原问题核心与适用条件，而非同主题无关问题）。任一不满足返回 422。
  - **可审计复测请求与结果绑定**：验证通过时在同事务内先写入 `gap.verify` 审计（`stage='request'`，记录 `claimedAt`、原问题、复测提问、提问/回答生成时间，返回审计主键 `verifyRequestId`），再写 `gap.verify`（`stage='result'`，携带同一 `verifyRequestId`、`messageId`、`outcome`、引用数与 `passed=true`）审计，并在 `verification` 对象中保存 `verifyRequestId` 与 `claimedAt`。API-057 可用 `action=gap.verify` 查询这两条成对记录，`history` 同样可见。
  - `closed` 保留验证证据；退回 `working` 或重开 `open` 清空本轮 `verification/resolution/verifiedBy/verifiedAt/closedAt`，但 `gap.transition` 审计的 `before` 完整保留旧状态、resolution 与 verification 对象快照。每次原子递增 `revision` 并写审计。

## 3. 前端真实接口对齐（本分支）

- **`AdminReviewView.vue`**：已对齐真实列表/详情 DTO；标记 `reason` 严格使用后端四值白名单 `inaccurate/incomplete/off_topic/bad_citation`（默认 `inaccurate`），提交 `POST /qa-records/{id}/mark` 携带 UUID `Idempotency-Key`（同内容重试复用同键）；API-054 处理与 API-052 trace 在真实模式明确禁用/占位，不发必败请求。
- **`AdminGapsView.vue`**：真实列表按 `status/topicId/from/to/page/pageSize` 查询（关键词仅对当前已加载真实行本地过滤，placeholder 明确标注）；选中或变更后调用 **API-060** 获取详情，展示 `history` 中变更前的验证结论（`verification.messageId/outcome` 与 `resolution`）及出处信息；create/PATCH 带幂等键/`If-Match`。

## 4. 验证记录（隔离真实环境，2026-12-24）

- 复审补充实现：稳定 `claimed_at`（不受新贡献 `updated_at` 干扰）、标题校验与内容级脱敏、唯一约束 `ON CONFLICT` 并发自动归并、复测原问题/适用条件子串约束与 `gap.verify`（request/result 成对、`verifyRequestId` 绑定）审计记录；新增 `test_gap_title_redaction_stable_claim_and_concurrent_merge` 覆盖手机号标题脱敏合并、纯手机号拒绝、新贡献后 `claimedAt` 不变、无关复测 422、`verifyRequestId` 关联与 API-057 查询、6 路不同幂等键并发贡献（`[201,200×5]` 全部成功且频次=6）。
- **合并真实主干后的最终分支验证（`feat/g4c-governance-gaps`，head `bd35e7a`，第二父 `origin/main` `61f07aa`）**：
  - 第一次合并 `1c1416c`（`14f75f4`）后，#24 已合入修复主干 #21 的测试污染；随后 #25/#26 合入使 `main` 再推进至 `61f07aa`，再次 merge 为 `bd35e7a`，冲突仅 5 份 README/基线文档（无迁移/代码冲突），以主干为底保留 #16～#26 全部状态后仅叠加 G4-C；`test_favorites_postgres.py` 旧 `0007_favorites` 断言已在 `14f75f4` 同步为 `0008_knowledge_gaps`。
  - **运行态计数（合并后按端点集合核对）**：全局 **45 项已挂载 + API-025～028 4 项真实仓储 + 35 项受保护 501 = 84**（用户端 14 挂载 + 4 查库 + 13 个 501 = 31；管理端 31 挂载 + 22 个 501 = 53）。
  - **Alembic（隔离 PG16 干净 schema，真实分支执行）**：`alembic heads` 单行 **`0008_knowledge_gaps (head)`**；`alembic upgrade head` rc=0；`downgrade 0007_favorites` 后 `current=0007_favorites`；再次 `upgrade head` 后 `current=0008_knowledge_gaps`。迁移 `0008_knowledge_gaps`（`down_revision="0007_favorites"`，新增 `claimed_at`）未改。
  - **`ctr-client`**：Ruff 通过；`pytest -o addopts='' -q` → **108 passed / 0 skipped**（71.99s）。
  - **`user-client`**：Ruff 通过；全量 `pytest -o addopts='' -q` → **477 passed / 0 skipped**（84.59s，含 #21 SSE、#20 收藏、#25 分类导航与 #26 API-028 文档详情及 #24 夹具修复后的全绿）。
  - **前端**：`pnpm type-check` 通过；`pnpm test --pool=threads` **18 files / 117 passed**（连续两次复跑通过，其中本分支 `AdminGapsView.spec.ts` 5 项与 `AdminReviewView` 幂等/白名单断言均包含在内）。
  - `generate_contracts.py --check` 与 `check_docs_consistency.py` 通过（84 API、25 任务、29 FR / 133 AC / 62 TC、D-01～D-26 连续）。
- 历史说明：在 `1c1416c` 上首次合并后的 `14f75f4` 实测 ctr 108/0、user 448/1（唯一失败即主干旧 #21 测试污染，已由单独修复 PR #24 `fix/chat-ask-test-cleanup`/`481c94f` 合入解决，非本分支代码问题）。

## 5. 尚未闭环

1. 用户提交的待审纠错文本不自动入缺口（AC-U07-02）；**管理员裁决确认错误依据**的自动聚合已由后续分支 `feat/g4c-correction-gap` 在 API-056 `status=accepted` 裁决事务内接入 `correction`（仅 `accepted` 触发；`pending/rejected` 与 `clarify/unsupported` 不登记；待 PR #42 与本补强合入及复核签字）。
2. API-052（trace，王祎豪）、API-054～056（曾谞炫）及真实会话/流式问答主链不在本分支；组件测试不等同真实浏览器+后端全栈人工走查。
3. 真实 BGE-M3/重排模型与 ≥30 份核验公开语料仍未提供；G4-C 跨阶段提前准备的放行口径、复核签字与 CSV 状态解除均未完成。

## 6. 自动缺口事件聚合补强（`feat/g4c-auto-gap-events`，已随 PR #33 合入 `main` `35130c6`）

- **共享实现**：新增平台模块 `Backend/platform/src/campusqa_platform/gap_events.py`（`record_auto_gap_event` / `record_auto_gap_event_safe`），不改迁移、不改 API 计数与 CSV 状态。
- **接入真实事件（3 条已接线，均在既有业务事务内同一连接执行）**：
  - G3-A 真实问答 `ask_service._finalize_done_frames`：`finalize_done` 实际生效终态为 `outcome=refused/partial` 时自动写入 occurrence（`reason=refused/partial`）；`clarify`、`unsupported`、系统 `error`、`cancelled`、被取消/失败未落终态的回答不自动归入。
  - API-014 点踩 `feedback.service.submit_feedback`：本人对未删会话已完成助手回答实际从非 down 改为 `down` 时写入 `reason=down`；同票重放、up 投票、撤票不新增；历史已记发生事实只追加，不因后续改票/撤票物理删除（`gap_occurrences` 仍仅 `SELECT/INSERT`）。
  - API-051 低质量标记 `qa_records.service.create_quality_mark`：管理员新建开放质量标记成功后自动写入 `reason=quality`；同一回答多个不同原因质量标记只产生一条 quality occurrence（唯一键 `(gap_id,message_id,reason)`）。
  - `correction` 仅在管理员确认错误依据后触发，见第 5 节，不因用户待审提交而自动登记。
- **聚合与脱敏规则**：仅接受未软删会话中 `status=done` 且 `outcome ∈ answered/refused/partial` 的助手消息；`refused/partial` 还必须与真实终态一致，`down` 必须仍是当前 `feedbacks.type='down'`，`quality` 必须有开放质量标记；主题取提问 `q.topic_id`（兜底回答 `m.topic_id`）且必须启用，否则跳过；摘要取提问文本，NFKC、去控制符与首尾空白、≤200 字，手机号/18 位身份证/邮箱/JWT/Bearer/`sk-` 密钥替换占位符，纯标点或脱敏后无有效内容跳过；`normalized_key` 与 API-059 手工路径同规则。按 `(topic_id, normalized_key)` 使用 `INSERT ... ON CONFLICT DO UPDATE` 原子归并，`max(last_seen_at)` 保留最近时间，`gap_occurrences` 使用 `ON CONFLICT DO NOTHING`；仅新增有效 occurrence 才递增 `revision` 并写 `gap.create`/`gap.contribute` 审计（detail 带 `source=auto` 与 `reason`）。
- **失败隔离**：自动聚合在嵌套 savepoint 中执行，异常只记 warning 并回滚该 savepoint，不阻断问答终态、点踩或质量标记主业务提交。
- **本轮隔离真库验证（分支 `feat/g4c-auto-gap-events`，PostgreSQL 16.16 + pgvector 0.8.6 + pg_trgm 1.6，D-24 独立库干净 schema，`CAMPUSQA_REQUIRE_DB_TESTS=1`）**：
  - 平台：Ruff 通过；`106 passed / 7 skipped / 17 subtests`（7 项为离线环境预期；新增 `tests/test_gap_events.py` 4 项脱敏/规范化纯函数回归）；
  - 管理端：Ruff 通过；全量 **193 passed / 0 skipped**（`test_qa_records_api.py` 增加质量标记自动归并、同回答多原因只记一次、revision 不重复递增断言）；
  - 用户端：Ruff 通过；全量 **564 passed / 0 skipped**（`test_chat_ask_postgres.py` 增加真实 partial/refused 自动 occurrences 且 clarify/unsupported 不入断言；`test_feedback_api.py` 增加点踩自动 down occurrence、同票重放不重复断言；并补充 G3-A/反馈夹具清理自动 gap 审计与 topic FK）；
  - `test_pg06`/`test_pg08`、`test_feedback_vote...`、`test_quality_mark_create...` 均随各自全量套件通过；无新增迁移，Alembic 保持 `0009_standard_questions` 单 head。
- **未闭环（更新）**：API-055/056 已由 PR #42（`f2bca70`）实现并获 DGLZR 复核 APPROVED（待合入）；`correction` 自动触发见第 7 节；自动聚合补强未变更 CSV 状态。

## 7. `correction` 自动缺口触发补强（`feat/g4c-correction-gap`，基于 PR #42 `f2bca70`，待合入）

- **共享规则扩展**：`campusqa_platform.gap_events.AUTO_GAP_REASONS` 纳入 `correction`；`record_auto_gap_event` 仅当未删会话中助手消息为 `status=done`、`outcome ∈ answered/refused/partial`、主题启用，且 `corrections` 存在 `status='accepted'` 记录时写入/归并 `knowledge_gaps` 与 `gap_occurrences(reason='correction')`；`pending`/`rejected` 纠错、`clarify/unsupported`、error/cancel 不自动登记。仍使用提问脱敏摘要与规范化键、`(gap_id,message_id,reason)` 去重、仅新增 occurrence 才递增 revision 并写 `gap.create/gap.contribute` 审计（`source=auto`）。
- **API-056 接入**：`governance.service.patch_correction` 在管理员裁决 `status='accepted'` 时，于更新 `corrections`、通知与 `correction.accept` 审计的**同一事务**内调用 `record_auto_gap_event_safe(..., reason='correction', actor_id=actor_id, request_id=request_id)`；`rejected` 不调用；自动旁路在嵌套 savepoint 中执行，异常只记 warning 不阻断裁决主事务。
- **验证（本分支隔离 PG16 + 平台纯函数）**：
  - 平台 `tests/test_gap_events.py`：Ruff 通过，**4 passed**（`AUTO_GAP_REASONS` 含 `correction`）。
  - 新增 `Backend/ctr-client/tests/test_correction_gap_auto_postgres.py`：使用 `migrated_database` 真实隔离库与 runtime 角色 `campusqa_app`，种子真实管理员/用户/主题/会话/两轮 `refused` 与一轮 `clarify` 回答及 `pending` 纠错；API-056 分别 `accepted`（refused 回答）、`rejected`（refused 回答）、`accepted`（clarify 回答），实测仅 accepted+refused 生成 1 条 `gap_occurrences(reason='correction')`，summary 为脱敏提问、主题正确，`audit_logs` 有 1 条 `gap.create` 且 `detail.source=auto/reason=correction`；`rejected` 与 `clarify` 不生成缺口。**1 passed / 0 skipped**。
  - 管理端全量真库（含 PR42 治理 API 与新增 correction 缺口测试）：**267 passed / 0 skipped**（详见最终提交证据；无迁移/依赖变更）。
- **边界**：本补强仅覆盖 `accepted` 纠错事件；`API-056` 拒绝/重复裁决语义、通知开关与去重沿用 PR42；CSV 仍全部 `TODO`、G4-C 保持 `进行中`，待正式复核签署。

## 2026-12-28 现状刷新（main `a84011c`）
> 仅刷新现状；G4-C 仍为**进行中**，接口状态与 FR 结论不变。
- 后续已合入：PR #42（`48c008f`，API-054～056 真实现挂载）、PR #43（`9648dd5`，accepted 纠错自动缺口）、PR #53（`59d9b5e`）、PR #54（`c3c3bbb`，治理真 PG 加固）、PR #59（`584bee5`）/PR #60（`37fca5e`，G4-UX）、PR #62（`d434d70`）/PR #64（`26e2d7b`，真实模型端口与向量空间）、PR #65（`e5c8f69`）、PR #66（`a84011c`）。
- 当前 CSV 状态（实读）：API-051/053/057～061 已实现；API-014、API-054～056、API-052 仍 `TODO`（API-054～056 负责人曾谞炫；API-052 负责人王祎豪）；G4-C 相关接口的 8.4 签署未解除。
- 尚未闭环：真实模型质量、≥30 份核验公开语料、跨阶段提前准备的放行口径、全栈/浏览器人工走查、负责人复核人签字与阶段门禁；G4-C 保持进行中。
