# G4-C 治理与知识缺口实施记录

> 状态：**进行中**（PR #14 分支 `feat/g4c-governance-gaps`，基于已合入 PR #9～#12 的最新 `main` `fa42c36`；未合并、未复核签字）。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，不改变 FR 验收结论。
> 阶段门禁说明：G4-C 计划前置为 `G3 已验收`，当前 G3 尚未验收；本轮属项目负责人要求的并行提前准备，正式阶段放行口径待项目负责人确认。

## 1. 范围与分工边界

本分支实现梁展榕名下 7 个接口（相对主干新增挂载 7 项），按 D-11 分工**不包含** API-054（标记处置）、API-055/056（纠错查询与裁决，归曾谞炫）及 API-052（检索 trace，归王祎豪）。P1 预留表 `corrections/quality_marks` 已在 `0006` 建立，其中 API-051/053 在本分支落地。

- **新增挂载 7 项接口**：`API-051`、`API-053`、`API-057`、`API-058`、`API-059`、`API-060`、`API-061`。
- **迁移 `0008_knowledge_gaps`**：`down_revision=0007_favorites`（按拍板排在 #20 `0007_favorites` 之后），线性链尾部 `0006_feedbacks_quality → 0007_favorites → 0008_knowledge_gaps`，唯一 Alembic head `0008_knowledge_gaps`。`knowledge_gaps` 运行角色 `campusqa_app` 授 `SELECT/INSERT/UPDATE`；`gap_occurrences` 为只追加发生事实，仅授 `SELECT/INSERT`（无 UPDATE/DELETE/TRUNCATE）；无任何新表 DELETE/TRUNCATE 授权。

## 2. 接口实现要点

- **API-051 `POST /admin/qa-records/{messageId}/mark`**：管理员 UUID `Idempotency-Key` 必填（缺失/非法/重复头 400），走 `operation_keys` 协议幂等（同键同体回放 201、异体/处理中冲突、失败释放）。`reason` 白名单 `inaccurate/incomplete/off_topic/bad_citation`、`note` 选填 ≤1000（非法 422）。仅未软删会话中的助手消息可标记（用户提问、软删会话消息、不存在均 404）。同一回答同一原因存在开放标记返回 409 `MARK_EXISTS`（含并发唯一索引冲突在 `_db` 外层统一捕获转换，杜绝漏出 `CONFLICT`）。写 `quality_mark.create` 审计。
- **API-053 `GET /admin/quality-marks`**：管理员按 `status`（open/resolved）、`reason`（四值白名单）交集筛选分页，按创建时间与 ID 倒序；非法筛选 422；成功查询写 `quality_mark.list` 审计。标记处置 `PATCH`（API-054）由曾谞炫实现，本分支不挂载。
- **API-057 `GET /admin/audit-logs`**：管理员按 `actorId/action/from/to` 交集筛选分页（北京时间日期日界），倒序分页；非法筛选 422。脱敏分两层：① 键名匹配 password/secret/token/authorization/cookie/apiKey/jwt 等替换 `[REDACTED]`；② **字符串内容正则脱敏**：手机号（`1[3-9]` 11 位）、8～10 位连续数字（学号/证件号）、JWT（`eyJ...` 三段）、`Bearer` 令牌、`sk-` 密钥串均替换为占位符，超长文本截断。所有审计行（含 `idempotency.result`）均在列表中保留展示、不隐藏记录；幂等结果行因缓存的是完整业务响应正文，detail 仅返回 `statusCode` 与 `redacted=true` 说明，不直接回显缓存正文。
- **API-058 `GET /admin/gaps`**：按 `status/topicId/from/to` 交集分页，按未删会话有效 done 助手的不同 `message_id` 频次降序、最近触发与 ID 倒序。只返回脱敏摘要、主题、频次、状态、负责人、revision、时间与更新时间，不返回学生身份或完整提问。成功查询写 `gap.list` 审计。
- **API-059 `POST /admin/gaps`**：OpenAPI 显式声明 `201` 成功与 `200` 合并响应模型（均 `GapDetail`）；UUID `Idempotency-Key` 必填。
  - 来源必须是未删会话 `status=done` 的助手消息，否则 404；`topicId` 必须引用启用主题，否则 422。
  - **明确排除 `clarify` 与 `unsupported`**，返回 422（单纯澄清与个人超范围请求不计入知识缺口）；非 `refused/partial` 的回答必须伴随点踩、纠错或开放低质量标记信号之一，否则 422。
  - 按 `(topic_id, normalized_key)` 合并；同键同体回放 201；已有同消息同原因返回 200 不重复计数；新消息贡献新增 `gap_occurrences` 并递增 `revision/last_seen_at`。原因归为 `down/correction/refused/partial/quality` 之一。写 `gap.create/gap.contribute` 审计。
- **API-060 `GET /admin/gaps/{id}`**：返回脱敏列表字段加 `messageIds`、`resolution`、`verification`（含复测消息 ID、outcome、引用数、说明与验证时间）、验证/关闭字段，以及由 `audit_logs` 派生的 `history`（含每次状态迁移前 `before` 的 status/resolution/verification 快照，保留前后验证结论与出处）。前端 `AdminGapsView` 选中与状态变更后均调用本接口刷新详情。
- **API-061 `PATCH /admin/gaps/{id}`**：`If-Match`（gap.revision）必填，缺失/非法 400，不符 409 `REVISION_CONFLICT`；`note` 必填 ≤1000。
  - 严格状态机：`open→working`、`working→verified`、`verified→closed` 或 `verified→working`（复测不通过）、`closed→open`（重开）；其余跳转 409 `INVALID_TRANSITION`。
  - `verified` 必须提供 `verificationMessageId`，且必须是**该缺口进入 `working`（最近更新时间）之后新产生的、同主题（提问 `topic_id` 一致）、`status=done` 且 `outcome='answered'` 且有 ≥1 条引用**的回答，否则 422（`partial` 未完整作答不予验证通过）。
  - `closed` 保留验证证据；退回 `working` 或重开 `open` 清空本轮 `verification/resolution/verifiedBy/verifiedAt/closedAt`，但 `gap.transition` 审计的 `before` 完整保留旧状态、resolution 与 verification 对象快照。每次原子递增 `revision` 并写审计。

## 3. 前端真实接口对齐（本分支）

- **`AdminReviewView.vue`**：已对齐真实列表/详情 DTO；标记 `reason` 严格使用后端四值白名单 `inaccurate/incomplete/off_topic/bad_citation`（默认 `inaccurate`），提交 `POST /qa-records/{id}/mark` 携带 UUID `Idempotency-Key`（同内容重试复用同键）；API-054 处理与 API-052 trace 在真实模式明确禁用/占位，不发必败请求。
- **`AdminGapsView.vue`**：真实列表按 `status/topicId/from/to/page/pageSize` 查询（关键词仅对当前已加载真实行本地过滤，placeholder 明确标注）；选中或变更后调用 **API-060** 获取详情，展示 `history` 中变更前的验证结论（`verification.messageId/outcome` 与 `resolution`）及出处信息；create/PATCH 带幂等键/`If-Match`。

## 4. 验证记录（隔离真实环境，2026-12-24）

- 后端环境：Python 3.13.12 + PostgreSQL 16.16（pgvector 0.8.6、pg_trgm 1.6），D-24 四套隔离测试库，`CAMPUSQA_REQUIRE_DB_TESTS=1`（0 skipped）：
  - 管理端 `ctr-client`：Ruff 通过，全量 **102 passed / 0 skipped**（相对主干 PR12 的 98 项净增 4 个测试函数，覆盖 QA 详情/筛选、标记创建与并发 MARK_EXISTS/软删排除、脱敏审计键级+内容级正则、缺口状态机/来源排除/复测新证据/重开历史）。
  - 已恢复 PR #11 `419c8f2` 在 `test_prune_script_cascades_and_clears_clarify_pointer` 中的 32 行跨 365 天临界断言（仅从 main 恢复并保留，迁移头断言适配为 `0008_knowledge_gaps`），未减少任何原有回归保护。
  - 用户端 `user-client`：全量 **259 passed / 0 skipped**（含主干 G1-D、0004 契约与反馈测试）。
- 前端（Node 24.22.3）：前端 Vitest 5 files/23 passed；`pnpm type-check`、`pnpm test --pool=threads`、`pnpm exec oxlint .`、`pnpm exec eslint .`、`pnpm build-only` 通过。聚合 `pnpm lint`/`pnpm build` 在沙箱因 `spawn EPERM` 不作通过声明。
- 可复跑命令（在对应后端目录，配好 D-24 测试库环境变量）：`pytest -o addopts='' -q`、`ruff check app tests`；前端在 `Frontend` 下执行上述独立命令。

## 5. 尚未闭环

1. 缺口**自动事件聚合**（从真实拒答/点踩/纠错/质量标记事件流自动写入 occurrence）尚未接入 G3-A 主链；当前由管理员显式调用 API-059 创建/归并。
2. API-052（trace，王祎豪）、API-054～056（曾谞炫）及真实会话/流式问答主链不在本分支；组件测试不等同真实浏览器+后端全栈人工走查。
3. 真实 BGE-M3/重排模型与 ≥30 份核验公开语料仍未提供；G4-C 跨阶段提前准备的放行口径、复核签字与 CSV 状态解除均未完成。
