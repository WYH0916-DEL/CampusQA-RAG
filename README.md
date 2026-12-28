# CampusQA-RAG · 校园智能咨询系统

基于大语言模型与检索增强生成（RAG）的校园智能咨询系统。仓库包含 Vue 3 双端前端、FastAPI 用户端/管理端 API 脚手架，以及企业级软件开发基线文档。

> **当前状态（2026-12-24，主干已合入 #14/#15/#20/#27～#34/#36～#38/#40，主干已合入 API-054～056 治理复核）**：界面、认证/健康探针、模型路由、API-005～024（含会话、SSE 发问、取消、热榜推荐、个人资料、头像上传 API-021、纠错与站内通知）、API-029（PDF 预览）、API-030（原文核对）、API-031（全文检索）及已合入的 API-054～056（质量标记流转、纠错列表与裁决）已挂载真实实现，API-025～028 已接真实 PostgreSQL 仓储；按基线 8.4 复核签署口径，CSV 84 项中 **36 项 `实现状态` 为 `已实现`、48 项保持 `TODO`**（含 PR #55 按基线 8.4 签署的 API-081～085），G3-B、G3-A、G4-B、G4-C 等任务状态为 `进行中`（G4-D 交付物全部合入主干转 `待复核`，G4-UX 已随 PR #59 补齐实验不污染真库回归并经梁展榕 Approve 转 `待复核`，详见 `docs/Api/delivery-plan.csv`）。
> **G4-B FAQ 审核工作区增量（2026-12-26，分支 `feat/g4b-faqs`）**：实现 API-065～069（FAQ 列表、幂等草稿、详情、If-Match 修改与发布/停用/删除）、迁移 `0014_faqs`（FAQ 表、发布校验触发器、文档来源换版/停用/删除自动转 `review`、`chat_messages.faq_id` 外键）及 `AdminFaqsView` 真实联调；当前分支运行态 80 项非仓储实现 + 4 项真实 PostgreSQL 仓储 = 84 项，受保护 501 清零；CSV 仍为 36 项 `已实现` / 48 项 `TODO`（API-065～069 待复核），G4-B 保持 `进行中`；详见 [G4-B FAQ 审核工作区实施记录](docs/G4-B-FAQ审核工作区实施记录.md)。
>
> - **运行态与实测口径**：当前主干运行态（PR #55 已合入 main `f4b642f`，API-081～085 对照实验台真实实现已挂载并按基线 8.4 签署解除 `TODO`）**75 项非仓储实现已挂载真实代码（其中 36 项在 CSV 已标 `已实现`、39 项仍为 `TODO`）**（用户端已挂载 **27 项**：`API-001～020`(20)、`API-021`(1)、`API-022～024`(3)、`API-029～031`(3)；管理端已挂载 **48 项**：`API-032～064`(33)、`API-070～079`(10)、`API-081～085`(5)；27+48=75）；**API-025～028（4 项真实 PostgreSQL 仓储）已接入并可查询，仍为 TODO**（仅未配置或连接失败返回 503 `UNAVAILABLE`，详情对不可见文档 404）；**5 项受保护 501 TODO**（用户端 **0 项**（无）；管理端 **5 项**：`API-065～069`；用户端 31−27−4=0，管理端 53−48=5，0+5=5、全局 **`75+4+5=84`** 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 当前为 **36 项 `已实现`、48 项 `TODO`**（48 项 TODO = 39 项非仓储已挂载未签署 + 4 项仓储 + 5 项 501，API-081～085 已签署解除 `TODO`）；本分支（API-081～085 对照实验台、共享 RAG 下沉与前端接线）独立测试模型实测回填：被测起始 a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过
> - 前端用户端、管理端页面和交互已可运行；示意数据仅限开发预览，**不代表真实校园政策**。历史分支合并快照保留于各实施记录（如 [G3-B 实施记录](docs/G3-B-标准问与推荐实施记录.md) 基于 `817ab1b` 的历史对照），不作为当前合并树运行态口径。
> - 真实 BGE-M3/重排、正式语料、FAQ 联动与 200 题正式问答验收仍未闭环；API-011/012/013 已在收口 PR #35 解除 `TODO` 标为 `已实现`；API-023/024（已挂载，尚未在本批 31 项复核签署清单内）及 API-010/014/029/030/031 等仍保持 `TODO`，待负责人、复核人签署后方可解除。

## 文档导航

| 文档 | 用途 |
|---|---|
| [G2-C 实施记录](docs/G2-C-入库与发布实施记录.md) | G2-C 本轮整改实现、验证结果、真实模型/语料/FAQ 联动阻塞与复核状态 |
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

`VITE_SCAFFOLD_PREVIEW=true` 仅在 Vite 开发模式下生效；生产构建永远不显示预览入口，也不能用它绕过鉴权。该开关为 `false` 时，登录调用已挂载的真实 API-002（CSV 按 8.4 待复核签署回填）：需先按 [平台说明](Backend/platform/README.md) 与 [用户端说明](Backend/user-client/README.md) 配置数据库、执行迁移和种子后才能使用预置账号登录。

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
| <http://127.0.0.1:8001/docs> | 用户端 Swagger UI（19 个已实现 + 12 个 TODO 接口） |
| <http://127.0.0.1:8002/docs> | 管理端 Swagger UI（12 个已实现 + 41 个 TODO 接口） |
| <http://127.0.0.1:8001/livez> | 用户端进程存活探针，返回 `{"status":"alive","service":"user-client"}` |
| <http://127.0.0.1:8002/livez> | 管理端进程存活探针，返回 `{"status":"alive","service":"ctr-client"}` |

> `/livez` 只检查进程存活；契约中的 `/api/v1/health`（API-001）代码已挂载真实就绪探测（校验 JWT 配置并检查认证表可读；200 `ok` / 503 `unavailable`），CSV 已在收口 PR #35 按 8.4 复核签署解除 TODO（标为 `已实现`），与前者不同。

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

**推荐统一工程入口**：跨平台环境封装脚本 [scripts/dev.py](scripts/dev.py)（纯标准库，说明见 [scripts/README.md](scripts/README.md)）自动处理 Node 24 PATH、`UV_DEFAULT_INDEX` 与 UTF-8 编码，并提供安全 worktree 依赖隔离工具与一次性 PostgreSQL 测试沙箱；设计取舍与后续演进见 [工程化护栏与契约优先演进ADR](docs/工程化护栏与契约优先演进ADR.md)。

```bash
python scripts/dev.py doctor        # 只读环境体检（不读取 .env）
python scripts/dev.py ruff          # 后端三处 ruff
python scripts/dev.py typecheck     # 前端 vue-tsc --build（Node 24）
python scripts/dev.py lint          # ruff + oxlint + eslint
python scripts/dev.py test-offline  # 无库回归（自动剥除测试 DSN）
python scripts/dev.py test-pg       # 一次性隔离 PG 沙箱严格真库回归（0 skipped）
python scripts/dev.py docs-check    # 契约生成与文档一致性只读校验
python scripts/pg_sandbox.py run -- uv run --locked --python 3.13 pytest
```

在 worktree 中安装前端依赖请用独立离线安装（`python scripts/worktree_tool.py create` 默认行为），不要为省事建指向主仓库 `node_modules` 的 junction；删除 worktree 用 `python scripts/worktree_tool.py remove <路径>`（默认拒绝含任何链接的目录）。

安装依赖后可按以下命令验证（均在对应子目录执行；PR #13 历史实测为合并主干 `b78fd93` 后的结果：管理端 103 passed/0 skipped、用户端 368 passed/0 skipped、平台 96 passed/0 skipped（均 Ruff 通过、真实独立 PG 0 skipped），前端 `pnpm test --pool=threads` **11 files / 73 passed**，`type-check`、`exec oxlint .`、`exec eslint .`、`build-only` 全部通过，详见 [G4-A03 实施记录](docs/G4-A03-版本恢复与差异实施记录.md)；历史合并前与 PR #19 切片记录见 [G1-C 验收记录](docs/G1-C-验收记录.md)、[G2-C 实施记录](docs/G2-C-入库与发布实施记录.md)、[G3-C 实施记录](docs/G3-C-反馈与问答审计实施记录.md)；`pnpm lint`/`pnpm build` 聚合脚本受沙箱 spawn EPERM 限制不写成全量通过；不能把跳过集成测试写成全量通过）：

```pwsh
# 前端：测试、代码检查、类型检查与生产构建
cd Frontend
pnpm test
pnpm lint
pnpm type-check
pnpm build

# 用户端 API：lint 与测试
cd ../Backend/user-client
uv run --locked ruff check app tests
uv run --locked pytest

# 管理端 API：lint 与测试
cd ../ctr-client
uv run --locked ruff check app tests
uv run --locked pytest

# 平台包：lint 与测试
cd ../Backend/platform
uv run --locked ruff check src tests
uv run --locked --extra migrations pytest
```

**测试库护栏与四套隔离 DSN（基线 D-24）**：真实数据库测试使用独立 PostgreSQL 16（含 `pgvector` 与 `pg_trgm`）。四套测试库两两互斥，每套由迁移/清理连接与运行连接配对，且两连接必须指向同一测试库、使用不同账号（运行账号必须是 `campusqa_app`，迁移/清理账号不得为 `campusqa_app`）：

| 套件 | 迁移/清理连接 | 运行连接 |
|---|---|---|
| user | `A08_USER_DATABASE_URL` | `A08_USER_RUNTIME_DATABASE_URL` |
| ctr | `A08_CTR_DATABASE_URL` | `A08_CTR_RUNTIME_DATABASE_URL` |
| migration | `A08_MIG_DATABASE_URL` | `A08_MIG_RUNTIME_DATABASE_URL` |
| auth | `CAMPUSQA_AUTH_TEST_DATABASE_URL` | `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL` |

- 库名须匹配 `test_*` 或 `*_test`；数据库主机只能是本机回环地址，或逐项列入 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 的精确白名单（禁止 `*` 通配）；测试库不得与生产目标 `DATABASE_URL`/`CAMPUSQA_MIGRATION_DATABASE_URL` 同 host/port/db。
- 执行破坏性 SQL 或 `alembic downgrade` 前必须通过上述校验；连接后核对 `current_database()`/`current_user` 与目标一致。运行角色 `campusqa_app` 无 `TRUNCATE`/`DELETE`（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号）权限、审计表仅允许 `INSERT`；测试清理使用迁移账号的独立 engine。
- 设置 `CAMPUSQA_REQUIRE_DB_TESTS=1` 时，缺少测试库配置或任何集成用例 `skip` 直接失败。PowerShell：

```pwsh
$env:CAMPUSQA_REQUIRE_DB_TESTS = "1"
uv run --locked pytest
```

`Backend/scripts/check_docs_consistency.py`、`generate_contracts.py` 不依赖数据库，可随时运行。数据库未配置时只允许运行明确标注的纯单元/契约测试，并在 [G1-C 验收记录](docs/G1-C-验收记录.md) 如实记录 `PASSED/SKIPPED` 与未执行范围，不得写成全量通过。后端尚未实现的业务接口返回错误结构 `{"code":"NOT_IMPLEMENTED","message":...,"requestId":...}` 并带 HTTP 501；这是脚手架的预期行为，不是环境故障。数据库与角色准备见 [平台说明](Backend/platform/README.md)。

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
│  ├─ user-client/                  用户端 FastAPI 应用（端口 8001，31 项契约）
│  ├─ ctr-client/                   管理端 FastAPI 应用（端口 8002，53 项契约）
│  ├─ platform/                     共享认证存储、Argon2id/JWT、测试库护栏与配置安全包
│  ├─ shared/                       共享模型适配与模型路由规则包
│  ├─ migrations/                   Alembic 迁移
│  └─ scripts/                        generate_contracts.py（契约生成）、check_docs_consistency.py（一致性校验）
├─ docs/                            企业级开发基线、接口/需求/任务登记表
├─ README.md
└─ .gitignore
```

后端两个子服务的启动、接口与测试说明见 [用户端 API 说明](Backend/user-client/README.md) 和 [管理端 API 说明](Backend/ctr-client/README.md)。

## 真实 BGE-M3 / reranker 向量空间切量与回滚运维（G3-A）

代码分支 `feat/g3a-real-rag-cutover` 已实现按数据库激活指针的原子切量与回滚（详细设计见 `docs/G3-A-真实检索主链切换与向量空间迁移详细设计.md`，基线 D-27）。`API-010` 在合入主干并按基线 8.4 完成复核签署前 CSV `实现状态` 仍为 `TODO`。

1. **两端一致环境变量**（user-client 与 ctr-client）：`EMBEDDING_BASE_URL`、`RERANKER_BASE_URL`、`EMBEDDING_MODEL`（默认 `BAAI/bge-m3`）、`RERANKER_MODEL`（默认 `BAAI/bge-reranker-v2-m3`）、可选 `MODEL_SERVICE_API_KEY`、可选 `MODEL_SERVICE_TIMEOUT_SECONDS`（默认 20，≤120）。推理 URL 禁止内嵌账号密码、query 或 fragment；非回环地址默认必须 `https://`，仅在使用裸 IP 明文 HTTP 过渡时可把精确主机/IP 填入 `MODEL_SERVICE_INSECURE_HOSTS`（逗号分隔，禁止 `*`）。公网裸 IP 推理服务应在云安全组限制来源为应用机 IP，并尽快启用服务端 Bearer 鉴权。
2. **切量与回滚顺序**：先完成 Alembic 升级到 `0013_embedding_space_switch`（`active_model_id` 初始为 `local-hash-v1`，切量前线上仍按 `local-hash-v1` 检索，即使进程已配 BGE 地址也不会提前切向量空间）；后台 `document_worker` 会自动在事务外补齐影子向量与草稿脏块向量。在 `Backend/ctr-client` 目录执行（`DATABASE_URL` 指向目标库运行角色连接）：

```bash
uv run --locked --python 3.13 python -m app.modules.documents.vector_space status
uv run --locked --python 3.13 python -m app.modules.documents.vector_space start --model BAAI/bge-m3
# 轮询 status 直到 scope.shadowReady == scope.total（由 document_worker 自动回填）
uv run --locked --python 3.13 python -m app.modules.documents.vector_space probe --min-doc-recall-at-5 0.8
uv run --locked --python 3.13 python -m app.modules.documents.vector_space switch
# 切量后如需即时回滚（仅一层，回滚后再次切入须重新走 start→probe→switch）：
uv run --locked --python 3.13 python -m app.modules.documents.vector_space rollback
# 未切换前可 cancel 取消迁移批次：
uv run --locked --python 3.13 python -m app.modules.documents.vector_space cancel
```

- 探针只使用库内已发布公开文档标题做自检索，不接触任何盲测题面或金标。FAQ 向量近似直答依赖上游 `faqs` 表与 `API-065～069`（归曾谞炫），不在本切片闭环范围内。

## 开发约定

- **唯一接口数据源**：`docs/Api/api-todo.csv`。修改清单后执行 `python Backend/scripts/generate_contracts.py` 并以 `python Backend/scripts/generate_contracts.py --check` 复核（仅使用 Python 标准库），同步更新 `Backend/user-client/app/api/registry.py`、`Backend/ctr-client/app/api/registry.py` 与 `Frontend/src/api/generated/endpoints.ts`；不要手工编辑生成文件。
- **基线与文档一致性**：接口/任务 CSV 变化后执行 `python Backend/scripts/check_docs_consistency.py --fix` 同步基线表格，再运行 `python Backend/scripts/generate_contracts.py --check` 与不带参数的 `python Backend/scripts/check_docs_consistency.py`（断链、FR/AC/TC、D 台账与表格差异会拦截提交）；01～07 Markdown 已按 v1.1 基线与 D-22～D-24 同步，08 Word、V3.0 工作簿与课程 PDF 在 `archive/main-baseline/` 保持只读。
- **TODO 口径**：接口只有在真实实现完成、鉴权接入、具备隔离测试/联调证据、代码合并入主干并通过负责人与复核人签字后，才能从 `TODO` 改为已实现；当前 36 项 `实现状态` 为 `已实现`、48 项为 `TODO`，其余未签署接口不得返回伪造成功数据。
- **开发预览隔离**：预览数据只能通过开发环境开关进入，不能作为生产数据或绕过鉴权；正式能力接入后，页面通过 `src/api/` 中的请求封装切换到真实接口。
- **注释与文档**：源码注释使用中文；变更接口、参数、目录或启动方式时，同时更新对应的 README 与基线文档。
- **待确认事项**：原始基线中的待确认问题（D-xx）仍需在对应阶段开工前关闭或签署暂用结论，详见企业级软件开发基线附录 C。

## 常见问题

**点击登录后提示“登录接口尚未实现（TODO · API-002）”？**
代码已挂载真实登录（CSV 按 8.4 待复核签署回填）：需启动用户端 API、准备数据库并执行迁移与种子；未就绪返回 503，凭据错误返回 401。仅做界面预览时请确认 `Frontend/.env.local` 中 `VITE_SCAFFOLD_PREVIEW=true`，重启 `pnpm dev` 后从登录页的预览入口进入。

**登录页没有出现预览按钮？**
确认修改的是 `Frontend/.env.local`（不是 `.env.example`），开关值为 `true`，并且通过 `pnpm dev` 启动。生产构建不会启用预览。

**刷新后对话或修改记录消失？**
预览会话与页面操作只保存在内存或当前页面，属于有意设计，不会写入真实服务。

**Swagger 中的业务接口返回 401 或 501？**
需要登录的接口在未携带有效令牌时返回 401。当前主干运行态（PR #55 已合入 main `f4b642f`，API-081～085 对照实验台真实实现已挂载并按基线 8.4 签署解除 `TODO`）**75 项非仓储实现已挂载真实代码（其中 36 项在 CSV 已标 `已实现`、39 项仍为 `TODO`）**（用户端已挂载 **27 项**：`API-001～020`(20)、`API-021`(1)、`API-022～024`(3)、`API-029～031`(3)；管理端已挂载 **48 项**：`API-032～064`(33)、`API-070～079`(10)、`API-081～085`(5)；27+48=75）；**API-025～028（4 项真实 PostgreSQL 仓储）已接入并可查询，仍为 TODO**（仅未配置或连接失败返回 503 `UNAVAILABLE`，详情对不可见文档 404）；**5 项受保护 501 TODO**（用户端 **0 项**（无）；管理端 **5 项**：`API-065～069`；用户端 31−27−4=0，管理端 53−48=5，0+5=5、全局 **`75+4+5=84`** 闭合）；**公开直接 501 已清零**（`/health` 与 `/login` 已实现）。CSV 当前为 **36 项 `已实现`、48 项 `TODO`**（48 项 TODO = 39 项非仓储已挂载未签署 + 4 项仓储 + 5 项 501，API-081～085 已签署解除 `TODO`）；本分支（API-081～085 对照实验台、共享 RAG 下沉与前端接线）独立测试模型实测回填：被测起始 a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过
**端口被占用或页面访问异常？**
确保 5173、8001、8002 未被占用，并按“启动服务”一节同时启动三个进程；前端开发代理依赖两个后端分别运行在 8001 与 8002。
