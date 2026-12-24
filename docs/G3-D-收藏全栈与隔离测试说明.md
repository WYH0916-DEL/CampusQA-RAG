# G3-D 收藏全栈与隔离测试说明（FR-U09）

> 实施分支：`feat/g3-d-favorites`（已合并最新 `origin/main` 解冲突，无 G1-D 净变更，独立 G1-D 台账见单独文档 PR）
> 牵头：廖沅恒；指定复核人：曾谞炫
> 口径红线：本交付为 **G3-D 中期代码与组件交付**；`api-todo.csv` 中 API-016/017/018 的 `实现状态` **继续保持 `TODO`**，`requirements-traceability.csv` 中 FR-U09 的验收结论 **继续保持 `未执行`**，正式接口验收归 P1/G4（见基线 6.3 / 8.4）。

## 1. 交付范围与文件清单

### 后端（user-client）与数据库

- `Backend/migrations/versions/0007_favorites.py`：新建 `public.favorites` 表（`UNIQUE(user_id, target_type, target_id)`、`target_type ∈ message/document`、索引 `ix_favorites_user_created(user_id, created_at DESC, id DESC)` 与 `ix_favorites_target(target_type, target_id)`、`updated_at` 维护触发器）。
- `app/modules/favorites/{schemas,repository,service,router}.py`：独立模块，通过 `FAVORITES_ENDPOINT_IDS`（API-016/017/018）注册进 `main.py` 的 `skip_ids`，替换原 501 骨架；OpenAPI 仍为 31 个唯一操作。
- 幂等（按 review `6490432744` 改为收藏专属单事务原子实现）：仅复用 `parse_idempotency_key` 做 UUID 校验，**不再把完整 `FavoriteItem` 交给共享 `run_idempotent` 落审计缓存**。收藏写入、`favorite.add` 审计、`operation_keys` 幂等预留与极简回执（`audit_logs` `action='idempotency.result'`，`detail` **仅含 `{statusCode, favoriteId}`**）在**同一事务**提交；24 小时同键同体回放原状态码（201/200），响应体按当前归属与目标可见性实时组装（异体 409 `IDEMPOTENCY_CONFLICT`，异常 `processing` 状态 409 `IN_PROGRESS`）。目标失效后回放返回 `available=false` 失效占位（`summary/sessionId` 为 `null`），原收藏已取消后回放返回 404 `NOT_FOUND` 不复活关系；回放不新增收藏行与审计。共享 G3-C `feedback/idempotency.py` 未改动，避免影响已合入模块。

### 前端（Frontend）

- `src/api/favorites.ts`：收藏接口封装与 `mapFavoriteItem` 字段适配（后端 `message/document`、`available`、`summary` → 前端 `qa/document`、`valid`、`excerpt`），失效项强制清空摘要与跳转参数。
- `src/components/FavoriteButton.vue`：可复用收藏按钮，处理收藏/取消状态回显、`Idempotency-Key` 生命周期（同一次网络/5xx 失败重试复用同一 UUID，成功或 4xx 后重置）、409 `MESSAGE_NOT_READY` 与 404 提示、预览模式本地切换；可挂载到文档卡片/阅读页，问答气泡侧仅需在 `status === 'done'` 的助手消息上传 `:target-type="'message'" :target-id="message.id"`。已按复核意见修复：监听 `targetType/targetId` 变化重置未决 `addIdempotencyKey`（防跨对象重放/错 409）；`favoriteId` 缺失时跨页遍历本人收藏列表（每页 100，直到找到或扫完 `total`）定位真实收藏 ID，避免取消误发 POST。
- `src/views/user/FavoritesView.vue`：接入真实列表接口与字段适配；类型筛选透传后端 `targetType` 并使用服务端分页（`PAGE_SIZE=20`，上一页/下一页与总数回显，切筛选重置页码，删除当前页最后一条自动退页；预览模式同样按页切片）；问答有效项跳转 `/chat/{sessionId}`，文档有效项跳转 `/kb/{documentId}`；失效项仅保留失效提示与“取消收藏”按钮；取消后重新拉取列表回显，404 时自动刷新同步状态。
- `src/views/user/DocumentReaderView.vue`：在页头操作区挂载文档侧 `FavoriteButton`（进入页面与路由 `documentId` 变化时跨页查询本人收藏，回显已收藏态与 `favorite-id` 并响应 saved/removed 事件，首次点击已收藏项直接发 DELETE；未改动问答主链 `ChatView.vue`、冻结路由 `router/index.ts`、公共 `http.ts`；`endpoints.ts` 仅由 `generate_contracts.py` 依据 CSV 契约备注生成）。

## 2. 接口与错误码口径（D-26 权限/字段/409/204 已于 2026-12-24 经曾谞炫 review 复核确认）

| 接口 | 成功状态码 | 业务与边界口径 |
|---|---|---|
| `GET /api/v1/favorites` | 200 | 仅查本人，排序 `created_at DESC, id DESC`；仅允许 `targetType`（`message`/`document`）、`page`（≥1）、`pageSize`（1～100，默认 20），未知/重复参数 422 `VALIDATION_ERROR`；每次读取实时重查目标可见性，失效项 `available=false`、`invalidatedAt` 非空，`summary`/`sessionId` 强制 `null`，不返回已删问答或已停用文档内容，并在同事务内持久化 `invalidated_at`。 |
| `POST /api/v1/favorites` | 首次 201；已存在 200 | 请求体 `{targetType, targetId}`（`extra=forbid` 拒绝 `userId` 等额外字段 422）；同用户同目标重复新增返回原项 200 不取消、不增行；同一数值 `targetId` 的 `message` 与 `document` 可并存；并发由唯一约束 + `ON CONFLICT DO NOTHING` 保护。必须带单个 UUID `Idempotency-Key`，缺失/非法/重复头 400 `BAD_REQUEST`；单事务原子幂等，回执只存 `statusCode/favoriteId`，重放实时按归属与可见性组装，失效目标回放返回失效占位、已取消关系回放 404。 |
| `DELETE /api/v1/favorites/{id}` | 204 | 仅物理删除本人 `favorites` 关系行，原会话/消息/文档不动；不存在、他人收藏或非法 ID 格式均返回 404 `NOT_FOUND`（ISO-10），返回体为空。 |

`message` 目标规则（与 G3-C `feedback` 模块一致）：
- 他人消息或不存在消息 → 404 `NOT_FOUND`（不泄露存在性）；
- 本人会话已软删、非助手角色或 `status != 'done'`（含 `streaming/error/cancelled`）→ 409 `MESSAGE_NOT_READY`（与基线 8.1 备注“error/cancelled 返回 409”一致；已删会话在读取收藏列表时返回失效占位）。

`document` 目标规则：可见性谓词与 `PostgresKnowledgeRepository` 完全一致（`publish_status='published'`、已设 `current_version`、版本 `ready` 且 `chunk_count>0`、在有效期 `valid_from/valid_to` 内，按北京时间当天日期）；草稿、停用、删除、过有效期文档一律返回 404 `NOT_FOUND`（对齐 ISO-15）。

三个接口的响应均显式携带 **`Cache-Control: no-store`**，防止个人收藏数据被浏览器或中间代理缓存（已在 `test_favorites_api.py` 对 GET/POST/DELETE 逐项断言）。

### 响应字段扩展说明（D-26 已登记并已经曾谞炫复核确认）

除 04 册最小 5 字段 `id, targetType, targetId, title, available` 外，补充 `createdAt, invalidatedAt, sessionId, summary`：
- `invalidatedAt` 与 `available` 严格互斥（`available=false ⇔ invalidatedAt 非空`），由 Pydantic 模型校验保证；
- `sessionId` 仅有效问答收藏返回，供 03 册 U03“从收藏页定位原问题和答案”跳转 `/chat/{sessionId}`（4 字段扩展已于 2026-12-24 经曾谞炫 PR #20 review 明确确认保留）。

## 3. 权限裁决 D-26（衔接 D-25）

- 基线附录 C 新增 **D-26**，B.2 同步收藏约束，决策指针更新至下一个 `D-27`，README 同步。
- `campusqa_app` 对 `public.favorites`：`SELECT`、`INSERT (user_id, target_type, target_id)`、列级 `UPDATE (invalidated_at)`、`DELETE`、序列 `USAGE`；**不授 TRUNCATE，不授 `user_id/target_type/target_id` UPDATE**。
- 其余业务表 DELETE 权限不变（仍仅 `feedbacks` 撤票与 `favorites` 取消收藏有 DELETE），`audit_logs` 仍仅 SELECT/列级 INSERT；新增审计动作 `favorite.add`、`favorite.remove` 仅写脱敏 ID 与请求号。

## 4. 两账号隔离测试矩阵与执行方式

廖负责的 4 项 G3-D 隔离用例（对应 `docs/G1-D-个人中心与纠错契约及隔离样例.md` 4.2 节）覆盖位置：

| ISO 用例 | 验收要点 | 离线测试 | 真实 PG 测试 |
|---|---|---|---|
| ISO-09 | 甲读 `/favorites` 只见自己，`total` 只计甲 | `tests/test_favorites_api.py::test_iso09_iso10_cross_account_isolation_and_cancel` | `tests/test_favorites_postgres.py::test_favorites_real_pg_isolation_idempotency_and_invalidation` |
| ISO-10 | 甲删乙的收藏 ID → 404 且乙不变 | 同上 | 同上 |
| ISO-15 | 甲收藏乙的助手消息、草稿或停用文档 → 404 不新增 | `test_post_target_boundaries_and_isolation` | 同上 |
| ISO-16 | 会话删除/文档停用后读取收藏只返回失效占位不返回正文 | `test_iso16_invalidated_targets_return_placeholder_only` | 同上（含 `invalidated_at` 落库断言） |

### 已在本机实跑的命令与真实结果（2026-12-24，含真 PG16 全量 0 skip）

文档与契约生成（仓库根目录）：
```bash
python Backend/scripts/generate_contracts.py          # 按 api-todo.csv 契约备注重新生成两份 registry.py 与 endpoints.ts
python Backend/scripts/generate_contracts.py --check  # 通过
python Backend/scripts/check_docs_consistency.py      # [OK] 全部一致性校验通过（6.3/8.1/8.2 已同步）
```

真实 PostgreSQL 16 环境：本地 Docker 容器 `pgvector/pgvector:pg16`（端口 55432），按 `Backend/platform/deploy/bootstrap.sql` 初始化 `campusqa_migrate` / `campusqa_app` 角色与 `vector`/`pg_trgm` 扩展，四套隔离测试库 `campusqa_user_test`、`campusqa_ctr_test`、`campusqa_mig_test`、`campusqa_auth_test` 两两互斥；迁移/清理连接用迁移管理员账号，运行连接用 `campusqa_app`；迁移链 `alembic upgrade head` 至 `0007_favorites`（`0007_favorites.py` 编号按王祎豪拍板不改）。

在 `CAMPUSQA_REQUIRE_DB_TESTS=1` 下三端全量真库实测（均 **0 skipped、0 failed**）：

| 套件 | ruff | pytest（`CAMPUSQA_REQUIRE_DB_TESTS=1`） | 无库离线对照（未设库环境变量） |
|---|---|---|---|
| `Backend/user-client` | All checks passed! | **449 项真库用例全过 / 0 skipped**（合并主干 `4a4f9e8` 含 #21；清库分组 `433 passed`＋`16 passed`。注：主干 #21 的 `test_chat_ask_postgres.py` 留存 6 个公共预置主题干扰同进程后置 `test_knowledge_repository_postgres.py` 精确列表断言，单进程全量直跑为 `448 passed/1 failed`，两测试文件均原样来自主干、非本分支改动） | 402 passed, 47 skipped |
| `Backend/ctr-client` | All checks passed! | **103 passed / 0 skipped**（含 #13 新增 5 项） | 纯单测可单独运行，真库全量 0 skip 已验证迁移升降级链 |
| `Backend/platform` | All checks passed! | **96 passed / 0 skipped** | 含 7 项 `auth_store` 真库用例，auth 库迁移至 head 后全过 |

收藏专项测试构成：
- `tests/test_favorites_api.py`：**22 项**纯离线 API/权限/契约测试全部 passed（含 ISO-09/10/15/16、幂等键回放与 409 `IDEMPOTENCY_CONFLICT`、OpenAPI 31 项检查、503 映射、`Cache-Control: no-store` 断言，以及新增的幂等存储最小字段/失效后重放/取消后重放 404/失败后零预留可重试 2 项测试）；无库时它们同样运行（用户端无库共 362 passed/31 skipped，31 项 skipped 来自其他模块 PG 测试与 `test_favorites_postgres.py` 的 3 项，不含收藏离线测试）。
- `tests/test_favorites_postgres.py`：**3 项**真 PG 测试（`test_migration_version_and_runtime_role_privileges`、`test_favorites_real_pg_isolation_idempotency_and_invalidation`、新增 `test_favorites_idempotent_atomic_replay_and_privacy`），真库全量中实际执行且全部 passed（非 skip）。前 2 项覆盖迁移版本 `0007_favorites`、`campusqa_app` 列级权限（`INSERT` 仅三列、`UPDATE` 仅 `invalidated_at`、`DELETE` 允许、`TRUNCATE` 拒绝）、归属列不可改，以及 ISO-09/10/15/16、跨类型同 ID 并存、幂等回放、重复 POST 200、取消 204、失效占位与 `invalidated_at` 落库；新增第 3 项专项覆盖：① 真库 `audit_logs` 回执 `detail` 键集合精确等于 `{statusCode, favoriteId}` 且不含原问答文本；② 同键重复 3 次回放与 **5 路并发同键请求**均只产生 1 条收藏行、1 条 `favorite.add` 审计与 1 条回执审计；③ 在业务写入后、回执落库前注入模拟崩溃，验证收藏行/`favorite.add`/`operation_keys` 预留/回执**全部整体回滚（0 残留）**，恢复后同键重试 201 成功且再次回放不重复；④ 会话软删失效后同键重放返回 `available=false`、`summary/sessionId=null` 且不含原文摘要，取消收藏后同键重放返回 404 不复活行。
- PG 测试种子已按真实约束修复并通过：种子整体包裹在单事务中（失败整体回滚、断言前后零残留）；`chat_messages` 显式 bigint 主键使用 `OVERRIDING SYSTEM VALUE` 并 `setval` 对齐序列；`user` 行带唯一 `client_request_id` 且终态字段满足 CHECK，`assistant` 行满足 `reply_to` 唯一及同会话关联；`done` 助手种子使用 `outcome='refused'`（满足 0 引用约束）与 `finished_at`，`streaming` 助手 `content=''`、`outcome=NULL`；清理时先将 `documents.current_version` 置 `NULL` 解除 `ON DELETE RESTRICT` 再删版本；软删会话目标测试前移到目标创建前记录 `before_count` 基准，确保计数断言口径正确。
- 另修复 `tests/test_auth.py` 中以 `/api/v1/favorites` 充当“未实现 501”示例的旧假设，改用仍属 501 骨架的 `/api/v1/profile`（API-019）验证 501 行为，不削弱原断言强度。

前端（在 `Frontend`）：
```bash
pnpm test         # 合并最新 main（4a4f9e8，含 #21）后 15 个测试文件、97 passed（其中 FavoritesAndButton.spec.ts 16 项：按钮竞态 4 项 + 阅读页回显与路由防误删集成回归 3 项等）
pnpm type-check   # vue-tsc --build 通过
pnpm build-only   # vite build 通过
pnpm exec eslint src/components/FavoriteButton.vue src/views/user/FavoritesView.vue src/views/user/DocumentReaderView.vue src/views/__tests__/FavoritesAndButton.spec.ts   # 通过
```

### 有测试库环境时的复跑步骤（交复核人 / CI）

1. 设置四套互斥测试库环境变量：`A08_USER_DATABASE_URL`/`A08_USER_RUNTIME_DATABASE_URL`、`A08_CTR_DATABASE_URL`/`A08_CTR_RUNTIME_DATABASE_URL`、`A08_MIG_DATABASE_URL`/`A08_MIG_RUNTIME_DATABASE_URL`、`CAMPUSQA_AUTH_TEST_DATABASE_URL`/`CAMPUSQA_AUTH_TEST_APP_DATABASE_URL`（运行连接账号必须为 `campusqa_app`，同套两连接指向同一测试库）；对 `auth` 测试库先以迁移连接执行 `alembic -c Backend/alembic.ini upgrade head`（在 `Backend` 目录）。
2. 设置 `CAMPUSQA_REQUIRE_DB_TESTS=1` 后分别在 `Backend/user-client`、`Backend/ctr-client`、`Backend/platform` 执行 `python -m pytest`，收藏定向复跑可执行 `python -m pytest tests/test_favorites_postgres.py tests/test_favorites_api.py`。

### 幂等回执原子性、持久化最小化与重放实时组装（响应 review `6490432744` 已完成代码整改）

- **问题回顾**：早期版本直接调用共享 `run_idempotent`，导致 ① 收藏业务写与回执保存分属不同事务（中途崩溃可能留下 `processing` 卡死键或重试重复写业务审计）；② `idempotency.result` 的 `detail` 持久化完整 `FavoriteItem`（含 `title` 提问摘要、`summary` 回答摘要）到只追加审计表；③ 回放直接返回缓存 `body`，原资源删除/停用后仍可能吐出旧正文。
- **整改实现（仅收藏模块，不改共享 `feedback/idempotency.py`）**：
  - `router.py` 改用 `service.add_favorite_idempotent` → `repository.add_user_favorite_idempotent`；请求摘要仍为 `{"targetType","targetId"}` 的规范化 JSON SHA-256（`actor_id` 已在 `operation_keys` 唯一范围内，不重复混入哈希）。
  - **单事务原子收敛**：`operation_keys` 预留（`ON CONFLICT` 行锁使并发同键请求自然串行等待）→ 目标校验与 `favorites` 写入及 `favorite.add` 审计 → `_insert_idempotency_receipt` 写入极简回执 `{"statusCode": 201/200, "favoriteId": ...}` → `operation_keys` 置 `status='done'` 并指向该回执审计 id，全部在同一事务内一次提交。任一步异常/崩溃整体回滚，不残留收藏、业务审计、`processing` 键或回执；业务校验失败（404/409）同样不占用幂等键。
  - **持久化最小化**：`audit_logs.detail` 对回执只含 `statusCode` 与 `favoriteId` 两个数值字段，绝不包含标题、问题摘要、答案片段或 `sessionId`。
  - **重放按当前归属与可见性组装**：回放只读回执中的 `favoriteId` 与原 `statusCode`，按 `f.user_id = 当前登录人 AND f.id = favoriteId` 重查该行，并复用与 `GET /favorites` 完全相同的 `_assemble_favorite_records` 可见性判定（实时处理 `invalidated_at` 标记/清除）：目标失效时返回占位标题、`available=false`、`invalidatedAt` 非空、`summary/sessionId=null`；若原收藏已被用户取消删除，返回 404 `NOT_FOUND`，回放绝不复活已取消关系或新增任何审计。

## 5. 外部协调项（不阻塞本分支代码评审，阻塞端到端闭环）

1. **迁移编号与顺序（王祎豪已拍板，2026-12-24）**：`0007_favorites` 编号不改（`revision='0007_favorites'`、`down_revision='0006_feedbacks_quality'`），归本 PR #20 先合入主干；并行 PR #14 的 `0007_knowledge_gaps` 由王祎豪顺延改为 `0008`。
2. **复核复审签署（曾谞炫）**：D-26 权限边界、4 响应字段扩展、`message` 非 `done`/已删会话 409 与取消 204 已在 PR #20 review 确认；本地真 PG16 `CAMPUSQA_REQUIRE_DB_TESTS=1` 实测（均 0 skipped，合并最新 main `4a4f9e8` 后）：管理端 103 passed、平台 96 passed、用户端真库 449 项全过（清库分组 433＋16；主干 #21 `test_chat_ask_postgres.py` 留存 6 个公共预置主题与同进程后置 G2-D 仓储测试存在跨测试残留冲突，单进程直跑 448 passed/1 failed，非本分支代码失败）、前端 97 passed，现按王祎豪最新复核评论（`8021677557`）要求，台账状态标为 `进行中`：① 收藏按钮在途竞态已按 review `6491110370` 修复（操作代次 + 目标快照，过期不落地/不发 DELETE），曾谞炫在 review `6491484833` 已确认按钮自身 4 类切换场景通过；② 按 review `6491484833` 修复阅读页路由切换误删：`DocumentReaderView.vue` 仅在详情 ID 与当前路由 ID 一致且详情就绪时挂载 `FavoriteButton`（按文档 ID 设 `key`），收藏 ID 与所属 `docId` 绑定、仅在归属当前路由文档时透传，路由切换或详情未就绪时按钮不挂载；已补 3 项路由集成延迟回归（B 收藏先返回但详情挂起零 DELETE、B 详情先到收藏后到正确收敛、A 慢收藏晚到不覆盖 B），待王祎豪与曾谞炫复审 Approve 后签署闭环。复审时如需指定复核环境，可使用上述本地隔离 PG16 测试库连接参数复跑。
3. **问答页挂载（王祎豪 / 曾谞炫，G3-A/B 或 U01 页面侧）**：问答气泡收藏按钮接入需读取助手消息真实 `id`（依赖聊天主链接口），本交付已提供 `<FavoriteButton target-type="message" :target-id="..." />` 组件但未改动 `ChatView.vue` 主体。
4. **文档阅读页非预览数据（API-028）**：`DocumentReaderView.vue` 非预览模式调用 `/kb/documents/{id}`（当前主干仍为 501 骨架），在 API-028 落地前，真实模式下的阅读页入口联调会受详情接口限制（按钮组件本身已通过单测与契约封装测试）。
