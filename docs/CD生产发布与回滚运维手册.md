# CD 生产发布与回滚运维手册（不可变制品 + main 自动同步 / 手动确认兜底 + 去提权链）

> - 适用范围：生产应用机（如 `8.138.168.223`）的 CampusQA 双端 FastAPI + Nginx 部署；本手册是 `.github/workflows/deploy.yml` 与 `Backend/scripts/deploy_release.sh` 的配套运维契约。
> - 关联基线：[企业级软件开发基线 v1.1](CampusQA-RAG-企业级软件开发基线-v1.0.md)（D-22/D-24/发布纪律）与 [根 README](../README.md)。

## 1. 核心原则

1. **main 更新经 CI 全绿自动同步生产（保留手动确认兜底）**：自 2026-12-28 起，`deploy.yml` 在 `push` 到 `main` 时自动触发，同时保留 `workflow_dispatch` 手动触发（确认串 `deploy-main`）作为兜底；强制 `github.ref == 'refs/heads/main'` 且事件为 `push` 或带正确确认串的 `workflow_dispatch`。工作流精确检出并锁定触发事件的 `github.sha`（`TARGET_SHA` 等于归档实际代码 commit，不接受任意 SHA 输入）；job 内轮询（最多 45 次、间隔 20 秒，约 15 分钟超时，超时即失败退出绝不带病发布）查 GitHub check-runs API，断言 `docs-and-lint / test-offline / test-pg / frontend / scripts-unit-tests` 五项在目标 `head_sha` 上**每个 job 最新一次 check-run（按最大 `id` 判定）**均为 `completed/success` 才允许构建（同 SHA 旧 success + 新 rerun failure/in_progress 一律拒绝，防止重跑失败或抢跑误判通过）。并发队列 `campusqa-app-production`（`cancel-in-progress: false`）保证串行发布互不覆盖；CI 门禁通过后、构建/SSH 前再次查询 `refs/heads/main` 最新 SHA，若 `$RELEASE_SHA` 已被更新提交超越则输出 `proceed=false` 到 `$GITHUB_OUTPUT`，由后续步骤的 `if: steps.latest-main.outputs.proceed == 'true'` 统一跳过构建与 SSH 部署（不覆盖线上，清理步骤仍保留 `if: always()`）。部署 job 仍绑定 GitHub `environment: production`；默认自动放行，如需人工审批可由管理员在 Environment 开启 **Required reviewers**。
2. **不可变制品与产物校验**：前端在 runner 用 Node 24 构建 `dist`（小内存生产机不跑前端构建），打包归档显式排除 `.env`、`.venv`、`storage` 与缓存，并用 `sha256sum` 生成 `.sha256` 伴随文件；服务器 root 发布器先校验路径模式（只允许 `/tmp/campusqa-release-<40位sha>-<run_id>.tar.gz`，非软链、属主为 root/deploy）与 SHA256 后才解包。
3. **去提权链（self-modifying sudoer 禁令 + 降权构建边界）**：仓库工作流**绝不包含** `sudo install` 或任何把仓库脚本覆盖为 root 属主脚本的步骤。`/usr/local/sbin/campusqa-deploy` 由管理员在服务器一次性安装并人工维护；脚本启动时自检：必须是 `/usr/local/sbin/campusqa-deploy` 真实路径、`root` 属主、组/他人不可写（`-type f -perm /022`）。
   - **为什么 sha256 不是防提权边界**：`deploy` 是 CI SSH 低权限主体，能自造归档并自算 sha256；若 root 直接解包并跑 `uv pip install`（PEP 517 构建后端代码），`deploy` 就能借自造包提权到 root。因此本脚本只把 sha256 当完整性校验，**tar 解包、`uv venv`、`uv pip install` 全部通过 `runuser -u deploy -- env -i ... bash --noprofile --norc -s` 在降权子进程与干净环境中执行**；root 不直接解包或运行归档代码。
   - **构建后 root 锁定与“root 绝不执行归档代码”信任边界**：构建完成后 root 立即 `chown -h -R root:root` 并把目录/文件权限固定为 `0755`（目录与可执行文件）/`0644`（普通文件），二次校验零组/他人可写。**锁定属主只防事后篡改，不赋予 root 执行其代码的安全性**：随后 `alembic upgrade head` 与两端 `Settings` 预检（含 `import app`）**全部通过 `runuser -u campusqa -- env -i ... bash --noprofile --norc -s` 在非 root 系统用户 `campusqa` 下降权执行**（DB 迁移凭据由 root 用纯 `sed` 从 `0600 root:root` 的 `migrate.env` 读出后仅经环境变量传给该子进程，OS 身份仍是非 root `campusqa`；`ctr.env`/`user.env` 为 `0640 root:campusqa` 组可读，预检不携带迁移凭据）。root 主 shell **绝不直接调用归档 `.venv/bin/python`、不执行 `alembic`、不 `import app`**（`scripts/tests/test_deploy_pipeline_contract.py` 有剥离 heredoc 后的静态防回归断言）。因此即使 `deploy` 完全失陷并自造归档，最坏只能在 `deploy`/`campusqa` 非 root 权限内执行代码，拿不到 root。
   - **工具链自身不可被非 root 篡改（含全祖先目录链）**：脚本启动时校验 `root 发布脚本自身`、`uv` 真实路径二进制与基准 Python 解释器均为 `root` 属主且非组/他人可写，并由 `assert_root_owned_ancestors` 沿 `dirname` 逐级向上一直校验到 `/`（含 `/`）的**每一级祖先目录**都是 `root` 属主且无组/他人写权限，防止通过可写上级目录 rename/替换二进制；构建时把 `UV` 绝对路径作为参数传入降权脚本，并在干净环境用已有 `BASE_PYTHON` 绝对路径建 venv（不让构建账号写 `/opt/uv-python`）。
   - **管理员策略文件等价 root 权限**：`/etc/campusqa/deploy-policy.env` 与其中的 `PRE_MIGRATION_BACKUP_CMD` 由 root 脚本 `bash -c` 执行，**等价于 root 代码执行权限**。脚本强制校验该文件为 root 属主且无组/他人写权限（`0600 root:root`）；运维纪律要求该文件与命令内容只能由服务器 root 管理员维护，任何非管理员获得写权限都等同于拿到 root。

## 2. 管理员一次性准备（在服务器上以 root 完成，不用 CD 自动更新）

1. 从**已评审通过**的代码检出中人工安装发布器：
   - `install -m 0755 -o root -g root Backend/scripts/deploy_release.sh /usr/local/sbin/campusqa-deploy`
   - 校验属主与权限：`stat -c '%a %U:%G' /usr/local/sbin/campusqa-deploy` 应为 `755 root:root`。
2. 配置最小 sudoers（`/etc/sudoers.d/campusqa-deploy`，权限 `0440`，先 `visudo -cf` 再原子替换）：
   - `deploy ALL=(root) NOPASSWD: /usr/local/sbin/campusqa-deploy *`
   - **严禁**给 `deploy` 授予 `/usr/bin/install` 或 `tee`/`cp` 覆盖 `/usr/local/sbin/` 的免密 sudo 权限；更新部署器只能由管理员重新走人工审核安装。
3. 配置 `deploy` 用户的受限 SSH 密钥（专用 CD 密钥对，公钥放 `deploy:~/.ssh/authorized_keys`），在 GitHub 仓库 Secrets 配置 `CD_SSH_PRIVATE_KEY` 与 `CD_SSH_KNOWN_HOSTS`（用 `ssh-keyscan` 核对后固定公钥，工作流强制 `StrictHostKeyChecking=yes`）。注意：本机 SSH config 中给管理员的 `root` 免密登录用于管理员人工运维，不应把 root 私钥交给 CI；CI 只用 `deploy` 密钥。
4. 配置 GitHub `Settings → Environments → production`：**Deployment branches** 限制为 `main`。按 owner 2026-12-28 决策，生产采用 `main` push 经 CI 五项全绿门禁后自动同步（不强制人工审批），并保留手动 `workflow_dispatch`（确认串 `deploy-main`）兜底；如后续需要恢复人工审批，在此开启 **Required reviewers**（人工审批人）即可让自动与手动部署都先经审批再执行。
5. 可选预迁移备份策略文件 `/etc/campusqa/deploy-policy.env`（`root:root`、权限 `0600` 或 `0640` 不可组写）：
   - 示例（已在生产机实测通过：`postgres` 只写 stdout、root shell 建 `0600` 文件，避免 `postgres` 对 `/var/backups` 目录无写权限）：`PRE_MIGRATION_BACKUP_CMD='umask 077 && runuser -u postgres -- /usr/bin/pg_dump -Fc campusqa > /var/backups/campusqa-predeploy-$(date +%Y%m%d%H%M%S).dump'`（反引号内为字面命令文本，由发布器在 root 子 shell 执行时求值；对应部署器为 `/usr/sbin/runuser` 或系统 PATH 可找到，配置后可先用同款命令手动试跑一次并 `pg_restore -l` 校验归档可读）。
   - 发布器只在确认该文件为 root 属主且无组/他人写权限时才读取执行；备份命令失败即中止迁移与切换。生产切换前建议显式配置该钩子。

### 数据库连接池与 PostgreSQL `max_connections` 预算（Issue #70）

- **单进程共享池**：user 与 ctr 各自进程内，同一事件循环、同一 `DATABASE_URL` 下，`campusqa_platform.db.Database`（认证/收藏/反馈/资料/审计等仓储）与 user 端 chat `_chat_db` **共用一个 asyncpg 池**，不再逐次 `asyncpg.connect`，也不再把第 N 个并发直接拒绝。池参数走两端 `Settings` 环境变量（`Backend/user-client/.env.example`、`Backend/ctr-client/.env.example` 均有默认值）：`DB_POOL_MIN_SIZE`（默认 2）、`DB_POOL_MAX_SIZE`（默认 20）、`DB_POOL_ACQUIRE_TIMEOUT_SECONDS`（默认 5 秒有界等待）、`DB_POOL_CONNECT_TIMEOUT_SECONDS`（默认 5）、`DB_POOL_COMMAND_TIMEOUT_SECONDS`（默认 10）、`DB_POOL_MAX_INACTIVE_SECONDS`（默认 300）。等待超过获取超时映射为 `503 UNAVAILABLE`（user 端 chat 文案为“会话服务暂不可用”）；不再出现“突发并发立即 connection limit reached”。连接在借出/归还时由 asyncpg 池重置事务与会话状态，异常/陈旧连接由池剔除重连。
- **其它小池**：user 端 `RuntimeModelProvider` 的模型路由解析改为同一事件循环/DSN 复用一个 SQLAlchemy 异步引擎（`pool_size=2, max_overflow=2`，上限 4）；ctr 端两个既有 SQLAlchemy 引擎（模型路由请求会话工厂、实验 worker 会话工厂）同样收紧为各 `2+2`（每引擎上限 4）。它们与共享 asyncpg 池是独立预算，重连由 `pool_pre_ping`/池回收保障。
- **联接预算（当前单进程/单 worker 部署口径）**：
  - `campusqa-user`：共享 asyncpg 池 `DB_POOL_MAX_SIZE`（默认 20）＋ 路由解析小池 4 ＝ **24**。
  - `campusqa-ctr`：共享 asyncpg 池 `DB_POOL_MAX_SIZE`（默认 20）＋ 两个 SQLAlchemy 小池各 4 ＝ **28**。
  - 两进程最坏合计 **52**，PostgreSQL 默认 `max_connections=100` 时仍预留约 48 给管理员、迁移、备份/健康检查与其它连接；**若启用多 worker、多实例或自定义更高池值，必须按 `worker 数 × 单进程上限` 重新计算，确保总上限＋至少 20～30 条运维余量 ≤ `max_connections`**。
- **生产核对命令（只读）**：`sudo -u postgres psql -c 'SHOW max_connections'`；高峰期采样 `SELECT usename, state, count(*) FROM pg_stat_activity WHERE datname = 'campusqa' GROUP BY usename, state ORDER BY count(*) DESC;`。`campusqa_app` 连接数应不超过对应进程池配置；压测后不应有 `idle in transaction` 残留。若需压测/调优，先只调 `DB_POOL_MAX_SIZE`（两端同步核算），`DB_POOL_MIN_SIZE=0` 可用于低资源演示环境但会增加冷启动握手延迟；不要在未核对其它实例/工具连接前直接把池上限调高到接近 `max_connections`。

## 3. 发布、失败与回滚状态机（对齐 8 项评审阻断项）

- **迁移顺序与 expand/contract 边界**：新版本在全新唯一目录 `$RELEASES/<SHA>` 中构建（不存在则不 `mv` 已存在目录；`.venv` 原地构建不跨目录移动，避免 shebang 失效）。先执行 `alembic upgrade head`，失败直接退出、不动软链接与旧服务。迁移必须遵守向后兼容的 expand/contract 规则（先加列/加表/双写，旧版本代码在迁移后仍能正常运行），**发布器绝不执行 `alembic downgrade`**。回滚边界明确：**代码回滚只回滚代码与软链接，不回滚数据库结构**；若破坏性变更违反 expand/contract 导致旧代码不兼容，必须按 `pg_dump` 备份由管理员决策恢复数据库（这是刻意的运维决策，不伪装成自动脚本回滚）。
- **重启失败纳入回滚**：`systemctl restart` 非零时进入 `rollback_and_exit`（关闭 `set -e` 保证回滚全部步骤执行），不再出现切软链后服务没起来但脚本直接裸退。
- **同 SHA 重部署幂等**：若 `$RELEASES/<SHA>` 已存在且结构完整，**绝不 `mv` 它去备份目录**，直接复用该不可变目录并执行切换/重启/健康门禁；失败回滚到上一软链目标（若同 SHA 即原地重启旧路径），绝不造成当前软链悬空。
- **回滚完整性与健康复验**：`rollback_and_exit` 恢复切换前精确软链目标与旧 `DEPLOYED_SHA`，重启旧服务后**再次执行完整健康轮询**（`8101/livez`、`8102/livez`、`/api/v1/health`、前端 `/`），输出明确 `ROLLBACK_RESULT=OK` 或 `ROLLBACK_RESULT=FAILED`（后者告警要求人工介入），并安全清理本次新建的失败目录（先确认它不是当前软链目标）。
- **归档与临时私钥清理**：服务器发布结束清理 `/tmp` 中本次上传的归档与 `.sha256`（严格模式匹配）；runner 私钥与临时归档用 `if: always()` 步骤清理；旧发布目录只清理基名为纯 40 位十六进制、非软链、非当前运行目录且非最近 3 个的目录。

## 4. 真实发布与回滚演练记录（2026-12-26 实测，非虚构 staging）

> 注：本节为 2026-12-26 当时受控手动部署流程的真实历史记录，原文保留；自 2026-12-28 起发布策略已改为 `main` push 自动同步（CI 全绿门禁）+ `workflow_dispatch` 手动确认兜底。

以下为在应用机 `8.138.168.223` 执行 PR #64 合并代码（`main` `26e2d7bfc828ed72a249816b7a14e56c1a34107f`）受控手工部署时真实发生的记录（用于验证回滚路径在真实生产服务上有效，且全程有备份兜底）：

1. **预迁移备份**：先用 `pg_dump -Fc campusqa` 生成自定义格式备份并 `pg_restore -l` 校验可读（备份文件约 447 KB，`/var/backups/campusqa-pre-26e2d7b-20261226190001.dump`），同时把 `user.env/ctr.env/migrate.env` 备份到 `0700 root:root` 目录 `/var/backups/campusqa-env-20261226190001`。
2. **第一轮自动回滚实测**：初版脚本在 `.staging.<pid>` 临时目录构建 `.venv` 后 `mv` 到最终 SHA 目录，因 uv 控制台脚本 shebang 写死 `.staging` 绝对路径，切换后新实例执行 `uvicorn` 报 `No such file or directory` 未能通过健康门禁。回滚逻辑自动把 `Backend` 与 `Frontend/dist` 软链及 `DEPLOYED_SHA` 恢复到旧版本 `2340868bbc4c93e21011758b7db638effcd4b28c` 并重启服务，输出 **`ROLLBACK_HEALTH_OK`**，恢复后 `8101/livez`、`8102/livez` 与 `/api/v1/health` 实测 HTTP **200**（`ROLLBACK` 后旧服务正常稳定运行）。
3. **修复 shebang 根因后的成功发布**：改为直接在全新最终 `$RELEASES/<SHA>` 目录原地构建 `.venv` 并在切换前显式执行 `uvicorn --version` 校验 shebang，第二轮在约 19 秒内完成：`alembic upgrade head` 到 `0013_embedding_space_switch`（纯增量迁移，旧版本运行中无中断），切换 `DEPLOYED_SHA=26e2d7b...`，三服务（`campusqa-user`、`campusqa-ctr`、`nginx`）全部 `active`，`8101/livez`、`8102/livez`、`/api/v1/health`、前端 `/` 与 `/login` 全部 HTTP **200**。
4. **回滚后数据库兼容性实证**：第一轮自动回滚发生时数据库已完成 `0013` 升级，旧代码 `2340868` 在 `0013` schema 上正常恢复并健康运行（验证 `0013` 向后兼容 expand 规则）。
5. **sudoers 与工具链权限现场收紧**：已在服务器现场备份并删除原 `/etc/sudoers.d/campusqa-deploy` 中的 `/usr/bin/install ... /usr/local/sbin/campusqa-deploy` 行，经 `visudo -c` 全量校验通过，`sudo -l -U deploy` 确认仅剩 `/usr/local/sbin/campusqa-deploy *`。同轮探查发现 `/usr/local/bin/uv` 软链目标 `/usr/local/local/bin/uv` 文件权限为 `777`（任何本机用户可写 root 可执行二进制）及 `/opt/uv-python` 部分库/pkgconfig 文件有非 root 写权限，已在生产机全部收回（uv 目标 `0755 root:root`、父目录去组/他人写权限、`/opt/uv-python` 零普通文件组/他人可写），并实测 `runuser -u deploy` 干净环境下可正常执行 `uv`。
5.1 **第三轮评审两项阻断修复说明**：① CI 门禁改为独立脚本 `scripts/check_release_ci_gate.py` 并以 `RELEASE_SHA="$TARGET_SHA" python3 ...` 行内环境变量调用（根除同 step 写 `$GITHUB_ENV` 不进当前 shell 的 `KeyError`），配套纯函数与 main 缺参单测；② 构建全流程改 `runuser` 降权 + `env -i` + 构建后 root 属主与不可写锁定。
5.2 **第四轮评审剩余阻断与两项建议修复说明（2026-12-27）**：① 迁移 `alembic upgrade head` 与两端 `Settings` 预检改为 `runuser -u campusqa -- env -i` 降权执行，root 主 shell 不再执行任何归档 Python（含 `from dotenv import ...` 也在降权子进程内运行），契约测试用 `_strip_heredocs` 断言 root 直接段无 `.venv/bin/python`/`-m alembic`/`import app`；② CI 门禁 `evaluate_check_runs` 改为按 job 取最大 `id`（最新一条）判定，杜绝同 SHA 旧 success 掩盖新 rerun failure 或进行中重跑；③ `uv`、基准 Python 与发布脚本自身的全部祖先目录链统一校验 `root` 属主且无组/他人写权限。上述为代码与静态契约变更，合并后仍需管理员重新 `install` 新版 `/usr/local/sbin/campusqa-deploy` 方在生产生效。
6. **尚未闭环的环境与外部项（如实披露）**：本轮未在非生产 staging 机演练（无独立 staging 机）；`129.204.148.252` 模型机当前从管理机和应用机均无免密 SSH key 权限，推理端口为明文 HTTP（无服务端 Bearer 鉴权），但其云安全组入站已核对收窄为指定 `/32` 来源（应用机 `8.138.168.223/32` 放通 8081/8082，另有开发机 `223.104.74.196/32` 调试放通，未对 `0.0.0.0/0` 开放）；如需更彻底防窃听/防滥用可后续启用推理服务 Bearer 鉴权与客户端 `MODEL_SERVICE_API_KEY` 配套上线；GitHub `production` environment 的审批人与 Secrets 需仓库管理员在网页配置后才能启用 PR #63 工作流。
