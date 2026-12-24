# 用户端 API（user-client）

CampusQA-RAG 用户端 FastAPI 服务，提供 `/api/v1` 前缀下的用户端接口与 OpenAPI 文档。

## 当前状态

- 已登记 31 个用户端契约接口，**全部保持 `TODO`**。当前合并树运行态（本分支 `feat/kb-chunk-detail` 已普通 merge 最新主干 `fec5dc4`，含 PR #28 标准问/热榜 API-012/013、迁移 `0009_standard_questions` 与 PR #30 取消接口 API-011，复核签字未完成）：**60 项已挂载真实实现仍为 TODO**（用户端 **26 项**：API-001～020(20)、API-022(1)、API-025～028 及 030(5)；管理端 **34 项**：API-032～051(20)、API-053(1)、API-057～064(8)、API-075～079(5)；26+34=60）；其中知识库真实 PostgreSQL 仓储只读接口共 **5 项（API-025～028、API-030）**（仅未配置数据库或连接失败返回 503 `UNAVAILABLE`，不可见对象 404；API-030 返回当前线上原文或本人合法引用降级快照 `snapshot=true`）；**24 项受保护 501 TODO**（用户端 **5 项**：API-021、023～024、029、031；管理端 **19 项**；5+19=24、全局 `60+24=84` 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 84 项全部 `TODO`，不代替复核签署。合并最新主干后的本切片实测证据（由独立测试模型在合并提交上全量实跑后回填）：**b250f53 合并树实测：user 无库 552 passed, 77 skipped, 0 failed；user 真库严格 629 passed, 0 skipped, 0 failed；ctr 无库 159 passed, 34 skipped, 0 failed；平台测试 102 passed, 7 skipped, 0 failed（另 17 subtests passed，7 个 skip 均为缺认证测试库 DSN）；前端 Vitest 24 files / 151 tests passed 与 vue-tsc/oxlint/eslint/vite build 四项门禁全过；独立 PG16 容器 campusqa-chunk-verify（端口 55496）实测 alembic_version=0009_standard_questions，业务运行角色 campusqa_app（迁移角色 campusqa_migrate）；Ruff、契约生成与文档一致性检查通过**；历史实测记录见对应实施记录。
- 用户端本分支与 #28 功能要点：API-011（本分支 `feat/chat-cancel-recovery`）为两段短事务取消（保留已生成片段与非破坏 CAS、不调用模型 provider），前端新增 `chatRecovery.ts` 断流/取消恢复轮询；API-012/013（#28 `app/modules/questions/`）为热榜 Top10 与主题/历史推荐（不足用启用标准问补足，不返回用户原话）；API-062～064（#28）为标准问分页、幂等新建与 `If-Match` 乐观锁修改。下方为历史 PR 快照对照。
- `/livez` 仅检查进程存活；`GET /api/v1/health`（API-001）在 PR #6 已实现真实就绪探测：校验 `JWT_SECRET` 非空并读取认证相关表，就绪返回 200 `{"status":"ok"}`，依赖未就绪返回 503 `{"status":"unavailable"}`，不泄露密钥、地址或堆栈。CSV 按 8.4 保持 `TODO`，勿将 `/livez` 当作就绪探针。
- 认证接口已接入 PostgreSQL：密码校验使用共享包 `campusqa_platform.passwords`（Argon2id 带盐哈希与等时占位校验），登录态/锁定/撤销使用 `campusqa_platform.auth` 与 `login_sessions`；用户端 `app/core/security.py` 只做令牌校验与错误映射，不承载密码散列实现。
- 环境变量与模型密钥边界（D-22）：`Settings` 继承 `ModelRouteKeySettings`，统一声明并严格校验 `CAMPUSQA_MODEL_ROUTE_KEYS`；`apiKeyRef` 仅允许 `LLM_*` 或显式允许的 `DEEPSEEK_API_KEY`/`AGNES_API_KEY`，`JWT_SECRET`/`DATABASE_URL`/`CAMPUSQA_*`/`A08_*` 等硬黑名单绝不读取。密钥读取源由 `Settings` 统一合并 `.env` 与进程环境并以 `SecretStr` 保存，保存、启用探测、`/test` 与运行时共用同一逻辑，探测接收已解析密钥、不二次读 env。
- `app/integrations/route_resolver.py` 提供 FR-A08 运行时路由组装：`DEEPSEEK_MODEL`/`DEEPSEEK_BASE_URL`/`DEEPSEEK_API_KEY` 定义主路由并固定 `priority=1`（不落表）；合并 DB 中 `enabled=true` 的备用路由（通过 Settings 提供的 `approved_map` 与 `secret_source` 校验配对并读取密钥，未登记/未配置或优先级冲突则跳过并记录脱敏原因码）；主模型未配置或主备均失败抛 `LlmConfigurationError` / `LlmError`（统一 `code=LLM_UNAVAILABLE`）。所有模型 HTTP 客户端设置 `follow_redirects=False`，3xx 直接失败、不跟随重定向。
- LLM 适配器与主备路由核心实现位于共享包 `Backend/shared`（`campusqa_shared.llm`），`app/integrations/` 下原模块为薄 re-export，原 import 路径与既有模型测试保持兼容。
- `serialize_model_attempts` / `build_model_attempts_trace` 将 `LlmAttemptRecord` 映射为 `chat_messages.trace["modelAttempts"]` 的白名单 JSON 结构（用量未知为 `null`），供 U02 主链终态提交调用；本分支已在 API-010 流式问答路由中接入该结构，详见 [SSE 发问接口详细设计](../../docs/SSE发问接口详细设计.md)。
- **连续两次健康探测位置**：按 02:336 落在运行时选路前置探测（`app/integrations/health_gate.py` 的 `ConsecutiveHealthGate` + `probe_routes_for_admission`）。路由首次探测成功仅累计 `streak=1` 尚不接纳，连续第 2 次成功才接纳/恢复；任意失败立即清零并撤出。管理端 `POST /admin/model-routes/{id}/test` 是单次手动探测，只更新 DB `health_status`，不替代该准入计数，并按 D-23 不要求 `If-Match`、不递增 `revision`。

## 环境与安装

要求 **Python 3.13+** 与 uv；在仓库根目录执行：

```pwsh
cd Backend/user-client
uv sync --locked
```

可选环境配置：`Copy-Item .env.example .env` 后修改；`.env` 不提交。`JWT_SECRET` 必须与 `ctr-client` 一致且至少 32 字节 UTF-8：非生产环境允许空值用于无认证预览，但任何非空值不足 32 字节或仅空白会被拒绝；`ENVIRONMENT=production` 时强制非空、至少 32 字节且不得含 `dev-only`/`change-me`/`password`/`secret` 等弱占位词，违规在 `Settings` 构造期直接抛 `ValidationError`（D-24）。真实认证需配置 `DATABASE_URL`（运行账号 `campusqa_app`）、执行迁移与种子（见 [平台说明](../platform/README.md)）；不创建 `.env` 使用开发默认值。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

- Swagger UI：<http://127.0.0.1:8001/docs>
- OpenAPI：<http://127.0.0.1:8001/openapi.json>
- 存活探针：<http://127.0.0.1:8001/livez>（`{"status":"alive","service":"user-client"}`）
- 就绪探针：<http://127.0.0.1:8001/api/v1/health>（已挂载实现，CSV 状态待签署回填仍为 TODO）

前端开发服务器将 `/api/v1/*`（`/api/v1/admin/*` 除外）代理到本服务。

## 测试

真实数据库测试按 D-24 配置隔离测试库与本套 DSN：

| 用途 | 环境变量 |
|---|---|
| 迁移/清理连接（非 `campusqa_app`） | `A08_USER_DATABASE_URL` |
| 运行连接（必须 `campusqa_app`） | `A08_USER_RUNTIME_DATABASE_URL` |

```pwsh
uv run --locked ruff check app tests
uv run --locked pytest
# 严格模式：缺配置或集成用例 skip 直接失败
$env:CAMPUSQA_REQUIRE_DB_TESTS = "1"
uv run --locked pytest
```

测试库名须匹配 `test_*` 或 `*_test`，仅本机回环或 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 精确白名单（禁止 `*`），不得与生产目标或其它套件复用同一测试库；连接后核对 `current_database()`/`current_user`。`campusqa_app` 无 `TRUNCATE`/`DELETE`（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号）、审计仅 `INSERT`，清理使用迁移账号独立 engine。PR #6 历史合并前树 `e00cb12` 隔离实测：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 12 passed（3 test files；type-check 与 build 通过）；G2-C 本轮新增 `tests/test_knowledge_repository_postgres.py` 2 项 PostgreSQL 仓储回归，合并 PR #11 前置后的隔离实测用户端 181 passed/0 skipped、管理端 98 passed/0 skipped、平台 96 passed/17 subtests/0 skipped，详见 [G2-C 实施记录](../../docs/G2-C-入库与发布实施记录.md)，PR #14 分支合并主干 `61f07aa` 后当前实测用户端 **477 passed/0 skipped**、管理端 **108 passed/0 skipped**、平台 **96 passed/0 skipped**（`pytest -o addopts='' -q`，`CAMPUSQA_REQUIRE_DB_TESTS=1`）。不得把 skip 写成全量通过。

## G1-A 模型脱敏连通自检

在本目录配置好 `.env` 中的 `DEEPSEEK_API_KEY`（主）与 `AGNES_API_KEY`（备）后执行：

```pwsh
uv run python -m app.integrations.self_check --route all
uv run python -m app.integrations.self_check --route all --json
```

自检使用固定短文本各跑一次非流式与流式调用，输出实际模型标识、耗时与用量，不输出密钥；通过返回退出码 0，失败返回 1。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、`/livez` 与 `/api/v1/health` 就绪探针 |
| `app/api/registry.py` | 自动生成的 31 项用户端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 登记表挂载（已实现接口跳过占位，其余 TODO 路由鉴权后 501） |
| `app/api/deps.py` | 当前登录态与管理端角色依赖 |
| `app/core/` | 配置（含 D-24 JWT 校验与 D-22 Settings 密钥源）、统一错误、请求标识、`security.py` 令牌校验辅助；密码散列在 `campusqa_platform.passwords` |
| `app/modules/auth/` | API-002～004 登录、退出、当前用户真实实现 |
| `app/modules/chat/` | API-005～011 会话管理、历史消息、SSE 发问与取消实现（含 `ask_service.py` 取消两段短事务协议与 `ActiveTurnRegistry`） |
| `app/modules/knowledge/` | API-025～028 知识库导航/详情与本分支 API-030 `GET /kb/chunks/{id}`（`chunk_policy.py` 纯函数降级规则、`ChunkDetail` DTO、真实 PostgreSQL 只读事务仓储）；未配置库或连接失败 503，不可见/越权 404 |
| `app/modules/` | 会话（chat 已实现 005～009）、认证、知识库只读、反馈、推荐、用户等模块（未列明接口仍为受保护 501 TODO） |
| `app/rag/` | RAG 各阶段入口与类型边界（均为 TODO） |
| `app/integrations/` | LLM OpenAI 兼容适配器与主备路由（已实现）、自检工具，Embedding/Reranker 端口（TODO） |
| `app/schemas/` | 公共模式与 A07 RAG 七键配置模式 |
| `tests/` | 契约与鉴权、认证、路由与健康门等隔离测试 |

## 接口清单维护

唯一数据源是仓库根目录的 `docs/Api/api-todo.csv`。在仓库根目录执行：

```pwsh
python Backend/scripts/generate_contracts.py
python Backend/scripts/generate_contracts.py --check
```

该脚本会同步生成用户端与管理端的 `app/api/registry.py`，以及 `Frontend/src/api/generated/endpoints.ts`。接口实现完成但未满足合并、实测证据与双方签字三要件前，所有条目状态保持 `TODO`。
