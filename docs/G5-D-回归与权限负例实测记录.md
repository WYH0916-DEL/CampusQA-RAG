# G5-D 四项功能回归、权限负例与证据核对记录

- **任务编号**：`G5-D`（负责人：廖沅恒；复核人：曾谞炫）
- **计划窗口**：2026-12-28 至 2026-12-30（12-28 验收录制、12-29 23:00 前提交、12-30 答辩）
- **覆盖范围**：本人名下 4 项需求共 23 条验收点：`FR-U07`（TC28，4 条）、`FR-U09`（TC30，4 条）、`FR-U10`（TC31/TC60/TC61/TC62，11 条）、`FR-U11`（TC32，4 条）。
- **记录性质**：负责人第 1 步实测排查与证据核对记录，**未代签复核人**；`api-todo.csv` 中 6 个接口 `TODO` 按基线 8.4 保持原状待复核人签署解除，`G5-D` 交付任务在独立演示录制、前置 `G4 已验收` 与复核人 Review 签署完成前保持 `进行中`。

## 1. 实测环境与执行口径

| 项目 | 配置 |
|---|---|
| 真库沙箱 | 官方 `scripts/dev.py test-pg` / `PgSandbox` 拉起的一次性 Docker 容器，镜像 `pgvector/pgvector:0.8.2-pg16-bookworm`（PostgreSQL 16.14），与 CI `test-pg` 同镜像同入口 |
| 权限与开关 | 运行库连接统一使用最小权限运行角色 `campusqa_app`，注入 `CAMPUSQA_REQUIRE_DB_TESTS=1`，门禁硬要求 `skipped=0`、`failed=0`、`error=0` |
| 隔离与零残留 | 4 个 `test_` 前缀互斥库；`alembic upgrade head` 断言唯一 head；各测试夹具在 `finally` 清理种子并断言 `users`、`corrections`、`notifications`、`operation_keys`、`audit_logs` 等无残留；套件结束后沙箱自动销毁并断言不存在 |
| 前端环境 | Node 24（本地 v24.21.0），Vitest 全量无过滤 + `vue-tsc --build` 类型检查 |

## 2. 执行基线与通过数字（均为真实本地运行结果）

### 2.1 最新主干基线 `a84011c`（`origin/main`，含 PR #68 冷启动修复与 PR #66）

| 检查项 | 实测数字 | 结论 |
|---|---|---|
| `python scripts/dev.py test-pg`（官方严格真库全量） | `ctr-client` **422 passed**；`user-client` **805 passed**；`platform` **115 passed**（另 17 subtests passed）；合计 **1342 passed / 0 skipped / 0 failed**，退出码 0 | 通过（耗时约 104s / 74s / 5s，沙箱自动销毁断言通过） |
| 前端 Vitest 全量（`node node_modules/vitest/vitest.mjs run`） | **Test Files 38 passed (38)，Tests 234 passed (234)**，退出码 0 | 通过 |
| 前端类型检查（`vue-tsc --build`） | 退出码 0，无类型错误 | 通过 |
| GitHub 远端 CI（`a84011c`） | `test-pg`、`frontend`、`test-offline`、`scripts-unit-tests`、`docs-and-lint` 五项 `completed=success` | 通过 |

### 2.2 补充断言固化切片（纯测试提交 `ef1fcb88571650a6f697ca3c6c92d622d2ef726f`，独立 PR）

为补齐主干既有测试文件中少数“代码逻辑成立但未直接断言”的真库边界点，另以独立最小切片分支 `feat/g5d-ac-regression-probes` 提交 7 个正式测试项（只改 4 个 `*_postgres.py` 测试文件，不改业务代码）：

| 检查项（提交 `ef1fcb8`） | 实测数字 |
|---|---|
| `python scripts/dev.py test-pg`（同严格沙箱口径） | `ctr-client` **425 passed / 0 skipped / 0 failed**（109.99s）；`user-client` **809 passed / 0 skipped / 0 failed**（94.69s）；`platform` **115 passed / 0 skipped / 0 failed**（另 17 subtests passed，5.28s）；合计 **1349 passed / 0 skipped / 0 failed**，退出码 0，沙箱自动销毁 |
| `python scripts/dev.py ruff` | 后端三处 `ruff check` 全部通过（退出码 0） |
| `python scripts/dev.py test-offline`（剥除 DSN） | `ctr-client` 340 passed / 85 skipped / 0 failed；`user-client` 709 passed / 100 skipped / 0 failed（退出码均 0，新增真库用例按预期正常跳过） |

## 3. 23 条 AC 逐条核对映射

| AC 编号 | 验收原文 | 结论 | 真库与前端实测证据 |
|---|---|---|---|
| AC-U07-01 | 空内容与 501 字拦截。 | 通过 | 补充固化测试 `test_profile_corrections_postgres.py::test_ac_u07_01_u07_02_invalid_length_and_pending_not_searchable_on_real_pg`（真库空/纯空白/501 字 422 `VALIDATION_ERROR` 且行数不增）；单测 `test_profile_corrections_api.py` 边界 1/500/501 字；前端 `ChatViewCorrection.spec.ts` `AC-U07-01` 码点校验 |
| AC-U07-02 | 待审文本不参与回答。 | 通过 | 同上真库测试（带唯一标记词的 pending 补充依据提交后 `chunks` 表 0 命中、原 `chat_messages.content` 未变、`GET /api/v1/kb/search` 返回 200 `total=0`）；既有真库提交回滚测试 |
| AC-U07-03 | 驳回必须说明原因。 | 通过 | 补充固化测试 `test_governance_review_postgres.py::test_ac_u07_03_rejected_invalid_reply_422_without_side_effects_on_real_pg`（`rejected` 缺 `reply` / 空串 / 纯空白 / 1001 字真库全 422，状态保持 `pending`、零通知） |
| AC-U07-04 | 采纳记录可追踪处理人和时间。 | 通过 | 补充固化测试 `test_governance_review_postgres.py::test_ac_u07_04_accept_persists_handled_by_and_handled_at_on_real_pg`（响应与 DB `handled_by/handled_at/resolution` 一致且时间偏差 < 600s）；既有 `test_pg_02` 并发单赢家与审计测试；`test_g4ux_receipt_isolation_postgres.py` 学生回执链路 |
| AC-U09-01 | 重复新增只出现一条。 | 通过 | 真库 `test_favorites_postgres.py`（同键 201 回放、异键重复 POST 200 返回同一收藏 ID 不重复建行） |
| AC-U09-02 | 不同类型相同编号可并存。 | 通过 | 同上真库测试（相同 `targetId` 不同 `targetType` 各自生成独立收藏 ID） |
| AC-U09-03 | 原会话删除后看不到正文。 | 通过 | 同上真库测试（软删原会话与停用文档后 `available=False`、`invalidatedAt` 非空、`summary=None`、`sessionId=None`，响应原文不含原问答正文与停用文档标题）；前端 `FavoritesAndButton.spec.ts` 失效卡片用例 |
| AC-U09-04 | 移除后刷新不再显示。 | 通过 | 同上真库测试（DELETE 204 后重新 GET `total` 减少、重复 DELETE 404，且原 `chat_messages`/`documents` 行仍保留，符合 D-26）；前端取消后刷新用例 |
| AC-U10-01 | 非法头像不覆盖旧图。 | 通过 | 真库 `test_profile_avatar_postgres.py` 全生命周期测试（换图成功后传不支持类型返回 415，DB `avatar_url` 保持旧图 URL）及回滚保留旧文件用例；单测超 2MB/坏 magic/损坏解码不动旧图；前端 `ProfileView.spec.ts` 本地拦截 GIF 与超 2MB 不发请求 |
| AC-U10-02 | 昵称刷新后生效。 | 通过 | 真库 `test_profile_corrections_postgres.py`（PATCH `"  新昵称甲  "` 后重新 GET `/profile` 持久化为 `"新昵称甲"`） |
| AC-U10-03 | 改为教职工不能访问后台。 | 通过 | 真库 `pg_env` 既有测试（`identity` 改为 `staff` 后 DB `users.role` 仍为 `user`、重新登录 JWT `role=user`、`role` 直写 422）+ 补充固化测试 `test_ac_u10_03_staff_identity_with_user_role_forbidden_on_admin_routes`（staff 身份新令牌打 `/admin/corrections`、`/admin/quality-marks`、`/admin/faqs` 全 403，无令牌 401） |
| AC-U10-04 | 关闭提醒不影响审核记录。 | 通过 | 真库 `test_pg_03_notify_switch_and_transaction_rollback`（`notify_enabled=false` 被驳回审核仍 200 落库、审计写 1 条且 `notified=False`、通知 0 条）与 `pg_env` 关提醒查纠错测试 |
| AC-U10-05 | 开启通知后纠错办结，自动生成一条指向本人处理结果的站内通知。 | 通过 | 真库 `test_pg_02`（开启通知用户被采纳后生成 1 条 `event_key=correction_result:{id}`、`correction_id` 指向该纠错、内容为固定脱敏摘要的通知）+ `test_g4ux_receipt_isolation_postgres.py` 学生端查回执 |
| AC-U10-06 | 同一纠错重复提交处理结果，通知按纠错编号去重不新增。 | 通过 | 真库 `test_pg_02`（重复裁决 409 `ALREADY_HANDLED`，通知数 `dup_notices == 1`，DB 层 `(user_id,event_key)` 唯一约束直插触发 `UniqueViolationError`） |
| AC-U10-07 | 关闭通知后办结不新增提醒，已有通知与处理状态仍可查询。 | 通过 | 真库 `test_pg_03`（关闭提醒办结不新增通知、处理状态可查）+ `test_notify_disabled_user_can_still_query_own_notifications`（关提醒用户仍可查本人历史通知） |
| AC-U10-08 | 甲查询或标记已读乙的通知被拒，返回资源不存在或权限不足。 | 通过 | 真库 `test_cross_account_mark_read_404_and_leaves_row_untouched` 与 `test_g4ux_receipt_isolation_postgres.py`（跨账号 PATCH 已读返回 404 且乙 DB `read_at` 仍为 NULL）；通知列表仅按本人 `user_id` 过滤 |
| AC-U10-09 | 点击通知定位本人对应纠错的处理结果，不跳至管理端。 | 通过 | 前端 `ProfileView.spec.ts` 专项用例 `点击在本人纠错区定位且不跳管理端（AC-U10-09）`；真库 `/notifications` 返回 `correctionId` 供本人纠错区定位 |
| AC-U10-10 | 重复标记已读保留首次已读时间。 | 通过 | 真库 `test_mark_read_idempotent_preserves_first_read_at`（二次标已读后 `read_at` 保持首次时间戳不变） |
| AC-U10-11 | 筛选未读时仅返回未读项，已读与未读分列不串。 | 通过 | 真库 `test_list_notifications_order_pagination_and_unread`（`unreadOnly=true` 仅返回未读、分页与排序准确）及 `test_g4ux_receipt_isolation_postgres.py`（标已读后从未读列表消失）；前端未读筛选乱序响应丢弃用例 |
| AC-U11-01 | 两种选择顺序结果一致。 | 通过 | 补充固化测试 `test_knowledge_repository_postgres.py::test_ac_u11_01_u11_04_http_filter_order_and_pagination_on_real_pg`（真库 HTTP 两种参数顺序响应 JSON 完全一致）+ 前端 `KbView.spec.ts` `AC-U11-01` |
| AC-U11-02 | 无结果展示空状态。 | 通过 | 上述真库 HTTP 交叉筛选 `total=0` 且 `items=[]` 返回 200 + `test_repository_intersection_and_pagination_totals` + 前端 `AC-U11-02` 空状态与重置恢复用例 |
| AC-U11-03 | 停用后旧详情地址无法取原件。 | 通过 | 既有真库 `test_ac_u11_03_disabled_and_invisible_old_urls_return_404_on_real_pg`（详情 404 不泄露标题）+ 补充固化参数化测试 `test_ac_u11_03_preview_stream_also_404_on_real_pg`（停用/过期文档 `/preview` 原件流也 404、不返回 `application/pdf`） |
| AC-U11-04 | 翻页时筛选不丢失。 | 通过 | 上述真库 HTTP 带 `deptId` 筛选翻第 1/2/99 页 `total` 均保持筛选后值且第 1/2 页文档 ID 不重复、超页 `items=[]` + 前端 `AC-U11-04` 翻页保留筛选与详情返回不丢状态 |

## 4. 权限负例矩阵核对（全部在真库套件内通过）

| 负例场景 | 预期结果 | 实测来源 |
|---|---|---|
| 未携带 Bearer Token 访问资料/收藏/通知/纠错/KB 接口及管理端接口 | 401 | 真库治理、资料纠错、KB 详情及本次补充测试 |
| 普通学生或 `identity_type=staff` 但 `role=user` 访问 `/api/v1/admin/*` | 403 | 真库治理 `test_pg_01/02` 及本次 `staff` 身份负例测试 |
| 登录请求体夹带 `role` 字段试图提权 | 422 | 真库 `test_two_account_isolation_postgres.py` |
| 甲读取/处理乙的纠错或标记乙的通知已读、操作乙的收藏 | 404 资源不存在（不泄露存在性）且原数据不变 | 真库 `test_profile_corrections_postgres.py`、`test_notifications_postgres.py`、`test_favorites_postgres.py` |
| 退出登录 / 账号停用 / 改密后旧会话继续使用 | 仅撤销对应目标账号的会话，另一账号会话不受影响 | 真库 `test_two_account_isolation_postgres.py`（真实登录 + JWT） |
| 最小权限运行账号 `campusqa_app` 在数据库层直写 `UPDATE users SET role='admin'` 或越权物理删除/清空业务表 | 权限拒绝 / 无 DELETE、TRUNCATE 权限 | 真库 `test_profile_avatar_postgres.py`、`test_notifications_postgres.py`、`test_favorites_postgres.py` |
| 收藏/通知事务故障注入（如通知写入异常） | 整体回滚，纠错状态保持 `pending`，零部分残留 | 真库 `test_pg_03` 及资料幂等回滚测试 |

## 5. 尚未闭环事项与复核边界（如实说明）

1. **`api-todo.csv` 6 项 TODO 未在本记录中解除**：`API-021`、`API-023`、`API-024`、`API-025`、`API-027`、`API-028` 代码与实测均已具备，但按基线 8.4 第③要件需负责人与复核人在 CSV 证据/评审记录中签字注明日期/提交号，由复核人曾谞炫签署后另行收口，本 PR 不代改 `实现状态`。
2. **`G5-D` 前置条件 `G4 已验收` 尚未闭环**：`delivery-plan.csv` 中 `G4-D` 当前状态为 `待复核`（复核人曾谞炫），需先完成 G4-D 复核签署。因此 `delivery-plan.csv` 中 `G5-D` 本次仅由 `未开始` 更新为 `进行中`。
3. **独立演示现场录制**：AC 回归与权限负例已通过自动化与真库测试证明，演示录屏按同目录《G5-D 独立演示操作清单》（`docs/G5-D-独立演示操作清单.md`）用真实账号（`demo01` / `demo02` / `admin`，关闭 `VITE_SCAFFOLD_PREVIEW`）现场执行并留存录制文件后，再补记演示文件位置并提请复核人签署 `G5-D`。
4. **需求追踪表 `当前结论` 依据**：按基线说明“状态只有取得运行证据后才可从未执行改为通过/失败”，`FR-U07`、`FR-U09`、`FR-U10`、`FR-U11` 在取得上述实测证据后回填为 `通过`；最终生效以复核人曾谞炫在本 PR 上正式 Review **Approve** 为准。
