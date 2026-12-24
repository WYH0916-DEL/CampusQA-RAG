# G4-D 站内通知消费端实施记录（API-023 / API-024）

> 范围：本人站内通知的查询、未读筛选、标记已读与前端个人中心通知区真实 DTO 联调，不含通知触发源。
> 关联需求：`FR-U10`（`AC-U10-07` 后半句已有通知查询、`AC-U10-08` 跨账号已读隔离、`AC-U10-09` 点击定位本人纠错处理结果）。

## 1. 最小切片边界与未声称闭环项

- **本切片做**：
  - 迁移 `0010_notifications` 建表 `public.notifications`、`campusqa_app` 列级最小权限、`(user_id, event_key)` 唯一约束与本人查询索引。
  - `API-023 GET /api/v1/notifications`（`unreadOnly` 布尔筛选、`page`/`pageSize` 分页、`created_at DESC, id DESC` 排序）。
  - `API-024 PATCH /api/v1/notifications/{id}`（严格 `{"read": true}`，保留首次 `readAt`，跨账号/不存在/非法 ID 统一 404）。
  - 前端 `ProfileView.vue` 通知区改用冻结契约 `summary` / `readAt` / `correctionId` 字段，修复旧代码漏传 `{ read: true }` body（原实现必 422）与错误读取 `content/body`/`read/isRead` 的问题；增加“全部 / 仅看未读”筛选与点击通知在下方“我的纠错记录”列表定位高亮（AC-U10-09，不跳转管理端）。
- **本切片不做、不声称闭环**：
  - 通知触发源 `API-056`（`POST /internal/notifications`，归曾谞炫）及 AC-U10-05（办结自动生成通知）、AC-U10-06（同一事件自动去重触发）。
  - `AC-U10-07` 前半句“关闭通知开关后办结不新增提醒”属于触发端职责；本切片只验证后半句“关闭开关的账号已有通知与处理状态仍可查询”（乙账号 `notify_enabled=false` 仍可查询本人已有通知）。
  - `api-todo.csv` 的 `实现状态` 按基线 8.4 保持 `TODO`（未解除 TODO 三要件中的复核签署）；任务台账 `delivery-plan.csv` 不在代码 PR 中夹带回填。

## 2. 数据表与权限设计

- 表字段对齐《05 数据库设计与数据字典》`notifications` 与 G1-D 数据映射：
  - `id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY`
  - `user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT`
  - `event_key varchar(128) NOT NULL`，`UNIQUE (user_id, event_key)`（供后续触发端按事件幂等去重）
  - `category` / `kind` 固定 `'correction_result'` 且 `kind = category`，`content varchar(300)` 去空白后 1～300 字（对应 DTO `summary`）
  - `correction_id bigint REFERENCES public.corrections(id) ON DELETE SET NULL`（纠错到期清理后保留通知摘要、`correctionId` 变 null）
  - `read_at timestamptz` 可空（未读为 null），约束 `read_at IS NULL OR read_at >= created_at`；`created_at timestamptz NOT NULL DEFAULT now()`
- 索引：`ix_notifications_user_created (user_id, created_at DESC, id DESC)` 与部分索引 `ix_notifications_unread_user_created ... WHERE read_at IS NULL`。
- 运行角色 `campusqa_app` 授权：
  - `SELECT`
  - 列级 `UPDATE (read_at)`（无表级 UPDATE；`content` / `user_id` / `event_key` 更新均被数据库拒绝）
  - 列级 `INSERT (user_id, event_key, category, content, correction_id, kind)`（不含 `read_at` / `id` / `created_at`，防止伪造已读时间）
  - 序列 `USAGE`；**无 `DELETE` / `TRUNCATE`**。

## 3. 接口契约与幂等口径

- `GET /notifications`：
  - 鉴权后只按 `principal.subject` 过滤，不接受前端传 `userId`；`unreadOnly` 缺省 `false`（显式布尔参数），`page>=1`、`pageSize` 1～100（默认 20）。
  - 未知或重复查询参数返回 422 `VALIDATION_ERROR`；响应头 `Cache-Control: no-store`。
- `PATCH /notifications/{id}`：
  - 严格接收 `{"read": true}`：`read=false`、`read=1`、字符串或多余字段均 422。
  - `notifications` 无 `revision` 列，04 写入规则只强制非豁免 POST 带 `Idempotency-Key`、有 `revision` 的更新带 `If-Match`；G1-D ISO-17 直接重复发送同一 PATCH，因此本接口**不强制** `Idempotency-Key` / `If-Match`，靠 SQL `COALESCE(read_at, GREATEST(statement_timestamp(), created_at))` 原子保留首次已读时间。
  - 非数字、前导零、超 bigint 范围路径参数与“他人通知/不存在”统一 404 `NOT_FOUND`（防枚举）。

## 4. 测试与迁移验证证据

测试环境：本机 Windows + Docker `campusqa-pg16-local`（PostgreSQL 16，`127.0.0.1:55432`），运行角色 `campusqa_app`，`CAMPUSQA_REQUIRE_DB_TESTS=1`；user / ctr / migration / auth 四组使用互不相同的隔离测试库（D-24）。验证 commit SHA 见本 PR 描述。

- Alembic：`alembic heads` 单行输出 `0010_notifications (head)`；在独立干净库实测 `upgrade head` → `downgrade 0009_standard_questions`（`notifications` 表删除、`standard_questions` 表保留，`version_num=0009_standard_questions`）→ `upgrade head` 全部 `rc=0`。
- 真 PostgreSQL 全套（0 skipped）：
  - 合并树基础：PR #28（merge commit `28b5ec7`）与 PR #30（merge commit `fec5dc4`）均已合入 `main`，本分支 merge 最新 `origin/main`（`fec5dc4`）后测试；验证树与推送 commit 的 tree 完全一致（commit SHA 见 PR 描述）。
- user-client：**595 passed / 0 skipped**（含 #30 API-011 取消真 PG 用例，以及新增 `tests/test_notifications_postgres.py` 6 项：排序分页与 `unreadOnly`、关闭通知开关账号仍可查本人通知、双向跨账号 PATCH 404 且目标 `read_at` 不变、ISO-17 重复已读 `readAt` 不变、删除纠错后 `correctionId` 置 null 摘要保留、`campusqa_app` 列级权限与 `event_key` 唯一；并同步更新 `test_two_account_isolation.py` 为 `/notifications` 返回 200 且互不含对方摘要）。测后 `notifications` 表 0 行、测试种子用户 0 残留。
  - ctr-client：**193 passed / 0 skipped**（`test_model_routes_migration.py` 与 `test_chat_core_migration.py` 的全库升降级断言合并保留 `standard_questions` 与 `notifications` 两表集合，最终 head 版本断言统一为 `0010_notifications`）。
  - platform：**109 passed / 0 skipped**。
- user-client 离线（未配置 PG 环境变量）：**521 passed / 74 skipped**（跳过均为需真实 PG 的用例）。改动后端文件 Ruff `check` 与 `format --check` 通过。
- 离线 pytest 与 lint：
  - user-client 离线（不配 PG 环境）：**483 passed / 60 skipped**；新增 `tests/test_notifications_api.py` 覆盖契约字段/时间格式/查询参数与 body 负例/ID 404/503/401 与 0010 迁移 SQL 权限断言。后端改动与新增文件 Ruff `check` 与 `format --check` 全通过。
- 前端：`pnpm test` **23 files / 152 passed**（`ProfileView.spec.ts` 11 passed，原有 7 项保持通过，新增 4 项：真实 DTO 与 AC-U10-09 本人纠错区定位不跳管理端、标已读 deferred 挂起防重复且传 `{ read: true }` body 回填服务端 `readAt`、`unreadOnly` 切换 deferred 乱序丢弃过期慢响应、仅看未读下标记已读后刷新列表）；`type-check`、改动文件 `eslint` 与 `build-only` 通过。

## 5. 与 PR #28 的迁移链合并结果与运行态重算（已按 #28 先合执行）

PR #28（G3-B 标准问）已合入 `main`（merge commit `28b5ec7`，含 `0009_standard_questions`）。按 PR 内既定“#28 先合”分支，本 PR 已 merge 最新 `origin/main`（`28b5ec7`）解冲突：

- `0010_notifications.py` 的 `down_revision` 已由 `"0008_knowledge_gaps"` 改为 **`"0009_standard_questions"`**，迁移链变为线性 `0008_knowledge_gaps → 0009_standard_questions → 0010_notifications`，`alembic heads` 单行 `0010_notifications (head)`。
- 迁移 head 断言同步更新为 `0010_notifications`，同时保留 #28 新增的 `standard_questions` 表与外键断言：`test_chat_core_schema.py`（`chain[-11:]` 含 `0009` 与 `0010`）、`test_chat_core_migration.py`、`test_model_routes_migration.py`（`all_tables` 同时含 `*_STANDARD_QUESTION_TABLES` 与 `*_NOTIFICATION_TABLES`）、`test_favorites_postgres.py`、`test_notifications_api.py`。
- `docs/Api/api-todo.csv` 合并后保留双方契约备注（API-012/013 与 API-023/024），84 行 `实现状态` 全部保持 `TODO`；3 份注册表经 `generate_contracts.py` 机器生成（未手改）。`delivery-plan.csv` 与 `origin/main` 零差异（保留主干 G4-D `进行中` 口径）。
- 运行态口径按合并后 `app.main` 实际挂载代码核对：用户挂载非仓储 **22 项**（`API-001～010` 10 项 + `API-012～020` 9 项 + `API-022～024` 3 项）+ 仓储可查询 **4 项** + 用户受保护 501 **5 项**（`API-011、API-021、API-029～031`，由 `main.py` 的 `skip_ids` 计算得出）= 31；管理端挂载 **34 项** + 受保护 501 **19 项** = 53。全局为 **`56+4+24=84`**（王祎豪评论括号中估的 `57+4+23` 系把仍处 501 的 `API-011` 计入 `API-001～020`，已在评论中以代码集合佐证说明）。

## 5.1 与 PR #30（API-011 取消）合入后的二次主干同步

PR #30 随后合入主干（merge commit `fec5dc4`），其携带 API-011 取消路由挂载与前端 `chatRecovery` 恢复逻辑。本分支再次 merge 最新 `origin/main`（`fec5dc4`）：

- 冲突范围：仅 5 份文档运行态段落（根 README、docs/README、user/ctr README 与基线文档，共 11 处冲突块）；`Backend/user-client/app/main.py` 与 `api-todo.csv` 自动合并，`profile_router`（含 `API-023/024`）与 API-011 取消路由均在 `skip_ids` 中正确排除脚手架 501 并真实挂载。
- 迁移链：#30 无新增迁移，`0010_notifications` 仍顺接 `0009_standard_questions`，`alembic heads` 单 head 为 `0010_notifications`，`upgrade head → downgrade 0009_standard_questions → upgrade head` 往返全部通过。
- 台账与生成物：`delivery-plan.csv` 与 `origin/main` 零差异；`api-todo.csv` 保留 API-011、API-012/013 与 API-023/024 双方契约备注，84 行 `实现状态` 仍全为 `TODO`；`registry.py` 与 `endpoints.ts` 由 `generate_contracts.py` 机器重生成。
- 最新运行态终态：用户端挂载非仓储 **23 项**（`API-001～020` 20 项 + `API-022～024` 3 项）+ PG 仓储 **4 项** + 受保护 501 **4 项**（`API-021`、`API-029～031`）= 31；管理端挂载 **34 项** + 501 **19 项** = 53。全局 **`57+4+23=84`**（`API-011` 挂载后用户 501 由 5 项减为 4 项、全局 501 由 24 项减为 23 项，与组长 2026-12-24 20:45 评论一致）。第 5 节中的 `56+4+24=84` 与 `567` 为 #30 合入前那一轮合并树的历史快照（PR 页面描述仍显示上一轮数字），最新口径与实测数字以本节及 PR 最新评论为准。
