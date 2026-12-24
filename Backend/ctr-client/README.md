# 管理端 API（ctr-client）

CampusQA-RAG 管理端（运营管理）FastAPI 服务，提供 `/api/v1/admin` 前缀下的管理接口与 OpenAPI 文档。

## 当前状态

- 53 个管理端契约接口中 **12 项已按 8.4 解除 TODO（API-048、051、053、057～064、079）、41 项保持 `TODO`**（下段运行态为历史分支合并快照，接口最新状态以 `docs/Api/api-todo.csv` 为准）：当前合并后运行态（主干已合入 PR #9～#14、#16～#26，本分支 PR #27 叠加 G4-D 资料与纠错 API-015/019/020/022，复核签字未完成）：**49 项已挂载真实实现仍为 TODO**（用户端已挂载 18 项：API-001～010(10)、API-014～020(7)、API-022(1)；管理端 31 项：API-032～048(17)、API-049～051(3)、API-053(1)、API-057～061(5)、API-075～078(4)、API-079(1)；18+31=49）；**API-025～028（4 项，025/027 G2-D、026 G3-B、028 文档详情）已接入真实 PostgreSQL 仓储并可查询**（仅未配置数据库或连接失败返回 503 `UNAVAILABLE`，详情对不可见文档返回 404 `NOT_FOUND`，仍为 TODO）；**31 项受保护 501 TODO**（用户端 9 项 + 管理端 22 项；用户端 31−18−4=9，管理端 53−31=22；9+22=31、全局 49+4+31=84 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 84 项全部 `TODO`，不代替复核签署。本端 53 项中已挂载 31 项（模型路由 4 + 文档/版本 18 + 问答审计 2 + 标记/日志/缺口 7，即 API-032～048(17)、079(1)、049～051(3)、053(1)、057～061(5)、075～078(4)）、其余 22 项（53−31=22）为鉴权后返回 `501 NOT_IMPLEMENTED` 的受保护 TODO；CSV 84 项全部 TODO。G2-C、G4-A03 与 G4-C 均仍 `进行中`、未复核签字；真实 BGE-M3/重排、≥30 份核验语料、FAQ 发布失效/停用转复核联动（上游无 faqs 表/接口）与复核签字未闭环，API-037/038 只完成文档主表/指针/校验/审计，API-079 的 `relatedFaqCount` 返回 `null` 不伪造 0，**不得宣称 FAQ 联动已完整落地**。本合并树（合入含 #14 的最新主干并叠加 G4-D 本分支后）实测（隔离干净 PG16 `CAMPUSQA_REQUIRE_DB_TESTS=1`、运行角色 `campusqa_app`，迁移往返/运行/认证库各自独立隔离）：用户端 **512 passed/0 skipped**、管理端 **108 passed/0 skipped**、平台 **96 passed/0 skipped**；前端 `pnpm test` **19 files / 124 passed**，`type-check` 与改动文件 eslint 通过；PR #14 分支历史复跑见 [G4-C 实施记录](../../docs/G4-C-知识缺口实施记录.md)。可复跑命令见 [G4-C 实施记录](../../docs/G4-C-知识缺口实施记录.md)。
- **G3-B 增量（PR #28，已合入主干）**：新增 API-062/063/064（标准问分页、新建、乐观锁修改），由 `app/modules/standard_questions/` 真实 PostgreSQL 实现并记录创建/修改审计。管理端当前运行态为 **34 项挂载实现 + 19 项受保护 501 = 53**（34 项＝API-032～051(20)、API-053(1)、API-057～064(8)、API-075～079(5)）；叠加用户端 API-011（PR #30 本分支）后全库口径为 **`55+4+25=84`**（用户挂载 21、管理挂载 34，仓储 4，用户 501 6、管理 501 19），CSV 已按收口复核更新为 31 项已实现、53 项 TODO。详见 [G3-B 标准问与推荐实施记录](../../docs/G3-B-标准问与推荐实施记录.md)。下方 PR #14/#27 快照为合入历史对照。
- 53 个管理端契约接口**全部保持 `TODO`**。PR #14 工作分支运行态（已合并最新主干 `61f07aa`，含 #24～#26，并叠加本分支 7 项治理/缺口接口；未合并、复核签字未完成）：**45 项已挂载真实实现仍为 TODO**（用户端已挂载 14 项：API-001～010(10)、API-014(1)、API-016～018(3)；管理端 31 项：API-032～048(17)、API-049～051(3)、API-053(1)、API-057～061(5)、API-075～078(4)、API-079(1)；14+31=45）；**API-025～028（4 项，025/027 G2-D、026 G3-B、028 文档详情）已接入真实 PostgreSQL 仓储并可查询**（仅未配置数据库或连接失败返回 503 `UNAVAILABLE`，详情对不可见文档返回 404 `NOT_FOUND`，仍为 TODO）；**35 项受保护 501 TODO**（用户端 13 项 + 管理端 22 项；用户端 31−14−4=13，管理端 53−31=22；45+4+35=84 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 84 项全部 `TODO`，不代替复核签署。本端 53 项中已挂载 31 项（模型路由 4 + 文档/版本 18 + 问答审计 2 + 标记/日志/缺口 7，即 API-032～048(17)、079(1)、049～051(3)、053(1)、057～061(5)、075～078(4)）、其余 22 项（53−31=22）为鉴权后返回 `501 NOT_IMPLEMENTED` 的受保护 TODO；CSV 84 项全部 TODO。G2-C、G4-A03 与 G4-C 均仍 `进行中`、未复核签字；真实 BGE-M3/重排、≥30 份核验语料、FAQ 发布失效/停用转复核联动（上游无 faqs 表/接口）与复核签字未闭环，API-037/038 只完成文档主表/指针/校验/审计，API-079 的 `relatedFaqCount` 返回 `null` 不伪造 0，**不得宣称 FAQ 联动已完整落地**。PR #14 分支合并主干 `61f07aa`（含 #24～#26）后最新复跑（隔离 PG16 `CAMPUSQA_REQUIRE_DB_TESTS=1`，管理端/用户端均 0 skipped 且 Ruff 通过）：管理端 **108 passed/0 skipped**、用户端 **477 passed/0 skipped**、平台 **96 passed/0 skipped**；前端 `pnpm test --pool=threads` **18 files / 117 passed**（连续两次复跑均通过），`pnpm type-check` 通过。可复跑命令见 [G4-C 实施记录](../../docs/G4-C-知识缺口实施记录.md)。
- 管理员通过用户端取得令牌；本服务核验签名、有效期、数据库登录态与管理员角色，两端共同识别登出或账号停用。
- `/livez` 检查进程存活；统一探活契约为用户端 `/api/v1/health`。
- 生产 JWT fail-fast（D-24）：`ENVIRONMENT=production` 时 `JWT_SECRET` 为空、UTF-8 不足 32 字节或含 `dev-only`/`change-me`/`password`/`secret` 等占位词，`Settings` 构造即抛 `ValidationError`；非生产空值约定不变，非空值始终要求至少 32 字节。`JWT_SECRET` 须与用户端一致。

## G2-C 文档入库与发布（整改中）

- 候选稿 `documents.candidate_version` 与发布指针 `documents.current_version` 分离；发布仅原子切换线上指针，草稿/候选/解析中版本不进入 G2-D 查询；已发布修订拒绝原地编辑。
- 发布前强制 `issuedOn`、`sourceUrl`、非空 `grades` 与 `campuses`、版本 `ready`、块数/向量完整及政策日期有效；PATCH/DELETE、发布、停用、重解析、替代版本与单块新增/编辑/删除均要求必填 `If-Match`，合并/拆分要求请求体 `revision`；缺失/非法 400，版本不符 409 `REVISION_CONFLICT`。
- 8 个 POST（上传、发布、停用、重解析、新增块、合并块、拆分块、上传替代版本）使用 `operation_keys` 持久幂等：24h 同键同体回放原响应，同键异内容 409 `IDEMPOTENCY_CONFLICT`，处理中 409 `IN_PROGRESS`，失败可同键重试。
- **G4-A03 版本恢复与差异（PR #13 分支已挂载，CSV 仍 TODO）**：叠加 API-048 后本服务已挂载文档 POST 幂等共 **9 个**。API-048 同事务复制源 `ready` 活动块快照到新候选（保留人工编辑/合并/拆分的正文、块数、`chunk_index`、`page_no/page_end/char_start/char_end/source_locator` 与向量），资产不完整返回 409 `NOT_READY` 且不建新候选；Worker 对 `change_type=rollback` 仅校验快照收尾 `ready`，不从原件重新解析覆盖。API-079 `from/to` 必填正整数、`response_model=VersionDiffOut`，比较正文/章节与页码/字符偏移并输出 `changedFields` 与 from/to 定位。跨文档同键按完整 `path` 作用域独立预留执行、不回放他文档 taskId（`task_key` 含 `documentId` 防 `uq_document_versions_created_task` 冲突）。
- `chunks` 使用 `page_no/search_text/search_vector(tsvector)/token_count/source_text/source_locator/edit_reason` 等 05 字段；`search_text` 为应用侧分词索引文本，`source_text` 保留原始片段；离线向量为确定性 `local-hash-v1` 1024 维，真实 BGE-M3/重排未接入。
- 独立 Worker 位于 `app/workers/document_worker.py`，管理端 lifespan 在配置数据库时自动启动，也支持独立进程运行；轮询 pending 与租约过期任务，`GET` 文档/列表只读状态、不再同步解析。`file_root` 默认不依赖 cwd（当前解析为管理端包内 `Backend/ctr-client/storage`），根 `.gitignore` 忽略 `**/storage/`。
- **阻塞**：真实 BGE-M3/重排、≥30 份公开语料、G3-C 反馈/审计上游表接口、FAQ 发布失效/停用转复核联动（上游当前无 `faqs` 表/接口）及负责人/复核人签字未完成；API-037/038 不得宣称 FAQ 联动已完整落地，G2-C 接口（API-032～047）状态仍 `TODO`。

## FR-A08 模型路由管理接口约定

前缀 `/api/v1/admin/model-routes`，全部要求管理员 JWT（未登录 401 `AUTH_EXPIRED`、普通用户 403 `FORBIDDEN`）：

- `GET`：返回 `{"items": [...]}`，按 `(priority, id)` 升序；含 `id`（字符串）、`name`、`provider`、`modelName`、`enabled`、`priority`、`healthStatus`、`revision`、`baseUrl`、`apiKeyRef`，不返回密钥原文。
- `POST` 携 UUID `Idempotency-Key`，返回 201 与所建对象。请求体拒绝未知字段，`enabled` 默认 `false`。
  - `provider` 白名单：`openai-compatible`；`baseUrl` 复用适配器 `validate_base_url`（禁凭据/查询参数/`#` 片段，非回环强制 `https://`）。
  - **密钥命名空间（D-22）**：`apiKeyRef` 匹配 `^[A-Z_][A-Z0-9_]*$` 且不含 `sk-`，仅允许 `LLM_*` 或显式允许的 `DEEPSEEK_API_KEY`/`AGNES_API_KEY`；`JWT_SECRET`/`DATABASE_URL`/`CAMPUSQA_*`/`A08_*` 等硬黑名单绝不读取。`baseUrl` 与 `apiKeyRef` 必须在 `Settings` 严格校验的 `CAMPUSQA_MODEL_ROUTE_KEYS` 中配对登记且对应密钥非空，否则返回 422 `INVALID_ROUTE`；登记配置非法由 `Settings` 构造期拒绝，不静默降级。保存、启用探测、`/test` 与运行时共用 `Settings` 从 `.env`/进程环境合并的 `SecretStr` 密钥源，探测接收已解析密钥、不二次读 env；所有模型 HTTP 客户端 `follow_redirects=False`，3xx 不跟随。
  - **启用与优先级规则**：新建或重新启用 `enabled=true`（或 `enabled=true` 且关键连接参数/健康状态变化）时，在写事务外先执行一次连通性探测（`max_retries=0`），通过才以 `health_status='healthy'` 落库；失败返回 409 `NOT_READY` 并整次回滚。也可先以 `enabled=false` 保存，再调 `/test` 通过后 PATCH 启用。主环境变量路由固定 `priority=1`，启用路由占用 `priority=1` 或重复启用 `priority`、重复名称均返回 **409 `ROUTE_CONFLICT`**；停用项之间允许相同 `priority`。
- `PATCH /{id}`：必须携带 `If-Match`（允许 `"3"` 带引号）；缺失或格式非法 400 `BAD_REQUEST`，版本不符 409 `REVISION_CONFLICT`，空对象 422 `VALIDATION_ERROR`。通过表锁与条件 `revision` 更新成功后 `revision` 自增。
  - 写事务先取 `LOCK TABLE model_routes IN SHARE ROW EXCLUSIVE MODE`（允许普通 SELECT 并发，序列化写事务防 TOCTOU）。
  - 最后有效主路由保护：有效可用路由定义为 `enabled=true` 且 `health_status='healthy'`；变更导致启用集合或健康有效集合变空返回 409 `INVALID_TRANSITION`（`campusqa_shared.model_route_rules.assert_last_effective_route`）；停用后 `health_status` 重置为 `unknown`。
  - `baseUrl`/`modelName`/`apiKeyRef` 变化时按 D-22 解析并探测；若结果 `enabled=true` 须探测通过并置 `healthy`，失败 409 保留旧值旧健康。
- `POST /{id}/test`（**D-23 新语义**）：仅接受空对象 `{}` 与 UUID `Idempotency-Key`，不要求 `If-Match`；同键 24 小时内幂等回放原四字段。探测只做单次检查，**不递增 `revision`**：开始时记录起始 `revision`，健康状态写回条件为 `id + revision`，若不匹配则丢弃本次写回并返回 409 `REVISION_CONFLICT`，同时释放该幂等预留。停用路由重置 `health_status=unknown`。前置鉴权/参数失败按真实 HTTP 码返回（401/403/400/404/422）；探测执行完成返回 **200** 与 `{healthy, latencyMs, checkedAt, errorCode}`（成功 `errorCode=null`，失败 `LLM_UNAVAILABLE` 或 `INVALID_ROUTE`，不返回供应商原文）。查询该路径的 GET 返回 405。
- 写入、追加审计与幂等结果指针在同一事务提交；两个 POST 按操作者、方法、路径与键登记 24 小时幂等，同体重试回放原结果，内容不一致或原请求处理中返回 409。
- 启用实际备用路由前，在用户端与管理端进程环境中设置 `CAMPUSQA_MODEL_ROUTE_KEYS`：值为 JSON 对象（密钥环境变量名到获授权模型地址），只接受符合 D-22 命名空间的引用并严格校验地址，例如 `{"AGNES_API_KEY":"https://api.agnes-ai.cn/v1"}`；对应模型密钥通过 `Settings` 的密钥源提供。配置表只保存引用名，手动探测与运行时调用都按 Settings 解析结果复核对应地址。
- **迁移与权限**请按 [数据库初始化说明](../platform/README.md) 接入同一迁移链；自 `0001` 起运行账号统一为 `campusqa_app`，旧 `campusqa_runtime` 双轨授权在升级时撤销，旧角色不再保留 `model_routes`/序列权限。应用运行账号 `campusqa_app` 无 `TRUNCATE`/`DELETE`（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号），审计仅 `INSERT`。

## 环境与安装

使用 **Python 3.13+** 与 uv。在仓库根目录执行：

```pwsh
cd Backend/ctr-client
uv sync --locked
```

按 [数据库初始化说明](../platform/README.md) 配置与用户端一致的 `DATABASE_URL`（运行账号 `campusqa_app`）和 `JWT_SECRET`（两服务一致；生产环境按 D-24 强制校验，违规启动即失败）。数据库使用应用运行账号，签名密钥与模型密钥由本机注入。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8002 --reload --no-access-log
```

- Swagger UI：<http://127.0.0.1:8002/docs>
- OpenAPI：<http://127.0.0.1:8002/openapi.json>
- 存活探针：<http://127.0.0.1:8002/livez>（`{"status":"alive","service":"ctr-client"}`）

前端开发服务器将 `/api/v1/admin/*` 代理到本服务（优先于用户端 `/api/v1` 代理规则）。

## 测试

真实数据库测试按 D-24 配置三套相关测试库的 DSN（本服务直接使用 ctr 套件；迁移回退测试使用 migration 套件，平台认证测试使用 auth 套件）：

| 套件 | 迁移/清理连接（非 `campusqa_app`） | 运行连接（必须 `campusqa_app`） |
|---|---|---|
| ctr | `A08_CTR_DATABASE_URL` | `A08_CTR_RUNTIME_DATABASE_URL` |
| migration | `A08_MIG_DATABASE_URL` | `A08_MIG_RUNTIME_DATABASE_URL` |
| auth | `CAMPUSQA_AUTH_TEST_DATABASE_URL` | `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL` |

```pwsh
uv run --locked ruff check app tests
uv run --locked pytest
# 严格模式：缺配置或集成用例 skip 直接失败
$env:CAMPUSQA_REQUIRE_DB_TESTS = "1"
uv run --locked pytest
```

测试库名须匹配 `test_*` 或 `*_test`，仅本机回环或 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 精确白名单（禁止 `*`），不得与生产目标或其它套件复用同一测试库；同套两连接指向同一测试库且账号不同，连接后核对 `current_database()`/`current_user`。`campusqa_app` 无 `TRUNCATE`/`DELETE`（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号）、审计仅 `INSERT`；测试清理使用迁移账号独立 engine，破坏性 SQL/downgrade 前先通过护栏校验。管理端测试覆盖角色守卫、契约、A07 参数、A08 并发/事务/审计/幂等、迁移回退与 G2-C 文档 API；PR #6 历史合并前树 `e00cb12` 隔离实测：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 12 passed（3 test files），ruff/type-check/build 通过；G2-C 本轮新增 `tests/test_documents_api.py` 2 项状态机/幂等回归，合并 PR #11 前置后的隔离实测管理端 98 passed/0 skipped、用户端 181 passed/0 skipped、平台 96 passed/17 subtests/0 skipped，详见 [G2-C 实施记录](../../docs/G2-C-入库与发布实施记录.md)，不得把 skip 写成全量通过。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活探针；lifespan 在配置 `DATABASE_URL` 时启动 `document_worker_loop()` 后台 Worker |
| `app/api/registry.py` | 自动生成的 53 项管理端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为管理员角色保护的 TODO 路由（A08 四项由独立 router 实现） |
| `app/core/` | 配置（含 D-24 生产 JWT 校验与 D-22 Settings 密钥源）、统一错误、请求标识、认证错误映射 |
| `app/modules/model_routes/` | FR-A08 API-075～078 已实现路由管理（schemas/service/router），含 D-22/D-23 语义 |
| `app/db/session.py` | SQLAlchemy 异步会话工厂（惰性初始化）；G2-C 文档服务使用 asyncpg `_db` 连接运行角色并映射约束错误 |
| `app/workers/document_worker.py` | 独立后台 Worker：消费 pending 及租约过期的 `document_versions` 任务，`FOR UPDATE SKIP LOCKED` + `run_id` 条件写回；可 `python -m app.workers.document_worker` 运行 |
| `app/modules/documents/` | 已挂载 API-032～048 与 API-079（G2-C 16 项＋G4-A03 2 项共 18 项）：解析/分块、候选/发布指针、If-Match、9 个 POST 幂等（idempotency.py）、知识块编辑/合并/拆分、历史块快照回滚（含资产校验与 Worker 快照收尾）与版本位置/政策差异（`VersionDiffOut`）；FAQ 联动/关联数待上游；API 状态仍 TODO |
| `app/modules/governance/` | 问答审计、纠错、缺口、FAQ、审计与统计占位 |
| `app/rag/indexing.py` | 解析→切片→向量化→索引→激活的处理骨架（均为 TODO） |
| `app/schemas/rag_config.py` | A07 RAG 七键配置模式（`topK`、`similarityThreshold`、`rerankThreshold`、`rerankEnabled`、`faqHitThreshold`、`contextTurns`、`temperature`） |
| `tests/` | 接口、鉴权、配置模式、A08 路由与迁移等隔离测试 |

## 接口清单维护

唯一数据源是仓库根目录的 `docs/Api/api-todo.csv`。在仓库根目录执行：

```pwsh
python Backend/scripts/generate_contracts.py
python Backend/scripts/generate_contracts.py --check
```

该脚本会同步生成两端接口和前端契约登记。真实实现完成但未满足合并、实测证据与负责人/复核人签字三要件前，CSV 状态仍保持 `TODO`。
