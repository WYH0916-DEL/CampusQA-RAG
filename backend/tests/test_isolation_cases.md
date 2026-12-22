# 跨账号隔离负例清单（G1-D）

范围：用户纠错（U07）、收藏（U09）、个人资料与站内通知（U10）、知识库导航（U11）。
依据：《04 前后端接口契约》v3.0、《07 测试与 RAG 评测方案》AC-U07/U09/U10、AC-C02 越权负例。

约定：
- 身份只认令牌（`Authorization: Bearer <accessToken>`），请求体里不传也不接受 `userId` / `role`；
- 他人的私有资源统一返回 **404 NOT_FOUND**（不返回 403），避免泄露资源是否存在；
- 普通用户访问 `/api/v1/admin/*` 返回 **403 FORBIDDEN**；
- 未登录、令牌过期、已退出或账号停用返回 **401 AUTH_EXPIRED**；
- 每条用例记录：请求号 `X-Request-Id`、实际状态码、响应体 `code`、是否通过。

测试账号：甲（user，id=21）、乙（user，id=22）、管理员（admin，id=1）。

## 用例表

| 编号 | 场景 | 操作（甲/乙/游客） | 期望 | 当前状态 |
|---|---|---|---|---|
| ISO-01 | 甲读乙的收藏 | 甲 `GET /api/v1/favorites`（乙已收藏消息 80、文档 18） | 200，仅返回甲自己的收藏；响应中不出现乙的收藏 ID 与目标；`total` 只计甲的记录 | 待认证与落库接入后执行 |
| ISO-02 | 甲取消乙的收藏 | 甲 `DELETE /api/v1/favorites/{乙的收藏ID}` | 404 `NOT_FOUND`；乙的收藏记录不变，重新查乙列表仍在 | 待认证与落库接入后执行 |
| ISO-03 | 甲对乙的消息提交纠错 | 甲 `POST /api/v1/messages/{乙的消息ID}/correction`（合法 body + Idempotency-Key） | 404 `NOT_FOUND`；不创建纠错记录 | 待认证与落库接入后执行 |
| ISO-04 | 甲查乙的纠错结果 | 甲 `GET /api/v1/profile/corrections` | 200，仅返回甲的纠错；乙的纠错 ID（如 76）不出现 | 待认证与落库接入后执行 |
| ISO-05 | 甲读乙的通知 | 甲 `GET /api/v1/notifications`（乙有 1 条未读通知） | 200，仅返回甲自己的通知；乙的通知 ID 不出现 | 待认证与落库接入后执行 |
| ISO-06 | 甲标记乙的通知已读 | 甲 `PATCH /api/v1/notifications/{乙的通知ID}` `{"read":true}` | 404 `NOT_FOUND`；乙的通知 `readAt` 仍为 null | 待认证与落库接入后执行 |
| ISO-07 | 游客访问个人接口 | 无令牌访问 `GET /profile`、`GET /notifications`、`GET /favorites`、`GET /profile/corrections`，以及 `PATCH /profile`、`POST /favorites`、`POST /messages/80/correction` | 401 `AUTH_EXPIRED`，`details` 不含内部信息 | 已自动化（`tests/test_profile_models.py::test_all_endpoints_require_login`） |
| ISO-08 | 普通用户访问管理端 | 甲访问任一 `/api/v1/admin/*`（如 `GET /admin/corrections`、`PATCH /admin/corrections/76`） | 403 `FORBIDDEN` | 待管理端路由接入后执行 |
| ISO-09 | 改身份提权 | 甲 `PATCH /profile` 把 `identity` 改为 `staff`（或 `graduate`），再访问 `/api/v1/admin/*` 与查看自己的 `role` | 资料更新成功但 `role` 仍为 `user`；访问管理端仍 403 | 待认证与落库接入后执行 |
| ISO-10 | 请求体伪造他人身份字段 | 甲在 `PATCH /profile` 传 `{"userId":"22"}` 或 `{"role":"admin"}`；在 `POST /favorites` / `POST /messages/{id}/correction` 传 `userId` | 422 `VALIDATION_ERROR`，`details[].field` 指向 `userId`/`role`（`extra=forbid`），不产生任何写入 | 部分自动化（`test_patch_profile_validation_over_http` 覆盖 `role`） |
| ISO-11 | 收藏他人私有或未公开目标 | 甲 `POST /favorites` 指向乙的助手消息 ID、未发布/已停用文档 ID | 404 `NOT_FOUND`，不新增收藏 | 待落库接入后执行 |
| ISO-12 | 失效收藏不泄露正文 | 乙的收藏目标（会话被删/文档停用）后甲/乙读取 `GET /favorites` | 只返回失效占位：`available=false`、`invalidatedAt` 非空、`title` 为快照；不返回已删正文 | 待落库接入后执行 |
| ISO-13 | 退出/过期令牌复用 | 乙登录拿到令牌后退出，再用旧令牌访问 `GET /profile`、`GET /notifications` | 401 `AUTH_EXPIRED` | 待认证模块（M-03）接入后执行 |
| ISO-14 | 重复标记已读幂等 | 甲 `PATCH /notifications/{甲的通知ID}` 两次 `{"read":true}` | 两次均 200；`readAt` 保持首次时间不变 | 待落库接入后执行 |

## 自动化覆盖说明

已由 `tests/test_profile_models.py` 覆盖的部分（当前 51 项全部通过）：
- 10 个接口未登录均 401 `AUTH_EXPIRED`，错误体四键齐全且 `requestId` 与 `X-Request-Id` 一致；
- `PATCH /profile` 传 `role` / `userId` 被 422 拒绝（`extra=forbid`），`details[0].field` 分别为 `role` / `userId`；
- 收藏、纠错、头像的 POST 缺 `Idempotency-Key` 返回 400；查询参数 / 路径参数非法返回 422 且 `field` 为纯字段名。

待认证与落库接入后（G3/G4）需补的集成测试：
- 用两个真实账号（甲/乙）执行 ISO-01～ISO-06、ISO-08、ISO-09、ISO-11～ISO-14；
- 每个负例同时断言“被访问方数据未变化”，避免只检查状态码。

## 执行记录模板（收工检查时填）

| 编号 | 请求号 | 实际状态码 | 实际 code | 通过/失败 | 首个失败点 | 责任人 | 下一步 |
|---|---|---|---|---|---|---|---|
| ISO-07 |  |  |  |  |  |  |  |
| ISO-10 |  |  |  |  |  |  |  |
