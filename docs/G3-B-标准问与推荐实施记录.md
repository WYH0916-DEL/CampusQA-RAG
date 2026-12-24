# G3-B 标准问与推荐接口实施记录

## 范围与状态

- 交付内容：API-012 `GET /api/v1/questions/hot`、API-013 `GET /api/v1/questions/recommended`、API-062 `GET /api/v1/admin/standard-questions`、API-063 `POST /api/v1/admin/standard-questions`、API-064 `PATCH /api/v1/admin/standard-questions/{id}`。
- 迁移 `0009_standard_questions` 已在主干 `817ab1b`（含 #14/#27，迁移链为 `0007_favorites → 0008_knowledge_gaps`）之后顺接，构成单链、单 head。
- 运行态口径：用户端 20 项非特殊挂载 + API-025～028 4 项真实仓储 + 7 项受保护 501；管理端 34 项挂载 + 19 项受保护 501；全局 **54+4+26=84**。
- CSV 中上述接口及全部 84 项仍为 `TODO`，G3-B 仍为 `进行中`；需要代码合并、真实库证据及负责人/复核人签署后再按基线 8.4 解除。
- 本次不实现 FAQ 表及 API-065～069，不改动 API-010 的提问落库链路；热榜与推荐对已写入 `chat_messages.standard_question_id` 的真实标准问数据进行统计与推荐。

## 迁移与初始化

- `0009_standard_questions` 创建 `standard_questions`：`topic_id`、`question`、全局唯一 `normalized_key`、`enabled`、`sort_order`、`reviewed_by`、`revision` 与时间戳；启用项必须有审核人。
- 部分索引 `ix_standard_questions_enabled_topic_sort ON (topic_id, sort_order, id) WHERE enabled = true`。
- 为 `chat_messages.standard_question_id` 补建 `fk_chat_messages_standard_question_id`（`ON DELETE RESTRICT`）；回退时先移除该外键再删表。
- 运行角色 `campusqa_app` 仅获 `standard_questions` 的 `SELECT/INSERT/UPDATE` 及序列使用权限，不授 `DELETE/TRUNCATE`。
- `campusqa-seed` 按业务键幂等预置 12 条已审核标准问（覆盖 6 个启用主题），初始 `sort_order` 1～12，保留管理员后续修改。

## 接口行为

### 用户端推荐

- API-012 只读统计近 7 天内未软删会话中的有效提问：用户消息带 `standard_question_id`，且同轮助手消息 `done` 且 `outcome` 为 `answered/partial`。按匹配次数降序、`sort_order`、`id` 升序取 10 条；不足时由启用且主题启用的标准问补足，匹配次数大于 0 标 `source=hot`，否则 `preset`。不读取也不返回用户原话。
- API-013 显式 `topicId` 时仅返回该启用主题内的启用标准问（`source=topic`）；未传时按本人未软删历史提问主题的频次、最近时间排序生成主题候选，再以热榜/预置项去重补足至 10 条。无历史时退回热榜。
- 两接口仅接受父级 active 鉴权；拒绝未知/重复查询参数及非法 bigint ID（422），存储未配置或失败返回 503。

### 管理端标准问

- API-062：管理员分页查询，支持 `topicId/enabled/page/pageSize`；返回 `id/question/topicId/enabled/revision`，按 `sort_order,id` 升序。
- API-063：管理员新建；`question` 去首尾空白后 1～500 字并拒绝手机号、身份证号、邮箱等个人信息；`topicId` 必须指向启用主题；`enabled` 为严格布尔且默认 `false`，启用时记录当前管理员为 `reviewed_by`。`normalized_key` 由公共规范化函数生成，唯一冲突返回 409。要求单个规范 UUID `Idempotency-Key`，24 小时内同键同体回放 201 原回执、异体返回 409 `IDEMPOTENCY_CONFLICT`。
- API-064：管理员局部更新；必填 `If-Match` 正整数 revision（支持带引号），行锁比较不符返回 409 `REVISION_CONFLICT`；只允许修改问题、主题、启用状态，拒绝 null/空更新/未知字段。修改后 revision 加一并保留审计。
- API-063/064 均在写入事务内记录 `standard_question.create/update` 审计；公共 SQL 连接均在 finally 中关闭。未登录 401、普通用户 403。

## 自动化验证

- 平台：Ruff 通过；测试 **102 passed / 7 skipped / 17 subtests**（含问题规范化与否定、数字、比较符保留）。
- 管理端：Ruff 通过；离线全量 **159 passed / 34 skipped**；新增标准问路由/服务层单测覆盖 API 参数、幂等头、If-Match、乐观锁、审计与无数据库连接路径。
- 用户端：Ruff 通过；离线全量（含已合入 #27）**482 passed / 54 skipped**；新增热榜/推荐编排、鉴权、参数、503 降级测试通过；跳过项为需要隔离 PostgreSQL 测试库的既有真库用例。
- 生成物与文档：`generate_contracts.py --check`、`check_docs_consistency.py`、`git diff --check` 通过。
- 环境限制：当前开发机无隔离 PostgreSQL 16 与 `A08_*` 测试库环境变量，未在本轮独立执行真实库迁移/集成测试；迁移 DDL、单 head 链与最小权限由离线测试核对，真实 PG 复跑需在具备隔离测试库的环境完成后再作为验收证据。
