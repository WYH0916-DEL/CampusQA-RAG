# G3-C 反馈与问答审计实施记录

> 合并状态更新（2026-12-24）：PR #12 已合入 `main`（合并提交 `23f5946`）。下文保留合并前分支的实测数字记录（98/181 为精简分支复跑结果），接口 CSV 仍按 8.4 保持 TODO 直至复核签署回填。
>
> 原记录状态：**G3-C 仍为进行中**（`feat/g3c-feedback-audit` 工作分支，基于 PR10 最新 `79b9bdf`；尚未合并、未复核签字）。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，本记录不改变任何 FR 验收结论，也不把代码挂载/隔离测试当成正式签收。

## 1. 本轮范围与落地内容

本轮落地 G3-C P0 的反馈投票与管理员问答审计只读能力，并预置 P1 纠错/低质量标记表结构（**仅建表，不开放 P1 写接口**）。涉及接口仍全部保持 CSV `TODO`。

- **迁移 `0006_feedbacks_quality`**：文件 `Backend/migrations/versions/0006_feedbacks_quality.py`，`revision = "0006_feedbacks_quality"`，`down_revision = "0005_documents"`；在 PR #11 前置 `0004_chat_core` 与本分支 `0005_documents` 之后形成单链，预期唯一 head 为 `0006_feedbacks_quality`（如后续无更新迁移）。
  - 新建 `feedbacks`、`corrections`、`quality_marks` 三表：`feedbacks` 对 `(message_id, user_id)` 唯一、`type ∈ up/down`，带创建/更新时间与查询索引；`corrections` 预留 kind/content/status/handled_by/handled_at/resolution/revision 及 CHECK；`quality_marks` 预留 reason/note/status/resolved_by/resolved_at/revision、部分唯一 `(message_id, reason) WHERE status='open'`。
  - 权限边界：运行角色 `campusqa_app` 对三表有 `SELECT`；`feedbacks` 额外授予 `INSERT, DELETE` 及序列使用权限，UPDATE 仅列级 `(type)`（不得改 `message_id`/`user_id`/`created_at`）；**DELETE 仅用于本人撤票物理删除该 feedbacks 行（D-25 例外；其余表仍无 DELETE/TRUNCATE）**；`corrections`/`quality_marks` 仅授予 `INSERT, UPDATE`（无 DELETE/TRUNCATE）；任何表均不授予 TRUNCATE。P1 API-051～056 等纠错/质量标记接口尚未实现，表结构预留不等于接口交付。
- **API-014 `POST /messages/{id}/feedback`（用户端真实现，CSV 仍 TODO）**：请求 `type` 取 `up`/`down`/`null`（`null` 撤票）；同一用户对同一消息始终至多一行，up/down 互改更新该单行，撤票物理删除 `feedbacks` 行；仅本人未删除会话中的 `status=done` 助手消息可投票，本人提问、流式/未完成、已删会话等返回 409 `MESSAGE_NOT_READY`；他人消息与不存在消息统一 404 `NOT_FOUND`；同票重复提交幂等且不追加审计；票型变更/撤票写 `audit_logs action='feedback.vote'`；请求体非法或 `type` 不在枚举返回 422 `VALIDATION_ERROR`。响应 `messageId/type`，投票与撤票即时影响满意度分母。
- **API-049 `GET /admin/qa-records`（管理端只读审计，CSV 仍 TODO）**：管理员 JWT；支持 `from`、`to`、`userId`、`topicId`、`keyword`、`satisfaction`（`up/down/none`）、`outcome`、`status`、`page`、`pageSize` 的交集筛选；`from/to` 纯日期按北京时间（UTC+8）整日闭区间（`to` 次日零点半开上界避免重复），含时区时间按实际瞬间；时间过滤按提问时刻（`q.created_at`），结果按提问时间倒序、助手消息 ID 稳定排序；`total` 与分页项同一快照；软删会话仍可审计读取并返回 `sessionDeleted=true`；每次成功列表查询写 `audit_logs action='qa_record.list'`（记录筛选条件、结果数与请求号，关键词仅记录 hasKeyword 不落原文）。非法筛选/分页返回 422。
- **API-050 `GET /admin/qa-records/{messageId}`（管理端只读详情，CSV 仍 TODO）**：仅助手消息 ID 可查，用户行/不存在统一 404；管理员只读返回完整提问/回答、引用快照 `citations`、已有 `qualityMarks` 与 `corrections`、以及软删标识 `sessionDeleted`；每次成功详情读取写 `audit_logs action='qa_record.read'`。不返回内部提示词、隐藏推理或密钥。
- **API-025/027 等既有接口保持**：G2-C 已接入的 PostgreSQL 知识库仓储与文档 API 032～047、A08 API-075～078、认证/健康 API-001～004 均保持原状态（CSV TODO）；本轮不修改既有接口契约、不改变 FR 结论或签字。

## 2. 真实隔离验证结果（2026-12-23）

- **管理端 ctr-client**：Ruff 通过；隔离真实 PostgreSQL 全量 **98 passed / 0 skipped**（原 96 + 新增 QA 记录审计 2 项；`tests/test_qa_records_api.py`：筛选边界/分页/访问审计、详情引用/标记/纠错/读取审计）。
- **用户端 user-client**：Ruff 通过；隔离真实 PostgreSQL 全量 **181 passed / 0 skipped**（原 179 + 新增反馈 2 项；`tests/test_feedback_api.py`：投票/改票/撤票/幂等与满意度行数、非本人/提问/流式/非法请求边界）。
- **平台包**：沿用前轮 **96 passed / 17 subtests passed / 0 skipped**（本轮仅新增独立 G3-C 模块与迁移，不修改平台包核心认证/配置逻辑）。
- **前端**：**18 passed**（4 test files）仍为 PR10 的既有测试，本轮 G3 分支未修改前端；不宣称 AdminReview 管理页面已接入真实 API。
- 真实数据库测试使用 D-24 隔离测试库与受限运行角色 `campusqa_app`，测试数据为合成夹具；迁移链、唯一 head 与运行角色权限由迁移测试/真实库测试覆盖。

## 3. 未闭环与阻塞（不得写成已完成）

1. **真实问答主链仍依赖 G3-A/G3-B**：真实会话创建、消息流式写入 `chat_messages`、`message_citations` 引用快照写入仍由王祎豪负责的 G3-A/G3-B 交付，当前尚未完成；本轮 API-014/049/050 使用真实表夹具验证，不替代真实流式问答端到端验收。没有真实会话与引用写入前，不能宣称问答审计全链路或前端 AdminReview 已完成。
2. **P1 未实现**：API-051、052、053、054、055、056 等低质量标记创建/处理、检索 trace、纠错/补充提交与处理等 P1 接口未实现；`corrections`/`quality_marks` 仅完成表结构预留，不对应已交付接口。
3. **前端未接真实 API**：`AdminReview` 等管理端页面仍待接真实问答审计 API；本分支没有前端改动，前端 18 项测试只是既有回归，不是 G3-C 页面验收。
4. **外部资源与模型**：真实 BGE-M3/重排、正式公开语料 ≥30 份、真实模型端到端问答仍未完成；与本轮反馈/审计接口无直接依赖，但不能写成已达成。
5. **验收与签字**：G3-C 保持 `进行中`；API-014/049/050 及全部 84 项仍 `TODO`，待 G3-A/B 真实主链合入、P1/前端边界明确、负责人与复核人按 8.4 复核签署后再讨论解除。

## 非阻塞技术债

- `feedback/idempotency.py` 与 G2-C 相同，将响应 JSON 暂存于只追加 `audit_logs`（`action=idempotency.result`）；业务已提交但标记 done 前进程崩溃会在 24h 窗口内返回 409 `IN_PROGRESS`，且缓存审计行不随过期幂等键清理。后续应统一复用同事务资源指针模式；当前回放/异体/处理中/失败释放已有真实库测试覆盖。

## 2026-12-28 现状刷新（main `a84011c`）
> 仅刷新现状；G3-C 仍为**进行中**，本任务不自行解除接口 TODO。
- 已合入后续：PR #14（`2006629`）、PR #35（`f4ec970`）、PR #53（`59d9b5e`）、PR #54（`c3c3bbb`）、PR #62（`d434d70`）、PR #64（`26e2d7b`）、PR #65（`e5c8f69`）、PR #66（`a84011c`，API-010 已实现）、PR #68（`14b55e2`）。真实问答主链与真实模型端口/向量空间已落地，`AdminCorrectionsView` 契约对齐与治理真 PG 加固已合入。
- 当前 CSV 状态（实读）：API-014、API-049、API-050 仍 `TODO`（PR #12 `23f5946` 合入但缺复核补签）；API-051/053/057～061 已实现；API-054～056 仍 `TODO`（负责人曾谞炫；PR #42 `48c008f`、PR #54 `c3c3bbb` 已实现但未按 8.4 解除）；API-052 仍 `TODO`。
- 尚未闭环：AdminReview/前端真实联调与全栈人工验收、≥30 份公开语料核验、真实模型质量/盲测、负责人与复核人签字及 G4 阶段门禁；G3-C 保持进行中。
