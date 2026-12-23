# CampusQA-RAG · 校园智能咨询系统

基于大语言模型与检索增强生成（RAG）的校园智能咨询系统。仓库包含 Vue 3 双端前端、FastAPI 用户端/管理端 API 脚手架，以及企业级软件开发基线文档。

> **当前状态为双端页面预览、G1-C 账号认证、A08 模型路由管理和独立模型自检。**
>
> - 用户端提供登录、登出和当前账号查询。两个 API 服务使用同一 PostgreSQL 登录态，普通用户访问管理接口返回 403。
> - 后端登记 84 个契约，认证、就绪和模型路由管理接口已接入。其余受保护的业务接口在通过鉴权后返回 `501 NOT_IMPLEMENTED`。页面数据仍以开发预览为主，示意资料不能用于查询校园政策。
> - 独立模型自检已接入。文档入库、业务问答和知识检索主链路待联调。

## 文档导航

| 文档 | 用途 |
|---|---|
| [文档中心](docs/README.md) | docs 文档索引、按角色阅读顺序与 SSOT/状态/校验规则 |
| [CampusRAG v3.0 归档规范](archive/main-baseline/Markdown/) | 本次复核的需求、设计、页面、接口、数据、分工与测试依据 |
| [企业级软件开发基线](docs/CampusQA-RAG-企业级软件开发基线-v1.0.md) | 工程组织与实现参考 |
| [接口登记表](docs/Api/api-todo.csv) | 84 个 HTTP 接口的编号、方法、路径、需求、状态和负责人 |
| [需求追踪矩阵](docs/Api/requirements-traceability.csv) | 功能需求、验收标准与测试用例的追踪关系 |
| [交付任务计划](docs/Api/delivery-plan.csv) | 任务负责人、前置依赖、优先级与交付物 |
| [G1-C 数据库与初始化](Backend/platform/README.md) | PostgreSQL、迁移账号、运行账号与预置账号的启动步骤 |
| [G1-C 验收记录](docs/G1-C-验收记录.md) | 双服务实测结果与尚待联调的条目 |

## 技术栈

| 层次 | 技术 |
|---|---|
| 前端 | Vue 3、TypeScript、Vite、Vue Router、Pinia、Element Plus、ECharts、markdown-it、DOMPurify、pdfjs-dist |
| 两端 API | Python 3.12、FastAPI、Uvicorn、Pydantic Settings、PyJWT |
| 账号和迁移 | PostgreSQL 16、asyncpg、Alembic、Argon2id |
| 质量工具 | vue-tsc、pytest、ruff |
| RAG 规划 | pgvector、PostgreSQL 全文检索、BGE-M3、bge-reranker-v2-m3、DeepSeek 兼容接口 |

## 快速开始

### 1. 环境要求

- Node.js：`^22.18.0 || >=24.12.0`（已在 Node 22.20.0 验证），包管理器使用 pnpm
- Python 3.12，依赖与虚拟环境使用 [uv](https://docs.astral.sh/uv/) 管理
- Git
- 浏览器。真实账号联调需要 PostgreSQL 16。前端开发预览可单独启动。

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
uv sync --locked --python 3.12

cd ../ctr-client
uv sync --locked --python 3.12
```

macOS / Linux 只需把复制命令换成 `cp -f .env.example .env.local`，其余相同。安装完成后回到仓库根目录。

依赖安装说明：

- 真实登录按 [G1-C 数据库与初始化](Backend/platform/README.md) 先执行迁移和预置账号。随后从两个服务各自的环境模板配置 `DATABASE_URL` 和 `JWT_SECRET`。两端使用同一运行账号连接地址和同一个至少 32 字节的随机签名密钥。
- 密钥、预置口令和带口令的连接地址通过本机环境注入。仅开发预览时可跳过数据库与两个后端服务。
- 前后端的依赖目录（`node_modules`、`.venv`）不随仓库提交，均由上述命令生成。

### 4. 选择真实登录或开发预览

正常联调用真实登录。浏览示意页面时，在前端本机配置中开启开发预览。

```dotenv
VITE_API_BASE_URL=/api/v1
VITE_SCAFFOLD_PREVIEW=true
```

预览入口仅在 Vite 开发模式下显示。真实登录使用初始化的账号，由后端验证凭据。

### 5. 启动服务

以下 3 个服务需要在**各自的终端**中保持运行：

```pwsh
# 终端 1：用户端 API（http://127.0.0.1:8001）
cd Backend/user-client
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload --no-access-log

# 终端 2：管理端 API（http://127.0.0.1:8002）
cd Backend/ctr-client
uv run uvicorn app.main:app --host 127.0.0.1 --port 8002 --reload --no-access-log

# 终端 3：前端（http://localhost:5173）
cd Frontend
pnpm dev
```

Vite 开发代理会将 `/api/v1/admin/*` 转发到管理端 `8002`，其余 `/api/v1/*` 转发到用户端 `8001`，无需修改前端请求地址。

### 6. 访问与验收

| 地址 | 说明 |
|---|---|
| <http://localhost:5173> | 前端入口。输入预置账号，或在开启开发预览后选择预览入口 |
| <http://127.0.0.1:8001/docs> | 用户端 Swagger UI（3 个认证接口、1 个就绪接口、27 个待实现接口） |
| <http://127.0.0.1:8002/docs> | 管理端 Swagger UI（4 个模型路由接口、49 个待实现接口） |
| <http://127.0.0.1:8001/livez> | 用户端进程存活探针，返回 `{"status":"alive","service":"user-client"}` |
| <http://127.0.0.1:8002/livez> | 管理端进程存活探针，返回 `{"status":"alive","service":"ctr-client"}` |

> `/livez` 检查进程存活。`/api/v1/health` 检查认证依赖，未就绪时返回 503。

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

> 数据库用例仅在使用独立 PostgreSQL 16 测试库时执行：用户端使用 `A08_USER_DATABASE_URL`，管理端使用 `A08_CTR_DATABASE_URL`、`A08_MIG_DATABASE_URL`，并分别用 `A08_CTR_RUNTIME_DATABASE_URL`、`A08_MIG_RUNTIME_DATABASE_URL` 验证运行账号。未配置数据库连接时相关用例跳过，仍然执行非数据库用例。平台认证测试使用 `CAMPUSQA_AUTH_TEST_DATABASE_URL` 和 `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL`。[平台说明](Backend/platform/README.md)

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
│  ├─ user-client/                  用户端 FastAPI 应用（端口 8001，31 个契约）
│  ├─ ctr-client/                   管理端 FastAPI 应用（端口 8002，53 个契约）
│  ├─ platform/                     两端共享的认证存储、数据库启动与账号初始化
│  ├─ shared/                       两端共享的模型路由与适配器
│  ├─ migrations/                   Alembic 迁移
│  └─ scripts/generate_contracts.py 从 CSV 生成契约登记表与前端接口清单
├─ docs/                            企业级开发基线、接口/需求/任务登记表
├─ README.md
└─ .gitignore
```

后端两个子服务的启动、接口与测试说明见 [用户端 API 说明](Backend/user-client/README.md) 和 [管理端 API 说明](Backend/ctr-client/README.md)。

## 开发约定

- **唯一接口数据源**：`docs/Api/api-todo.csv`。修改清单后执行 `python Backend/scripts/generate_contracts.py`（仅使用 Python 标准库），同步更新 `Backend/user-client/app/api/registry.py`、`Backend/ctr-client/app/api/registry.py` 与 `Frontend/src/api/generated/endpoints.ts`；不要手工编辑生成文件。
- **基线与文档一致性**：接口/任务 CSV 变化后执行 `python Backend/scripts/check_docs_consistency.py --fix` 同步基线表格，再运行不带参数的 `python Backend/scripts/check_docs_consistency.py`（断链、FR/AC/TC 与表格差异会拦截提交）；原始 01～08 归档在 `archive/main-baseline/` 只读不改动。
- **TODO 口径**：接口只有在真实实现完成、鉴权接入并通过测试/联调后，才能从 `TODO` 改为已实现；不得返回伪造成功数据。
- **开发预览隔离**：预览数据只能通过开发环境开关进入，不能作为生产数据或绕过鉴权；正式能力接入后，页面通过 `src/api/` 中的请求封装切换到真实接口。
- **注释与文档**：源码注释使用中文；变更接口、参数、目录或启动方式时，同时更新对应的 README 与基线文档。
- **待确认事项**：工程对齐稿附录 C 的 D-xx 差异与待确认问题需在对应阶段开工前按归档规范核对、关闭或取得确认；未获确认的工程口径不覆盖 `archive/main-baseline/Markdown/` 的归档规范。

## 常见问题

**真实登录返回 503？**
检查用户服务的签名密钥、数据库连接配置和迁移状态。再按 [数据库初始化说明](Backend/platform/README.md) 核对预置账号。

**登录页没有出现预览按钮？**
确认修改的是 `Frontend/.env.local`（不是 `.env.example`），开关值为 `true`，并且通过 `pnpm dev` 启动。生产构建不会启用预览。

**刷新后对话或修改记录消失？**
预览会话与页面操作只保存在内存或当前页面，属于有意设计，不会写入真实服务。

**Swagger 中的业务接口返回 401 或 501？**
需要登录的接口在未携带有效令牌时返回 401；即使通过鉴权，只要仍标记为 TODO 就返回 501。这是当前阶段的状态。

**端口被占用或页面访问异常？**
确保 5173、8001、8002 未被占用，并按“启动服务”一节同时启动三个进程；前端开发代理依赖两个后端分别运行在 8001 与 8002。
