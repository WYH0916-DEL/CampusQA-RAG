# 用户端 API（user-client）

CampusQA-RAG 用户端 FastAPI 脚手架，提供 `/api/v1` 前缀下的用户端接口与 OpenAPI 文档。

## 当前状态

- 已接入登录（API-002）、退出（API-003）和当前账号（API-004）。JWT 有效期 8 小时，两端共同检查数据库中的撤销状态和账号角色。
- `/livez` 只检查进程存活。公开 `/api/v1/health`（API-001）检查签名配置以及运行角色读取当前认证迁移所需的表和列。成功返回 `200 {"status":"ok"}`，未就绪返回 `503 {"status":"unavailable"}`。
- 其余 27 个契约接口仍处于 TODO。受保护的待实现接口在通过鉴权后返回 `501 NOT_IMPLEMENTED`。
- PostgreSQL 当前服务于账号认证和 A08 路由解析。业务问答、Embedding 与 Reranker 待接入。
- LLM 适配器与主备路由核心实现位于共享包 `Backend/shared`（`campusqa_shared.llm`），`app/integrations/` 下原模块为薄 re-export，原 import 路径与 53 项模型测试保持不变。
- `app/integrations/route_resolver.py` 使用部署环境配置的主路由，筛选已启用、健康、地址和密钥已登记且与主路由地址独立的备用路由。主模型未配置或主备均失败时返回 `LLM_UNAVAILABLE`。
- `serialize_model_attempts` / `build_model_attempts_trace` 将 `LlmAttemptRecord` 映射为 `chat_messages.trace["modelAttempts"]` 的 JSON 白名单结构（用量未知为 `null`），供 U02 主链终态提交调用；U02 `API-010` 流式问答接口本身仍为 501 TODO，本次未越界解除。
- 由调用方持有一个 `ConsecutiveHealthGate`，通过 `refresh_runtime_route_health` 定期执行固定短文本探测。`build_runtime_router` 只给当前配置及修订连续两次探测通过的路由分配新请求。探测失败或配置切换时重新累计，已经取得路由器的在途请求继续使用原快照。正式问答入口待接入这一流程。

数据库中的备用路由只有在密钥引用及对应地址已通过部署环境登记时才可被运行时采用。配置方式见 [A08 管理端说明](../ctr-client/README.md#fr-a08-模型路由管理接口约定)。

## 环境与安装

使用 Python 3.12 与 uv。在仓库根目录执行：

```pwsh
cd Backend/user-client
uv sync --locked --python 3.12
```

真实认证需要 [先迁移和初始化账号](../platform/README.md)。从环境模板设置 `DATABASE_URL` 为应用运行账号的连接地址，`JWT_SECRET` 为至少 32 字节的随机值。两项配置与管理端一致。

登录仍只提交 `username` 和 `password`。客户端可为一次逻辑提交生成可选的 `X-Login-Attempt-Id`（UUID v4），网络重试时复用。同账号同标识仍检查口令并复用有效登录态，过期或已撤销的登录态返回 `401 AUTH_EXPIRED`。省略该标识时，每次成功登录独立建立会话。响应 `X-Request-Id` 由服务端生成，用于查找日志。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload --no-access-log
```

- Swagger UI：<http://127.0.0.1:8001/docs>
- OpenAPI：<http://127.0.0.1:8001/openapi.json>
- 存活探针：<http://127.0.0.1:8001/livez>（`{"status":"alive","service":"user-client"}`）

前端开发服务器将 `/api/v1/*`（除 `/api/v1/admin/*`）代理到本服务。

## 测试

```pwsh
uv run pytest
uv run ruff check app tests
```

设置 `A08_USER_DATABASE_URL` 可在独立 PostgreSQL 16 测试库执行 A08 运行时联调。该库需安装 `vector` 和 `pg_trgm`，并提供迁移角色连接。用例会清空该测试库的模型路由数据。

## G1-A 模型脱敏连通自检

在本目录配置好 `.env` 中的 `DEEPSEEK_API_KEY`（主）与 `AGNES_API_KEY`（备）后执行：

```pwsh
uv run python -m app.integrations.self_check --route all
uv run python -m app.integrations.self_check --route all --json
```

自检使用固定短文本各跑一次非流式与流式调用，输出实际模型标识、耗时与用量，不输出密钥；
通过返回退出码 0，失败返回 1。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活和认证就绪探针 |
| `app/api/registry.py` | 自动生成的 31 项用户端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为带鉴权的 TODO 路由 |
| `app/api/deps.py` | JWT 和 PostgreSQL 登录态鉴权依赖 |
| `app/core/` | 配置、统一错误、请求标识、认证错误映射 |
| `app/modules/auth/router.py` | 登录、退出、当前账号和账号锁定响应 |
| `app/modules/` | 认证和待接入的问答、知识库、推荐及用户功能 |
| `app/rag/` | RAG 各阶段入口与类型边界（均为 TODO） |
| `app/integrations/` | LLM OpenAI 兼容适配器与主备路由（已实现）、自检工具，Embedding/Reranker 端口（TODO） |
| `app/schemas/` | 公共模式与 A07 RAG 七键配置模式 |
| `tests/` | 认证响应、接口清单、路由鉴权及 RAG、模型适配测试 |

## 接口清单维护

唯一数据源是仓库根目录的 `docs/Api/api-todo.csv`。在仓库根目录执行：

```pwsh
python Backend/scripts/generate_contracts.py
```

该脚本会同步生成两端接口和前端契约登记。真实实现完成并通过对应联调后再更新接口状态。
