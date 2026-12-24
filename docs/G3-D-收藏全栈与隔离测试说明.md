# G3-D 收藏全栈与隔离测试说明（FR-U09）

> 实施分支：`feat/g3-d-favorites`（基于 `origin/main` `23f5946`）
> 牵头：廖沅恒；指定复核人：曾谞炫
> 口径红线：本交付为 **G3-D 中期代码与组件交付**；`api-todo.csv` 中 API-016/017/018 的 `实现状态` **继续保持 `TODO`**，`requirements-traceability.csv` 中 FR-U09 的验收结论 **继续保持 `未执行`**，正式接口验收归 P1/G4（见基线 6.3 / 8.4）。

## 1. 交付范围与文件清单

### 后端（user-client）与数据库

- `Backend/migrations/versions/0007_favorites.py`：新建 `public.favorites` 表（`UNIQUE(user_id, target_type, target_id)`、`target_type ∈ message/document`、索引 `ix_favorites_user_created(user_id, created_at DESC, id DESC)` 与 `ix_favorites_target(target_type, target_id)`、`updated_at` 维护触发器）。
- `app/modules/favorites/{schemas,repository,service,router}.py`：独立模块，通过 `FAVORITES_ENDPOINT_IDS`（API-016/017/018）注册进 `main.py` 的 `skip_ids`，替换原 501 骨架；OpenAPI 仍为 31 个唯一操作。
- 幂等：直接复用 `app/modules/feedback/idempotency.py` 的 `parse_idempotency_key` 与 `run_idempotent`（基于 `operation_keys` + `audit_logs`，24 小时同键同体回放原状态码与原响应，异体 409 `IDEMPOTENCY_CONFLICT`，处理中重入 409 `IN_PROGRESS`），不重复造轮子。

### 前端（Frontend）

- `src/api/favorites.ts`：收藏接口封装与 `mapFavoriteItem` 字段适配（后端 `message/document`、`available`、`summary` → 前端 `qa/document`、`valid`、`excerpt`），失效项强制清空摘要与跳转参数。
- `src/components/FavoriteButton.vue`：可复用收藏按钮，处理收藏/取消状态回显、`Idempotency-Key` 生命周期（同一次网络/5xx 失败重试复用同一 UUID，成功或 4xx 后重置）、409 `MESSAGE_NOT_READY` 与 404 提示、预览模式本地切换；可挂载到文档卡片/阅读页，问答气泡侧仅需在 `status === 'done'` 的助手消息上传 `:target-type="'message'" :target-id="message.id"`。
- `src/views/user/FavoritesView.vue`：接入真实列表接口与字段适配；类型筛选/关键词搜索；问答有效项跳转 `/chat/{sessionId}`，文档有效项跳转 `/kb/{documentId}`；失效项仅保留失效提示与“取消收藏”按钮；取消后重新拉取列表回显，404 时自动刷新同步状态。
- `src/views/user/DocumentReaderView.vue`：在页头操作区挂载文档侧 `FavoriteButton`（未改动问答主链 `ChatView.vue`、冻结路由 `router/index.ts`、公共 `http.ts` 与任何生成物）。

## 2. 接口与错误码口径（待曾谞炫复核确认）

| 接口 | 成功状态码 | 业务与边界口径 |
|---|---|---|
| `GET /api/v1/favorites` | 200 | 仅查本人，排序 `created_at DESC, id DESC`；仅允许 `targetType`（`message`/`document`）、`page`（≥1）、`pageSize`（1～100，默认 20），未知/重复参数 422 `VALIDATION_ERROR`；每次读取实时重查目标可见性，失效项 `available=false`、`invalidatedAt` 非空，`summary`/`sessionId` 强制 `null`，不返回已删问答或已停用文档内容，并在同事务内持久化 `invalidated_at`。 |
| `POST /api/v1/favorites` | 首次 201；已存在 200 | 请求体 `{targetType, targetId}`（`extra=forbid` 拒绝 `userId` 等额外字段 422）；同用户同目标重复新增返回原项 200 不取消、不增行；同一数值 `targetId` 的 `message` 与 `document` 可并存；并发由唯一约束 + `ON CONFLICT DO NOTHING` 保护。必须带单个 UUID `Idempotency-Key`，缺失/非法/重复头 400 `BAD_REQUEST`。 |
| `DELETE /api/v1/favorites/{id}` | 204 | 仅物理删除本人 `favorites` 关系行，原会话/消息/文档不动；不存在、他人收藏或非法 ID 格式均返回 404 `NOT_FOUND`（ISO-10），返回体为空。 |

`message` 目标规则（与 G3-C `feedback` 模块一致）：
- 他人消息或不存在消息 → 404 `NOT_FOUND`（不泄露存在性）；
- 本人会话已软删、非助手角色或 `status != 'done'`（含 `streaming/error/cancelled`）→ 409 `MESSAGE_NOT_READY`（与基线 8.1 备注“error/cancelled 返回 409”一致；已删会话在读取收藏列表时返回失效占位）。

`document` 目标规则：可见性谓词与 `PostgresKnowledgeRepository` 完全一致（`publish_status='published'`、已设 `current_version`、版本 `ready` 且 `chunk_count>0`、在有效期 `valid_from/valid_to` 内，按北京时间当天日期）；草稿、停用、删除、过有效期文档一律返回 404 `NOT_FOUND`（对齐 ISO-15）。

### 响应字段扩展说明（D-26 已登记，待复核确认）

除 04 册最小 5 字段 `id, targetType, targetId, title, available` 外，补充 `createdAt, invalidatedAt, sessionId, summary`：
- `invalidatedAt` 与 `available` 严格互斥（`available=false ⇔ invalidatedAt 非空`），由 Pydantic 模型校验保证；
- `sessionId` 仅有效问答收藏返回，供 03 册 U03“从收藏页定位原问题和答案”跳转 `/chat/{sessionId}`；若复核决定收紧为最小 5 字段，需同步明确前端定位方式。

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

### 已在本机实跑的命令与真实结果（2026-12-24）

在仓库根目录：
```bash
python Backend/scripts/check_docs_consistency.py
python Backend/scripts/generate_contracts.py --check
```

在 `Backend/user-client`：
```bash
python -m ruff check app tests   # All checks passed!
python -m pytest                 # 264 passed, 17 skipped
```
其中 `tests/test_favorites_api.py` 新增 20 项纯离线测试**全部 passed**（模型校验、迁移 DDL 权限文本检查、ISO-09/10/15/16、幂等键回放与 409、OpenAPI 31 项检查、503 映射）；3 项真实 PG 测试在本机因未配置 `A08_USER_DATABASE_URL` / `A08_USER_RUNTIME_DATABASE_URL` 按 D-24 护栏自动 **skipped**（未设置 `CAMPUSQA_REQUIRE_DB_TESTS=1`）。管理端迁移测试 `test_model_routes_migration.py`、`test_chat_core_migration.py` 的版本与表清单断言已同步到 `0007_favorites`，本机同样因无测试库配置 skip。

在 `Frontend`：
```bash
pnpm test         # 5 个测试文件、23 passed（含新增 FavoritesAndButton.spec.ts 5 项）
pnpm type-check   # vue-tsc --build 通过
pnpm build-only   # vite build 通过
pnpm exec eslint src/api/favorites.ts src/components/FavoriteButton.vue src/views/user/FavoritesView.vue src/views/user/DocumentReaderView.vue src/views/__tests__/FavoritesAndButton.spec.ts   # 通过
```

### 有测试库环境时的复跑步骤（交复核人 / CI）

1. 设置 `A08_USER_DATABASE_URL`（迁移账号）与 `A08_USER_RUNTIME_DATABASE_URL`（`campusqa_app`），指向隔离的 `test_*` 库；若强约束所有 PG 测试必须运行再设 `CAMPUSQA_REQUIRE_DB_TESTS=1`。
2. 执行 `python -m pytest tests/test_favorites_postgres.py tests/test_chat_core_schema.py`（内部自动 `alembic upgrade head` 至 `0007_favorites`）。
3. 执行 `Backend/ctr-client` 下 `pytest tests/test_model_routes_migration.py`，验证完整 upgrade→downgrade→upgrade 链与 D-26 权限矩阵。

## 5. 外部协调项（不阻塞本分支代码评审，阻塞端到端闭环）

1. **迁移链协调（梁展榕）**：`0007_favorites` 的 `down_revision` 当前为 `0006_feedbacks_quality`。若合入主干前出现其他并行 `0007_*` 迁移，需由梁协调串链并调整 `down_revision`。
2. **复核签署（曾谞炫）**：确认 D-26 中响应字段扩展（尤其 `sessionId` 与取消 204）与 `message` 已删会话 409 口径；在真实测试库跑通 `test_favorites_postgres.py` 后签署。
3. **问答页挂载（王祎豪 / 曾谞炫，G3-A/B 或 U01 页面侧）**：问答气泡收藏按钮接入需读取助手消息真实 `id`（依赖聊天主链接口），本交付已提供 `<FavoriteButton target-type="message" :target-id="..." />` 组件但未改动 `ChatView.vue` 主体。
4. **文档阅读页非预览数据（API-028）**：`DocumentReaderView.vue` 非预览模式调用 `/kb/documents/{id}`（当前主干仍为 501 骨架），在 API-028 落地前，真实模式下的阅读页入口联调会受详情接口限制（按钮组件本身已通过单测与契约封装测试）。
