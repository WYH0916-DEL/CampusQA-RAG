# G2-C 文档入库与发布实施记录

> 合并状态更新（2026-12-24）：PR #10 已合入 `main`（合并提交 `b3298cd`）。下文保留合并前工作树的实现与实测数字记录（96/179 为该工作树实测），代码合并后接口 CSV 仍按 8.4 保持 TODO 直至复核签署回填。
>
> 原记录状态：**G2-C 仍为进行中**（PR #10 复核整改工作树，尚未合并、未复核签字）。[api-todo.csv](Api/api-todo.csv) 全部 84 项保持 **TODO**，本记录不替代负责人/复核人签署，也不把代码挂载当成接口已验收。

## 1. 本轮整改范围

本轮针对 PR #10 的 CHANGES_REQUESTED 意见整改 G2-C 文档入库、发布与 G2-D PostgreSQL 查询仓储；同时并入 PR #11 的 `0004_chat_core` 作为前置迁移，本整改迁移改名为 **`0005_documents`**（文件 `Backend/migrations/versions/0005_documents.py`，`revision = "0005_documents"`，`down_revision = "0004_chat_core"`）。统一迁移链为：

`20261223_a08_routes → 0001_platform → 0002_auth_boundaries → 0003_operation_records → 0004_chat_core（PR #11 前置）→ 0005_documents`

- **候选稿与发布指针分离**：`documents.candidate_version` 指向当前可编辑/待处理的候选修订，`documents.current_version` 仅在发布事务成功后指向线上发布修订；两者各有指向 `document_versions(document_id, version_no)` 的延迟复合外键。接口 `versionNo` 映射候选稿版本，`publishedVersionNo` 仅在 `published/disabled` 时取 `current_version`；草稿、候选稿和解析中的修订不进入用户端知识库/检索，已发布修订禁止原地改元数据或知识块，变更必须通过上传替代原件/重建/回滚生成新的候选版本。
- **发布前硬校验**：候选修订必须 `status=ready`、`chunk_count>0`、全部活动块正文非空且嵌入完整、`embedding_model` 一致；发布前必须补齐并核实 `issuedOn`、`sourceUrl`（http/https）以及非空 `grades`（四位入学年份）与 `campuses`；`policy.validFrom/validTo`、`supersedesId` 非自指/不成环。API-037 仅在这些条件满足后原子切换 `current_version` 与 `publish_status`，失败保留旧线上版本；API-038 停用只更新发布状态，不删除历史版本。
- **If-Match 必填**：文档 `PATCH/DELETE`、`publish`、`disable`、`reprocess`、上传替代版本以及单块新增/编辑/删除均要求 `If-Match` 正整数修订号（可带引号），缺失或格式非法返回 400 `BAD_REQUEST`，修订不符返回 409 `REVISION_CONFLICT`；知识块合并/拆分在请求体以必填 `revision` 校验同一候选稿修订，成功后递增修订。
- **8 个 POST 接入 `operation_keys` 幂等**：上传（API-032）、发布（037）、停用（038）、重建候选稿（039）、新增知识块（041）、合并知识块（044）、拆分知识块（045）、上传替代原件（047）均要求 UUID `Idempotency-Key`。先持久预留再执行副作用，按 actor + method + path + key + 规范请求体摘要（上传/替代原件另含文件名、类型、大小、SHA-256）判断：24 小时内同键同体回放原状态码与响应体，同键异内容 409 `IDEMPOTENCY_CONFLICT`，处理中重入 409 `IN_PROGRESS`，处理失败标记 `failed` 允许同键重试；结果快照与审计一并持久化。
- **chunks 表字段对齐 05**：`page_no/page_end`、`char_start/char_end`、`source_text`、`content`、`search_text`、`token_count`、`source_locator`（jsonb 数组）、`edit_reason`、`embedding vector(1024)`、`embedding_model`，以及由 `search_text` 生成的 `search_vector tsvector`（GIN 索引）。`search_text` 为应用侧中文二元切词 + ASCII 词元（只供检索，不直接展示），`token_count>0`；`source_text` 保留首次提取原文，人工编辑写 `edit_reason` 并保留原片段。当前离线向量为确定性 `local-hash-v1` 1024 维归一化向量。
- **独立后台 Worker 与租约回收**：新增 `Backend/ctr-client/app/workers/document_worker.py`，可由 `python -m app.workers.document_worker` 独立启动；管理端 `app/main.py` 的 lifespan 在配置了 `DATABASE_URL` 时创建后台 `document_worker_loop()`。Worker 轮询 `document_versions.status='pending'` 及 `status='processing' AND lease_until < now()` 的过期租约，使用 `FOR UPDATE SKIP LOCKED` + `run_id` 领取，解析/切块/向量化在数据库事务外执行，写回必须匹配 `run_id` 与候选版本；失败记录错误码并释放租约，不覆盖旧线上版本。`GET /admin/documents`、`GET /admin/documents/{id}` 不再同步解析或嵌入，只读数据库状态。
- **存储根与忽略规则**：`Backend/ctr-client/app/core/config.py` 的 `file_root` 默认值由配置文件位置推导为管理端包内绝对 `storage/` 路径（当前为 `Backend/ctr-client/storage`，不再依赖进程 cwd 的 `../storage`）；路径写入前规范化并限制在存储根内。根 `.gitignore` 增加 `**/storage/`，文件卷与临时上传产物不进入 Git。`FILE_ROOT` 仍可由部署环境显式覆盖（测试使用隔离临时目录）。
- **数据库约束错误映射**：`_db` 将 `UniqueViolationError` 映射为 409 `CONFLICT`（刷新后重试）；外键、CHECK、NOT NULL、字符串截断等约束违规映射为 422 `VALIDATION_ERROR`；连接不可用/Postgres 运行错误映射为 503 `UNAVAILABLE`；不向接口返回原始 SQL、路径或堆栈。
- **第二轮复审补充整改**：`0005_documents.upgrade()` 在 `chunks` 建表后核对无孤儿引用并补建交接外键 `fk_message_citations_chunk_id`（`message_citations.chunk_id → chunks(id) ON DELETE SET NULL`），`downgrade()` 最前面先移除该外键；API-047 上传替代原件时继承当前候选版本（否则当前发布版本）的 `issuedOn/sourceUrl/policy_no/policy` 元数据，但原件仍写新路径；`grades` 列对齐为 `smallint[]`；基线文件名与 `document_versions` 列清单已修正。该外键使前置聊天测试中构造的无效 `chunk_id=501/502` 需改为 `NULL`，并增加迁移结构断言，未回改 `0004_chat_core.py` 已合入前置迁移。
- **G2-D PostgreSQL 仓储**：`PostgresKnowledgeRepository` 使用 `departments/topics/documents/document_versions` 真实表查询，只返回 `publish_status='published'`、`current_version` 指向的 `ready` 且 `chunk_count>0`、政策有效期覆盖当天（`valid_from/valid_to` 双端包含）的文档；过滤停用/删除/候选未发布/过期/失败版本，支持部门与主题交集、固定排序与同快照分页计数。未配置 `DATABASE_URL` 或数据库连接失败才返回 503 `UNAVAILABLE`；配置有效时可实际查询，不再以“仓储未接入”返回 503。G2-D 任务仍为 `待复核`（前端真实联调与复核签字待完成），接口状态仍为 TODO。
- **前端真实 API 对齐**：`AdminDocsView` 以真实 API-025 字典渲染部门选项，上传使用 `deptId/topicId` 表单字段并携带 `Idempotency-Key`，不伪造部门名；`AdminDocDetailView` 的元数据保存发送真实 `deptId/topicId`、保留完整 `policy` 数组（日期、对象/年级/校区、来源、替代关系）并携带必填 `If-Match`，列表/详情字段按 `DocumentSummary/DocumentDetail` 真实 DTO 对齐。第二轮复审补齐 `grades`/`campuses`/`audiences` 可编辑控件与校验（新文档可满足发布前非空要求）、发布按钮仅在候选版本等于线上版本时拦截；`AdminDocsView.spec.ts` 扩展为 6 项组件测试（字典失败、真实筛选 ID、上传、policy 保存与数组回填、未上线 v2 可发布、非法年份/空校区阻止提交）。

## 2. 验证记录

- **本轮合并 PR #11 前置后的隔离全量复跑结果（2026-12-23）**：Python 3.13.12 + PostgreSQL 16.16 + pgvector 0.8.6 + pg_trgm 1.6，`CAMPUSQA_REQUIRE_DB_TESTS=1`，全部 0 skipped。管理端 **96 passed**（含 PR #11 的会话迁移/权限/并发测试及新增 G2-C API 自动化）；用户端 **179 passed**（含 PR #11 模型对齐测试及新增 G2-D PostgreSQL 仓储测试）；平台 96 passed/17 subtests/0 skipped。`alembic heads` 唯一为 `0005_documents`。Ruff 管理端与用户端均通过。
- 本轮新增/涉及的测试范围：管理端文档 API 状态机、发布指针隔离、If-Match 与幂等自动化 **2 项新增**（`tests/test_documents_api.py`）；用户端 PostgreSQL 仓储 **2 项新增**（`tests/test_knowledge_repository_postgres.py`，覆盖候选/停用/过期/失败不可见与交集分页计数）；原解析/向量纯单测 **9 项**等保留；前端 `AdminDocsView.spec.ts` 共 **6 项**（首轮4项+第二轮2项），原 Vitest、类型检查与构建回归继续执行。
- 本轮实际执行入口：管理端 `.venv/Scripts/python -m pytest -o addopts='' -q`、用户端同命令；前端 `pnpm test -- --pool=threads`、`pnpm type-check`、`pnpm exec oxlint .`、`pnpm exec eslint .`、`pnpm build-only`。
- **前端实测**：Type-check 通过；Vitest **4 files / 18 passed**（`AdminDocsView.spec.ts` 6 项、登录 5、导航 4、模型路由 3）；oxlint 0 warnings/0 errors；eslint 通过；Vite 生产构建 `build-only` 通过。Node.js 24.22.3。**`pnpm test` 默认 forks、`pnpm lint`、`pnpm build` 等聚合脚本受当前沙箱子进程 `spawn EPERM` 限制**，因此不把它们写成“聚合命令通过”，只记录上述独立等价命令的真实通过结果；此限制不是用例断言失败。
- 真实数据库测试按 D-24 使用隔离测试库与运行角色 `campusqa_app`；队列、迁移回退、权限与 G2-D 查询均不以 mock 数据替代真实 PostgreSQL 验收。历史 PR #6 合并前结果仍保存在 [G1-C 验收记录](G1-C-验收记录.md)，不在本记录中改写。

## 3. 尚未闭环与阻塞（不得写成已验收）

1. **真实模型未接入**：当前向量化仍为确定性 `local-hash-v1` 离线向量，真实 BGE-M3 1024 维语义嵌入、重排服务与真实模型端到端问答未接入；离线测试向量不构成语义质量验收。正式评测语料仍需按 D-18 核验至少 30 份真实公开材料，当前未完成。
2. **FAQ 发布失效/停用转复核联动为外部依赖阻塞**：上游当前没有 `faqs` 表/接口（属于 G4/曾谞炫负责），因此 API-037 发布时令相关 FAQ 失效、API-038 停用时将相关 FAQ 转 `review` 的联动**尚未实现**；当前 API-037/038 只完成文档主表、候选/发布指针、必要元数据、版本与审计逻辑，**不得宣称 API-037/038 的 FAQ 联动已完整落地**。待上游提供 FAQ 表/接口后再接入联动与验收。
3. **G3-C 反馈/问答审计依赖上游**：本轮已将 PR #11 的 `0004_chat_core` 表/ORM 作为迁移前置并入，但 `chat_messages/chat_sessions/message_citations` 的真实创建、流式完成、引用写入与 G3-A/B 业务接口仍待其负责人交付；反馈、问答审计与资源隔离联动未完成，不把仅有表结构当作 G3-C 完成。
4. **幂等实现技术债**：当前 8 个 POST 使用独立 `operation_keys` + 仅追加 `audit_logs` 保存响应快照；业务写事务提交后到幂等 done 之间若进程崩溃，同键需等 24h 过期才能重试，且快照审计行不随幂等键清理。A08 `operations.py` 的同事务资源指针模式尚未复用，已明确列为后续技术债；当前回放/异体/处理中/失败行为有自动化测试。
5. **G2-C 验收与签字**：G2-C 保持 `进行中`；全部 84 个接口保持 `TODO`，需 PR #11 前置合入、PR #10 复核通过、真实模型/语料与 FAQ 外部依赖解除后，由负责人与复核人按证据签署，方可讨论解除 TODO。

## 2026-12-28 现状刷新（main `a84011c`）
> 仅刷新现状；G2-C 仍为**进行中**，接口状态与 FR 结论不变。
- PR #10 已合入（`b3298cd`）；后续真实 BGE-M3 `embed_texts`/重排 `HttpReranker` 端口与按 DB `active_model_id` 的向量空间切换已由 PR #62（`d434d70`）、PR #64（`26e2d7b`）合入。
- 尚未闭环：FAQ 发布失效/停用转复核联动仍依赖上游 `faqs` 表/接口（未提供；FAQ 相关 API-065～069 仍 501 TODO、Issue #58 开放）；文档入库/发布相关接口仍按 8.4 保持 TODO 待签收；真实公开语料 ≥30 份核验、人工验收与负责人/复核人签字未完成。
