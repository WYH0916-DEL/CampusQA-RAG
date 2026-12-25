# 工程化护栏与契约优先演进 ADR

- **状态**：提案 / 部分已实施（ADR-1～ADR-4 的基础工具与类型模块已在 `feat/devguardrails-p1` 实施；ADR-5～ADR-6 为后续二/三期提案，本 PR 不做）
- **适用范围**：CampusQA-RAG 仓库工程效能（DevEx）、测试隔离、worktree 依赖隔离、契约枚举与后续架构演进
- **关联基线**：企业级软件开发基线 v1.1 第 5.8 节（B608～B613）、附录 B.2/B.3、附录 C 的 D-12、D-24（以及权限例外 D-25/D-26）
- **本 PR 边界**：不改 `app` 顶层包名、不迁移 RAG 目录、不新增或修改 Alembic 迁移文件（保持单 head `0011_rag_configs`）、不改任何现有业务接口逻辑、不改三份 CSV 台账与锁文件、不修改既有测试文件、不 push 不建 PR。

## 1. 背景与问题清单

以下问题此前主要靠交接文档与口头提醒约束，靠人记忆容易踩坑，本 ADR 将其中可立即工具化/类型化的部分固化下来，其余给出可分阶段落地的决策记录。

1. **同名 `app` 包冲突**：`Backend/user-client/app` 与 `Backend/ctr-client/app` 顶层包名均为 `app`。同一 Python 解释器进程、pytest 混收或 IDE 静态解析同时接触两端时，`sys.modules['app']` 与 `sys.path` 顺序会导致串包或误解析。`app.rag` 在两端含义还不同：user 侧有 `app/rag/turn/` 查询原语，ctr 侧 `app/rag/` 只有 `indexing.py` 等骨架。
2. **query RAG 原语只在用户端**：查询改写/语义帧、上下文、检索、重排、生成、句级校验等查询侧原语集中在 `Backend/user-client/app/rag/turn/`；`Backend/ctr-client/app/rag/indexing.py` 的解析、切块、向量、索引函数仍抛 `NotImplementedError`。离线评测/实验编排若需复用查询原语，只能跨服务引用私有 `app` 包。`app/rag/turn/embeddings.py` 的 `tokenize_lexical` 注释明确写着“与 ctr-client 的 search_tokens 保持一致，在 user-client 侧独立实现，不跨服务 import 私有模块”，正是同名 `app` 包与边界缺失的直接证据。
3. **junction 删根依赖风险**：为节省磁盘/安装时间，给 worktree 的 `Frontend/node_modules` 建指向主仓库 `node_modules` 的 junction 后，若直接执行 `git worktree remove --force`、资源管理器删除或递归 `rm -rf`，可能顺链删除主仓库真实依赖。实测 Windows Python 3.12 下 `os.walk(..., followlinks=False)` 仍会进入 junction（`isjunction=True` 但 `islink=False`），因此扫描必须显式剪枝，不能只靠 `followlinks=False`。
4. **uv / Node 环境靠口头前缀**：uv 子进程常需剥除 `UV_DEFAULT_INDEX` 避免镜像索引与锁文件冲突；中文路径/输出需要 `PYTHONIOENCODING=utf-8`；本机存在 Node 20 与 Node 24 并存，直接用 `pnpm.mjs` 启动若未把 Node 24 放到 PATH 最前，引擎检查与子进程脚本会读到 Node 20（本次实测 pnpm 即报 `not 20.19.5`）；platform 真库测试还需显式 `--extra migrations`。
5. **序列落后撞 PK**：迁移种子或测试显式指定 `id`（含 `OVERRIDING SYSTEM VALUE`）插入后，PostgreSQL 序列不会自动前进，后续默认 `nextval` 可能撞上已有主键。仓库测试已出现显式 `MAX(id)+偏移 + OVERRIDING SYSTEM VALUE` 的局部补丁（如 `ctr-client/tests/test_stats_trace_postgres.py`），说明需要在测试环境初始化层统一校准序列。
6. **8 个测试 DSN 手配**：D-24 要求 user、ctr、migration、auth 四套测试库两两互斥，每套迁移/清理账号（`campusqa_migrate`，非 `campusqa_app`）与运行账号（`campusqa_app`）配对共 8 个环境变量。手敲 `source /tmp/xx_pw.env`、手建库、漏配 `vector`/`pg_trgm` 扩展或 `Asia/Shanghai` 时区、清理时误删别人容器都很常见。此外官方 `bootstrap.sql` 会 `REVOKE ALL ON DATABASE ... FROM PUBLIC` 并只授予 `CONNECT`，因此 `campusqa_migrate` **没有 TEMP 权限**，权限自检绝不能用 `TEMP TABLE`。
7. **CSV / 前端枚举漂移**：后端注册表与 CSV 有生成器和一致性脚本约束，但前端实验页此前手写枚举：`GROUP_OPTIONS` 使用“C 混合检索 / D 开启重排 / E 无 FAQ 主链路”，与基线 5.8 六臂定义不符；`STATUS_LABELS` 用 `draft/completed` 充当正式状态（基线 B.3 实为 `queued/running/succeeded/partial_failed/failed/cancelled`）；`normalizeExperiment` 对未知状态静默强转为 `'draft'`。
8. **D-12 重排语义容易混淆**：配置 `rerankEnabled=false` 是主动关闭，按融合 TopK 严格校验，证据不足可正常 `clarify/refused`；而 `rerankEnabled=true` 但重排服务超时/报错且无独立可靠佐证时，属于**技术依赖故障**：开流前 HTTP 503 `UNAVAILABLE`、开流后 SSE `error`（码 `UNAVAILABLE`），不进覆盖率分母 N、不自动生成知识缺口、写降级 trace 与告警。实验臂 D（不重排）、E（融合+重排）与降级/故障口径必须在展示与评测归因中区分，不能把技术 `error` 当业务拒答，也不能把降级结果当满血重排指标。
9. **FAQ 表与真实 BGE 未接入却易被当成已完成**：`faqs` 表、标准问与检索参数已落库，但查询嵌入当前存在确定性哈希替身 `LocalHashEmbedding`（`model_id='local-hash-v1'`，非 BGE-M3），`BgeM3Embedding` 未配置推理地址时明确抛 `EmbeddingUnavailableError`，默认重排端口报告 `bge-reranker-v2-m3` 未配置不可用，`ctr` 侧文档索引骨架仍抛 `NotImplementedError`。基线同时规定正式 RAG 评测主路径默认不走 FAQ 捷径。若只看表存在、页面可点或替身测试通过，就把指标记成真实 BGE-M3 / bge-reranker-v2-m3 成绩，会造成验收虚报。

## 2. 决策总览

| 编号 | 决策主题 | 本 PR 状态 | 后续动作 |
|---|---|---|---|
| ADR-1 | 工具链密封入口 `scripts/dev.py` | 已实施 | 队友逐步从口头前缀迁移到统一子命令 |
| ADR-2 | worktree 依赖默认独立离线安装、禁默认 junction | 已实施（工具） | 评审与 CI 推荐统一使用 `worktree_tool.py` |
| ADR-3 | 自动一次性 PG 测试沙箱替代手工 DSN 环境 | 已实施 | 作为本地真库回归与评测预检标准入口 |
| ADR-4 | 前端契约枚举 TS 类型穷尽约束 | 已实施基础模块与实验页展示接入 | A13 接口实现后对齐生成类型与 `kind`/`status` 字段名 |
| ADR-5 | 统一 Python 包名 `campusqa_user`/`campusqa_ctr` + `campusqa_shared.rag` + import-linter | 未实施（二期提案） | 并行 PR 收敛后的安静窗口分步迁移 |
| ADR-6 | UoW/幂等/乐观锁、OpenAPI 契约优先、`adapterKind`、Branch Protection/CODEOWNERS/CI | 未实施（二/三期提案） | 先补 CI workflow，再由人工在 GitHub Settings 开启门禁 |

## ADR-1 工具链密封入口 `scripts/dev.py`（本 PR 已实施）

- **背景**：ruff、typecheck、lint、无库/真库 pytest、文档检查分散在三个后端目录与前端目录，环境前缀（剥 `UV_DEFAULT_INDEX`、Node 24 PATH、`PYTHONIOENCODING=utf-8`）靠口头传递；`shell=True` 或字符串拼接命令在中文路径和 Git Bash 下易出现引号/路径转换错误。
- **决策**：新建纯标准库 `scripts/dev.py`，兼容系统 Python 3.12+，提供 `doctor`、`ruff`、`typecheck`、`lint`、`test-offline`、`test-pg`、`docs-check` 子命令：
  - 所有子进程用 list argv 调 `subprocess.run`（`shell=False`），退出码原样透传；`test-pg` 直接 import `PgSandbox` 类，不拼 shell 字符串。
  - `NODE24_DIR`/`PNPM_MJS` 默认按当前运行环境自动发现（Node 优先本机 nvm 已存在目录再 `PATH` 上 `node` 目录，pnpm 优先当前用户 corepack 缓存最新版本，均可分别由 `CAMPUSQA_NODE24_DIR`、`CAMPUSQA_PNPM_MJS` 显式覆盖）；前端子进程 PATH 最前放 Node24 目录并强制校验 `node --version` 主版本为 24。
  - 后端 uv 统一 `uv run --locked --python 3.13`（platform 测试加 `--extra migrations`），env 剥除 `UV_DEFAULT_INDEX` 并设 `PYTHONIOENCODING=utf-8`。
  - `test-offline` 剥除全部 8 个 DSN、`CAMPUSQA_REQUIRE_DB_TESTS`、`DATABASE_URL`、`CAMPUSQA_MIGRATION_DATABASE_URL`，默认全量跑 ctr/user pytest（仅接受 `--` 后显式追加参数），打印解析出的 passed/skipped/failed 摘要。
  - `test-pg` 注入沙箱 8 DSN 与 `CAMPUSQA_REQUIRE_DB_TESTS=1`，剥除生产 URL 与 `UV_DEFAULT_INDEX`，依次全量跑 ctr、user、platform，要求 0 skipped 且失败/错误为 0，结束后自动销毁沙箱。
  - `lint` 前端 oxlint 通过 `node node_modules/oxlint/bin/oxlint .` 调用（与 `./node_modules/.bin/oxlint .` 同一 CLI 入口），避免 Windows 下无扩展名 shell shim / `.cmd` 在 `shell=False` 下的执行差异；eslint 走 `node node_modules/eslint/bin/eslint.js .`。
- **备选方案与未选原因**：
  - PowerShell / Bash 双脚本：两套语法漂移快，Windows 与 CI Linux 行为不一致，且管道/退出码易被吞。
  - `package.json` scripts / `Makefile` 做总入口：后端三服务不在一个 Node workspace 内，Makefile 在 Windows 原生环境不自带，仍需 Python 封装跨平台细节。
  - 引入 `nox` / `tox`：会新增依赖与锁文件变更，违背本 PR 零依赖变更约束。
- **后果/成本**：统一入口默认路径按环境自动发现（Node 24 强校验失败时需用 `CAMPUSQA_NODE24_DIR` 显式指向 Node 24，pnpm 未用 corepack 或自定义安装时需用 `CAMPUSQA_PNPM_MJS` 显式指定）；测试在跑完单套后汇总输出（子进程输出不丢，实时性通过结束后立即回显保证，失败详情完整可见）。
- **回滚方式**：纯新增文件，删除 `scripts/dev.py`（及后续 `scripts/README.md` 对应段落）即可，不影响任何业务代码与既有脚本。

## ADR-2 worktree 依赖默认独立离线安装、禁默认 junction（本 PR 工具已实施）

- **背景**：junction 指向根 `Frontend/node_modules` 虽省磁盘，但删除 worktree 的工具或手工命令一旦顺链操作，会毁掉主仓库依赖，且多个 worktree 共用同一份 `node_modules` 会互相覆盖版本或构建缓存。
- **决策**：新建纯标准库 `scripts/worktree_tool.py`：
  - `create` 默认 `--deps standalone`：先 `git fetch origin`，创建 worktree 后用 Node24 执行 `node <pnpm.mjs> install --frozen-lockfile --prefer-offline` 生成独立真实目录，校验非 junction/symlink，不改锁文件。只有显式 `--deps junction` 才用 `subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True)` 建 junction 并断言 `os.path.isjunction`。
  - `remove` 先用 `os.walk(followlinks=False)` 扫描并**手动从 `dirnames` 剪枝所有 junction/symlink**（防止 Windows 下进入 junction 甚至循环链接），默认发现任何链接即拒绝删除，列出路径、`kind` 与 `os.path.realpath` 目标，绝不调用 `git worktree remove` 或 `shutil.rmtree`。
  - `--prune-junction` 先对全部链接做预检：只允许唯一目标恰好为 `<worktree>/Frontend/node_modules` 的 junction（其它任何链接一律整体拒绝、一个都不提前摘）。摘除只用 `os.rmdir(link)`，随后断言 `not os.path.lexists(link)` 且原目标目录仍完好存在，复检全树零链接。
  - 删除前路径红线：必须严格位于 `tempfile.gettempdir()` 或显式 `--temp-root` 之下，且真实路径也在该临时根之下；不等于主仓库根、不为主仓库根父目录、不与任何其它已登记 worktree 路径相同或互相包含（从 `git worktree list --porcelain -z` 解析逐一比对）。
  - 链接复检通过后调 `git worktree remove <路径>`；仅当失败原因含 `untracked`/`modified`（普通未跟踪/缓存文件如 `.venv`）时，打印原因并再次确认零链接后用 `git worktree remove --force <路径>`；其它拒绝原因直接报错停止。代码中没有任何 `shutil.rmtree` / `os.unlink` / `rm -rf` 目录删除逻辑。
- **备选方案与未选原因**：
  - 默认全仓 junction + 强删前统一摘除：把高风险操作变成默认路径，一旦有人绕过工具直接 `git worktree remove --force` 仍然危险。
  - 使用 `os.unlink` 删 junction：Windows 上对目录 junction 语义不当（历史上会报错或误删目标内容），`os.rmdir` 才是移除目录 reparse point 本身而不删目标内容的安全系统调用。
  - 仅检查 `os.path.islink` 不检查 `isjunction`：Windows junction 的 `islink` 为 False，会漏检，明确不采用。
- **后果/成本**：每个独立依赖 worktree 占用自己的 `node_modules` 目录空间（pnpm store 硬链接已大幅降低真实磁盘占用，实测离线安装约 20 余秒）；带非 `Frontend/node_modules` 链接（如 `.venv` 内符号链接）的 worktree 需要人工先清理链接再删。
- **回滚方式**：删除 `scripts/worktree_tool.py` 即恢复原手工流程；工具自身不修改 git 配置，已创建的独立 worktree 仍是标准 git worktree。

## ADR-3 自动一次性 PG 测试沙箱替代手工 DSN 环境（本 PR 已实施）

- **背景**：D-24 的 4 库 × 2 角色隔离要求正确性高，但手工准备容器、建库、跑迁移、处理序列落后与清理容器步骤多，AI 与人都容易漏项或打印口令。
- **决策**：新建纯标准库 `scripts/pg_sandbox.py`（不直接 import `asyncpg`，系统 Python 3.12 即可运行），提供 `PgSandbox` 上下文管理器与 CLI `self-check` / `run [--keep] -- <命令...>`：
  - 容器镜像固定 `pgvector/pgvector:0.8.2-pg16-bookworm`，名称 `campusqa-sbx-<8位hex>`，标签 `campusqa.sandbox=<uuid>`，`-p 127.0.0.1::5432` 动态分配本机回环端口，`docker port <cid> 5432/tcp` 解析端口。
  - 三个口令用 `secrets.token_hex(24)` 生成且互不相同；挂载官方 `database-entrypoint.sh` 与 `bootstrap.sql`，`--entrypoint sh` 执行 `/usr/local/bin/campusqa-entrypoint.sh postgres`，使用 `scram-sha-256`。
  - 4 库名均为 `test_<8位hex>_{ctr,mig,usr,auth}` 且两两不同，首库由 `POSTGRES_DB` 创建；额外 3 库通过 `docker exec ... psql -h 127.0.0.1 -U campusqa_bootstrap -d postgres -v ON_ERROR_STOP=1 -c "<SQL>"`（不用 heredoc、不依赖 `-i` stdin）逐条执行建库与授权/时区/扩展 SQL；`GRANT ... ON SCHEMA public` 在目标库 `-d <db>` 连接内执行。所有库统一 `psql` 参数加 `-X -q -w` 与 `-h 127.0.0.1`（强制 TCP + scram 认证，同时 `-q` 避免 `INSERT ... RETURNING` 混出 `INSERT 0 1` 标签）。
  - 就绪轮询用容器内 TCP psql 查询两个业务角色是否存在（超时 90 秒），容器提前退出立即失败；失败先打印经口令脱敏的最近 50 行日志，再清理容器后退出。
  - 4 库分别用 `campusqa_migrate` DSN 经 `Backend/platform` 的 `uv run --locked --python 3.13 --project <platform> --extra migrations python -m alembic -c <Backend/alembic.ini> upgrade head`（cwd=`Backend`，env 只设 `CAMPUSQA_MIGRATION_DATABASE_URL` 并剥除 `DATABASE_URL` 与其它 DSN）迁移到 head。
  - 迁移后对 `public` 下所有 `is_identity='YES'` 或默认值为 `nextval(...)` 的列逐表执行一条 `SELECT setval(pg_get_serial_sequence(...), CASE WHEN COALESCE(MAX(col),0)<=0 THEN 1 ELSE MAX(col) END, COALESCE(MAX(col),0)>0) FROM ...`：空表 `setval(seq, 1, false)` 下次从 1 开始，非空表设为 `MAX(id)` 且 `is_called=true`，下次 `nextval` 为 `MAX(id)+1`。
  - 安全脱敏是硬约束：口令只放子进程内存 env 与 `docker exec -e PGPASSWORD=...` 参数中；`_invoke` 捕获非零退出与异常时**不使用 `check=True` 抛原始 `CalledProcessError`**（其消息含完整 argv），而是抛自定义 `PgSandboxError`（`from None`），并把文本中所有口令及其 URL 编码形式替换为 `***`（长的优先，忽略空串）；终端摘要只打库名、版本、端口、容器 ID 前 12 位和口令为 `***` 的占位 DSN。
  - 销毁只按自己记录的精确容器 ID 执行 `docker rm -f -v <cid>`，随后断言 `docker container inspect <cid>` 非零且按本沙箱唯一 UUID label 查询无残留；`close()` 幂等，`__exit__` 与 `start()` 失败路径都会调用清理。
  - `self-check` 校验 4 库 `alembic_version` 等于动态读取的当前单 head、4 库名互不相同、`campusqa_migrate` 无 TEMP 权限（核对官方 bootstrap 口径）并能建普通表再删、`campusqa_app` 连接后 `current_user` 与库名正确且 `SHOW timezone` 为 `Asia/Shanghai`、4 库 `vector`/`pg_trgm` 齐全；在 `public._seq_probe` 显式插入 `id=1` 与 `id=41` 制造序列落后场景，校准后自增插入返回 `42`（不撞 PK 且大于 max），随后立即 DROP 并断言 `to_regclass` 为 NULL。
- **备选方案与未选原因**：
  - 在 `pg_sandbox.py` 内直接 `import asyncpg`：系统 Python 3.12 未装项目依赖会直接失败；改用 uv 子进程或容器内 psql 可彻底解耦宿主解释器，最终选纯标准库 SQL + `docker exec psql`。
  - Testcontainers-python：新增第三方依赖和锁文件变更，本 PR 禁止；且自建 4 库 D-24 角色/ACL 逻辑仍需自己写。
  - 固定宿主机端口（如 55432）：多沙箱或本机已有 PG 时冲突，动态回环端口无此问题。
- **后果/成本**：每次冷启动约 40～55 秒（含初始化 4 库与 4 次 Alembic 全链迁移）；`--keep` 保留容器时终端给出手动 `docker rm -f -v <cid>` 命令，责任交给显式使用者；默认路径强制清理。
- **回滚方式**：删除 `scripts/pg_sandbox.py` 并把 `scripts/dev.py` 的 `test-pg` 子命令移除或指回原手动 DSN 方式即可；沙箱容器均为独立临时容器，回滚代码不影响业务数据库。

## ADR-4 前端契约枚举 TS 类型穷尽约束（本 PR 已实施基础模块）

- **背景**：前端实验页手写 label/status 映射与基线 B.3、5.8 漂移，未知状态被静默改成 `draft` 后显示错误文案，甚至模板硬索引映射得到 `undefined`。
- **决策**：
  - 新建 `Frontend/src/api/contractEnums.ts`，定义 `ExperimentBatchStatus`（6 值）、`ExperimentItemStatus`（5 值）、`ExperimentGroupCode`（A～F）、`OnlineExperimentGroupCode = Exclude<ExperimentGroupCode, 'A'>`、`ExperimentKind`（`'sandbox' | 'offline'`），配套常量数组与全部 `Record<枚举, string>` 穷尽文案映射（TS 编译期强制键不多不少）。
  - 组别标签严格对齐基线 5.8（B608～B613）：A 纯模型直答（仅离线）、B 全文检索基线、C 向量检索基线、D 双路融合不重排、E 双路融合加重排、F 完整安全链路（融合重排+句级校验）。
  - `safeExperimentStatusLabel` 对已知批次状态返回穷尽 label，未知非空字符串返回原文、空白返回 `'未知状态'`，绝不返回 `undefined`；`isExperimentBatchStatus`/`isExperimentKind` 用 `Object.prototype.hasOwnProperty.call` 防原型键误判。
  - 在无开放 PR 修改 `AdminExperimentsView.vue` 的前提下做最小展示层改动：`GROUP_OPTIONS` 改用 `ONLINE_EXPERIMENT_GROUP_CODES` + `EXPERIMENT_GROUP_LABELS`；`STATUS_LABELS`/`STATUS_TONES` 以正式穷尽映射为主、`draft/completed` 明确标为“旧预览”兼容项；`ExperimentRow` 改为 `Omit<Experiment, 'status'> & { status: string; revision?: string }`（不改 `adminFixtures.ts` 的 `Experiment` fixture 类型），`normalizeExperiment` 保留原始 status 字符串、未知状态经 `safeExperimentStatusLabel` 安全显示。API 请求路径与 `mode` 参数名保持不变，代码注释注明 `kind` 与 `status` 契约名以 A13 详细设计为准。
  - 新增 `Frontend/src/api/__tests__/contractEnums.spec.ts` 覆盖长度、唯一性、Record 键集合、在线组不含 A、B～F 臂关键词与安全回退。
- **备选方案与未选原因**：
  - 立即全量接入 `openapi-typescript` 生成类型：后端 API-081～085 尚未实现（受保护 501），OpenAPI 中无实验 DTO，强接会伪造契约；故先用基线冻结枚举模块，待 A13 实现后对齐（纳入 ADR-6）。
  - 修改 `adminFixtures.ts` 的 `Experiment.status` 联合类型：预览 fixture 本身用的是 `completed` 等旧值，改它会波及 preview 分支与并行 PR，本 PR 用 `Omit` 局部扩展 `ExperimentRow` 更小切口。
- **后果/成本**：契约 `queued` 加入可取消展示条件；`draft/completed` 在下拉筛选中标注“旧预览”以区分正式契约状态；后端未实现前真实请求仍走既有 501 提示路径。
- **回滚方式**：回退 `AdminExperimentsView.vue` 的单文件改动并删除 `contractEnums.ts` 与 `contractEnums.spec.ts` 即可；无后端或数据库依赖。

## ADR-5【后续二期提案，本 PR 不做】统一包名 `campusqa_user`/`campusqa_ctr` + `campusqa_shared.rag` + import-linter

- **状态**：后续二期提案，**本 PR 明确不实施**。
- **背景**：
  - 双端顶层包都叫 `app`，用户端 RAG 原语在 `user-client/app/rag/turn`，管理端有独立的 `app/rag/indexing.py` 骨架；离线实验（A13/G5）与管理端诊断要复用查询 RAG 原语时，跨服务 import `app.*` 既不可靠也污染依赖方向。
  - `Backend/shared` 已是 src layout（`Backend/shared/src/campusqa_shared`），而 user/ctr 仍是仓库内平铺 `app/` 加 pytest `pythonpath = ["."]`。
- **决策（目标态）**：
  1. 用户端包改为 `campusqa_user`（src layout：`Backend/user-client/src/campusqa_user`），管理端包改为 `campusqa_ctr`（`Backend/ctr-client/src/campusqa_ctr`）。
  2. 将 query RAG 原语下沉到 `Backend/shared/src/campusqa_shared/rag/`，原 `app/rag/turn`（迁移后为 `campusqa_user/rag/turn`）保留**薄 re-export**（显式 `__all__`，不做 `sys.modules` 别名魔法），待全部调用方迁移后再删除。
  3. 引入 `import-linter` 架构守护测试，契约至少包含：`campusqa_user` 与 `campusqa_ctr` 互不 import；`campusqa_shared` 不反向 import 任一服务包；`campusqa_shared.rag` 不 import FastAPI 路由/HTTP 层模块（通过端口/协议参数注入配置）。
- **为什么不在本期做**：
  - 当前队友并行 PR 与在途分支密集（实验设计、台账证据、治理复核等同时推进），全仓 import 改名与目录移动几乎必然与每个在途 PR 撞车；本任务明确要求与队友并行开发零冲突。
  - src layout 切换要改各自 `pyproject.toml` 的 hatch wheel `packages`、pytest `pythonpath`，`import-linter` 还要新增 dev 依赖并更新 `uv.lock`——均属于本 PR 严格禁区（不改 `pyproject.toml` 依赖声明、不动 `uv.lock`）。
  - `turn` 模块当前部分依赖服务侧配置/模型类型，若不做依赖解耦直接平移，会把 `campusqa_user.app.*` 反向拖进 `campusqa_shared` 造成循环 import；需要先拆接口参数，工作量属于独立重构 PR。
  - 契约生成器 `Backend/scripts/generate_contracts.py` 硬编码了两份 `app/api/registry.py` 路径，`check_docs_consistency.py` 会按该路径逐字比对；包路径变更必须与生成器路径常量和生成文件原子同步，否则 `docs-check` 必红。
- **备选方案与未选原因**：
  - 一次性大爆炸全仓改名 PR：一次解决所有引用，但在并行开发期 review 面巨大、rebase 地狱、与 CSV/文档生成路径/启动命令同时冲突，明确不选。
  - 长期保留两个同名 `app` 仅靠文档约定不串包：无法消除 Python 模块缓存冲突与 IDE 误解析，也不支持跨进程共享 RAG 原语。
  - 用 `sys.modules['app']` 动态别名兼容新旧包名：隐式全局状态会让 pytest 收集顺序决定谁覆盖谁，比显式薄 re-export 文件更难排查，明确不选。
- **建议的低冲突分步迁移步骤**：
  - **第 0 步（冻结窗口与台账通知）**：先由负责人在群内/任务台账约定一个 1～2 天的重构窗口；要求所有在途分支先合并或 rebase 到最新 `origin/main`，窗口内暂停非必要的大面积 `user-client`/`ctr-client` 业务 PR。用只读统计脚本列出全部 `from app` / `import app` 引用点。
  - **第 1 步（只下沉 RAG 纯原语到 `campusqa_shared.rag`，不动 `app` 包名）**：
    - 在 `Backend/shared/src/campusqa_shared/rag/` 新建模块，把 `turn` 内纯逻辑（frame/contracts/context/policy/verify/rerank/generate/retrieve/embeddings/trace_summary）复制/迁移进去，包内引用一律改为相对导入。
    - 把原先对 `app.core.config`、DB session 或服务私有 repository 的耦合抽到参数对象/Protocol 端口，由调用方传入；确保 `campusqa_shared` 不 import `app`。
    - 原 `Backend/user-client/app/rag/turn/*.py` 改为薄 re-export（保留原模块路径与 `__all__`），原测试与 `app` 内部 import **一行都不用改**。若 `ctr` 侧 `search_tokens` 等纯函数也要复用，同样下沉到 `campusqa_shared.rag`（或 `campusqa_shared.text`）后让两端原位置薄 re-export，消除 `tokenize_lexical` 手工对齐注释。
    - 独立 PR 合入并跑通无库 + 沙箱真库全量回归。
  - **第 2 步（小步切换调用方 import）**：按模块分批把 user/ctr 内部 `from app.rag.turn...` 改为 `from campusqa_shared.rag...`（每批 5～10 个文件一个小 PR），每批独立可 revert；业务模块内部的其它 `app.*` import 此步暂不动。
  - **第 3 步（src layout 包名一次性原子切换，安静窗口内单 PR 完成）**：每个服务内部一个 PR 完成 `app/` -> `src/campusqa_user`（另一 PR 做 `campusqa_ctr`，或同一窗口连续两个 PR 但各自全量测试绿）：
    - 移动目录；改对应 `pyproject.toml` 的 `[tool.hatch.build.targets.wheel] packages = ["src/campusqa_user"]`（ctr 同理）与 pytest `pythonpath`；`uv lock` 仅在构建元数据需要时于同一 PR 显式更新并复核 diff（不允许夹带依赖升级）。
    - 用基于 AST 的 codemod 把本服务 `from app.` / `import app.` 改为 `campusqa_user.` / `campusqa_ctr.`（相对导入保持不变）；保留一个**极薄临时兼容包 `app/__init__.py` 重定向**仅在过渡期内可选使用，优先不留双包名（避免 `pytest` 同名模块歧义复发），改为要求未合并 PR 在合并前 rebase 并跑 codemod。
    - 同 PR 更新 `Backend/scripts/generate_contracts.py` 的 `USER_REGISTRY`/`ADMIN_REGISTRY` 路径常量并重新生成两份 `registry.py`（**不改 CSV 内容**，只改输出路径映射；`api-todo.csv` 字节不变），跑 `generate_contracts.py --check` 与 `check_docs_consistency.py`。
    - 同 PR 更新 Uvicorn 启动路径（`app.main:app` -> `campusqa_user.main:app` / `campusqa_ctr.main:app`）、所有 README/部署脚本/CI 命令引用与 `scripts/dev.py` ruff 路径（若 `ruff check app tests` 改为 `ruff check src tests`）。
  - **第 4 步（引入 import-linter 守护）**：单独依赖 PR 增加 `import-linter` 到 dev 依赖并更新锁文件；在 `pyproject.toml` 或独立 `.importlinter` 配置层间/独立性契约，把 `import-linter` 加入 `scripts/dev.py lint` 与 CI 必过检查。
  - **第 5 步（清理薄 re-export 与临时 shim）**：确认全仓及在途 PR 都不再引用旧路径后，单独 PR 删除 `app/rag/turn` 薄 re-export 和任何过渡 shim；保留架构测试防止回潮。
- **影响测试清单（按当前基线实际检索）**：
  - `Backend/user-client` 中 **38 个测试文件** import `app.*`，其中直接引用 `app.rag` 的 6 个文件：`tests/test_chat_ask_contract.py`、`tests/test_chat_ask_postgres.py`、`tests/test_chat_cancel_contract.py`、`tests/test_chat_cancel_postgres.py`、`tests/test_rag_scaffold.py`、`tests/test_trace_summary.py`；此外 `tests/conftest.py`（导入 `app.db.session`）及全部 chat/knowledge/auth/profile/favorites/feedback 契约与 PG 测试文件都受第 3 步包名切换影响。第 1～2 步因有 `app/rag/turn` 薄 re-export 理论上**不要求改动这些测试文件**。
  - `Backend/ctr-client` 中 **16 个测试文件** import `app.*`（含 `tests/conftest.py` 的 `app.db.session`、迁移测试与文档/治理/模型路由测试）；第 3 步全部受影响，若原测试保留 `app.` import 则需 codemod 同步更新（迁移独立测试 PR 需提前声明）。
  - `Backend/platform/tests`：主要测 `campusqa_platform` 本身，但若共享 RAG 下沉牵动 platform 导出或跨包 fixture 需跑全量（当前基线 113 个测试 + 17 个 subtests）确认；`Backend/scripts/tests`（`test_backup_snapshot.py` 及新增工程护栏测试）需核对是否有 `app` 路径假设。
  - 生成物与文档门禁：`Backend/scripts/tests/` 中契约生成相关测试（如有路径断言）、`generate_contracts.py --check`、`check_docs_consistency.py`、`scripts/tests/test_dev_and_worktree.py`（ruff 路径断言）。
- **后果/成本**：src layout 彻底消除同名 `app` 冲突与“从仓库根误 import 未安装源码”的幻觉（测试只测已安装包）；共享 RAG 原语可在 user、ctr、离线评测间安全复用；代价是一次必须避开并行高峰的目录迁移、锁文件构建元数据更新与大量 open PR rebase 成本。
- **回滚策略**：
  - 每一步都是独立 commit / 独立 PR，禁止 force-push 共享 `main`；回滚一律用 `git revert` 对应 PR。
  - 第 1 步回滚：revert `campusqa_shared/rag` 与原文件薄 re-export 替换 commit，直接恢复原 `turn` 文件即可（接口签名未变）。
  - 第 2 步回滚：按批次 revert 调用方 import codemod commit，薄 re-export 仍在，业务不受影响。
  - 第 3 步回滚：在安静窗口内原子 revert 该包名切换 PR（含目录移动、`pyproject.toml`、生成器路径、registry 生成物、启动命令与文档），revert 后旧 `app` 包与旧生成路径完整恢复；已基于新包名合并的后续 PR 需先回退或一起 revert，因此切换后 24 小时内避免叠加其它大规模移动 PR。

## ADR-6【后续二/三期提案，本 PR 不做】事务/契约/OpenAPI/adapterKind/Branch Protection 与 CI 门禁

- **状态**：后续二期/三期提案，**本 PR 明确不实施**（本 PR 只写 ADR 与列出人工设置项，不改远端仓库任何设置）。
- **背景**：
  - 各接口模块重复手写 `async with session.begin()`、幂等键查询/插入、冲突回放与 `If-Match`/`revision` 乐观锁更新，细节略有差异易漏锁顺序或同事务审计。
  - 当前契约源头是 CSV + `generate_contracts.py` 生成端点清单，而 FastAPI Pydantic DTO / OpenAPI schema 在代码内演进，前端类型手写多；缺契约模糊测试（fuzz/contract testing）。
  - 当前 `local-hash-v1` 嵌入、未配置即失败的 BGE-M3/reranker 端口骨架、FAQ 直答与正式 RAG 主链并存，仅靠 trace 文本或注释人工区分，实验/看板指标可能把 stub 结果混入正式评测口径。
  - 仓库 `.github/` 当前**只有 `pull_request_template.md`，没有任何 `.github/workflows/*.yml` CI workflow**，也没有 `.github/CODEOWNERS`；Branch Protection 如果先于 CI workflow 开启必过检查，会因检查名不存在而卡死所有 PR。
- **决策（目标态）**：
  1. **统一 UoW / 幂等 / 乐观锁公共组件**（放 `Backend/platform` 或 `campusqa_shared.db` 的独立模块，不改动现有业务行为直至逐接口迁移）：
     - `UnitOfWork` 统一事务边界、连接角色核对、锁顺序（如会话锁 → 消息行 → operation_keys/audit）与领域事件/审计同事务写出。
     - `IdempotencyExecutor` 统一 `operation_keys` 的“请求哈希规范化 → 同事务占坑/锁行 → 同键同体回放原响应、同键异体 409 `IDEMPOTENCY_CONFLICT`、24h 过期清理语义”，严格对齐基线 B.3 与 D-25/D-26。
     - `OptimisticLock` 辅助 `UPDATE ... WHERE id = :id AND revision = :expected RETURNING ...` 与 `If-Match` 解析/409 `REVISION_CONFLICT`（模型路由 `test` 等 D-23 特例按基线豁免显式声明），迁移逐接口补并发测试，不一次性重写所有接口。
  2. **OpenAPI 契约优先 + `openapi-typescript` + `schemathesis`**：
     - 已实现接口以 FastAPI Pydantic DTO 生成的 OpenAPI 为可执行契约源，通过 CI 导出 `openapi.json` 快照（用户端与管理端分开），用 `openapi-typescript` 生成 TS 类型到 `Frontend/src/api/generated/`（生成文件禁止手改，沿用现有生成物纪律）；`csv` 台账继续负责人/任务/签署状态追踪，避免把“任务管理台账”与“机器 DTO schema”混为一谈。
     - 用 `schemathesis` 针对本地 ASGI app（隔离 PG 沙箱 + stub/real 显式标记模型适配器）跑基于 OpenAPI 的属性/契约测试：校验状态码集合、响应 schema、422/401/409/404 负向路径、header `If-Match`/`Idempotency-Key` 约束，禁止对破坏性端点无隔离 fuzz。
  3. **`adapterKind: stub | real` 数据级隔离防替身冒充真实 BGE 指标**：
     - 在嵌入、重排、LLM 适配器返回值或 trace 元数据中强制携带 `adapterKind`（`'stub'` / `'real'`）与具体 `modelId`（如 `local-hash-v1` vs `BAAI/bge-m3`），并在 `experiment_items.stage_metrics` / `trace` JSON 中持久化（新增列才需迁移且必须单独立项评审，优先写入既有 jsonb `trace`/`stage_metrics` 零新迁移）。
     - 服务端在评测汇总与实验报告输出处做硬聚合：只要某批次任一臂含 `adapterKind='stub'`（含 `local-hash-v1`）或重排降级 `rerankSkippedDueToError=true`/`degraded=true`，报告显著标注“非正式 BGE 指标”并拒绝计入 G5 正式离线通过判据；严格对齐 D-12——技术重排故障无独立佐证记技术 `error`，`rerankEnabled=false` 主动关闭记配置臂属性而非故障，两者都不冒充正常重排成功指标。
     - FAQ 近似/精确命中在主 RAG 评测中默认隔离（基线 5.8 主路径默认不走 FAQ 捷径），FAQ 命中贡献单列，不能把 FAQ 直答命中率当检索臂 Hit@5。
  4. **`.github/CODEOWNERS` + CI workflow + GitHub Branch Protection**：
     - 后续 PR 新增 `.github/CODEOWNERS`，至少包含（GitHub handle 已按任务要求确认为 `@DGLZR`）：
       ```text
       # 迁移链与数据库引导变更必须梁展榕评审
       /Backend/migrations/** @DGLZR
       /Backend/platform/deploy/bootstrap.sql @DGLZR
       /Backend/platform/deploy/database-entrypoint.sh @DGLZR
       # 契约台账与生成器建议共同评审（具体 handle 以团队 GitHub 账号核对后补齐）
       ```
       补充说明：CODEOWNERS 合并到默认分支后才生效，文件中其它团队 handle 需先在团队内核实真实 GitHub 用户名，避免写错导致 owner 校验失效或请求错人。
     - 先新增 `.github/workflows/ci.yml`（当前仓库无 workflow）：至少拆出后端 ruff、无库 pytest、隔离 PG service 真库 pytest（`CAMPUSQA_REQUIRE_DB_TESTS=1`）、`docs-check`、前端 `vue-tsc --build`/`oxlint`/`eslint`/`vitest run`/`vite build`，job 名固定下来并实际跑绿若干次。
- **备选方案与未选原因**：
  - 立即在全仓启用 Branch Protection 要求 CI 必过：仓库尚无 workflow，开启即全员无法合并；必须先落 CI workflow 跑绿再开规则。
  - 只用 OpenAPI 自动生成并废弃 CSV 台账：CSV 承载 84 接口负责人/阶段/复核签署状态且被一致性脚本与分工规则强绑定（D-11 等），废弃会破坏治理流程；选“CSV 管任务状态、OpenAPI 管 DTO schema”双层各自单一职责。
  - 只在 README 写“不要用 local-hash 跑正式评测”：仍是口头纪律，无法阻止报告误聚合，选 `adapterKind` 数据级硬隔离。
- **需要用户在 GitHub Settings 手动开启的项（模型不擅自改远端设置）**：
  1. **合并包含 `.github/CODEOWNERS` 与 `.github/workflows/ci.yml` 的后续 PR 之后**，进入仓库 **Settings → Rules → Rulesets**（或旧版 **Settings → Branches → Add branch ruleset / Add classic branch protection rule**），目标分支设为 `main`。
  2. 开启 **Require a pull request before merging**：Required approving reviews 建议 ≥1，勾选 **Require review from Code Owners**（配合 `CODEOWNERS` 使 `/Backend/migrations/**` 修改必须 `@DGLZR` 批准）。
  3. 开启 **Require status checks to pass before merging**：勾选 **Require branches to be up to date before merging**；在 CI workflow 已真实跑过至少一次后，从搜索框**精确选择真实存在的 job 名称**作为必过检查（切勿手填尚未存在的 job 名）。
  4. 开启 **Require conversation resolution before merging**；建议开启 **Require linear history**（若团队偏好 merge commit 则保持团队共识，不强制改历史风格）。
  5. **Block force pushes** 与 **Disallow deletions** 对 `main` 生效；Restrict bypass（仅仓库管理员在紧急流程下可绕过，普通开发者与机器人不绕过）。
  6. 在 **Settings → Collaborators and teams / Roles** 确认 `@DGLZR` 对仓库具有可审批（Write 及以上）权限；在 **Settings → Actions → General** 确认 Actions 启用、Workflow permissions 默认只读（`contents: read`），第三方 action 锁定 commit SHA。
  7. 以上勾选属于远端仓库治理变更，需要具备 Admin 权限的人确认；本次任务模型不 push、不建 PR、不调用写接口修改 GitHub 设置，也不改锁文件。
- **后果/成本**：契约与架构质量长期提升；短期成本是新增 CI 运行时长（可用后端 job 并行 + 隔离 PG service 控制）、OpenAPI 快照更新纪律、`adapterKind` 元数据贯穿适配器与评测报告，以及接口逐步迁移 UoW 公共组件的适配测试。
- **回滚方式**：
  - UoW/幂等组件按接口逐个接入，单接口异常可 revert 该接口适配 PR 回到原事务函数（组件保持向后兼容）。
  - `openapi-typescript` 与 `schemathesis` 先以独立 job/非阻断告警试运行，稳定后再设为必过；回滚时从 Branch Protection 必过列表移除对应检查（需人工 Settings 操作）并 revert CI 配置 PR。
  - `adapterKind` 先做加字段与标注（向后兼容的可选字段/JSON 元数据），回滚只需关闭聚合硬阻断开关，再 revert 元数据写入 PR；若后续新增强制非空列则另写回滚迁移方案，本 PR 不涉及。
  - Branch Protection 规则本身由管理员在 GitHub Settings 中修改或临时禁用即可回退，不影响 git 提交内容；CODEOWNERS 文件通过 revert 删除即可。

## 3. 本 PR 已实施部分的实测使用方式

详细命令见 `scripts/README.md`、`docs/README.md` 第 4 节与根 `README.md`“质量检查”。最小上手顺序：

```bash
python scripts/dev.py doctor
python scripts/dev.py docs-check
python scripts/dev.py ruff
python scripts/dev.py typecheck
python scripts/dev.py lint
python scripts/dev.py test-offline
python scripts/pg_sandbox.py self-check
python scripts/dev.py test-pg
```
