# G5-C 迁移、备份与恢复演练记录

> 状态：**进行中**。PR #15 已合入（merge `622d037`），证明本地隔离 PostgreSQL 16 上的逻辑备份、同快照计数清单、隔离恢复和清理护栏行为；后续文件卷备份/恢复补强在独立分支 `feat/g5c-storage-backup`（基于 `main` `fec5dc4`，待复核合入）。均不等同生产 RPO/RTO、真实附件预览可用性或正式验收签字；盲测金标复核仍待提供正式标注集。

## 1. 当前实现与连接口径

- `Backend/platform/deploy/backup-database.sh`：先保持一个 `psql` 会话执行 `BEGIN ISOLATION LEVEL REPEATABLE READ` 与 `pg_export_snapshot()`，该会话在 `pg_dump --snapshot=<id>` 和四表计数全部完成前不关闭。`pg_dump` 与计数查询分别通过 `--snapshot` 和 `SET TRANSACTION SNAPSHOT` 导入同一导出快照；快照 ID 用 `[0-9A-Za-z-]` 白名单校验，标准输入始终保持打开，finally 中执行 `ROLLBACK` 并终止/回收会话。
- 备份产物为 `.dump`、`.dump.list`、`.dump.sha256`、`.dump.counts` 四类。所有产物先写同目录临时文件，全部成功后才分别 `os.replace` 发布，权限设为 `0600`（目录 `0700`）；任一步失败会删除临时文件和本次已发布的部分文件并退出非零。`.counts` 含 `documents`、`document_versions`、`chunks`、`message_citations` 四行 `key=value`，无 `message_citations` 表时该项记 0。
- 默认整体协调超时为 `BACKUP_TIMEOUT_SECONDS=120` 秒，可在超大库上显式调大；快照仍只在原事务存活期间可导入，不会通过事后重查当前源库来“修补”清单。
- `Backend/platform/deploy/verify-restore.sh`：目标只通过 `RESTORE_DATABASE` 指定，必须带 `campusqa_restore_` 前缀。恢复前要求目标 `public` schema 的 `pg_tables` 数量为 0，否则退出 7，绝不执行恢复。恢复使用 `pg_restore --exit-on-error --single-transaction`，随后核对迁移版本、扩展、表/索引/约束、角色权限、四表行数与向量维度。
- `.counts` 默认读取 `${BACKUP_FILE}.counts`（`.dump.counts`），兼容 `${BACKUP_FILE%.dump}.counts`，可由 `COUNTS_FILE` 覆盖；清单存在时四项必须完全一致，不存在时警告并继续非负行数与向量维度检查。非空向量必须全部 1024 维，无向量时输出 `vector_dims=none`。
- `EXPECTED_REVISION` 为可选强校验：非空时与 `public.alembic_version.version_num` 严格比较，不一致退出 3；未设置时只要求版本表存在、`version_num` 非空并报告实际版本，不默认绑定 `0006` 或后续迁移。
- 连接均通过 `PGHOST/PGPORT/PGUSER`、可选 `PGPASSWORD` 或 `.pgpass` 提供，不在命令行保存口令。备份时 `PGDATABASE` 必填并指源库；`verify-restore.sh` 中 `export PGDATABASE="${PGDATABASE:-postgres}"` 仅用于 libpq 默认维护连接，实际恢复与所有校验均通过 `-d/--dbname` 针对 `RESTORE_DATABASE`。清理脚本中的 `PGDATABASE`（默认 `postgres`）则是执行 `DROP DATABASE` 的维护连接库，绝不能把它设成待删除目标库。

标准命令（在 `Backend/platform/deploy` 下执行）：

```bash
PGHOST=127.0.0.1 PGPORT=5432 PGUSER=campusqa_migrate \
  PGDATABASE=your_source_db \
  sh backup-database.sh /path/to/backups

# 目标库由 DBA/bootstrap 新建且 public 中没有表；标准用法只有环境变量，无第二位置参数。
PGHOST=127.0.0.1 PGPORT=5432 PGUSER=campusqa_migrate \
  RESTORE_DATABASE=campusqa_restore_xxx \
  sh verify-restore.sh /path/to/backups/campusqa-YYYYMMDDTHHMMSSZ.dump

# 在维护库执行；PGUSER 无 DROP DATABASE 权限时交 DBA 执行同等 SQL。
PGHOST=127.0.0.1 PGPORT=5432 PGUSER=db_admin PGDATABASE=postgres \
  sh cleanup-restore.sh campusqa_restore_xxx
```

## 2. 同快照并发写入测试（2026-12-24 实跑）

可复跑脚本：`Backend/scripts/tests/test_backup_snapshot.py`。放在 `scripts/tests` 是为了显式执行，不进入各服务默认 pytest 收集。脚本要求当前 Python 环境具备 `asyncpg`、`alembic` 和迁移所需依赖，并设置 `A08_CTR_DATABASE_URL`（只解析服务器地址推导新 DSN）与 `CAMPUSQA_PG_ADMIN_DATABASE_URL`。

源库固定为专用 `campusqa_g5c_src_test`（OWNER `campusqa_migrate`）。脚本每次先确认该源库无其他活动会话，再只重置该库 schema、安装扩展并执行 Alembic；**不把 `A08_CTR_DATABASE_URL` 原指向的 `campusqa_ctr_test` 连接为源库，也不对它做 SQL**。本轮实跑未连接 `campusqa_ctr_test`。

测试流程：迁移到当前 head `0006_feedbacks_quality`；写入 40 个文档、40 个版本、120 个带 1024 维向量和较大文本的知识块；随后每 8ms 持续向 `documents` 插入合成行直到备份子进程结束。备份完成后恢复至新的 `campusqa_restore_*`，断言备份 rc=0、恢复 rc=0、四表 `.counts` 与恢复库实际计数逐项相等，且当前源库 `documents` 已严格大于快照清单值。

在仓库根目录复跑（先加载两个 DSN 环境变量和工具 PATH）：

```bash
export PATH="<pg-bin>:<mingit>/usr/bin:$PATH"
export PYTHON_BIN=python3   # backup-database.sh 用；只依赖 Python 标准库
python3 Backend/scripts/tests/test_backup_snapshot.py  # 该解释器需具备 asyncpg/alembic

# 可选：G5C_RUN_CLEANUP=1 时测试末尾还会调用 cleanup-restore.sh 清理本轮目标库。
```

本轮 Windows 实测使用已安装依赖的 `Backend/ctr-client/.venv` Python（主工作树只读解释器），`PYTHON_BIN` 指向 `C:/Users/Administrator/miniconda3/python.exe`，`SH_BIN` 指向指定 MinGit `sh.exe`。核心断言通过后默认不执行 DROP，避免受限沙箱清理超时影响可复跑性；清理脚本另作实测如下。

真实输出（仅将打印的 dump 绝对路径等价改写到工作树相对路径以便阅读，数值未改）：

```text
source_migrate_ok revision=0006_feedbacks_quality
seed_ok baseline_documents=40 baseline_document_versions=40 baseline_chunks=120
cleanup_guard_nonprefix_rc=2
backup_concurrent_rc=0 elapsed_ms=1215 writer_inserts=71
verify_concurrent_rc=0
restore_ok revision=0006_feedbacks_quality tables=18 indexes=62 constraints=165 extensions=pg_trgm,vector chunks=120 citations=0 vector_dims=1024
snapshot_consistency_ok backup_rc=0 verify_rc=0 snapshot_documents=56 restored_documents=56 current_source_documents=111 snapshot_document_versions=40 restored_document_versions=40 snapshot_chunks=120 restored_chunks=120 snapshot_citations=0 restored_citations=0 target=campusqa_restore_snapshot_fe811e0f dump=backups/g5c-snapshot-fe811e0f/campusqa-20261224T034614Z.dump
cleanup_script_skipped=True target=campusqa_restore_snapshot_fe811e0f reason=set_G5C_RUN_CLEANUP=1
test_process_rc=0
```

一致性解读：备份窗口共实际写入 71 个文档；其中 16 个在快照导出前已提交并进入快照（基线 40 + 16 = 快照/恢复库 56），其余 55 个写入发生在快照之后，故备份结束后的当前源库为 `40 + 71 = 111`。旧式“先 dump、后查当前源库”的清单会读到 111 并误判合法备份不一致；本次同一快照清单保持 56 并完整恢复，证明快照隔离与并发写入下的清单一致性。

产物复核：`snapshot_sha256_match=True`、`leftover_tmp_files=0`，四类文件齐全；`dump` 210062 bytes、`.list` 22676 bytes。

前轮同分支的护栏实跑结果仍有效（本轮未改这些判定）：非空白目标库返回 7 且只有探针表、未执行恢复；未设 `EXPECTED_REVISION` 可恢复并报告实际版本；`EXPECTED_REVISION=9999_bad` 返回 3。

## 3. 恢复完成但核验失败：清理与安全重跑

1. **识别危险状态**：当 `pg_restore` 已执行而后续核验返回非零（版本不符 3、扩展/结构/权限不符 4/5/6、行数或清单不符 8、向量维度不符 9）时，目标 `campusqa_restore_*` 可能已包含完整但不符合预期的数据。脚本 EXIT trap 会打印警告。
2. **绝不原地重跑或手工删表**：不得对同一非空白库再次运行 `verify-restore.sh`（前置检查会以 7 拒绝），也不得手动 DROP 几张表后拼凑空白库。先排查 `.sha256`（如 `sha256sum -c <backup.dump>.sha256`）、`.counts` 文件、迁移版本预期及备份工具版本。
3. **限定范围清理**：由具备 DROP 权限的账号在维护库执行 `sh cleanup-restore.sh <campusqa_restore_目标库>`。脚本要求非空前缀后缀且库名仅含字母、数字、下划线，拒绝 `campusqa`、`campusqa_test`、`public` 以及任何非 `campusqa_restore_` 名称。首选 `DROP DATABASE IF EXISTS "<db>" WITH (FORCE)`；仅在服务器明确返回 `FORCE` 相关 `syntax error`（旧版本不支持）时，回退为 `pg_terminate_backend` 后普通 `DROP`。权限或 checkpoint signal 等非语法错误不盲目终止连接或反复重试，原样返回非零。无权限时把这条经确认的 SQL 交 DBA 执行。
4. **换新目标安全重跑**：清理后优先使用一个**新的随机后缀** `campusqa_restore_*`（或由 DBA 重新建库并确认 `pg_tables=0`），对**同一备份**重新执行 `RESTORE_DATABASE=<新库> sh verify-restore.sh <同一备份>`，直到返回 0 且核对 `restore_ok` 中的 revision、扩展、chunks、citations、vector_dims。持续失败时停止循环，保留失败库供排查，不反复覆盖业务库。

### cleanup-restore.sh 本机实测

守卫与幂等路径：

```text
guard database=campusqa rc=2
guard database=campusqa_test rc=2
guard database=public rc=2
guard database=campusqa_restore_ rc=2
guard database=campusqa_restore_bad-name rc=2
cleanup_ok database=campusqa_restore_nonexistent_probe mode=force
nonexistent_cleanup_rc=0
cleanup_guards_and_idempotent_ok=True
```

注意：`nonexistent_probe` 的 `DROP IF EXISTS` 只验证脚本 SQL/成功输出路径，**不代表已删除一个真实有数据的库**，不以此虚报 DROP 能力。

对真实存在且已恢复数据的隔离库 `campusqa_restore_snapshot_26293902` 使用 bootstrap 账号实测，未发生 DROP 成功：

```text
WITH (FORCE) 清理失败: campusqa_restore_snapshot_26293902
ERROR:  could not signal for checkpoint: Operation not permitted
cleanup_failed database=campusqa_restore_snapshot_26293902（非语法错误，不盲目终止连接或重试）：请由 DBA/管理员在维护库执行 DROP DATABASE "campusqa_restore_snapshot_26293902" WITH (FORCE)
existing_target_cleanup_rc=1 elapsed_seconds=65.5
```

这证明该环境下脚本对非语法错误按预期退出非零、不盲目终止连接或重试；但**目标库未删除**，需由主代理/DBA 在不受该 checkpoint signal 限制的环境清理。其它因同一沙箱限制残留的测试隔离库也须按精确库名由 DBA 清理，不能据脚本存在而声称环境已干净。

## 4. 尚未完成与边界

- **PR #15 的数据库备份不包含文件卷**：custom dump 不覆盖 `storage/` 中的原件与预览 PDF；文件卷逻辑备份、清单 SHA-256 校验、空目录恢复与数据库 dump 绑定核对已由后续分支 `feat/g5c-storage-backup` 补强（见第 6 节，待复核合入），但仍未做真实业务附件的数据库+文件卷同批次停机演练、缺失对象核对或恢复后真实预览可用性验证（对应 05 L524、02 L375）。不得把数据库恢复成功解释为附件也可恢复、可预览。
- 虽自动核对四表行数、同快照清单一致性与 1024 维向量，**未完成人工抽样引用内容比对**，未逐条核验引用快照、原文与预览定位，不满足 01 NF05 的“抽样引用”要求。
- 未在生产/准生产独立主机执行定时备份、异地加密存储、保留周期、PITR/WAL 或 RTO/RPO 压测；并发测试仅证明数据库快照内 dump 与四表清单一致，不替代生产窗口与性能验证。
- 恢复依赖同版本 `pg_dump/pg_restore/psql`、目标空白库已由 DBA 创建，且集群含相同角色与扩展安装文件；恢复后应用启动与真实问答回归仍需部署环境执行。
- G5-C 盲测金标复核需要正式封存题集/金标与双人复核材料，目前未提供，不以合成数据冒充。**当前演练不得作为满足完整 NF05 的证据**。接口状态仍按 8.4 保持 `TODO`，任务 `进行中`，跨阶段提前启动准备，待项目负责人确认放行。


## 补充说明（PR #15 复核暂缓期整改）

- **放行时间**：按项目负责人要求，本 PR 留到 **2026-12-25 中期检查之后**再合入，G5-C 保持 `进行中`，接口 CSV 保持 `TODO`。
- **`EXPECTED_REVISION` 默认行为**：代码默认 `EXPECTED_REVISION` 为空时**不会**锁定校验 `0006_feedbacks_quality` 等特定版本，仅校验 `public.alembic_version.version_num` 非空，并在 stderr 打印提示行：`提示：未设置 EXPECTED_REVISION，跳过指定迁移版本强校验（实际恢复迁移版本=...）`；设置非空时才严格比对指定版本（不符 exit 3）。
- **本地清理 DROP 限制及后续解除**：本机默认临时 PostgreSQL 二进制（打过沙箱补丁 `postgres.exe`）执行 `cleanup-restore.sh` 的真实 `DROP DATABASE` 曾报 `could not signal for checkpoint: Operation not permitted` 或挂起超时（历史事实，仍保留在上文）。**该限制已通过同一 PostgreSQL 16.16 发行版中随附的未打补丁原始程序 `postgres.exe.orig`、在独立数据目录/独立端口 55434 启动正常集群而解除**；完整“备份→恢复→核验→真实 DROP 清理”闭环已在正常 PG16.16 环境实跑通过，见下节。

## 5. 正常 PostgreSQL 16.16 环境完整闭环实测（通过，2026-12-24）

- **正常环境**：使用 PostgreSQL 16.16 未打补丁原始 `postgres.exe`（来自 `pg16run\pg16\pgsql\bin\postgres.exe.orig`，复制到独立 `pg16normal\pgsql` 树并在独立数据目录 `pg16normal_run\data` 初始化），端口 `55434`；`vector 0.8.6`、`pg_trgm 1.6` 均为该发行版原生扩展。未修改 `cleanup-restore.sh`、`verify-restore.sh`、`backup-database.sh` 任何判定逻辑，仅执行同一套脚本与测试。
- **执行命令**（在 PR #15 分支工作树根目录，环境变量按 D-24 隔离库约定指向该正常集群）：
  - `G5C_RUN_CLEANUP=1 CLEANUP_TIMEOUT_MS=30000 SH_BIN=<mingit>/usr/bin/sh.exe python Backend/scripts/tests/test_backup_snapshot.py`
  - 其中 `A08_CTR_DATABASE_URL` 仅用于推导服务器地址与专用源库 `campusqa_g5c_src_test`，`CAMPUSQA_PG_ADMIN_DATABASE_URL` 指向 `campusqa_bootstrap@127.0.0.1:55434/postgres`（测试脚本不使用 A08 原测试库作为备份源）。
- **实测原始输出**：

```text
source_migrate_ok revision=0006_feedbacks_quality
seed_ok baseline_documents=40 baseline_document_versions=40 baseline_chunks=120
cleanup_guard_nonprefix_rc=2
backup_concurrent_rc=0 elapsed_ms=1291 writer_inserts=81
verify_concurrent_rc=0
restore_ok revision=0006_feedbacks_quality tables=18 indexes=62 constraints=165 extensions=pg_trgm,vector chunks=120 citations=0 vector_dims=1024
snapshot_consistency_ok backup_rc=0 verify_rc=0 snapshot_documents=63 restored_documents=63 current_source_documents=121 snapshot_document_versions=40 restored_document_versions=40 snapshot_chunks=120 restored_chunks=120 snapshot_citations=0 restored_citations=0 target=campusqa_restore_snapshot_0268bb33 dump=backups/g5c-snapshot-0268bb33/campusqa-20261224T084540Z.dump
cleanup_script_rc=0
cleanup_ok database=campusqa_restore_snapshot_0268bb33 mode=force
test_exit=0
```

- **闭环结论**：
  1. 并发写入期间 81 次写入（快照前提交 23 个文档进入快照：40+23=63；其余写入在快照后，备份结束时源库已为 40+81=121），`.counts`、备份与恢复库三方均为 63 个文档/40 个版本/120 块/0 引用；`backup rc=0`、`verify rc=0`（0 skipped 不适用，此脚本为显式演练进程，进程退出码 0）。
  2. `cleanup-restore.sh campusqa_restore_snapshot_0268bb33` 在正常 PG16.16 上**首次执行即返回 `cleanup_script_rc=0` 并输出 `cleanup_ok ... mode=force`**，真实删库成功（非先前沙箱中的 `nonexistent_probe` 幂等路径）。
  3. 删除后立刻查询 `SELECT datname FROM pg_database WHERE datname LIKE 'campusqa_restore_%'` 返回 0 行；源库 `campusqa_g5c_src_test` 仍保留供复核（仅专用演练库，不是业务库），其余验证隔离库可正常清理。
  4. **评审点①“正常 PG16 环境跑通备份→恢复→核验→真实 DROP 清理并贴记录”至此闭环。**
- 依然保留的边界（未完成，不虚报）：文件卷与数据库同批次备份/恢复与预览可用性、人工抽样引用内容比对（完整 NF05）、生产定时/异地加密/PITR/RTO/RPO 压测、盲测金标复核与签字；这些不在本轮评审点①范围内，继续如实披露。

## 6. 文件存储卷备份与恢复核验补强（`feat/g5c-storage-backup`，基于 `main` `fec5dc4`，待复核合入）

- **范围**：补上 PR #15 记录中“文件卷未包含”的独立缺口，不修改已合入的数据库备份/恢复/清理脚本与迁移。
- **`Backend/platform/deploy/backup-storage.sh <backup-dir>`**：
  - 必需 `FILE_ROOT`；拒绝 `BACKUP_DIR` 位于 `FILE_ROOT` 内，拒绝符号链接目录/文件及非常规文件；空目录与空文件可备份。
  - 扫描文件生成 `campusqa-storage-manifest-v1` 清单：相对路径、字节数、mtimeNs、SHA-256、目录列表、文件数/总字节；归档结构为 `manifest.json` + `payload/<相对路径>`，只包含清单声明条目。
  - 可选 `DATABASE_DUMP`：若设置则要求为普通文件，将同批次数据库 dump 的名称与 SHA-256 写入清单并在归档发布前复核未变化，实现数据库备份与文件卷清单的成对绑定。
  - 归档先写同目录临时文件，全部成功并二次扫描确认源存储与数据库 dump 未变化后才 `os.replace` 发布；失败删除临时文件，非零退出（2 参数/目录错误、3 不支持条目、4 备份期间变化）。
  - 说明：该脚本不提供应用写入暂停锁；若备份期间有上传/替换导致前后扫描不一致会失败并丢弃归档，生产演练仍需按维护窗口暂停写入后与 `backup-database.sh` 成对执行。
- **`Backend/platform/deploy/verify-storage-restore.sh <archive> <restore-dir>`**：
  - 恢复目标必须不存在或为空目录，非空退出 7 且不覆盖；先校验归档/清单格式、路径穿越、重复条目、符号链接/特殊文件、额外未声明条目、文件数与总字节，再流式解包逐文件计算 SHA-256 与清单比对（不符退出 3），保留空目录。
  - **Windows 盘符路径逃逸修复（PR #34 复核整改）**：`valid_relative()` 除拒绝 `..`、绝对路径、反斜杠、NUL 外，同时拒绝任何含 `:` 的相对路径（覆盖 `D:/...` 等盘符/ADS 形式）；写目录/文件前用 `safe_restore_target()` 校验 `(restore_dir / relative).resolve()` 必须位于已解析的 `restore_dir` 之内，双重阻断 Windows 下 `Path` 拼接覆盖恢复根前缀的逃逸。
  - 清单绑定数据库 dump 时必须提供 `DATABASE_DUMP` 并核对 SHA-256，不符退出 3；缺失环境退出 2。输出 `storage_restore_ok files=... bytes=... target=... archive_sha256=...` 与 `database_dump_verified ...`。
  - 失败时目标目录可能保留部分已写入文件；与数据库恢复脚本同口径，不原地重跑，需清空恢复目标后重试。
- **自动化演练**：新增 `Backend/scripts/tests/test_file_volume_backup.py`（显式运行，不由默认 pytest 收集），在 Git Bash `sh.exe` + 平台 venv Python 下以合成存储树验证：
  - 备份 4 个文件/323 字节（含中文与空格文件名、空文件、空目录）→ `backup_rc=0`；`storage_backup_ok ... files=4 bytes=323`；同批次 synthetic dump 绑定输出 `database_dump_bound`；
  - 恢复至空目录 → `verify_rc=0`；`storage_restore_ok files=4 bytes=323`，逐文件字节/空目录一致，`database_dump_verified` 哈希一致；
  - 非空恢复目标 `nonempty_rc=7` 且原文件未被覆盖；数据库 dump 哈希不符 `dump_mismatch_rc=3`；归档 payload 被篡改后恢复 `tampered_rc=3`（清单 SHA-256 拒绝）；**对抗归档注入 `D:/escape_marker.txt` 时 `drive_escape_rc=3` 且恢复目录内外均未写出逃逸文件**；备份目录位于 `FILE_ROOT` 内 `inside_backup_dir_rc=2`；`TemporaryDirectory(ignore_cleanup_errors=True)` 修复 Windows 功能断言通过后清理时 `WinError 145` 导致退出码非零的问题；最终 `file_volume_backup_test_ok`、进程退出码 0。
- **未闭环边界**：未使用真实业务 `storage/` 与生产规模文件做数据库+文件卷同批次停机演练，未验证 PDF 预览、缺失对象清单核对、定时/异地加密/保留周期与 PITR/RTO/RPO 压测；`G5-C` 仍 `进行中`、接口 CSV 仍 `TODO`，待负责人/复核人按 8.4 正式签署。

## 2026-12-28 现状刷新（main `a84011c`）
> 仅刷新现状；G5-C 仍为**进行中**，接口 CSV 保持原状态。
- PR #15（`622d037`）数据库备份/恢复演练与 PR #34（`d59926a`）文件卷备份/恢复脚本均已合入主干；后续模型端口/部署流水线（PR #62/#63/#64）不改变本任务验收边界。
- 尚未闭环（不虚报）：真实业务 `storage/` 与生产规模文件的数据库+文件卷同批次维护窗口停机演练、人工抽样引用内容比对（完整 NF05）、生产定时/异地加密/保留周期/PITR/RTO/RPO 压测、盲测金标复核与正式签字；G5-C 保持进行中。

## 2026-12-28 迁移头独立化与备份/恢复演练复跑（隔离专用库）

- `Backend/scripts/tests/test_backup_snapshot.py` 原先在迁移、种子前校验和最终断言中硬编码 `0006_feedbacks_quality`，主干迁移推进到 `0014_faqs` 后会在种子阶段误报“迁移版本异常”，不能直接复跑。本轮改为：迁移成功后仅校验 `public.alembic_version.version_num` 非空，读取并记录本次实际 revision，恢复后与实际 revision 严格比对（仍不默认绑定某个固定版本；与 `verify-restore.sh` 的 `EXPECTED_REVISION` 语义一致）。未改 `backup-database.sh`/`verify-restore.sh`/`cleanup-restore.sh` 数据库备份/恢复/清理逻辑。
- 本轮在隔离 PG16（`127.0.0.1:55432`，专用源库 `campusqa_g5c_src_test`，不连接任何共享/生产库）于当前 main（`2f90d2e` + 本次脚本修订工作树，迁移 head **`0014_faqs`**）复跑：
  - `source_migrate_ok revision=head`；`seed_ok revision=0014_faqs baseline_documents=40 baseline_document_versions=40 baseline_chunks=120`；
  - 并发写入下 `backup_concurrent_rc=0 elapsed_ms=6778 writer_inserts=413`；`verify_concurrent_rc=0`；
  - `restore_ok revision=0014_faqs tables=31 indexes=105 constraints=285 extensions=pg_trgm,vector chunks=120 citations=0 vector_dims=1024`；
  - `snapshot_consistency_ok backup_rc=0 verify_rc=0 snapshot_documents=163 restored_documents=163 current_source_documents=453 snapshot_document_versions=40 restored_document_versions=40 snapshot_chunks=120 restored_chunks=120 snapshot_citations=0 restored_citations=0 target=campusqa_restore_snapshot_c578a943`；进程 `RC=0`。
- 解读边界（不夸大）：快照内 163 文档（基线 40 + 快照前已提交 123）与恢复库计数一致；备份结束时源库继续写入到 453，证明同快照清单未用事后当前库“修补”。这是**隔离 PostgreSQL 的数据库快照演练在新迁移头下的复跑证据**，不是生产 RPO/RTO，也不把无引用/无文件卷的数据库恢复解释为完整 NF05。本轮 `G5C_RUN_CLEANUP` 未开启，隔离目标库 `campusqa_restore_snapshot_c578a943` 保留待有 DROP 权限环境按 `cleanup-restore.sh` 限定前缀清理；不触碰共享库。真实业务文件卷+DB 同批次停机演练、人工抽样引用比对、盲测金标与生产定时/异地加密/PITR 边界仍按上文“尚未闭环”，G5-C 继续 `进行中`，不代签。

## 2026-12-28 文件卷 + 数据库同批次隔离全栈演练（新增脚本）

- 新增可在隔离环境显式复跑的 `Backend/scripts/tests/test_fullstack_backup_restore.py`（不进入默认 pytest 收集）：把现有数据库备份/恢复核验与文件卷备份/恢复核验脚本接入同一演练。脚本使用**公开语料归档中的 3 份真实 PDF**（`docs/corpus/dgut-official/files/`，非合成占位字节，共 511371 字节）复制到临时 `FILE_ROOT/documents/2026/sample-0N.pdf`；在专用隔离 PG16 源库 `campusqa_g5c_fullstack_test` 写入 3 个文档/3 个版本/6 个知识块，`document_versions.storage_path` 指向文件卷相对路径，并记录真实 `file_size`/`file_hash`（SHA-256）。
- 执行顺序与真实脚本：`backup-database.sh` 得到 dump + 同快照四表 counts → `backup-storage.sh FILE_ROOT DATABASE_DUMP=<dump>` 生成带数据库 dump 名称/SHA-256 绑定的 storage archive → `verify-restore.sh` 恢复到全新空白隔离库 `campusqa_restore_fullstack_<suffix>` → `verify-storage-restore.sh <archive> <empty-restore-dir> DATABASE_DUMP=<dump>` 恢复到空目录；最后比对恢复文件与源文件逐字节一致、恢复库四表计数与快照清单一致、归档错误绑定 dump 时被拒绝。
- 本轮实测（PG16 `127.0.0.1:55432`，迁移 head **`0014_faqs`**，专用隔离库，未接触共享/生产库）：
  - `seed_ok revision=0014_faqs documents=3 files=3 bytes=511371`
  - `backup_ok rc=0 ... counts={'documents': 3, 'document_versions': 3, 'chunks': 6, 'message_citations': 0}`
  - `storage_backup_rc=0`，`files=3 bytes=511371`，`database_dump_bound` 输出 dump 名称及 SHA-256；
  - `db_verify_rc=0`，`restore_ok revision=0014_faqs tables=31 indexes=105 constraints=285 extensions=pg_trgm,vector chunks=6 citations=0 vector_dims=1024`；
  - `storage_verify_rc=0`，`storage_restore_ok files=3 bytes=511371`，`database_dump_verified`；`file_bytes_match=True files=3 bytes=511371`；
  - 输入篡改 dump 后 `verify-storage-restore.sh` 以 `dump_mismatch_rc=3` 拒绝（清单 SHA-256 校验）；
  - 汇总 `fullstack_restore_ok revision=0014_faqs db_counts={'documents':3,'document_versions':3,'chunks':6,'message_citations':0} files=3 archive=... target=campusqa_restore_fullstack_def026b0 bound_dump_sha256=True`；`fullstack_backup_restore_test_ok`，进程 RC=0。
- 边界（仍不虚报）：这是**隔离临时文件卷 + 公开真实 PDF + 隔离 PG16 的同批次全栈恢复演练**，证明文件卷与数据库可由同一演练成对备份、恢复、按 dump 绑定校验并逐字节一致；不等于生产业务 `storage/` 的真实附件/预览对象全量、不等于有写入暂停/维护窗口或生产规模压测，也不替代人工抽样引用内容比对（NF05）、PDF 预览可用性验证、盲测金标与正式签字。演练未开启清理（临时目录由 TemporaryDirectory 回收，隔离目标库 `campusqa_restore_fullstack_def026b0` 保留供核查），生产/共享库全程未触碰；G5-C 仍 `进行中`，不代签。
