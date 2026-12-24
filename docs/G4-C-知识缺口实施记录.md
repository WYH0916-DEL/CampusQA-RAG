# G4-C 治理与知识缺口实施记录

> 状态：**进行中**（PR #14 分支 `feat/g4c-governance-gaps`，基于已合入 PR #9～#12 的最新 `main` `fa42c36`；未合并、未复核签字）。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，不改变 FR 验收结论。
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

- 本轮按复审补充实现：稳定 `claimed_at`（不受新贡献 `updated_at` 干扰）、标题校验与内容级脱敏、唯一约束 `ON CONFLICT` 并发自动归并、复测原问题/适用条件子串约束与 `gap.verify`（request/result 成对、`verifyRequestId` 绑定）审计记录；新增 `test_gap_title_redaction_stable_claim_and_concurrent_merge` 覆盖手机号标题脱敏合并、纯手机号拒绝、新贡献后 `claimedAt` 不变、无关复测 422、`verifyRequestId` 关联与 API-057 查询、6 路不同幂等键并发贡献（`[201,200×5]` 全部成功且频次=6）。
- **组合迁移链实测（`0007_favorites` + 本分支 `0008_knowledge_gaps`）**：按评审要求在独立临时工作树合并 PR #20 最新分支的 `0007_favorites` 与本分支 `0008` 组成线性链（临时合并提交不推入 PR #14 分支）：
  - 干净隔离 PostgreSQL 16.16 库 `alembic upgrade head` rc=0，`alembic heads` 单行 `0008_knowledge_gaps (head)`；实跑 `alembic downgrade 0007_favorites`（current=`0007_favorites`）后再 `alembic upgrade head`（current=`0008_knowledge_gaps`）升级/回退均通过。
  - `ctr-client` Ruff 通过、全量 **103 passed / 0 skipped**（`CAMPUSQA_REQUIRE_DB_TESTS=1`；相对上一轮 102 净增上述并发/脱敏/认领时间测试函数 1 个）。
  - `user-client` 在 `0008` 组合链干净库全量实测：**383 passed / 1 failed**；唯一失败为 PR #20 分支自带的 `tests/test_favorites_postgres.py:398` 硬编码断言迁移版本为 `0007_favorites`（在追加 `0008` 的链上自然读到 `0008_knowledge_gaps`）。待 #20 合入 `main` 后，本分支合并 `origin/main` 时将该断言同步改为 `0008_knowledge_gaps`，再在 PR #14 分支本身直接复跑全量确认 0 skip。
- **当前 PR #14 分支单独说明**：本分支不含 `0007_favorites.py`，按评审约定不单独在 PR #14 分支跑 Alembic 全量，等 #20 合入 `main` 后合并最新 `origin/main`（解 5 个文档冲突及迁移测试断言冲突时保留两边表和权限断言）再做最终 PR 分支直接验证并 @ 复核人。
- 前端（Node 24.22.3）：Vitest **5 files / 23 passed**；`pnpm type-check` 通过。`check_docs_consistency.py` 与生成器检查通过。

## 5. 尚未闭环

1. 缺口**自动事件聚合**（从真实拒答/点踩/纠错/质量标记事件流自动写入 occurrence）尚未接入 G3-A 主链；当前由管理员显式调用 API-059 创建/归并。
2. API-052（trace，王祎豪）、API-054～056（曾谞炫）及真实会话/流式问答主链不在本分支；组件测试不等同真实浏览器+后端全栈人工走查。
3. 真实 BGE-M3/重排模型与 ≥30 份核验公开语料仍未提供；G4-C 跨阶段提前准备的放行口径、复核签字与 CSV 状态解除均未完成。
