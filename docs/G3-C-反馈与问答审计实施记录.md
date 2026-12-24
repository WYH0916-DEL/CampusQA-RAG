# G3-C 反馈与问答审计实施记录

> 状态：**G3-C 仍为进行中**（`feat/g3c-feedback-audit` 工作分支，基于 PR10 最新 `79b9bdf`；尚未合并、未复核签字）。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，本记录不改变任何 FR 验收结论，也不把代码挂载/隔离测试当成正式签收。

## 1. 本轮范围与落地内容

本轮落地 G3-C P0 的反馈投票与管理员问答审计只读能力，并继续落地梁展榕负责的 P1 API-051/053 低质量标记创建与只读队列、API-057 脱敏审计日志查询；同时协作完成质量标记处置 API-054（PATCH resolved/open，If-Match+note，审计旧处置），保留其他负责人范围的纠错/补充接口。涉及接口仍全部保持 CSV `TODO`。

- **迁移 `0006_feedbacks_quality`**：文件 `Backend/migrations/versions/0006_feedbacks_quality.py`，`revision = "0006_feedbacks_quality"`，`down_revision = "0005_documents"`；在 PR #11 前置 `0004_chat_core` 与本分支 `0005_documents` 之后形成单链，预期唯一 head 为 `0006_feedbacks_quality`（如后续无更新迁移）。
  - 新建 `feedbacks`、`corrections`、`quality_marks` 三表：`feedbacks` 对 `(message_id, user_id)` 唯一、`type ∈ up/down`，带创建/更新时间与查询索引；`corrections` 预留 kind/content/status/handled_by/handled_at/resolution/revision 及 CHECK；`quality_marks` 预留 reason/note/status/resolved_by/resolved_at/revision、部分唯一 `(message_id, reason) WHERE status='open'`。
  - 权限边界：运行角色 `campusqa_app` 对三表有 `SELECT`；`feedbacks` 额外授予 `INSERT, UPDATE, DELETE` 及序列使用权限，**DELETE 仅用于本人撤票物理删除该 feedbacks 行**；`corrections`/`quality_marks` 仅授予 `INSERT, UPDATE`（无 DELETE/TRUNCATE）；任何表均不授予 TRUNCATE。P1 API-051～056 等纠错/质量标记接口尚未实现，表结构预留不等于接口交付。
- **API-014 `POST /messages/{id}/feedback`（用户端真实现，CSV 仍 TODO）**：请求 `type` 取 `up`/`down`/`null`（`null` 撤票）；同一用户对同一消息始终至多一行，up/down 互改更新该单行，撤票物理删除 `feedbacks` 行；仅本人未删除会话中的 `status=done` 助手消息可投票，本人提问、流式/未完成、已删会话等返回 409 `MESSAGE_NOT_READY`；他人消息与不存在消息统一 404 `NOT_FOUND`；同票重复提交幂等且不追加审计；票型变更/撤票写 `audit_logs action='feedback.vote'`；请求体非法或 `type` 不在枚举返回 422 `VALIDATION_ERROR`。响应 `messageId/type`，投票与撤票即时影响满意度分母。
- **API-049 `GET /admin/qa-records`（管理端只读审计，CSV 仍 TODO）**：管理员 JWT；支持 `from`、`to`、`userId`、`topicId`、`keyword`、`satisfaction`（`up/down/none`）、`outcome`、`status`、`page`、`pageSize` 的交集筛选；`from/to` 纯日期按北京时间（UTC+8）整日闭区间（`to` 次日零点半开上界避免重复），含时区时间按实际瞬间；时间过滤按提问时刻（`q.created_at`），结果按提问时间倒序、助手消息 ID 稳定排序；`total` 与分页项同一快照；软删会话仍可审计读取并返回 `sessionDeleted=true`；每次成功列表查询写 `audit_logs action='qa_record.list'`（记录筛选条件、结果数与请求号，关键词仅记录 hasKeyword 不落原文）。非法筛选/分页返回 422。
- **API-050 `GET /admin/qa-records/{messageId}`（管理端只读详情，CSV 仍 TODO）**：仅助手消息 ID 可查，用户行/不存在统一 404；管理员只读返回完整提问/回答、引用快照 `citations`、已有 `qualityMarks` 与 `corrections`、以及软删标识 `sessionDeleted`；每次成功详情读取写 `audit_logs action='qa_record.read'`。不返回内部提示词、隐藏推理或密钥。
- **API-051 `POST /admin/qa-records/{messageId}/mark`（P1，CSV仍TODO）**：管理员 UUID `Idempotency-Key` 必填；仅助手消息可标记，用户消息/不存在404；reason 白名单 inaccurate/incomplete/off_topic/bad_citation（422），note 可空≤1000；首次返回201 id/messageId/status=open/revision；同键同体回放201，同消息同原因已有open返回409 MARK_EXISTS；写入 `quality_mark.create` 审计。
- **API-053 `GET /admin/quality-marks`（P1，CSV仍TODO）**：管理员按 status(open/resolved)、reason 白名单交集筛选并分页，按创建时间/ID倒序，返回 adminId/note/创建时间等完整项；非法筛选422；成功查询写 `quality_mark.list` 访问审计。
- **API-057 `GET /admin/audit-logs`（P1，CSV仍TODO）**：管理员按 actorId、action、from/to 交集筛选分页，按时间/ID倒序；北京时间日期边界与含时区时间沿用统一口径；响应含对象、动作、时间与脱敏 detail；递归将 password/secret/token/authorization/cookie/apiKey 等敏感键替换 `[REDACTED]`、长文本截断；`idempotency.result` 缓存只返回 statusCode 与 redacted 标记，不暴露缓存响应正文；非法筛选422。
- **API-054 `PATCH /admin/quality-marks/{id}`（P1，CSV仍TODO）**：补齐质量标记处置队列；管理员 `If-Match`=mark.revision 必填，body `{status:resolved|open,note(1..1000)}`；open→resolved 记录 resolvedBy=当前管理员、resolvedAt、note 与新 revision；resolved→open 清空解决人/时间并保留/更新 note；同态409 ALREADY_HANDLED/INVALID_TRANSITION，重开与同消息同原因已有open冲突409 MARK_EXISTS，旧revision409；写 `quality_mark.transition` 审计含处理前完整快照。
- **API-025/027 等既有接口保持**：G2-C 已接入的 PostgreSQL 知识库仓储与文档 API 032～047、A08 API-075～078、认证/健康 API-001～004 均保持原状态（CSV TODO）；本轮不修改既有接口契约、不改变 FR 结论或签字。

## 2. 真实隔离验证结果（2026-12-23）

- **管理端 ctr-client**：Ruff 通过；隔离真实 PostgreSQL 全量 **103 passed / 0 skipped**（原 96 + QA 记录审计 2 项 + 质量标记 1 项 + 脱敏审计日志 1 项；`tests/test_qa_records_api.py`：筛选边界/分页/访问审计、详情引用/标记/纠错/读取审计、标记创建幂等/冲突/列表筛选、审计日志过滤/分页/脱敏与北京时间日界）。
- **用户端 user-client**：Ruff 通过；隔离真实 PostgreSQL 全量 **181 passed / 0 skipped**（原 179 + 新增反馈 2 项；`tests/test_feedback_api.py`：投票/改票/撤票/幂等与满意度行数、非本人/提问/流式/非法请求边界）。
- **平台包**：沿用前轮 **96 passed / 17 subtests passed / 0 skipped**（本轮仅新增独立 G3-C 模块与迁移，不修改平台包核心认证/配置逻辑）。
- **前端**：type-check 通过；Vitest **5 test files / 29 passed**（AdminReviewGapsView.spec.ts 5项 + 原文档21项）；oxlint/eslint通过，build-only通过。AdminReview/Gaps 已接入真实 API 字段、幂等键、If-Match、严格状态机与详情重试，文档详情另对齐版本差异/回滚；API-052 trace/API-054处理未实现时真实模式不发请求并明确提示。
- 真实数据库测试使用 D-24 隔离测试库与受限运行角色 `campusqa_app`，测试数据为合成夹具；迁移链、唯一 head 与运行角色权限由迁移测试/真实库测试覆盖。

## 3. 未闭环与阻塞（不得写成已完成）

1. **真实问答主链仍依赖 G3-A/G3-B**：真实会话创建、消息流式写入 `chat_messages`、`message_citations` 引用快照写入仍由王祎豪负责的 G3-A/G3-B 交付，当前尚未完成；本轮 API-014/049/050 使用真实表夹具验证，不替代真实流式问答端到端验收。没有真实会话与引用写入前，不能宣称问答审计全链路或前端 AdminReview 已完成。
2. **P1 部分未实现**：本轮已实现梁展榕负责的 API-051（标记创建）、API-053（标记列表）、API-057（脱敏审计日志），并协作实现 API-054 标记处置；API-052 检索 trace（王祎豪）与 API-055/056 纠错处理（曾谞炫）尚未实现；`corrections/quality_marks` 表结构已预留，不把表结构当作其余接口已交付。
3. **前端真实联调边界**：AdminReview 与 AdminGaps 已接真实 API 并通过 Mock 组件测试；尚未在浏览器+真实后端全栈人工走查，其它管理页面（纠错审核/统计等）及图片附件类视觉验收仍待统一页面阶段；不把组件测试当作正式 UI 验收签字。
4. **外部资源与模型**：真实 BGE-M3/重排、正式公开语料 ≥30 份、真实模型端到端问答仍未完成；与本轮反馈/审计接口无直接依赖，但不能写成已达成。
5. **验收与签字**：G3-C 保持 `进行中`；API-014/049/050 及全部 84 项仍 `TODO`，待 G3-A/B 真实主链合入、P1/前端边界明确、负责人与复核人按 8.4 复核签署后再讨论解除。
