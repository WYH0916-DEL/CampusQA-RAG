# G4-B FAQ 审核工作区实施记录（API-065～069 / FR-A06）

## 1. 范围与结果

本切片在分支 `feat/g4b-faqs` 实现 G4-B / FR-A06 剩余的 5 个 FAQ 审核工作区接口，同时补齐 FAQ 表、文档来源变更联动与前端 `AdminFaqsView` 真实联调：

- `API-065 GET /admin/faqs`：按关键词、主题、状态分页查看 FAQ 审核工作区。
- `API-066 POST /admin/faqs`：提交带来源文档版本、知识块与 `[n]` 角标映射的 FAQ 草稿；必填 `Idempotency-Key` UUID，24 小时同键同体回放。
- `API-067 GET /admin/faqs/{id}`：读取完整问题、答案、来源、状态与版本。
- `API-068 PATCH /admin/faqs/{id}`：修改 FAQ 或流转状态；已发布 FAQ 修改问题/答案/主题/来源/知识块后自动转 `review` 并停用直答；发布前校验来源与角标映射，来源失效返回 `409 SOURCE_STALE`。
- `API-069 DELETE /admin/faqs/{id}`：已发布 FAQ 必须先停用；其余状态软删除归档（`status=disabled`、`enabled=false`、`deleted_at` 非空）返回 204 并写 `faq.delete` 审计，归档记录不再出现在列表/详情中；`chat_messages.faq_id` 外键 `ON DELETE RESTRICT`，运行角色无物理 DELETE 权限，绝不更新终态 `chat_messages`，历史回答与引用快照原样保留。

本切片未改 CSV `实现状态`（5 项仍为 `TODO`，待代码合入主干与非本人复核 Approve 后按基线 8.4 签署解除）；G4-B 保持 `进行中`。

## 2. 数据库迁移 `0014_faqs`

- `down_revision = 0013_embedding_space_switch`，当前单 head `0014_faqs`。
- 新建 `public.faqs`：问题/答案、主题、可选标准问、来源 `(document_id, version_no)` 复合外键、`chunk_ids`、`normalized_key`、`embedding`、`enabled`、状态 `draft/published/review/disabled`、创建/审核人、审核时间、命中数与 `revision`。
- 约束与索引：`enabled = (status = 'published')`；已发布必须有审核人与审核时间；`chunk_ids` 1～50 且无 NULL；部分唯一索引 `uq_faqs_published_source_key` 防同来源同问法重复发布。
- 触发器 `validate_faq_publish`：数据库层兜底校验已发布 FAQ 的审核人、来源为当前已发布版本且有效、知识块属于该来源版本未删除、答案 `[n]` 角标与 `chunk_ids` 一一对应。
- 触发器 `review_faqs_on_document_change`：文档发布新版本、停用或软删除时，同事务将关联的已发布 FAQ 转为 `review`、`enabled=false`、清空审核人并写 `faq.review` 审计（`actor_id=NULL`，记录 reason/documentId/previousVersionNo）。
- `chat_messages.faq_id` 补建外键 `fk_chat_messages_faq_id`（`ON DELETE RESTRICT`）；同步 ORM `ChatMessage` 元数据。
- 运行角色 `campusqa_app` 仅获得 `faqs` 的 SELECT、最小列级 INSERT 与业务字段 UPDATE 权限（含 `deleted_at`/`revision`，无 DELETE/TRUNCATE，也不允许修改 `id/created_by/created_at`）与序列使用权限；向下迁移删除触发器、函数、外键与表。

## 3. 后端与前端

- 后端新增 `Backend/ctr-client/app/modules/faqs/{schemas,service,router}.py`；`main.py` 挂载 FAQ 路由并将 API-065～069 从脚手架跳过集合转入真实实现。
- 输入校验：问题 1～500 字且拒绝手机号/身份证号/邮箱等个人信息；答案 1～10000 字；`chunkIds` 1～50 个且不重复；`[n]` 角标必须与有序 `chunkIds` 完全对应；主题须启用、来源文档修订须 ready、知识块须属于该修订。
- 并发控制：PATCH/DELETE 必填正整数 `If-Match`，行锁内比对 `revision`，失配 `409 REVISION_CONFLICT`；成功写 `faq.create/update/publish/review/disable/delete` 审计，不写入答案/问题正文。
- 查询：关键词匹配问题或答案，支持主题与状态过滤，分页默认 20、最大 100；全部管理端读取响应带 `Cache-Control: no-store`。
- 前端 `Frontend/src/views/admin/AdminFaqsView.vue` 移除假状态 `pending_review`，接入真实 FAQ 列表、来源已发布文档选择、来源知识块勾选与 `[n]` 插入、`Idempotency-Key`、`If-Match`、四态标签与停用/发布/删除保护；维护记录 `adminFixtures.ts` 预览数据同步为真实字段。
- 前端 `FaqStatus` 统一为 `draft/review/published/disabled`，与后端契约一致。

## 4. 验证证据

### 离线测试（本机）

- `uv run --locked --python 3.13 ruff check app tests`：通过。
- `python scripts/dev.py test-offline`（合并 `a84011c` 主干后）：管理端 **402 passed / 83 skipped**、用户端 **709 passed / 96 skipped**，均 0 failed；`tests/test_faqs_postgres.py` 在离线套件中按环境预期 skipped。
- 前端全量 `vitest run`（合并主干后）：**39 files / 236 passed**；`vue-tsc --build`、oxlint、eslint 与 `pnpm build-only` 全部通过；`AdminFaqsView.spec.ts` 覆盖真实 DTO、来源选择、`Idempotency-Key`、`If-Match` 与删除请求。
- `docs-check`（`generate_contracts.py --check` 与 `check_docs_consistency.py`）通过，84 接口、25 任务、29 FR / 133 AC / 62 TC 闭合。

### 云端隔离 PostgreSQL（方案二）

按用户授权在云服务器现有 PostgreSQL 中新建独立测试库，仅用于本次验证，不读取/修改 `campusqa` 演示库数据：

- 测试库 `campusqa_faq_ctr_test`：PostgreSQL 16.14，含 `vector`、`pg_trgm` 扩展；以迁移角色执行 `upgrade head` 到 `0014_faqs`；`tests/test_faqs_postgres.py` **1 passed**。
  - 覆盖：草稿创建与 201 响应、同键同体幂等回放、列表过滤、发布、已发布删除拒绝、已发布答案修改自动转 `review`、重新发布、文档停用触发 FAQ 转 `review` + `faq.review` 审计、来源失效发布 `409 SOURCE_STALE`、待复核删除成功及 `faq.delete` 审计。
- 测试库 `campusqa_faq_mig_test`：`tests/test_embedding_space_switch_migration.py` **1 passed**（升级到 `0014_faqs`、回退到 `0012_experiment_tables` 再升级回 `0014_faqs`）；`tests/test_chat_core_migration.py::test_schema_indexes_triggers_and_orm_alignment` **1 passed**（ORM 与 DB 约束一致）。

### 边界

- 本机无 Docker；真库验证通过云端隔离数据库完成，未部署或重启云端组件，未触碰 `campusqa` 演示库。
- 用户端 FAQ 精确/向量近似直答仍不在本切片范围；发布/停用/删除对关联 FAQ 的转复核联动已在 `0014_faqs` 数据库触发器落地。`API-079 relatedFaqCount` 的接入由后续独立分支 `feat/version-diff-faq-count` 补齐（统计基准版本未归档 FAQ）。
- 本切片不改 `api-todo.csv` 的 `实现状态` 计数；合并已签署 API-010 的主干后，当前分支 CSV 为 **37 项已实现 / 47 项 TODO**（其中 API-065～069 已挂载真实实现但仍待复核签署）；G4-B 保持 `进行中`。
