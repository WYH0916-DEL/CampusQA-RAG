# G4-C 知识缺口与重新验证实施记录

> 状态：**进行中**（`feat/g3c-feedback-audit` 工作分支，基于 PR #10 `79b9bdf`；未合并、未签字）。接口 CSV 仍全部 `TODO`，FR 结论不改写。

## 本轮实现（API-058～061，梁展榕）

- 迁移 `0007_knowledge_gaps`（down_revision=`0006_feedbacks_quality`）：`knowledge_gaps` 按 `(topic_id,normalized_key)` 唯一聚合，状态 open/working/verified/closed、负责人、resolution、verification jsonb、验证人/时间、关闭时间、last_seen_at、revision；`gap_occurrences` 以 `(gap_id,message_id,reason)` 唯一，reason 白名单 refused/partial/down/correction/quality；`knowledge_gaps` 运行角色 SELECT/INSERT/UPDATE；`gap_occurrences` 为只追加事实，仅 SELECT/INSERT（无 UPDATE/DELETE/TRUNCATE），并有迁移权限断言。
- **API-058 `GET /admin/gaps`**：状态/主题/created_at 日期时间交集筛选分页；按有效不同 message 的频次降序、最近触发与 ID 倒序；只返回脱敏摘要/主题/频次/状态/负责人，不返回学生身份或完整提问；日期按北京时间，非法筛选422。
- **API-059 `POST /admin/gaps`**：UUID `Idempotency-Key` 必填；messageId 必须为未删会话 done 助手回答，topicId 为启用主题，title 去空白后1～500；规范化摘要（NFKC+casefold+去标点空白）与主题相同即合并到同一条目（同键回放201同响应；已有同消息同原因返回200不重复加频次）；新贡献记录 occurrence 并递增 revision/last_seen；原因按现有点踩、纠错、refused、partial 等信号归类；审计 gap.create/gap.contribute；新条目201、已有200。
- **API-060 `GET /admin/gaps/{id}`**：返回 gap 字段、关联有效 answered 等 done messageIds、resolution、verification、验证人/时间、关闭时间及审计派生 history；不返回完整原文/个人身份。
- **API-061 `PATCH /admin/gaps/{id}`**：If-Match=gap.revision 必填，缺失/非法400、过期409 REVISION_CONFLICT；状态机严格 open→working→verified→closed、verified→working（复测不通过）、closed→open（重开）；其他跳转409 INVALID_TRANSITION。verified 必填 verificationMessageId，且必须属于未删会话 done 助手、outcome answered/partial 且至少有1条 citation，否则422；写 verification 证据快照和 resolution/verifiedBy/verifiedAt。closing 保留验证证据；退回 working/重开清空本轮字段但审计 `gap.transition.before` 保存原状态/resolution/verification/验证人和时间，历史处置记录不丢失。重开/处理 note 必填；ownerId 可指定管理员；每次原子 revision+1 并写 gap.transition 审计。

## 验证（2026-12-24 隔离 PostgreSQL 16）

- 管理端 Ruff 通过；全量 **102 passed / 0 skipped**。新增 `test_qa_records_api.py` 第5项覆盖：规范化合并与多回答贡献频次、同键回放/已有200、脱敏列表、状态筛选/主题/日期/422/404、open直接verified拒绝、缺验证/流式/无据验证422、working→verified证据快照、verified→closed、非法closed→working、重开清空本轮并保留history旧处置、再次验证及复测不通过退回working。
- 用户端 Ruff 通过，**181 passed / 0 skipped**（迁移头断言更新为0007）；平台前轮96 passed/17 subtests；前端 type-check/oxlint/eslint/build-only通过，Vitest **5 files/26 passed**，AdminGaps 真实列表/create幂等键/状态机If-Match/history组件测试纳入。
- `alembic heads` 唯一 `0007_knowledge_gaps`；生成物与文档一致性检查通过。

## 尚未完成

- G4-C 的纠错/补充提交与审核接口（API-055/056，其他负责人范围；API-054 标记处置已协作实现）、缺口自动聚合触发（从拒答/点踩/纠错事件自动写入）、真实问答流与 RAG 主链仍待集成；AdminGaps/AdminReview 已做真实API字段与交互对齐及Mock组件测试，但尚未完成真实前后端全栈人工走查/视觉验收。
- 真实 BGE-M3/重排与正式语料未接入；全部84 API CSV仍TODO，本记录不表示正式验收或签字。
