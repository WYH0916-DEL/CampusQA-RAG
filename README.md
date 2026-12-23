# CampusQA-RAG · 校园智能咨询系统

基于大语言模型与检索增强生成（RAG）的校园智能咨询系统。仓库包含 Vue 3 双端前端、FastAPI 用户端/管理端 API 脚手架，以及企业级软件开发基线文档。

> **当前状态：可运行的界面与接口脚手架，业务能力尚未实现。**
>
> - 前端用户端、管理端页面和交互已可运行；数据来自仅限开发预览的示意数据，**不代表真实校园政策**。
> - 后端已登记 84 个契约接口（用户端 31 个、管理端 53 个），CSV 状态全部为 **TODO**。其中模型路由管理 4 项（API-075～078）已挂载真实实现与迁移，但因复核签字、真实备用资源验收及统一鉴权/审计幂等组件未闭环仍保留 TODO（见管理端 README 与基线 D-19）；知识库只读 2 项（API-025、API-027，G2-D）已挂载路由实现，因真实 PostgreSQL 仓储待 G2-C 接入、接入前带鉴权请求返回 `503 UNAVAILABLE`，同样保留 TODO；其余 78 项为 `501 NOT_IMPLEMENTED` 骨架，其中 API-001、API-002 公开直接返回 501，其余 76 项受保护接口未携带有效令牌返回 401、鉴权通过后返回 501。当前请使用开发预览模式浏览前端。
> - 除 FR-A08 模型路由管理已接入 PostgreSQL 与连通探测、共享包已实现 LLM 适配器外，业务问答、入库与认证主链路尚不调用数据库业务表或大模型；向量检索、Embedding、Reranker 与问答主链将在后续阶段按基线文档接入。

## 文档导航

| 文档 | 用途 |
|---|---|
| [文档中心](docs/README.md) | docs 文档索引、按角色阅读顺序与 SSOT/状态/校验规则 |
| [企业级软件开发基线](docs/CampusQA-RAG-企业级软件开发基线-v1.0.md) | 项目总纲（v1.1）：架构、模块、双端框架、RAG 方案、阶段计划、人员分工、接口与开发规范 |
| [接口 TODO 清单](docs/Api/api-todo.csv) | 84 个唯一 HTTP 接口的唯一数据源（编号、方法、路径、需求、状态、负责人） |
| [需求追踪矩阵](docs/Api/requirements-traceability.csv) | 功能需求、验收标准与测试用例的追踪关系 |
| [交付任务计划](docs/Api/delivery-plan.csv) | 任务负责人、前置依赖、优先级与交付物 |

## 技术栈

| 层次 | 技术 |
|---|---|
| 前端 | Vue 3、TypeScript、Vite、Vue Router、Pinia、Element Plus、ECharts、markdown-it、DOMPurify、pdfjs-dist |
| 用户端 API | Python 3.13+、FastAPI、Uvicorn、Pydantic Settings、PyJWT |
| 管理端 API | Python 3.13+、FastAPI、Uvicorn、Pydantic Settings、PyJWT |
| 质量工具 | vue-tsc、pytest、ruff |
| 后续 RAG 接入（尚未实现） | PostgreSQL、pgvector / PostgreSQL 全文检索、BGE-M3、bge-reranker-v2-m3、DeepSeek 兼容接口 |

## 快速开始

### 1. 环境要求

- Node.js：`^22.18.0 || >=24.12.0`（已在 Node 22.20.0 验证），包管理器使用 pnpm
- Python：3.13 及以上（已在 3.13.12 验证），依赖与虚拟环境使用 [uv](https://docs.astral.sh/uv/) 管理
- Git
- 浏览器；开发环境不需要安装数据库或模型服务

可用以下命令检查：

```pwsh
node --version
pnpm --version
python --version
uv --version
git --version
```

如尚未安装 pnpm 或 uv，可先执行 `npm install -g pnpm`、`python -m pip install uv`（也可以使用各自官方安装方式）。

### 2. 获取代码

```pwsh
git clone https://github.com/WYH0916-DEL/CampusQA-RAG.git
cd CampusQA-RAG
```

如果代码已经在本机，直接进入仓库根目录即可。

### 3. 安装依赖

在仓库根目录执行。Windows PowerShell：

```pwsh
cd Frontend
pnpm install --frozen-lockfile
Copy-Item .env.example .env.local -Force

cd ../Backend/user-client
uv sync --locked

cd ../ctr-client
uv sync --locked
```

macOS / Linux 只需把复制命令换成 `cp -f .env.example .env.local`，其余相同。安装完成后回到仓库根目录。

依赖安装说明：

- `Frontend/.env.local` 已在本步骤创建；开发预览需要将其中的 `VITE_SCAFFOLD_PREVIEW` 改为 `true`（见下一节）。
- 后端 `.env` 为可选项：不创建时使用 `app/core/config.py` 中的开发默认值。需要自定义端口、JWT 或模型配置时，分别在 `Backend/user-client`、`Backend/ctr-client` 下执行 `Copy-Item .env.example .env` 后修改；两个后端的 `JWT_SECRET` 必须一致，且 `.env` 不要提交到仓库。
- 前后端的依赖目录（`node_modules`、`.venv`）不随仓库提交，均由上述命令生成。

### 4. 开启开发预览

打开 `Frontend/.env.local`，确认以下配置：

```dotenv
VITE_API_BASE_URL=/api/v1
VITE_SCAFFOLD_PREVIEW=true
```

`VITE_SCAFFOLD_PREVIEW=true` 仅在 Vite 开发模式下生效；生产构建永远不显示预览入口，也不能用它绕过鉴权。该开关为 `false` 时，登录会调用尚未实现的 API-002 并得到 501 提示，此时无法进入业务页面。

### 5. 启动服务

以下 3 个服务需要在**各自的终端**中保持运行：

```pwsh
# 终端 1：用户端 API（http://127.0.0.1:8001）
cd Backend/user-client
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload

# 终端 2：管理端 API（http://127.0.0.1:8002）
cd Backend/ctr-client
uv run uvicorn app.main:app --host 127.0.0.1 --port 8002 --reload

# 终端 3：前端（http://localhost:5173）
cd Frontend
pnpm dev
```

Vite 开发代理会将 `/api/v1/admin/*` 转发到管理端 `8002`，其余 `/api/v1/*` 转发到用户端 `8001`，无需修改前端请求地址。

### 6. 访问与验收

| 地址 | 说明 |
|---|---|
| <http://localhost:5173> | 前端入口。登录页点击“学生预览”或“管理员预览”进入 |
| <http://127.0.0.1:8001/docs> | 用户端 Swagger UI（31 个 TODO 接口） |
| <http://127.0.0.1:8002/docs> | 管理端 Swagger UI（53 个 TODO 接口） |
| <http://127.0.0.1:8001/livez> | 用户端进程存活探针，返回 `{"status":"alive","service":"user-client"}` |
| <http://127.0.0.1:8002/livez> | 管理端进程存活探针，返回 `{"status":"alive","service":"ctr-client"}` |

> `/livez` 只检查进程存活；契约中的 `/api/v1/health` 仍是 TODO 接口，与前者不同。

可用 HTTP 客户端快速确认服务已启动：

```pwsh
curl.exe http://127.0.0.1:8001/livez
curl.exe http://127.0.0.1:8002/livez
```

### 7. 可浏览页面

- **用户端**：`/chat`（智能咨询）、`/history`（历史会话）、`/favorites`（我的收藏）、`/kb`（知识库）、`/kb/:documentId`（文档阅读）、`/profile`（个人资料）。
- **管理端**：`/admin/docs`（文档工作台及其详情页）、`/admin/review`（问答审计）、`/admin/review/corrections`（纠错处理）、`/admin/review/gaps`（知识缺口）、`/admin/faqs`（标准问与 FAQ）、`/admin/experiments`（对比实验台）、`/admin/settings`（RAG 参数配置）、`/admin/model-routes`（模型路由）、`/admin/stats`（统计看板）。
- 另有 `/login`、`/forbidden` 及 404 页面。

预览模式下，绝大部分数据为带明确标识的示意数据，仅保存在内存中，刷新后重置；管理端页面以“开发预览 · 示意数据”横幅提示。用户端问答预览会模拟检索阶段、流式回答与引用展示，不代表真实 RAG 输出。

## 质量检查

安装依赖后可按以下命令验证（均在对应子目录执行）：

```pwsh
# 前端：代码检查、类型检查与生产构建
cd Frontend
pnpm lint
pnpm type-check
pnpm build

# 用户端 API：单元测试与 lint
cd ../Backend/user-client
uv run pytest
uv run ruff check app tests

# 管理端 API：单元测试与 lint
cd ../ctr-client
uv run pytest
uv run ruff check app tests
```

> 注意：两端 `tests/conftest.py` 均配置了会话级自动执行 Alembic 迁移的测试夹具，运行完整 `uv run pytest` 前须先启动本机 `localhost:55432` 的测试 PostgreSQL 容器（可用 `A08_USER_DATABASE_URL`、`A08_CTR_DATABASE_URL`、`A08_MIG_DATABASE_URL` 覆盖连接串）。数据库未就绪导致 setup 失败属于环境未就绪；`Backend/scripts/check_docs_consistency.py` 不依赖数据库，可随时运行。

后端未提供的业务接口统一返回错误结构 `{"code":"NOT_IMPLEMENTED","message":...,"requestId":...}` 并带 HTTP 501；这是脚手架的预期行为，不是环境故障。

## 项目结构

```text
.
├─ Frontend/                        Vue 3 前端（用户端 + 管理端，Vite 端口 5173）
│  ├─ src/api/                      请求封装、SSE 解析、84 项契约与类型生成文件
│  ├─ src/views/user/               用户端页面
│  ├─ src/views/admin/              管理端页面
│  ├─ src/data/                     仅开发预览使用的示意数据
│  ├─ src/stores/                   鉴权与预览会话状态
│  └─ .env.example                  前端环境变量模板
├─ Backend/
│  ├─ user-client/                  用户端 FastAPI 应用（端口 8001，31 个 TODO 接口）
│  ├─ ctr-client/                   管理端 FastAPI 应用（端口 8002，53 个 TODO 接口）
│  └─ scripts/generate_contracts.py 从 CSV 生成契约登记表与前端接口清单
├─ docs/                            企业级开发基线、接口/需求/任务登记表
├─ README.md
└─ .gitignore
```

后端两个子服务的启动、接口与测试说明见 [用户端 API 说明](Backend/user-client/README.md) 和 [管理端 API 说明](Backend/ctr-client/README.md)。

## 开发约定

- **唯一接口数据源**：`docs/Api/api-todo.csv`。修改清单后执行 `python Backend/scripts/generate_contracts.py`（仅使用 Python 标准库），同步更新 `Backend/user-client/app/api/registry.py`、`Backend/ctr-client/app/api/registry.py` 与 `Frontend/src/api/generated/endpoints.ts`；不要手工编辑生成文件。
- **基线与文档一致性**：接口/任务 CSV 变化后执行 `python Backend/scripts/check_docs_consistency.py --fix` 同步基线表格，再运行不带参数的 `python Backend/scripts/check_docs_consistency.py`（断链、FR/AC/TC 与表格差异会拦截提交）；01～07 Markdown 中已废止的冲突条款已按 v1.1 基线清理，08 Word、V3.0 工作簿与课程 PDF 在 `archive/main-baseline/` 保持只读。
- **TODO 口径**：接口只有在真实实现完成、鉴权接入并通过测试/联调后，才能从 `TODO` 改为已实现；不得返回伪造成功数据。
- **开发预览隔离**：预览数据只能通过开发环境开关进入，不能作为生产数据或绕过鉴权；正式能力接入后，页面通过 `src/api/` 中的请求封装切换到真实接口。
- **注释与文档**：源码注释使用中文；变更接口、参数、目录或启动方式时，同时更新对应的 README 与基线文档。
- **待确认事项**：原始基线中的待确认问题（D-xx）仍需在对应阶段开工前关闭或签署暂用结论，详见企业级软件开发基线附录 C。

## 常见问题

**点击登录后提示“登录接口尚未实现（TODO · API-002）”？**
这是当前脚手架的预期行为。请确认 `Frontend/.env.local` 中 `VITE_SCAFFOLD_PREVIEW=true`，重启 `pnpm dev` 后从登录页的预览入口进入。

**登录页没有出现预览按钮？**
确认修改的是 `Frontend/.env.local`（不是 `.env.example`），开关值为 `true`，并且通过 `pnpm dev` 启动。生产构建不会启用预览。

**刷新后对话或修改记录消失？**
预览会话与页面操作只保存在内存或当前页面，属于有意设计，不会写入真实服务。

**Swagger 中的业务接口返回 401 或 501？**
需要登录的接口在未携带有效令牌时返回 401；即使通过鉴权，只要仍标记为 TODO 就返回 501。这是当前阶段的状态。

**端口被占用或页面访问异常？**
确保 5173、8001、8002 未被占用，并按“启动服务”一节同时启动三个进程；前端开发代理依赖两个后端分别运行在 8001 与 8002。
