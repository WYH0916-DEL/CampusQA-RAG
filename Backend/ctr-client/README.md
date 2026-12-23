# 管理端 API（ctr-client）

CampusQA-RAG 管理端（运营管理）FastAPI 脚手架，提供 `/api/v1/admin` 前缀下的管理接口与 OpenAPI 文档。

## 当前状态

- 已登记 53 个管理端契约接口。其中 FR-A08 模型路由 4 项（API-075～API-078）已挂载真实实现并接入数据库与模型探测；其余 49 项仍为 **TODO**，鉴权通过后的请求统一返回 `501 NOT_IMPLEMENTED`。`api-todo.csv` 中 4 项的 `实现状态` 在合并 PR、复核签字与真实备用资源实测前仍保留 `TODO`（SDD 8.4）。
- 所有接口要求管理员角色；管理员登录与令牌吊销校验尚未实现。
- `/livez` 为进程存活探针；契约中的 `/api/v1/health` 仍属 TODO。

## FR-A08 模型路由管理接口约定

前缀 `/api/v1/admin/model-routes`，全部要求管理员 JWT（401 `AUTH_EXPIRED` / 403 `FORBIDDEN`）：

- `GET`：返回 `{"items": [...]}`，按 `(priority, id)` 升序；含 `id`（字符串）、`name`、`provider`、`modelName`、`enabled`、`priority`、`healthStatus`、`revision`、`baseUrl`、`apiKeyRef`，不返回密钥原文。
- `POST`：201 返回所建对象；`extra="forbid"`，`enabled` 默认 `false`。
  - `provider` 白名单：`openai-compatible`；`baseUrl` 复用适配器 `validate_base_url`（禁凭据/查询参数/`#` 片段，非回环强制 `https://`）。
  - `apiKeyRef` 匹配 `^[A-Z_][A-Z0-9_]*$` 且运行时 `os.environ` 已配置非空值，否则 422 `INVALID_ROUTE`（日志与响应绝不包含密钥值）。
  - **固定启用规则**：新建或重新启用 `enabled=true`（或 `enabled=true` 且关键连接参数/健康状态变化）时，在写事务外先执行一次连通性探测（`max_retries=0`），通过才以 `health_status='healthy'` 落库；失败返回 409 `NOT_READY` 并整次回滚。也可固定先以 `enabled=false` 保存，再调 `/test` 通过后 PATCH 启用。
  - 主环境变量路由固定 `priority=1`，启用路由占用 `priority=1` 或重复启用 `priority`、重复名称均返回 **409 `ROUTE_CONFLICT`**（在基线 8.5 之外补充的业务冲突码，已登记于 CSV 备注）；停用项之间允许相同 `priority`。
- `PATCH /{id}`：必须携带 `If-Match`（允许 `"3"` 带引号）；缺失/非正整数 400 `BAD_REQUEST`，版本不符 409 `REVISION_CONFLICT`。空对象 422 `VALIDATION_ERROR`。条件更新 `WHERE id AND revision` 成功后 `revision` 自增。
  - 写事务先取 `LOCK TABLE model_routes IN SHARE ROW EXCLUSIVE MODE`（允许普通 SELECT 并发，序列化所有路由写事务，防 TOCTOU）。
  - 最后有效主路由保护：有效可用路由定义为 `enabled=true` 且 `health_status='healthy'`；变更导致启用集合或健康有效集合变空返回 409 `INVALID_TRANSITION`（纯函数 `campusqa_shared.model_route_rules.assert_last_effective_route`）。
  - `baseUrl`/`modelName`/`apiKeyRef` 变化时：若结果 `enabled=true` 须探测通过并置 `healthy`，失败 409 保留旧值旧健康；若结果 `enabled=false` 重置 `health_status='unknown'`。
- `POST /{id}/test`：仅 POST（D-01，`GET .../test` 返回 405），空对象 `{}`（额外字段 422）。无论健康与否均返回 200 `healthy/latencyMs/checkedAt/errorCode`（成功 `errorCode=null`，失败 `LLM_UNAVAILABLE` 或 `INVALID_ROUTE`）并更新 `health_status`，不返回供应商原文、请求头、URL 查询串或堆栈。
- **迁移与权限**：Alembic 配置在 `Backend/alembic.ini`，迁移在 `Backend/migrations/`（`DATABASE_URL` 环境变量覆盖连接串）。运行角色（默认 `campusqa_runtime`，可通过自定义 GUC `campusqa.runtime_role` 指定）若已存在则授予表 DML 与序列 `USAGE`，无 DDL/`TRUNCATE`；若角色在迁移后才创建，需补执行 `GRANT`。
- **已知上游组件前置阻塞**：仓库当前尚无 `users`、`audit_logs`、`operation_keys` 表与统一审计/幂等组件。本实现通过数据库事务 + 表锁保证 AC-A08-05 整次原子失败，`Idempotency-Key` 仅做可选格式边界校验、不伪造幂等回放；审计先写脱敏结构化日志（`action=model_route.*`），统一落库审计与 24h 幂等回放待对应基础设施迁移就绪后接入。

## 环境与安装

要求 Python 3.13+ 与 uv；在仓库根目录执行：

```pwsh
cd Backend/ctr-client
uv sync --locked
```

可选环境配置：`Copy-Item .env.example .env` 后修改。`JWT_SECRET` 至少 16 个字符，且必须与用户端 `user-client` 保持一致；`.env` 不提交。不创建 `.env` 时使用开发默认值。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8002 --reload
```

- Swagger UI：<http://127.0.0.1:8002/docs>
- OpenAPI：<http://127.0.0.1:8002/openapi.json>
- 存活探针：<http://127.0.0.1:8002/livez>（`{"status":"alive","service":"ctr-client"}`）

前端开发服务器将 `/api/v1/admin/*` 代理到本服务（优先于用户端 `/api/v1` 代理规则）。

## 测试

```pwsh
uv run pytest
uv run ruff check app tests
```

当前测试覆盖：管理端 53 项登记、管理角色守卫、未实现接口 501、JWT 基础行为、A07 七键配置模式严格校验，以及 FR-A08 接口契约/并发/原子回滚/探测脱敏与真实 PostgreSQL 迁移往返（默认连接 `localhost:55432` 的测试容器，可通过 `A08_CTR_DATABASE_URL` / `A08_MIG_DATABASE_URL` 覆盖）。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活探针 |
| `app/api/registry.py` | 自动生成的 53 项管理端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为管理员角色保护的 TODO 路由 |
| `app/core/` | 配置、统一错误、请求标识、JWT 基础函数 |
| `app/modules/model_routes/` | FR-A08 API-075..078 已实现路由管理（schemas/service/router） |
| `app/db/session.py` | SQLAlchemy 异步会话工厂（惰性初始化） |
| `app/modules/documents/` | API-032..048 文档生命周期、切片编辑、版本与回滚占位 |
| `app/modules/governance/` | 问答审计、纠错、缺口、FAQ、审计与统计占位 |
| `app/rag/indexing.py` | 解析→切片→向量化→索引→激活的处理骨架（均为 TODO） |
| `app/schemas/rag_config.py` | A07 RAG 七键配置模式（`topK`、`similarityThreshold`、`rerankThreshold`、`rerankEnabled`、`faqHitThreshold`、`contextTurns`、`temperature`） |
| `tests/` | 接口、鉴权与配置模式测试 |

## 接口清单维护

唯一数据源是仓库根目录的 `docs/Api/api-todo.csv`。在仓库根目录执行：

```pwsh
python Backend/scripts/generate_contracts.py
```

该脚本会同步生成用户端与管理端的 `app/api/registry.py`，以及 `Frontend/src/api/generated/endpoints.ts`。接口实现完成前，所有条目的状态保持 `TODO`。
