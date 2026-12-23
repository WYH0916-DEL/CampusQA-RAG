# 管理端 API（ctr-client）

CampusQA-RAG 管理端（运营管理）FastAPI 脚手架，提供 `/api/v1/admin` 前缀下的管理接口与 OpenAPI 文档。

## 当前状态

- 53 个管理端契约中，FR-A08 模型路由 4 项已接入数据库并完成隔离联调。真实供应商切换仍待验证。其余 49 项在鉴权通过后返回 `501 NOT_IMPLEMENTED`。
- 管理员通过用户端取得令牌。本服务核验签名、有效期、数据库登录态与管理员角色，两端共同识别登出或账号停用。
- `/livez` 检查进程存活。统一探活契约为用户端 `/api/v1/health`。

## FR-A08 模型路由管理接口约定

前缀 `/api/v1/admin/model-routes`，全部要求管理员 JWT（401 `AUTH_EXPIRED` / 403 `FORBIDDEN`）：

- `GET`：返回 `{"items": [...]}`，按 `(priority, id)` 升序；含 `id`（字符串）、`name`、`provider`、`modelName`、`enabled`、`priority`、`healthStatus`、`revision`、`baseUrl`、`apiKeyRef`，不返回密钥原文。
- `POST` 携 UUID `Idempotency-Key`，返回 201 与所建对象。请求体拒绝未知字段，`enabled` 默认 `false`。
  - `provider` 白名单：`openai-compatible`；`baseUrl` 复用适配器 `validate_base_url`（禁凭据/查询参数/`#` 片段，非回环强制 `https://`）。
  - `apiKeyRef` 匹配 `^[A-Z_][A-Z0-9_]*$`，且与 `baseUrl` 一起通过部署环境的登记校验。引用或目标地址未经登记时返回 422 `INVALID_ROUTE`。
  - **固定启用规则**：新建或重新启用 `enabled=true`（或 `enabled=true` 且关键连接参数/健康状态变化）时，在写事务外先执行一次连通性探测（`max_retries=0`），通过才以 `health_status='healthy'` 落库；失败返回 409 `NOT_READY` 并整次回滚。也可固定先以 `enabled=false` 保存，再调 `/test` 通过后 PATCH 启用。
  - 主环境变量路由固定 `priority=1`，启用路由占用 `priority=1` 或重复启用 `priority`、重复名称均返回 **409 `ROUTE_CONFLICT`**（已按 D-16 纳入基线错误码）；停用项之间允许相同 `priority`。
- `PATCH /{id}`：必须携带 `If-Match`（允许 `"3"` 带引号）；缺失/非正整数 400 `BAD_REQUEST`，版本不符 409 `REVISION_CONFLICT`。空对象 422 `VALIDATION_ERROR`。条件更新 `WHERE id AND revision` 成功后 `revision` 自增。
  - 写事务先取 `LOCK TABLE model_routes IN SHARE ROW EXCLUSIVE MODE`（允许普通 SELECT 并发，序列化所有路由写事务，防 TOCTOU）。
  - 最后有效主路由保护：有效可用路由定义为 `enabled=true` 且 `health_status='healthy'`；变更导致启用集合或健康有效集合变空返回 409 `INVALID_TRANSITION`（纯函数 `campusqa_shared.model_route_rules.assert_last_effective_route`）。
  - `baseUrl`/`modelName`/`apiKeyRef` 变化时：若结果 `enabled=true` 须探测通过并置 `healthy`，失败 409 保留旧值旧健康；若结果 `enabled=false` 重置 `health_status='unknown'`。
- `POST /{id}/test` 携空对象、`If-Match` 和 UUID `Idempotency-Key`。当前版本只探测一次，返回 200 与 `healthy`、`latencyMs`、`checkedAt`、`errorCode`，并更新健康状态和修订号。版本冲突返回 409。同键回放原四字段。查询该测试路径的 GET 返回 405。
- **迁移与权限**请按[数据库初始化说明](../platform/README.md)接入同一迁移链。应用使用运行账号访问路由表。
- 两个 POST 按操作者、路径和键登记 24 小时幂等结果。同体重试回放，内容不一致或原请求处理中返回 409。路由状态、追加审计和结果指针一起提交。

启用备用路由前，在两个服务的进程环境中设置 `CAMPUSQA_MODEL_ROUTE_KEYS`。值是从密钥环境变量名到获授权模型地址的 JSON 对象，例如 `{"AGNES_API_KEY":"https://api.agnes-ai.cn/v1"}`。同时在运行环境注入对应的模型密钥。配置表只保存引用名，手动探测与运行时调用都会复核对应地址。

## 环境与安装

使用 Python 3.12 与 uv。在仓库根目录执行：

```pwsh
cd Backend/ctr-client
uv sync --locked --python 3.12
```

按 [数据库初始化说明](../platform/README.md) 配置与用户端一致的 `DATABASE_URL` 和 `JWT_SECRET`。数据库使用应用运行账号，签名密钥由本机注入。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8002 --reload --no-access-log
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

管理端测试覆盖角色守卫、契约、A07 参数与 A08 并发和事务。运行 PostgreSQL 联调时，将 `A08_CTR_DATABASE_URL` 与 `A08_MIG_DATABASE_URL` 分别指向两个独立测试库的迁移角色连接。用 `A08_CTR_RUNTIME_DATABASE_URL` 与 `A08_MIG_RUNTIME_DATABASE_URL` 提供各自测试库的运行角色连接。数据库用例会清空测试数据或回退迁移。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活探针 |
| `app/api/registry.py` | 自动生成的 53 项管理端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为管理员角色保护的 TODO 路由 |
| `app/core/` | 配置、统一错误、请求标识、认证错误映射 |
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

该脚本会同步生成两端接口和前端契约登记。真实实现完成并通过对应联调后再更新接口状态。
