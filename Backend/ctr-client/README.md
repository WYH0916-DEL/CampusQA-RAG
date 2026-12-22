# 管理端 API（ctr-client）

CampusQA-RAG 管理端（运营管理）FastAPI 脚手架，提供 `/api/v1/admin` 前缀下的管理接口与 OpenAPI 文档。

## 当前状态

- 已登记 53 个管理端契约接口，全部为 **TODO**：真实实现替换前，鉴权通过后的请求统一返回 `501 NOT_IMPLEMENTED`。
- 所有接口要求管理员角色；管理员登录与令牌吊销校验尚未实现。
- `/livez` 为进程存活探针；契约中的 `/api/v1/health` 仍属 TODO。
- 文档上传与索引、RAG 实验、A07 参数配置读写、问答审计等为后续阶段的工作；当前不连接数据库与模型服务。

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

当前测试覆盖：管理端 53 项登记、管理角色守卫、未实现接口 501、JWT 基础行为，以及 A07 七键配置模式的严格校验（缺键、未知键、范围校验与统一默认值）。

## 代码地图

| 路径 | 内容 |
|---|---|
| `app/main.py` | 应用入口、CORS、请求标识中间件、存活探针 |
| `app/api/registry.py` | 自动生成的 53 项管理端契约登记表（请勿手工编辑） |
| `app/api/routes.py` | 将登记表挂载为管理员角色保护的 TODO 路由 |
| `app/core/` | 配置、统一错误、请求标识、JWT 基础函数 |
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
