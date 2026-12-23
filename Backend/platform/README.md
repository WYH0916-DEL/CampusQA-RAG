# CampusQA 数据库基础

`campusqa-platform` 是用户端和管理端共用的 Python 3.12+ 包。安装 `migrations` 额外依赖可运行 Alembic。部署先启动数据库，再执行迁移和种子初始化，最后用应用账号接入两个 API。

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
| `campusqa_app` | `CAMPUSQA_DB_RUNTIME_PASSWORD` | 读认证与字典数据、写入登录态、撤销会话、更新登录失败计数、节流记录和资料，可读、新增及更新模型路由 |

新数据卷初始化时读取口令。已有数据库的密码轮换通过数据库管理操作生效，然后同步部署配置及对应连接串。其他 PostgreSQL 16 环境可使用已安装 `pgvector` 和 `pg_trgm` 的服务端，由数据库管理员在空的应用库执行同一个 `psql` 脚本。脚本从 `POSTGRES_PASSWORD`、`CAMPUSQA_DB_MIGRATION_PASSWORD`、`CAMPUSQA_DB_RUNTIME_PASSWORD` 读取口令。

## 执行迁移和种子

在命令所在终端注入以下环境变量。连接串中口令的 URI 特殊字符须编码。启动 API 时分别为两个服务配置 `DATABASE_URL`，使用 `campusqa_app` 的连接串。生成 32 字节随机值并编码为十六进制，将同一个值注入两个服务的 `JWT_SECRET`。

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

种子命令在一个事务中按小写用户名和字典名称补齐记录，并为新账号存储带盐的 Argon2id 哈希。再次运行时保留已有账号和字典记录的全部字段。部门名称以学校公布的机构设置为准，主题顺序为教务、学工、后勤、图书、就业、其他，查询按 `sort_order, id` 排列。[东莞理工学院机构设置](https://www.dgut.edu.cn/xxgk/jgsz.htm)

## 迁移约定

两个服务共用 [Alembic 配置](../alembic.ini)和版本链 `20261223_a08_routes` → `0001_platform` → `0002_auth_boundaries` → `0003_operation_records`。从空库升级时依次建立模型路由、认证、分类、节流、审计和幂等记录。新迁移沿本链追加并明确授权。部署和种子使用 `CAMPUSQA_MIGRATION_DATABASE_URL`。Alembic 也支持旧测试通过 `DATABASE_URL` 提供迁移凭据，或从自定义配置的 `sqlalchemy.url` 读取该凭据。两个环境变量同时设置时优先使用 `CAMPUSQA_MIGRATION_DATABASE_URL`。

未登记登录名的失败计数使用 `login_attempt_buckets` 中最多 65,536 个循环槽位，每个槽位存储登录名摘要和计数状态。滚动窗口最多保存最近五次失败的时刻。升级旧 G1 库时，以旧窗口起点近似回填这些时刻，保留仍有效的锁定。登录重试摘要与登录态存放在同一行。账号停用、角色变更和密码哈希变更都会在同一事务内永久撤销现有登录态。建库、扩展管理、DDL 以及用户和登录态的物理删除由部署角色处理。

## 清理过期记录

由部署人员定期使用迁移角色执行 [登录态清理](deploy/prune-login-sessions.sql) 和 [幂等键清理](deploy/prune-operation-keys.sql)。先在相应表核对 `expires_at <= statement_timestamp()` 的待清理量，使用 PostgreSQL 的受保护连接配置运行以下命令。每次最多删除 1,000 条已到期记录并返回实际数量。运行角色可读取、追加审计记录；只向其授予幂等状态和结果所需的写入权限。未过期的撤销记录保留到令牌过期。审计归档另按学校学年执行。

```sh
psql -X -w --file deploy/prune-login-sessions.sql
psql -X -w --file deploy/prune-operation-keys.sql
```

## 升级已有 A08 数据库

`alembic current` 显示 `20261223_a08_routes` 时，由数据库管理员在同一 PostgreSQL 16 应用库将 `vector` 和 `pg_trgm` 安装到 `public`，设定数据库时区 `Asia/Shanghai`，并确保 `campusqa_app` 已创建且有数据库 `CONNECT` 和 `public` 的 `USAGE` 权限。`CAMPUSQA_MIGRATION_DATABASE_URL` 可使用原有专用迁移角色。要改用 `campusqa_migrate`，先为它授予数据库 `CONNECT` 和 `public` 的 `USAGE, CREATE` 权限，并将 `public.alembic_version`、`public.model_routes` 与 `public.model_routes_set_updated_at()` 转交给它。

完成准备后执行相同的 `upgrade head` 和 `campusqa-seed`。既有路由数据和 `campusqa_runtime` 或自定义 A08 运行角色的授权会被保留。`campusqa_app` 获得模型路由的 `SELECT`、`INSERT`、`UPDATE` 权限，用于两端读取、添加、更新和连通性检测。回退到 A08 时，仍可通过这些角色访问保留的模型路由。

管理端的迁移回归测试会回退和重建所有应用表。将 `A08_MIG_DATABASE_URL` 与 `A08_MIG_RUNTIME_DATABASE_URL` 分别设为同一个独占测试库的迁移和运行角色连接串，再从管理端目录执行 `uv run --locked pytest tests/test_model_routes_migration.py`。测试库需先按相同方式安装扩展和准备角色。
