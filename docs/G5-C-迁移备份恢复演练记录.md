# G5-C 迁移、备份与恢复演练记录

> 状态：**进行中**。本记录只证明本地隔离 PostgreSQL 16 上的逻辑备份、同快照计数清单、隔离恢复和清理护栏行为，不等同生产 RPO/RTO、文件卷可恢复性或正式验收签字；盲测金标复核仍待提供正式标注集。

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

- **未包含文件卷同批次备份与恢复验证**：custom dump 不覆盖 `storage/` 中的原件与预览 PDF，未做数据库与文件卷同批次一致性、缺失对象核对或恢复后预览可用性验证（对应 05 L524、02 L375 的文件卷要求）。不得把数据库恢复成功解释为附件也可恢复、可预览。
- 虽自动核对四表行数、同快照清单一致性与 1024 维向量，**未完成人工抽样引用内容比对**，未逐条核验引用快照、原文与预览定位，不满足 01 NF05 的“抽样引用”要求。
- 未在生产/准生产独立主机执行定时备份、异地加密存储、保留周期、PITR/WAL 或 RTO/RPO 压测；并发测试仅证明数据库快照内 dump 与四表清单一致，不替代生产窗口与性能验证。
- 恢复依赖同版本 `pg_dump/pg_restore/psql`、目标空白库已由 DBA 创建，且集群含相同角色与扩展安装文件；恢复后应用启动与真实问答回归仍需部署环境执行。
- G5-C 盲测金标复核需要正式封存题集/金标与双人复核材料，目前未提供，不以合成数据冒充。**当前演练不得作为满足完整 NF05 的证据**。接口状态仍按 8.4 保持 `TODO`，任务 `进行中`，跨阶段提前启动准备，待项目负责人确认放行。


## 补充说明（PR #15 复核暂缓期整改）

- **放行时间**：按项目负责人要求，本 PR 留到 **2026-12-25 中期检查之后**再合入，G5-C 保持 `进行中`，接口 CSV 保持 `TODO`。
- **`EXPECTED_REVISION` 默认行为**：代码默认 `EXPECTED_REVISION` 为空时**不会**锁定校验 `0006_feedbacks_quality` 等特定版本，仅校验 `public.alembic_version.version_num` 非空，并在 stderr 打印提示行：`提示：未设置 EXPECTED_REVISION，跳过指定迁移版本强校验（实际恢复迁移版本=...）`；设置非空时才严格比对指定版本（不符 exit 3）。
- **本地清理 DROP 未完成披露**：本机临时 PostgreSQL 二进制环境（受沙箱补丁限制）执行 `cleanup-restore.sh` 的真实 `DROP DATABASE`（无论 `WITH (FORCE)` 还是普通 `DROP DATABASE`）均报 `could not signal for checkpoint: Operation not permitted` 或挂起超时，因此**本地尚未跑通真实删除隔离库这一步闭环**；已验证非前缀/非法名称拒绝守卫与脚本语法，正常 PG16 环境下的“备份→恢复→核验→真实 DROP 清理”全闭环留待中期后环境具备条件时补跑并贴证据。
