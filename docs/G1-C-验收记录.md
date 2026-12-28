# G1-C 认证与工程基础复核记录（PR #6）

> 合并状态更新（2026-12-23）：PR #6 已合入 `main`（合并提交 `d30b3c4`，其文件树与合并前测试树 `e00cb12` 完全一致）。第 2～4 节的实现范围与测试数字为合并前对树 `e00cb12`（`main` `22a6f9c` + PR #6）的实测记录，因合并后代码树未变，数字同样适用于 `d30b3c4`；第 1 节状态口径已同步为合并后事实。接口 CSV 状态回填仍需按 8.4 完成复核签署。
>
> 测试基准记录：合并树 `e00cb12`（`main` `22a6f9c` + PR #6）记录日期：2026-12-23（北京时间）。归档 01～07 Markdown 已按基线同步，08 Word、V3.0 工作簿与课程要求 PDF 保持原样只读。[归档规范](../archive/main-baseline/Markdown/)

## 1. 当前状态与验收口径

- **接口状态**：`api-todo.csv` 全部 84 项保持 **TODO**。API-001～004（`/health` 就绪探针、登录、退出、当前用户）与 API-075～078（FR-A08 模型路由，含 D-22/D-23 修正）共 8 项已随 PR #6 合入主干（`d30b3c4`）并附隔离测试记录，但未经负责人与复核人签字，按 8.4 三要件不解除 TODO。PR #7 G2-D 已为 API-025、API-027 挂载知识库部门/文档查询契约与路由实现，真实 PostgreSQL 仓储待 G2-C 接入（接入前带鉴权请求返回 `503 UNAVAILABLE`），同样保持 TODO；其余 74 项为鉴权后返回 501 的脚手架 TODO（用户端 25 项 + 管理端 49 项），公开直接 501 已清零。
- **需求结论**：FR-C01 为 `未执行`（PR #6 已合入主干并有隔离测试记录，但未复核签字、未准入，不得写为通过）；FR-C02 与 FR-A08 保持 `阻塞`；其余 FR 均为 `未执行`。
- **任务状态**：G1-C `进行中`；G1-B `进行中`（PR #6 已改登录页、router、`stores/auth.ts`、`http.ts` 等登录/守卫/统一错误分片，未复核签字）；G4-A08 `进行中`（模型路由与 D-22/D-23 已实现并合入主干，未复核签字，真实备用资源与正式问答待验证）；G2-D `待复核`（PR #7 契约、样例与单测已提交，DB 仓储待 G2-C）；G1-A `待复核`（PR #8 复核人已于 2026-12-23 签署代码与替身测试复核记录，任务正式关闭待 G1 阶段门禁及当前提交真实模型自检重放闭环）。详见 [交付任务表](Api/delivery-plan.csv) 与 [需求追踪](Api/requirements-traceability.csv)。

## 2. 代码实现与规范对照（隔离工作记录）

| 条目 | PR #6 已落地实现/核验范围 | 当前口径与未闭环 |
|---|---|---|
| API-001 `/health`、探针分层 | 公开就绪探针校验 `JWT_SECRET` 已配置并读取认证相关表；就绪 200 `{"status":"ok"}`，依赖未就绪 503 `{"status":"unavailable"}`，不返回密钥/地址/堆栈；`/livez` 仅检查进程存活 | 用户端全量隔离回归通过（173 passed / 0 skipped，见第 4 节；合并 main `7e48b42..22a6f9c` 后实测）；CSV 保持 TODO，已合入主干、未复核签字 |
| FR-C01、TC01、API-002～004 | 使用 `campusqa_platform.auth` 与 `campusqa_platform.passwords`：登录写入 `login_sessions`，Argon2id 带盐密码校验与占位等时校验，8 小时 JWT，退出/停用/角色或密码变更撤销登录态；同次网络重试可复用 `X-Login-Attempt-Id` UUID v4；连续失败 5 次锁定 15 分钟；未知账号与错误口令响应一致；`/auth/me` 返回当前账号、角色与资料 | 用户端与平台包隔离回归通过（含真实 PostgreSQL 登录/撤销/锁定）；FR-C01 当前结论 `未执行`，接口保持 TODO |
| FR-C02、TC02 | 匿名请求受保护接口返回 401，普通用户访问管理接口返回 403，管理员鉴权与管理路由角色检查已有隔离测试 | 仅覆盖匿名与角色检查；FR-C02 因 TC03 保持 `阻塞` |
| FR-C02、TC03 | 会话、收藏、历史引用和问答审计业务接口仍为脚手架 TODO | 真实资源归属、跨账号读改删、原数据未变待主业务模块联调；`阻塞` |
| G1-C 迁移、种子、角色与护栏 | 单一迁移链 `20261223_a08_routes → 0001_platform → 0002_auth_boundaries → 0003_operation_records`；自 `0001` 起统一运行角色为 `campusqa_app`，升级撤销旧 `campusqa_runtime` 双轨授权，旧角色即使存在也不再保留 `model_routes`/序列权限；种子写入 Argon2id 哈希并保留既有账号数据；生产 JWT fail-fast 与测试库隔离护栏（D-24）已实现 | 平台包 96 passed / 17 subtests / 0 skipped，管理端迁移回归在旧角色存在的测试集群上通过（79 passed / 0 skipped）；四套 DSN 与运行角色限制均按记录实测 |
| FR-A08（API-075～078）、TC47/51/52/53 | 模型路由 CRUD、迁移、运行时路由组装、连续 2 次健康门、统一登录态、库内审计与 24h 幂等回放；A01 密钥命名空间、Settings 统一密钥源与 `follow_redirects=False`（D-22）；`/test` 仅空对象 + UUID `Idempotency-Key`、不要求 `If-Match`、不递增 revision 且条件写回失配 409 `REVISION_CONFLICT` 并释放幂等预留（D-23） | 管理端全量隔离回归通过（79 passed / 0 skipped，含慢探测并发、删除、回放、停用重置）；正式 U02 问答主链、真实授权备用资源、正式历史与复核签字未闭环；FR-A08 保持 `阻塞` |
| G2-D、API-025/027（最新 main PR #7） | 知识库部门/文档查询契约、参数校验与可见性规则已挂载；契约样例 `docs/mock/kb-*.json`，证据 `tests/test_kb_navigation.py`（合并后已适配真实 AuthStore/平台令牌）；真实 PostgreSQL 仓储待 G2-C 接入，接入前带鉴权请求返回 `503 UNAVAILABLE` | 任务 G2-D `待复核`；接口状态保持 `TODO`（不返回伪造数据）；FR-U11 仍为 `未执行` |
| FR-A10/TC09～TC13 规则部分 | 既有合成政策日期/范围/冲突规则测试保留 | 真实入库、发布与问答未接通；不改变 FR-A10 `未执行` |

## 3. 环境、测试库与验证方式

- 项目运行版本为 **Python 3.13+**（后端三处 `pyproject.toml` 均 `>=3.13`）；文档生成与一致性脚本仅用 Python 标准库，可由系统 Python 执行。前端保持 Vue 3 / TypeScript / Vite 与锁文件依赖。
- 真实数据库测试使用隔离 PostgreSQL 16（pgvector、pg_trgm）。按 D-24 配置四套互斥测试库，每套需迁移/清理连接与运行连接指向同一测试库、使用不同账号（运行账号必须为 `campusqa_app`）：
  `A08_USER_DATABASE_URL` / `A08_USER_RUNTIME_DATABASE_URL`；
  `A08_CTR_DATABASE_URL` / `A08_CTR_RUNTIME_DATABASE_URL`；
  `A08_MIG_DATABASE_URL` / `A08_MIG_RUNTIME_DATABASE_URL`；
  `CAMPUSQA_AUTH_TEST_DATABASE_URL` / `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL`。
- 测试库名须匹配 `test_*` 或 `*_test`；仅本机回环或 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 精确白名单（禁止 `*`）；不得与生产目标 `DATABASE_URL`/`CAMPUSQA_MIGRATION_DATABASE_URL` 同 host/port/db；四套测试库目标两两互斥；破坏性 SQL/downgrade 前校验目标，连接后核对 `current_database()`/`current_user`。
- 运行角色 `campusqa_app` 无 `TRUNCATE`/`DELETE` 权限，审计仅允许 `INSERT`；测试清理使用迁移账号的独立 engine。设置 `CAMPUSQA_REQUIRE_DB_TESTS=1` 时，缺少测试库配置或集成用例 `skip` 直接失败。
- 使用合成资料、测试口令与本地替身；真实授权备用模型与正式公开语料未就绪时不得写成已验收。

## 4. 最终复核结果（2026-12-23 合并 main `7e48b42..22a6f9c` 后实测）

| 检查范围 | 执行命令（在对应目录或仓库根） | 最终结果 |
|---|---|---|
| 用户端 API | `uv run --locked ruff check app tests`；`CAMPUSQA_REQUIRE_DB_TESTS=1 uv run --locked pytest` | Ruff **通过**；pytest **173 passed, 0 skipped**（合并 main `7e48b42..22a6f9c`、适配 G2-D `kb_navigation` 到真实 AuthStore/平台令牌后实测；Python 3.13.12，隔离 PostgreSQL 16.16） |
| 管理端 API | `uv run --locked ruff check app tests`；`CAMPUSQA_REQUIRE_DB_TESTS=1 uv run --locked pytest` | Ruff **通过**；pytest **79 passed, 0 skipped**（真实 A08 API/迁移回归，覆盖旧 `campusqa_runtime` 角色存在时授权被撤销） |
| 平台包 | `uv run --locked ruff check src tests`；`CAMPUSQA_REQUIRE_DB_TESTS=1 uv run --locked --extra migrations pytest` | Ruff **通过**；pytest **96 passed, 17 subtests passed, 0 skipped**（含 57 项无 DB 护栏单测与真实认证存储并发回归） |
| 前端 | `pnpm test`、`pnpm type-check`、`pnpm build` | 全部 **通过**；Vitest **3 test files / 12 passed**，type-check 通过，Vite 生产构建通过 |
| 文档与生成物 | `python Backend/scripts/generate_contracts.py`、`python Backend/scripts/check_docs_consistency.py --fix`、`python Backend/scripts/check_docs_consistency.py`、`python Backend/scripts/generate_contracts.py --check` | 全部 **通过**；84 API、25 任务、29 FR / 133 AC / 62 TC，D-01～D-24 连续，3 份生成物与 CSV 一致 |

以上为合并最新 main `22a6f9c`（`7e48b42..22a6f9c`，含 PR #7 G2-D、PR #8 G1-A 复核修正）后在隔离 PostgreSQL 16.16（pgvector 0.8.6、pg_trgm 1.6）上的本轮实测，集成用例无 skip；测试使用合成资料与本地模型替身。PR #7 的 G2-D 契约路由与 PR #8 的 G1-A 复核签署不改变接口 TODO、FR-C01 `未执行` 或任何正式签收结论；G1-C、G4-A08 仍为 `进行中`。

## 5. 阻塞项与签收条件

G1-C 维持 **进行中**，全部 84 项接口仍为 **TODO**。关闭至少需：

1. 完成 **TC03**：用两名普通用户与一名管理员复核真实会话、收藏、引用等资源的读取、更新、删除归属与审计，确认跨账号访问被拒且原数据未变。
2. 完成正式 **U02** 问答主链（当前业务接口仍为 TODO，尚未接入 SSE/模型路由端到端）。
3. 验证 **真实授权备用模型资源** 下的主备切换、正式问答历史保存与断流错误终止；本地替身与 `MockTransport` 不替代该项。
4. ~~PR #6 合并入主干~~（已完成，合并提交 `d30b3c4`）；后续由负责人与复核人按证据记录签字（含上述实测测试数回填）；在此之前所有接口保持 TODO，FR-C01 `未执行`，FR-C02、FR-A08 `阻塞`。

证据入口：[交付任务表](Api/delivery-plan.csv) · [需求追踪](Api/requirements-traceability.csv) · [API TODO 登记表](Api/api-todo.csv) · [基线附录 C](CampusQA-RAG-企业级软件开发基线-v1.0.md) · [第四册](../archive/main-baseline/Markdown/04%20前后端接口契约.md) · [第五册](../archive/main-baseline/Markdown/05%20数据库设计与数据字典.md)

## 2026-12-28 现状刷新（main `a84011c`）
> 仅刷新现状与证据索引；G1-C 仍为**进行中**，FR-C01/C02 与接口状态不变。
- 主干后续已合入：模型端口与向量空间（PR #62 `d434d70`、PR #64 `26e2d7b`）、CD 运维手册/部署器（PR #63 `4643510`）、演示修复/轻量云组件（PR #65 `e5c8f69`）、API-010 台账收口（PR #66 `a84011c`）、冷启动/退出本机凭证修复（PR #68 `14b55e2`）。
- 本任务交付（数据库迁移、初始化账号、资源隔离）的当前主干状态：迁移链已扩展至 `0013_embedding_space_switch` 单 head（应用 `campusqa_app`/迁移 `campusqa_migrate` 角色分离）；演示种子含 `--demo` 账号选择与单测；跨账号/资源隔离已有实验不污染（`test_g4ux_experiment_isolation_postgres.py`）、向量空间切换（`test_vector_space_switch_postgres.py`）及治理/收藏/纠错相关真实 PG 回归随主干合入。
- 仍未关闭：正式 U02 端到端人工验收、真实授权备用模型资源、G1 阶段门禁、以及负责人与复核人按 8.4 对本任务的签收。本轮不将 G1-C 改为已完成或待复核，也不解除任何接口 TODO。
