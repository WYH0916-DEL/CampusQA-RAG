# G1-D 个人中心与纠错请求模型及两账号隔离样例

> 任务：G1-D「定义个人中心与纠错请求模型，准备两账号隔离样例」（负责人：廖沅恒；复核人：曾谞炫）。
> 依据：《04 前后端接口契约》v3.0（FR-U07、FR-U10）、《01 需求规格说明书》AC-U07-01～04 / AC-U10-01～11、《05 数据库设计与数据字典》users / corrections / notifications 字段。
> 状态：模型、样例与隔离测试已合入主干（PR #9，2026-12-24 09:33 合并，合并提交 `8cc146f`），复核人曾谞炫（`@AEngr-Koria`）就 `44004ec` 给出 Approve 意见并确认第 5 节 6 项口径；因 G1 阶段门禁尚未全部通过，任务状态按基线 6.1 保持 `待复核`（签署与合并记录见第 8 节）。不改变接口 `实现状态`（API-015、API-019～024 仍为 `TODO`，未登录返回 401，鉴权后返回 501 骨架）。

## 1. 本轮交付范围

- **请求/响应模型**：`Backend/user-client/app/modules/profile/schemas.py`（API-019～021、023～024）、`Backend/user-client/app/modules/corrections/schemas.py`（API-015、022）；公共 `IdStr`、北京时间 `Timestamp` 提取到 `Backend/user-client/app/schemas/common.py`，`knowledge/schemas.py` 复用同一实现。
- **mock 样例**：`docs/mock/` 下 9 个 JSON 文件（纯请求体/响应体，与现有 `kb-*.json` 同风格），可直接供前端联调；测试对每个样例与模型做 `model_dump(by_alias=True)` 往返比对。
- **两账号隔离样例**：`Backend/user-client/tests/test_two_account_isolation.py`（真实 PostgreSQL 16 + 真实登录/JWT 会话）+ 本文第 4 节隔离用例清单。
- **明确不在本轮范围**：API-016～018 收藏（归 G3-D）；个人中心/纠错/通知的路由实现与落库（归 G4-D，依赖梁展榕的 corrections / notifications 表迁移与 G2-C 的文档/会话表）；因此本分支**不挂载真实路由**，现有 501 骨架保持不动。

## 2. 冻结的 DTO 与校验口径

通用约定：camelCase 传输；请求体 `extra="forbid"`（提交 `userId`、`role`、`identity_type` 等未约定字段即 422）；ID 为 1～9223372036854775807 的十进制字符串；时间按北京时间 RFC 3339（`+08:00`）输出；空值显式 `null`。

| 接口 | 请求模型 | 响应模型 | 冻结约束 |
|---|---|---|---|
| API-019 `GET /profile` | — | `ProfileOut` | `id`、`nickname`、`avatarUrl`（可 null）、`identity`、`notifyEnabled`；不返回 `role`、密码哈希或他人信息 |
| API-020 `PATCH /profile` | `ProfileUpdate` | `ProfileOut` | 至少提交 `nickname`/`identity`/`notifyEnabled` 之一；已提交字段不得为 null；`nickname` 去首尾空白后按 Unicode 码点计 2～20 字；`identity` ∈ `undergraduate`/`graduate`/`staff`/`unset`；`notifyEnabled` 为严格布尔（拒绝 `"true"`、`1`）；**模型不存在 role/userId 字段** |
| API-021 `POST /profile/avatar` | multipart `file` | `AvatarOut` | `file` 实际内容按文件头魔数判定为 JPG/PNG/WebP（不信任文件名与 Content-Type）；≤2 MB；失败不覆盖旧图（校验函数 `detect_avatar_type` 已测，落盘保留旧图待 G4-D）；魔数仅初筛，落盘前须完整解码校验（G4-D）；非豁免 POST，按 04 册写入规则需 `Idempotency-Key`（UUID，缺失/非法 400，24 小时同键同内容重放）；错误码 413 `TOO_LARGE`、415 `UNSUPPORTED_TYPE` |
| API-015 `POST /messages/{id}/correction` | `CorrectionCreate` | `CorrectionCreated` | `kind` ∈ `correction`/`supplement`；`content` 去首尾空白后 1～500 字（空串、纯空白、501 字拦截）；回执只含 `id` 与固定初始状态 `pending`；404（非本人/非助手/会话已删）、409 `MESSAGE_NOT_READY`（仍在生成）、400（缺 `Idempotency-Key`）口径见第 4 节待落库项 |
| API-022 `GET /profile/corrections` | 分页 `page`/`pageSize` | `CorrectionPage` | 项含 `id`、`messageId`、`status`（`pending`/`accepted`/`rejected`）、`reply`（可 null）、`updatedAt`；只返回本人记录 |
| API-023 `GET /notifications` | `unreadOnly?`、`page`/`pageSize` | `NotificationPage` | 项含 `id`、`kind`（本期仅 `correction_result`）、`correctionId`（可 null，纠错到期清理后置空且 `summary` 保留）、`summary`（1～300 字脱敏摘要）、`createdAt`、`readAt`（未读为 null） |
| API-024 `PATCH /notifications/{id}` | `NotificationPatch` | `NotificationItem` | 仅接受 `{"read": true}`（严格布尔）；`read=false`、缺字段或空 body 422；重复标记保留首次 `readAt`；非本人或不存在统一 404 |

**库表字段映射（设计口径，待 G2-C/G3-C/G4 迁移确认）**

| 契约字段 | 库表列 | 说明 |
|---|---|---|
| `profile.identity` | `users.identity_type` | 只用于政策适用性判断；`role` 仅由管理端或部署脚本变更，与本模型完全分离 |
| `profile.avatarUrl` | `users.avatar_url` | 未设置为 null；地址形如 `/api/v1/media/avatars/<userId>-<hash12>.<ext>`（G4-D 实现为内容寻址命名，兼容旧 `<userId>.<ext>`，文件落盘在 G4-D） |
| `profile.notifyEnabled` | `users.notify_enabled` | 仅控制是否新增站内提醒，不阻止查询已有通知与本人纠错结果 |
| `correction.reply` | `corrections.resolution` | 管理端 `PATCH /admin/corrections/{id}` 写入；待审为 null |
| `correction.updatedAt` | `corrections.handled_at` / `created_at` | 已办结取办结时间，未办结取提交时间 |
| `notification.summary` | `notifications.content` | 脱敏摘要；不是原问题或个人信息 |
| `notification.kind` | `notifications.category` / `kind` | 两者一致，本期仅 `correction_result` |
| `notification.correctionId` | `notifications.correction_id` | 外键指向纠错记录，`ON DELETE SET NULL` |
| `notification.readAt` | `notifications.read_at` | 首次标记已读写入后不再变更；`(user_id, event_key)` 唯一去重 |

## 3. mock 样例清单

| 文件 | 对应接口 / 方向 | 校验模型 |
|---|---|---|
| `docs/mock/profile.json` | API-019 / API-020 响应 | `ProfileOut` |
| `docs/mock/profile-patch.json` | API-020 请求体 | `ProfileUpdate` |
| `docs/mock/avatar.json` | API-021 响应 | `AvatarOut` |
| `docs/mock/correction-create.json` | API-015 请求体 | `CorrectionCreate` |
| `docs/mock/correction-created.json` | API-015 响应（201） | `CorrectionCreated` |
| `docs/mock/corrections-page.json` | API-022 响应 | `CorrectionPage` |
| `docs/mock/notifications-page.json` | API-023 响应 | `NotificationPage` |
| `docs/mock/notification-patch.json` | API-024 请求体 | `NotificationPatch` |
| `docs/mock/notification-item.json` | API-024 响应 | `NotificationItem` |

样例全部为合成数据（无需登录态）；`tests/test_profile_models.py::test_mock_samples_match_frozen_models` 逐一解析并比对，字段或别名漂移会直接失败。

## 4. 两账号隔离样例

**账号与前置**：甲（`user`）、乙（`user`）、管理员（`admin`）。自动化测试使用 D-24 的 `user` 测试库套件（`A08_USER_DATABASE_URL` + `A08_USER_RUNTIME_DATABASE_URL`），在测试夹具中临时创建三个账号（用户名前缀 `iso_g1d_`，密码随机），经真实 `POST /api/v1/auth/login` 取得令牌，用例结束仅清理本次创建的账号与会话。

**隔离规则**（04 册「调用约定」与 G1-C 认证边界）：
- 身份只认 `Authorization: Bearer <accessToken>` 与库内 `login_sessions`；请求体与查询参数中的 `userId`/`username`/`role` 不参与判定，出现在请求体即 422；
- 跨账号访问他人私有资源统一 404（不暴露资源是否存在）；普通用户访问 `/api/v1/admin/*` 返回 403；未登录/令牌失效/账号停用返回 401 `AUTH_EXPIRED`；
- 任何负例同时断言被访问方数据未发生变化。

### 4.1 当前已自动化（真实 PG + 真实登录）

| 编号 | 场景 | 期望 | 自动化位置 |
|---|---|---|---|
| ISO-01 | 甲、乙、管理员各自登录后读 `/auth/me`；甲带 `?userId=<乙>`、`?username=<乙>`、`?id=<乙>` 访问 | 各自只返回本人 `id/username/role/nickname`，响应不含 `password`/密码；查询参数不能改身份；`admin` 的 `role` 为 `admin`，甲乙为 `user` | `test_each_account_only_sees_its_own_identity` |
| ISO-02 | 甲登录两次得到两个会话后退出其中一个；再用被退出令牌访问 | 被退出令牌 401；甲的另一会话与乙的会话仍 200 | `test_logout_only_revokes_the_current_session_of_that_account` |
| ISO-03 | 管理员停用甲账号 | 甲旧令牌 401、甲再登录 401；库内甲无未撤销会话；乙令牌 200 且 `enabled=true` | `test_disabling_one_account_revokes_only_its_sessions` |
| ISO-04 | 修改甲密码；乙登录请求体附 `role:"admin"` 与 `userId` | 甲旧会话 401、旧密码 401、新密码登录后仍 `role=user`；乙会话 200；附 `role`/`userId` 的登录请求 422 且不签发令牌 | `test_password_and_role_change_impact_only_the_target_account` |
| ISO-05 | 两账号分别调用未实现的 `/profile`、`/profile/corrections`、`/notifications` | 均为 501 `NOT_IMPLEMENTED`，响应不含任一账号的昵称、用户名 | `test_private_endpoints_leak_no_data_before_implementation` |
| ISO-06 | 未登录访问 7 个个人中心/纠错接口（API-015、019～024） | 401 `AUTH_EXPIRED`，错误体 `requestId` 与 `X-Request-Id` 一致 | `test_profile_models.py::test_profile_endpoints_require_login` |
| ISO-07 | 已登录调用上述 7 个接口 | 501 `NOT_IMPLEMENTED` 且 `details.status=TODO`（不返回伪造成功数据） | `test_profile_models.py::test_profile_endpoints_remain_todo_skeletons_after_login` |
| ISO-08 | `PATCH /profile` 提交 `role`/`userId`/`identity_type`；`correction` 提交 `userId` | 422 `VALIDATION_ERROR`（`extra_forbidden`），无任何写入路径 | `test_profile_models.py`（模型层） |

### 4.2 待业务落库后自动化（G3-D / G4-D）

以下用例在个人中心/纠错/通知/收藏真实读写数据库后，按同一规则转为集成测试；当前业务接口为 501 骨架，**不得**写成已通过。

| 编号 | 场景 | 期望 | 责任阶段 |
|---|---|---|---|
| ISO-09 | 甲读 `GET /favorites`（乙已收藏消息/文档） | 200，仅返回甲自己的收藏；不出现乙的收藏 ID 与目标；`total` 只计甲 | G3-D |
| ISO-10 | 甲 `DELETE /favorites/{乙的收藏ID}` | 404 `NOT_FOUND`，乙的收藏记录不变 | G3-D |
| ISO-11 | 甲读 `GET /profile/corrections`、`GET /notifications` | 200，仅返回甲自己的记录；乙的 ID 不出现 | G4-D |
| ISO-12 | 甲 `POST /messages/{乙的消息ID}/correction` | 404 `NOT_FOUND`，不创建纠错记录 | G4-D |
| ISO-13 | 甲 `PATCH /notifications/{乙的通知ID}` `{"read":true}` | 404 `NOT_FOUND`，乙的通知 `readAt` 仍为 null | G4-D |
| ISO-14 | 甲 `PATCH /profile` 把 `identity` 改为 `staff` 后访问 `/api/v1/admin/*` | 资料更新成功但 `role` 仍为 `user`；管理端仍 403（管理端角色检查已有 G1-C 覆盖，个人资料更新路径待 G4-D） | G4-D |
| ISO-15 | 甲收藏乙的助手消息或未发布/停用文档 | 404 `NOT_FOUND`，不新增收藏 | G3-D |
| ISO-16 | 原会话删除/文档停用后读取收藏 | 仅返回失效占位（`available=false`、`invalidatedAt` 非空），不返回已删正文 | G3-D |
| ISO-17 | 甲重复 `PATCH /notifications/{甲的通知ID}` 两次 `{"read":true}` | 两次 200，`readAt` 保持首次时间 | G4-D |
| ISO-18 | 头像上传校验失败（非图片/超 2 MB） | 413/415，库内 `avatar_url` 与旧文件保持不变 | G4-D |

## 5. 待复核确认项（曾谞炫）

> 确认状态（2026-12-24 更新）：以下 6 项已由曾谞炫在 PR #9 复核意见中逐项回复「确认」，并附 G4-D 非阻塞备忘（见第 8 节）；本节保留作为冻结口径存档。

1. `ProfileOut` / `ProfileUpdate` 字段与别名（`avatarUrl`、`identity`、`notifyEnabled`）是否符合前端个人中心页与 `ProfileView.vue` 预期；
2. `reply`、`correctionId` 可空，`summary` 上限 300 字，`updatedAt` 取「已办结=办结时间、未办结=提交时间」的口径；
3. `NotificationPatch` 仅接受 `{"read": true}`，对 `read=false` 返回 422 而不是 400 的口径；
4. 头像地址形式 `/api/v1/media/avatars/<userId>-<hash12>.<ext>`（兼容旧 `<userId>.<ext>`）与 413/415 错误码；
5. `POST /profile/avatar`（API-021）同属非豁免 POST，按 04 册写入规则需带 `Idempotency-Key`（UUID，缺失/非法 400，24 小时幂等回放），且同键重放不重复覆盖头像文件；请确认 G4-D 落库时的幂等键与旧图保留口径；
6. 本轮不挂真实路由、7 个接口保持 501 骨架，路由实现与联调统一放在 G4-D；收藏请求模型留待 G3-D 一并冻结。

## 6. 本地验证记录（2026-12-23，北京时间）

| 检查 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `cd Backend/user-client && uv run ruff check app tests` | **All checks passed** |
| 用户端全量测试（真实 PG 16.15，user 测试库套件，`CAMPUSQA_REQUIRE_DB_TESTS=1`） | `A08_USER_DATABASE_URL=... A08_USER_RUNTIME_DATABASE_URL=... CAMPUSQA_REQUIRE_DB_TESTS=1 uv run pytest` | **251 passed, 0 skipped**（较 G1-C 记录的 173 项新增 78 项：`test_profile_models.py` 73 项 + `test_two_account_isolation.py` 5 项；含复核后补的 OpenAPI 非可空校验） |
| 新增隔离与模型测试 | 同上 `pytest tests/test_profile_models.py tests/test_two_account_isolation.py` | 78 passed（5 项两账号隔离在真实测试库上执行） |
| 文档一致性 | `python Backend/scripts/check_docs_consistency.py` | 通过（见交付计划 G1-D 状态与基线 6.3 同步） |

环境说明：本机用户测试库原先停在 `20261223_a08_routes`，本轮按 D-24 补齐 `campusqa_app` 运行角色与 `vector`/`pg_trgm` 扩展后升级到 head（`0003_operation_records`），未改动测试库隔离护栏实现。

## 7. 关联文件

- 模型：`Backend/user-client/app/schemas/common.py`、`Backend/user-client/app/modules/profile/schemas.py`、`Backend/user-client/app/modules/corrections/schemas.py`
- 样例：`docs/mock/profile.json`、`profile-patch.json`、`avatar.json`、`correction-create.json`、`correction-created.json`、`corrections-page.json`、`notifications-page.json`、`notification-patch.json`、`notification-item.json`
- 测试：`Backend/user-client/tests/test_profile_models.py`、`Backend/user-client/tests/test_two_account_isolation.py`
- 证据登记：[交付任务表](Api/delivery-plan.csv) · [API TODO 登记表](Api/api-todo.csv) · [第四册接口契约](../archive/main-baseline/Markdown/04%20前后端接口契约.md) · [第五册数据库设计](../archive/main-baseline/Markdown/05%20数据库设计与数据字典.md)

## 8. PR #9 复核签署与合并记录（2026-12-24）

- **复核签署**：指定复核人曾谞炫（`@AEngr-Koria`）于 2026-12-24 在 PR #9 对 `44004ec` 给出 Approve 意见，当前 GitHub 将该评审标为 `DISMISSED`。此处保留[原评审意见](https://github.com/WYH0916-DEL/CampusQA-RAG/pull/9#pullrequestreview-6489465584)作为历史复核证据。
- **签署基线与合并**：签署基于提交 `44004ec`（该提交已合入当时 `main` 的 PR #11 `d6932a9`，且 G1-D 相关文件与 `9885262` 逐字未变）；PR #9 随后于 `2026-12-24T09:33:29+08:00` 合并进 `main`，合并提交 `8cc146f23ae2179636a00b6cfad0ea46f288d0ed`（已核实 `44004ec` 在主干祖先链中）。
- **6 项口径结论**：第 5 节 6 项口径逐项确认通过（`avatarUrl`/`identity`/`notifyEnabled` 别名与 `identity` 不改变 `role`；`reply`/`correctionId` 可空、`summary` 1～300 字、`updatedAt` 取值与北京时间 RFC 3339 且拒绝无时区时间；`NotificationPatch` 仅接受 `{"read": true}` 且 `read=false`/未知字段返回 422；头像魔数与 ≤2 MB、413/415 及契约地址形态；API-021 的 `Idempotency-Key` 24h 回放；本轮不挂真实路由、7 个接口保持 501 骨架、收藏模型留 G3-D）。
- **复核验证证据**：复核方本地 `check_docs_consistency.py`、`generate_contracts.py --check`、`ruff check app tests` 通过；无库 `pytest` 为 user-client `244 passed / 11 skipped`、ctr-client `65 passed / 20 skipped`；结合 PR 内隔离真实 PostgreSQL 16.16 复跑记录，user-client 全量为 **`255 passed / 0 skipped`**（含 5 项两账号真实 PG 隔离用例）。
- **非阻塞备忘（移交 G4-D / 前端对接）**：
  1. `ProfileUpdate` 落库写库使用 `model_dump(by_alias=True, exclude_unset=True)`，避免未提交字段以 `None` 覆盖库内值。
  2. `CorrectionCreated.status` 当前复用 `CorrectionStatus`（OpenAPI 枚举含 accepted/rejected），G4-D 实现路由时收紧为 `Literal["pending"]`。
  3. 当前 `ProfileView.vue` 仍使用脚手架预览字段 `identityLabel` / `notifications`，G4-D 接入真实接口时切换到本 DTO 的 `identity` / `notifyEnabled`；头像落盘前须完整解码校验，并明确媒体读取端的鉴权与接口登记及换头像后的缓存失效策略（不得静默新增公开路径）。
- **任务状态口径**：按基线 6.1「`已完成` = 交付齐全且复核签署、阶段门槛通过」，本任务已交付且有历史复核意见，因 G1 阶段门禁（G1-A/B/C 尚未全部完成）未通过，任务继续保持 `待复核`；`api-todo.csv` 84 项继续保持 `TODO`（API-015、API-019～024 正式接口验收归 G4）。
