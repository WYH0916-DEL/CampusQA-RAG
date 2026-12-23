# 用户端 API（user-client）

CampusQA-RAG 用户端 FastAPI 脚手架，提供 `/api/v1` 前缀下的用户端接口与 OpenAPI 文档。

## 当前状态

- 已登记 31 个用户端契约接口：API-025 `GET /api/v1/kb/departments`、API-027 `GET /api/v1/kb/documents` 的契约、参数校验与可见性规则已就绪（G2-D，PR #7）；真实 PostgreSQL 仓储待 G2-C 接入，接入前带鉴权请求明确返回 `503 UNAVAILABLE`（不返回伪造数据）。其余 29 项接口为 **TODO**：其中公开接口 API-001 `GET /api/v1/health` 与 API-002 `POST /api/v1/auth/login` 未带令牌直接返回 `501 NOT_IMPLEMENTED`，其余 27 项未带令牌返回 401、鉴权通过后返回 `501 NOT_IMPLEMENTED`；登录、JWT 吊销校验与其余业务模块待后续开发。
- `/livez` 为进程存活探针；契约中的 `/api/v1/health`（API-001）也是 TODO 接口。
- 当前不连接数据库、不调用 Embedding / Reranker；业务问答接口仍为 TODO 不发起模型调用。
- LLM 适配器与主备路由核心实现位于共享包 `Backend/shared`（`campusqa_shared.llm`），`app/integrations/` 下原模块为薄 re-export，原 import 路径与 53 项模型测试保持不变。
- `app/integrations/route_resolver.py` 提供 FR-A08 运行时路由组装：`DEEPSEEK_MODEL`/`DEEPSEEK_BASE_URL`/`DEEPSEEK_API_KEY` 环境变量主路由固定 `priority=1`，合并 DB 中 `enabled=true` 的备用路由（`api_key_ref` 从环境变量读密钥，读不到或优先级冲突则跳过并记录脱敏原因）；主模型未配置或主备均失败抛 `LlmConfigurationError` / `LlmError`（统一 `code=LLM_UNAVAILABLE`）。`build_runtime_router` 直接复用 `LlmRouter`。
- `serialize_model_attempts` / `build_model_attempts_trace` 将 `LlmAttemptRecord` 映射为 `chat_messages.trace["modelAttempts"]` 的 JSON 白名单结构（用量未知为 `null`），供 U02 主链终态提交调用；U02 `API-010` 流式问答接口本身仍为 501 TODO，本次未越界解除。
- **连续两次健康探测位置**：按 02:336 落在运行时选路前置探测（`app/integrations/health_gate.py` 的 `ConsecutiveHealthGate` + `probe_routes_for_admission`）。路由首次探测成功仅累计 `streak=1` 尚不接纳，连续第 2 次成功才接纳/恢复；任意失败立即清零并撤出。管理端 `POST /admin/model-routes/{id}/test` 是单次手动探测，只负责更新 DB `health_status`。

## 环境与安装

要求 Python 3.13+ 与 uv；在仓库根目录执行：

```pwsh
cd Backend/user-client
uv sync --locked
```

可选环境配置：`Copy-Item .env.example .env` 后修改。`JWT_SECRET` 至少 16 个字符，且必须与管理端 `ctr-client` 保持一致；`.env` 不提交。不创建 `.env` 时使用开发默认值。

## 启动

```pwsh
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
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
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活探针 |
| `app/api/registry.py` | 自动生成的 31 项用户端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为带鉴权的 TODO 路由 |
| `app/api/deps.py` | JWT 鉴权依赖 |
| `app/core/` | 配置、统一错误、请求标识、JWT 签发与校验基础函数（密码散列待 G1-C 认证实现） |
| `app/modules/` | 认证、问答、知识库、推荐、用户等模块占位 |
| `app/rag/` | RAG 各阶段入口与类型边界（均为 TODO） |
| `app/integrations/` | LLM OpenAI 兼容适配器与主备路由（已实现）、自检工具，Embedding/Reranker 端口（TODO） |
| `app/schemas/` | 公共模式与 A07 RAG 七键配置模式 |
| `tests/` | 接口清单、路由 501/鉴权、配置与 RAG 配置模式测试 |

## 接口清单维护

唯一数据源是仓库根目录的 `docs/Api/api-todo.csv`。在仓库根目录执行：

```pwsh
python Backend/scripts/generate_contracts.py
```

该脚本会同步生成用户端与管理端的 `app/api/registry.py`，以及 `Frontend/src/api/generated/endpoints.ts`。接口实现完成前，所有条目的状态保持 `TODO`。
