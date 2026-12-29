# 工程护栏脚本说明（`scripts/`）

本目录存放不依赖第三方包的工程入口与隔离工具（均可用系统 Python 3.12+ 直接运行），配套纯单测位于 `scripts/tests/`（不进入任何后端服务的默认 pytest 收集目录）。

## 1. `dev.py`：统一跨平台工程入口

所有外部命令以 list argv 执行（`shell=False`，不拼 shell 字符串），退出码原样透传。后端 `uv` 子进程统一使用 `uv run --locked --python 3.13`（platform 测试用 `--extra migrations`），自动移除 `UV_DEFAULT_INDEX` 并注入 `PYTHONIOENCODING=utf-8`。

```bash
# 只读体检（分支、Python、uv、Node24 版本、pnpm.mjs、Docker daemon、node_modules 是否 junction、worktree 列表）
# 绝不读取或输出 .env
python scripts/dev.py doctor

# 后端三处 ruff check / 前端 vue-tsc --build / ruff + oxlint + eslint
python scripts/dev.py ruff
python scripts/dev.py typecheck
python scripts/dev.py lint

# 无库回归：剥除 8 个测试 DSN、REQUIRE_DB_TESTS 与生产 DATABASE_URL 后全量跑 ctr/user
python scripts/dev.py test-offline
# 如需显式追加 pytest 参数，必须放在 -- 之后（默认不加任何路径或 -k 过滤）
python scripts/dev.py test-offline -- -k test_something

# 严格真库回归：自动拉起一次性 PG 沙箱，依次全量跑 ctr/user/platform，要求 0 skipped，结束自动销毁
python scripts/dev.py test-pg

# 文档与契约门禁（只读 --check + check_docs_consistency.py）
python scripts/dev.py docs-check
```

环境覆盖变量：

- `CAMPUSQA_NODE24_DIR`：显式指定 Node 24 安装目录。未设置时按「本机 `NVM_SYMLINK`/`NVM_HOME`/`D:\nvm\v24.22.3` 中已存在的 `node` 安装目录 → `PATH` 上 `node` 所在目录」自动发现；前端子进程 PATH 最前会放该目录，且校验 `node --version` 主版本必须为 24，否则中文报错并提示通过 `CAMPUSQA_NODE24_DIR` 指定 Node 24。
- `CAMPUSQA_PNPM_MJS`：显式指定 `pnpm.mjs` 路径。未设置时自动扫描当前用户 corepack 缓存（`%LOCALAPPDATA%/node/corepack/v1/pnpm/*/bin/pnpm.mjs`、`~/.cache/node/corepack/...` 等）并选最新版本，不绑定特定用户名或固定小版本目录。

注意：`typecheck` 与前端 `lint` 要求当前 worktree 的 `Frontend/node_modules` 已安装。缺依赖时只给提示并返回非零，绝不自动改锁文件；请用独立离线安装（见下节），不要把 `node_modules` 链接到主仓库。

## 2. `worktree_tool.py`：安全 worktree 与依赖隔离

### 创建

```bash
# 默认 --base origin/main（先 git fetch origin），默认 --deps standalone：
# 用 Node24 执行 pnpm install --frozen-lockfile --prefer-offline，生成独立真实 node_modules
python scripts/worktree_tool.py create --name my-task --branch feat/my-task

# 其它可选依赖模式：--deps standalone | junction | none
# 仅显式传 junction 才会用 cmd /c mklink /J 建链接并断言 os.path.isjunction
python scripts/worktree_tool.py create --name my-task-j --branch feat/my-task-j --deps junction

# 默认在系统临时目录下建 <目录名>；如需自定义父目录，追加 --temp-root <临时目录路径>
```

安全设计：**绝不默认建 junction**。独立安装即使耗时稍长，也不会在删除 worktree 时顺链伤害主仓库 `Frontend/node_modules`。创建过程绝不修改锁文件。

### 删除（安全红线必读）

```bash
# 安全删除：只要 worktree 内存在任何 junction / symlink 就拒绝删除并列出目标路径
python scripts/worktree_tool.py remove "<worktree父目录>/my-task"

# 仅当唯一链接恰好是 <worktree>/Frontend/node_modules 这个 junction 时，显式允许先摘除再删
python scripts/worktree_tool.py remove "<worktree父目录>/my-task-j" --prune-junction
```

`remove` 的硬性约束：

1. **默认拒绝带链接删除**：发现任何 junction 或 symlink（含子目录深处）立即报错退出非零，绝不调用 `git worktree remove` 或 `shutil.rmtree`。
2. **扫描显式剪枝**：Windows 上 `os.walk(followlinks=False)` 仍会进入 junction，工具会手动从遍历队列移除链接目录，绝不进入链接目标扫描。
3. **`--prune-junction` 先整体预检**：只要存在一个不在白名单的链接（例如 `.venv` 里有符号链接，或另一个目录链接），整批拒绝、一个都不提前摘。通过预检后只用 `os.rmdir(link)` 摘除 `Frontend/node_modules` junction，核实 `not os.path.lexists(link)` 且原目标目录仍完好存在，复检全树零链接后才继续。
4. **绝不强删目录**：工具代码不使用 `shutil.rmtree`、不对目录链接用 `os.unlink`、不执行 `rm -rf`。调用 `git worktree remove <路径>` 被拒时，只有错误原因是普通未跟踪/已修改缓存文件（`untracked`/`modified`）才在再次确认零链接后用 `git worktree remove --force <路径>`；其它原因直接报错保留现场。
5. **路径红线断言**：目标必须严格位于系统临时目录（或 `--temp-root` 指定临时目录）之下；不等于主仓库根、不在主仓库根父级、不与其它已登记 worktree 相同或互相包含（逐一比对 `git worktree list --porcelain -z` 结果）。脚本也不会删除任何本地或远端 git 分支。

## 3. `pg_sandbox.py`：一次性隔离 PG 测试沙箱

纯标准库实现，系统 Python 3.12 可直接运行（容器与库管理用 `docker` + 容器内 `psql`，迁移用 `Backend/platform` 的 `uv run --locked --python 3.13 --extra migrations python -m alembic`）。

### 作为上下文管理器使用

```python
from scripts.pg_sandbox import (
    PgSandbox,
)  # 或将 scripts 目录加入 sys.path 后 from pg_sandbox import PgSandbox

with PgSandbox() as sandbox:
    # sandbox.dsns 为 8 个 DSN 字典；sandbox 本身也是 Mapping，可直接 sandbox["A08_CTR_DATABASE_URL"]
    run_my_checks(sandbox.dsns)
# 离开上下文（含抛异常）必按精确容器 ID docker rm -f -v 清理，并断言容器已不存在
```

### CLI 自检与运行任意命令

```bash
# 全链路自检：拉容器 -> 建 4 个互斥 test_* 库 -> 迁移到当前单 head -> 校准序列 ->
# 校验 alembic_version、库名互异、运行角色 current_user、Asia/Shanghai、扩展、
# migrate 无 TEMP 权限但可建普通表、_seq_probe 显式 id=1/41 后序列校准 nextval=42 不撞 PK -> 销毁并核实无容器
python scripts/pg_sandbox.py self-check

# 拉起沙箱，在子进程 env 注入 8 个 DSN + CAMPUSQA_REQUIRE_DB_TESTS=1，
# 剥除 UV_DEFAULT_INDEX、DATABASE_URL、CAMPUSQA_MIGRATION_DATABASE_URL 后执行 -- 后命令
# 子进程继承当前工作目录与标准输入输出，退出码原样透传；默认退出前强制销毁容器
python scripts/pg_sandbox.py run -- uv run --locked --python 3.13 pytest

# 例如在管理端目录跑全量真库测试（调用方无需自己写 env -u UV_DEFAULT_INDEX）
cd Backend/ctr-client
python ../../scripts/pg_sandbox.py run -- uv run --locked --python 3.13 pytest

# --keep 保留容器供临时排查（启动失败仍会清理）；终端打印手动 docker rm -f -v 命令
python scripts/pg_sandbox.py run --keep -- uv run --locked --python 3.13 pytest
```

安全与脱敏规则：

- 镜像固定 `pgvector/pgvector:0.8.2-pg16-bookworm`，`-p 127.0.0.1::5432` 动态分配回环端口；三个口令用 `secrets.token_hex(24)` 生成且互不相同，通过官方 `database-entrypoint.sh` + `bootstrap.sql` 初始化。
- 库名形如 `test_<8hex>_ctr`、`test_<8hex>_mig`、`test_<8hex>_usr`、`test_<8hex>_auth`，四套互斥；迁移/清理 DSN 用户为 `campusqa_migrate`，运行 DSN 用户为 `campusqa_app`（符合 D-24）。
- **终端与异常绝不打印真实口令或含真口令 DSN**：错误文本、子进程异常和失败日志统一经过脱敏函数把口令替换为 `***`；对外只打印口令为 `***` 的占位 DSN。
- 清理只按自己创建容器的精确 ID（`docker rm -f -v <cid>`）与自身唯一 label UUID 核对，绝不按模糊名称匹配删除其它容器。
- 沙箱子进程环境只改传入子进程的 env 字典副本，父进程 shell 环境零残留。

## 4. 运行本目录纯单元测试

本目录另有 `g5a_eval_core.py`（纯标准库 G5-A 离线 A～F 指标、盲测技术锁、双人盲评 κ/Wilson 与 Markdown 报告工具，对应跑批器在 `Backend/ctr-client/app/modules/experiments/offline_eval.py`），直接用系统 Python 3.12 即可运行 `python scripts/g5a_eval_core.py --help`，用法见 [G5-A 离线评测工具使用说明](../docs/G5-A-离线评测工具使用说明.md)。

`scripts/tests/` 只放无 Docker 依赖的纯单测（junction 测试全部在 pytest `tmp_path` 内闭环），运行快且 0 skip；放在根 `scripts/tests` 是为了不被三个后端服务各自的默认 `testpaths` 收集。用 platform 的 uv 环境执行（也可直接用系统 Python 3.12 的 pytest 执行 `python -m pytest scripts/tests -q`）：

```bash
cd Backend/platform
env -u UV_DEFAULT_INDEX uv run --locked --python 3.13 pytest ../../scripts/tests
```

## 5. `corpus_preflight.py`：候选语料预检分桶清单生成器

纯标准库离线脚本（系统 Python 3.12 直接可跑），读取 `dgut-official`、`batch2-DGLZR`（#123）、`batch2-incc-11`（#126）与第三批 `batch3-agent`（102 份，含 HTML 正文经 Chromium 转 PDF 的图书/就业制度）四份 `catalog.csv`（统一 `utf-8-sig`，兼容 BOM），生成到 `docs/corpus/ingest-plan/`：

- `priority-manifest.csv`：优先直传候选（默认 48 份，精选目标区间 42～50，含已核废止替代新版与图书/就业主题保底代表，厂商数据库软件说明书降权）；含 `repoFilePath`、实际校验后的 `sha256`、`deptName`/`deptMappedFrom`、`topicName`、`docKind`、`policyNo`、`issuedOn`、`sourceUrl`、`sourceUrlWarning`、确认列与 `publishGateBlocker`。
- `form-manifest.csv`：明确空白表单模板（`docKind=form`），仅供下载与全文搜索，不计 ≥30 主指标。
- `deferred-or-excluded.csv`：其余全部候选及 `bucket`/具体 `reason`（废止旧版、扫描件、隐私/人事名单、待 D5 格式转换、过旧、手机号备选、年度时效、2021 年前成文、扩容备选等）。
- `summary.json` 与 `README.md`：由脚本一键重算统计与口径说明，CSV 均为 UTF-8 无 BOM、LF。

```bash
python scripts/corpus_preflight.py            # 默认仓库根目录 docs/corpus/ingest-plan
python scripts/corpus_preflight.py --help     # 不依赖任何第三方包
```

脚本默认绝不伪造 `validTo`、绝不替人勾 `longTermValidConfirmed=true`；人工确认结果请另存 CSV 副本再交给批量 CLI。

## 6. `batch_ingest_corpus.py`：批量上传/元数据补全/发布 CLI

纯标准库 `urllib.request` 实现 JSON 与 multipart/form-data。不加 `--execute` 一律 **dry-run（零 HTTP 请求、零写请求）**；`--base-url` 指向生产 IP `106.55.155.93` 时默认拒绝（包括 dry-run），必须显式 `--allow-production` 才放行。

路由前缀与真实后端一致（读 `main.py` 核实）：
- 管理端文档路由挂载在 `{api_v1_prefix}/admin`：API-032 `POST /api/v1/admin/documents/upload`（202，multipart `files`/`deptId`/`topicId`/`docKind`、非空才发 `issuer`，UUID `Idempotency-Key`）；API-034 `GET /api/v1/admin/documents/{id}`（顶层 `status` 判断 `ready`，`step` 为版本 `stage`）；API-035 `PATCH .../{id}`（`If-Match` 修订号，`validTo`/`validFrom` 放 `policy` 嵌套内，仅在 ready 后调用）；API-037 `POST .../{id}/publish`（`If-Match` + `Idempotency-Key`，body 含必填 `versionNo`、`longTermValidConfirmed`、`scopeVerified`）。
- 登录 `/api/v1/login` 与字典 `/api/v1/kb/departments`、`/api/v1/kb/topics`（API-025/026）挂在**用户端** `user-client`（本机默认 `:8001`）。管理端 `ctr-client`（`:8002`）不挂这两组路由：本机 `--base-url http://127.0.0.1:8002` 会自动把登录/字典请求发到同机 `:8001`；反向代理同源或跨机部署用 `--user-base-url`（或环境变量 `CAMPUSQA_USER_BASE_URL`）显式指定。

常用命令（先在 CSV 副本填好 `longTermValidConfirmed=true` 或 `validTo`）：

```bash
python scripts/batch_ingest_corpus.py \
  --manifest docs/corpus/ingest-plan/priority-manifest.csv \
  --base-url http://127.0.0.1:8002

python scripts/batch_ingest_corpus.py \
  --manifest path/to/priority-manifest.confirmed.csv \
  --base-url http://127.0.0.1:8002 \
  --token "$CAMPUSQA_ADMIN_TOKEN" \
  --scope-verified \
  --concurrency 2 \
  --timeout-seconds 600 \
  --resume-file .qa/corpus-ingest-resume.json \
  --execute
```

- 凭据：支持 `--token`/`CAMPUSQA_ADMIN_TOKEN` 或 `--username` 配 `--password`/`CAMPUSQA_ADMIN_PASSWORD`，绝不打印密码或 Authorization 头；HTTP 错误解析 `code`/`message`/`details` 并脱敏。
- 默认跳过 `longTermValidConfirmed` 与 `validTo` 均未确认的非 form 行（`--only-ready` 为显式同义开关；`--include-unconfirmed` 才会尝试上传并交由服务端发布门禁校验）。`scopeVerified=true` 仅在人工传 `--scope-verified`（或在 CSV 显式填 `scopeVerified=true`）时发送。
- `--resume-file` 记录 `documentId/versionNo/revision/stage/fileSha256`：已上传未 ready 的条目重跑只轮询不再上传；已 `published` 的同 SHA 条目直接跳过；resume 绑定 `baseUrl` 防跨环境串用。单行 409/422 记录字段级错误后继续后续行，最终有失败行时退出码为 1。

## 7. 重排本地对比工具（`benchmark_tools/` 与 `rerank_benchmark_metrics.py`）

- `rerank_benchmark_metrics.py`：纯标准库指标汇总模块（复用 `g5a_eval_core.py` 的最近秩 P50/P95，失败记 `+∞`），直接 `python scripts/rerank_benchmark_metrics.py --runs-dir <目录>` 运行；单测位于 `scripts/tests/test_rerank_benchmark_metrics.py`。
- `benchmark_tools/run_rerank_models_local.py`：模型下载（顶层仅标准库 urllib + zipfile，支持 ModelScope/HF 兜底与 `.part` 断点续传）+ 5 个重排臂各自独立子进程串行运行 + 报告调度。`numpy`/`onnxruntime`/`tokenizers` 全部函数内懒加载，不写入任何 `pyproject.toml` 或 lockfile；单测 `scripts/tests/test_rerank_models_local_helpers.py` 在无第三方包环境下可直接跑。
- 数据集、候选池、完整运行命令与臂定义见 [`docs/rerank-benchmark-inputs/README.md`](../docs/rerank-benchmark-inputs/README.md)。
