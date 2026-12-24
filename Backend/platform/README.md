# CampusQA 数据库基础

`campusqa-platform` 是用户端和管理端共用的 **Python 3.13+** 包，提供认证存储、Argon2id 密码散列、生产配置校验、测试库护栏、迁移与种子能力。安装 `migrations` 额外依赖可运行 Alembic。部署先启动数据库，再执行迁移和种子初始化，最后用统一运行账号 `campusqa_app` 接入两个 API。

## 本地 PostgreSQL 16

从 `Backend/platform` 目录执行命令。以 `deploy/.env.example` 为模板在 `deploy/.env` 中配置三个不同的数据库口令，可选设定 `CAMPUSQA_DB_PORT`。数据库容器会在初始化数据卷前校验口令是否齐备且互不相同。默认地址为 `127.0.0.1:5432`，数据库为 `campusqa`，数据保存在 Compose 的 `pgdata` 命名卷。

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d --wait
```

首次启动时，[初始化脚本](deploy/bootstrap.sql)为 `campusqa` 安装 `vector` 和 `pg_trgm`、配置 `Asia/Shanghai` 并分配数据库权限。容器用运行账号登录验证 PostgreSQL 主版本、连接时区和两个扩展所在的 `public` 模式。镜像固定为 `0.8.2-pg16-bookworm` 的多架构索引摘要。[Docker Hub](https://hub.docker.com/v2/repositories/pgvector/pgvector/tags/0.8.2-pg16-bookworm)

| PostgreSQL 账号 | 口令环境变量 | 用途 |
| --- | --- | --- |
| `campusqa_bootstrap` | `CAMPUSQA_DB_BOOTSTRAP_PASSWORD` | 初建角色、扩展及授权 |
| `campusqa_migrate` | `CAMPUSQA_DB_MIGRATION_PASSWORD` | 所有业务表的迁移、初始化和受控维护 |
| `campusqa_app` | `CAMPUSQA_DB_RUNTIME_PASSWORD` | 统一运行账号：读取认证与字典数据、写入登录态/节流/资料、撤销会话、追加审计（仅 `INSERT`）、读取/新增/更新模型路由 |

`campusqa_app` 是唯一应用运行账号：不具备 `TRUNCATE` 权限，仅 `feedbacks` 撤票（D-25）与 `favorites` 取消收藏（D-26）开放业务 DELETE 例外、其余表无 `DELETE` 权限，审计记录只允许 `INSERT` 追加；日志与接口均不返回口令、哈希或密钥。新数据卷初始化时读取口令。已有数据库的密码轮换通过数据库管理操作生效，然后同步部署配置及对应连接串。其他 PostgreSQL 16 环境可使用已安装 `pgvector` 和 `pg_trgm` 的服务端，由数据库管理员在空的应用库执行同一个 `psql` 脚本。脚本从 `POSTGRES_PASSWORD`、`CAMPUSQA_DB_MIGRATION_PASSWORD`、`CAMPUSQA_DB_RUNTIME_PASSWORD` 读取口令。

## 执行迁移和种子

在命令所在终端注入以下环境变量。连接串中口令的 URI 特殊字符须编码。启动 API 时分别为两个服务配置 `DATABASE_URL`，均使用 **`campusqa_app`** 的连接串。生成 32 字节随机值并编码为十六进制，将同一个值注入两个服务的 `JWT_SECRET`（生产环境还须满足下方 D-24 弱词/长度校验）。

| 环境变量 | 值或用途 |
| --- | --- |
| `CAMPUSQA_MIGRATION_DATABASE_URL` | `postgresql://campusqa_migrate:<编码后的迁移口令>@127.0.0.1:5432/campusqa` |
| `DATABASE_URL` | `postgresql+asyncpg://campusqa_app:<编码后的运行口令>@127.0.0.1:5432/campusqa`，由两个 API 进程使用 |
| `CAMPUSQA_SEED_DEMO01_PASSWORD` | `demo01` 本科生普通账号的独立口令 |
| `CAMPUSQA_SEED_DEMO02_PASSWORD` | `demo02` 研究生普通账号的独立口令 |
| `CAMPUSQA_SEED_ADMIN_PASSWORD` | `admin` 管理员账号的独立口令 |

```sh
uv run --locked --extra migrations alembic -c ../alembic.ini upgrade head
uv run --locked --extra migrations campusqa-seed
uv run --locked --extra migrations alembic -c ../alembic.ini current
```

种子命令在一个事务中按小写用户名和字典名称补齐记录，并通过 `campusqa_platform.passwords` 为新账号存储带随机盐的 Argon2id 哈希。密码校验与占位哈希等时处理位于同一模块，不把明文口令或哈希写入日志/接口；再次运行时保留已有账号和字典记录的全部字段。部门名称以学校公布的机构设置为准，主题顺序为教务、学工、后勤、图书、就业、其他，查询按 `sort_order, id` 排列。[东莞理工学院机构设置](https://www.dgut.edu.cn/xxgk/jgsz.htm)

## 迁移约定

两个服务共用 [Alembic 配置](../alembic.ini)和版本链 `20261223_a08_routes` → `0001_platform` → `0002_auth_boundaries` → `0003_operation_records` → `0004_chat_core`。从空库升级时依次建立模型路由、认证、分类、节流、审计/幂等记录，以及会话、消息和引用快照核心表。新迁移沿本链追加并明确授权。部署和种子使用 `CAMPUSQA_MIGRATION_DATABASE_URL`。Alembic 也支持旧测试通过 `DATABASE_URL` 提供迁移凭据，或从自定义配置的 `sqlalchemy.url` 读取该凭据；两个环境变量同时设置时优先使用 `CAMPUSQA_MIGRATION_DATABASE_URL`。

未登记登录名的失败计数使用 `login_attempt_buckets` 中最多 65,536 个循环槽位，每个槽位存储登录名摘要和计数状态。滚动窗口最多保存最近五次失败的时刻。升级旧 G1 库时，以旧窗口起点近似回填这些时刻，保留仍有效的锁定。登录重试摘要与登录态存放在同一行。账号停用、角色变更和密码哈希变更都会在同一事务内永久撤销现有登录态。建库、扩展管理、DDL 以及用户和登录态的物理删除由部署角色处理。

## 升级已有 A08 数据库

`alembic current` 显示 `20261223_a08_routes` 时，由数据库管理员在同一 PostgreSQL 16 应用库确认 `vector`、`pg_trgm`、数据库时区 `Asia/Shanghai` 与 `campusqa_app` 角色已就绪，再使用迁移角色（`CAMPUSQA_MIGRATION_DATABASE_URL`，例如 `campusqa_migrate` 或既有专用迁移角色）执行 `upgrade head` 和 `campusqa-seed`。

自 `0001_platform` 起统一运行角色为 **`campusqa_app`**：两个 API 的 `DATABASE_URL` 都使用它，模型路由读取/新增/更新、认证和审计权限都授予它。升级会**撤销旧 `campusqa_runtime` 双轨授权**；旧角色即使仍存在，也不再保留 `model_routes` 表或相关序列的权限，不得继续以旧角色作为运行账号或宣称保留其授权。若旧库只向 `campusqa_runtime` 授权，升级前应先确保 `campusqa_app` 已创建并具备 `CONNECT` 与 `public` 的 `USAGE` 权限，由迁移角色接管原有对象（必要时转交 `alembic_version`、`model_routes` 与更新触发器函数），升级后仅按 `campusqa_app` 验证读写、审计追加与受限删除边界。

## 密码、JWT 与生产启动校验（D-24）

- **密码散列**：`campusqa_platform.passwords` 使用 Argon2id 带随机盐（`hash_password` / `verify_password`），限制并发校验线程与队列，对未知/损坏哈希执行等时占位校验；`security.py` 等 API 侧模块只调用该实现，不另存无散列口令。
- **生产 JWT fail-fast**：`ENVIRONMENT=production` 时，`JWT_SECRET` 为空、UTF-8 编码不足 32 字节，或包含 `dev-only`、`dev_only`、`change-me`、`changeme`、`password`、`secret`、`placeholder` 等占位词（精确清单见 `campusqa_platform.config_rules`），在两个服务的 `Settings` 构造期直接抛 `ValidationError`。非生产环境空值约定不变，但任何非空值仍须为合法 UTF-8 且至少 32 字节；`JWT_SECRET` 不入库、不回显日志。

## 清理过期记录

由部署人员定期使用**迁移角色**执行 [登录态清理](deploy/prune-login-sessions.sql) 和 [幂等键清理](deploy/prune-operation-keys.sql)。先在相应表核对 `expires_at <= statement_timestamp()` 的待清理量，使用 PostgreSQL 的受保护连接配置运行以下命令。每次最多删除 1,000 条已到期记录并返回实际数量。运行角色 `campusqa_app` 只能读取/追加审计记录，不具备物理清理所需 `DELETE`/`TRUNCATE`；清理使用迁移账号独立连接，未过期的撤销记录保留到令牌过期。会话消息与引用快照按一学年（365 天）保留，到期由迁移角色执行 `deploy/prune-chat-messages.sql` 分批物理清理（每批最多 1,000 条，级联成对回复与引用快照、续问指针置 NULL 后清理空会话壳）。审计归档另按学校学年执行。

```sh
psql -X -w --file deploy/prune-login-sessions.sql
psql -X -w --file deploy/prune-operation-keys.sql
```

## 测试库隔离护栏与四套测试库（D-24）

真实数据库测试必须使用隔离 PostgreSQL 16（安装 `pgvector`、`pg_trgm`），并为四套互斥的测试库分别配置迁移/清理连接与运行连接：

| 套件 | 迁移/清理连接（非 `campusqa_app`） | 运行连接（必须 `campusqa_app`） |
| --- | --- | --- |
| user | `A08_USER_DATABASE_URL` | `A08_USER_RUNTIME_DATABASE_URL` |
| ctr | `A08_CTR_DATABASE_URL` | `A08_CTR_RUNTIME_DATABASE_URL` |
| migration | `A08_MIG_DATABASE_URL` | `A08_MIG_RUNTIME_DATABASE_URL` |
| auth | `CAMPUSQA_AUTH_TEST_DATABASE_URL` | `CAMPUSQA_AUTH_TEST_APP_DATABASE_URL` |

护栏由 `campusqa_platform.db` 强制执行，测试/迁移入口不得绕过：

- `CAMPUSQA_REQUIRE_DB_TESTS=1` 时，缺少任一所需测试库配置或集成用例尝试 `skip` 都直接失败；未设置时缺失配置也不得把跳过写成全量通过。
- 执行破坏性 SQL 或 `alembic downgrade` 前验证测试库 URL：库名须匹配 `test_*` 或 `*_test`；主机仅允许本机回环地址，或 `CAMPUSQA_TEST_DB_ALLOWED_HOSTS` 中逐项列明的精确主机/主机端口白名单（禁止通配符 `*`）；不得与生产目标 `DATABASE_URL`/`CAMPUSQA_MIGRATION_DATABASE_URL` 指向同一 host/port/db。
- 四套测试库 DSN 目标两两互斥（不得多套复用同一数据库）；同一套的迁移/清理连接与运行连接必须指向同一测试库、账号不同（迁移/清理账号不得为 `campusqa_app`，运行账号必须为 `campusqa_app`）。
- 建立连接后核对 `current_database()` 与 `current_user`，确认实际连接与已验证目标/角色一致后再执行 SQL。
- 运行角色 `campusqa_app` 无 `TRUNCATE`/`DELETE` 权限（`feedbacks` 本人撤票 DELETE 例外见 D-25、`favorites` 取消收藏 DELETE 与 `invalidated_at` 列级更新例外见 D-26；测试清理仍仅用迁移账号），审计表仅允许 `INSERT`；测试清理使用迁移账号的独立 engine 执行 `TRUNCATE`/删除，不复用运行角色会话。

从各自服务目录执行（最新隔离实测（合并 main 7e48b42..22a6f9c，含 PR #7/PR #8 与 G1-A 复核）见 [G1-C 验收记录](../../docs/G1-C-验收记录.md)：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 12 passed（3 test files），ruff/type-check/build 通过）：

```sh
# user-client
uv run --locked pytest

# ctr-client
uv run --locked pytest

# platform
uv run --locked --extra migrations pytest
```

严格模式可在命令前设置 `CAMPUSQA_REQUIRE_DB_TESTS=1`（PowerShell 用 `$env:CAMPUSQA_REQUIRE_DB_TESTS = "1"`）。管理端迁移回归测试（`tests/test_model_routes_migration.py`）会回退并重建应用表，只允许在上述 migration 套件独立测试库执行，前提是测试库已安装扩展并准备好迁移/运行角色。
