# G5-C 迁移、备份与恢复演练记录

> 状态：**进行中**。本记录只证明本地隔离 PostgreSQL 16 上可执行逻辑备份、校验和生成与恢复验证，不等同生产 RPO/RTO 或正式验收签字；盲测金标复核仍待提供正式标注集。

## 本轮新增

- `Backend/platform/deploy/backup-database.sh`：`pg_dump --format=custom --compress=6 --no-password --lock-wait-timeout=30s`，保留 owner、授权、扩展与迁移版本；生成 `.dump`、`.list`、`.sha256` 与 `.dump.counts` 四文件。行数清单为 `documents`、`document_versions`、`chunks`、`message_citations` 的精确 `count(*)`（无 `message_citations` 表时记 0），四行均为 `key=value`；目录与四类文件一并限制权限（支持生产 `sha256sum/shasum`，测试环境可用 `PYTHON_BIN` 指定 Python hashlib）。
- `Backend/platform/deploy/verify-restore.sh`：仅允许目标库名以 `campusqa_restore_` 开头，防误覆盖业务库；恢复前要求目标库 `public` schema 的 `pg_tables` 表数严格为 0，否则退出非零且不执行 `pg_restore`。随后以 `pg_restore --exit-on-error --single-transaction` 恢复，校验迁移版本、`vector/pg_trgm` 扩展、表/索引/约束数量下限及运行角色 `campusqa_app` 对 `documents` 无 DELETE 权限。
- 恢复后实际查询上述四表行数；默认读取 `${BACKUP_FILE}.counts`（即 `.dump.counts`），兼容 `${BACKUP_FILE%.dump}.counts`，也可用 `COUNTS_FILE` 显式覆盖。清单存在时四项必须完全一致，否则退出非零；清单不存在时打印警告，仍执行非负行数与向量维度核对。非空向量必须全部为 1024 维，无向量时允许并输出 `vector_dims=none`。
- `EXPECTED_REVISION` 是**可选强校验**变量：设置非空时与 `public.alembic_version.version_num` 严格比对，不一致退出 3；未设置时只要求版本表存在且 `version_num` 非空，并在汇总行输出实际版本，不默认绑定 `0006_feedbacks_quality` 或后续版本，避免迁移合并顺序耦合。

## 标准执行命令与连接口径

在 `Backend/platform/deploy` 目录执行。备份时 `PGDATABASE` 指定**源库**；恢复时不设该变量会使用默认 `postgres`：

```bash
PGHOST=127.0.0.1 PGPORT=5432 PGUSER=campusqa_migrate \
  PGDATABASE=campusqa_ctr_test \
  sh backup-database.sh /path/to/backups

# 目标库须由 DBA/bootstrap 预先创建为 campusqa_restore_* 空白库。
PGHOST=127.0.0.1 PGPORT=5432 PGUSER=campusqa_migrate \
  RESTORE_DATABASE=campusqa_restore_xxx \
  sh verify-restore.sh /path/to/backups/campusqa-YYYYMMDDTHHMMSSZ.dump
```

- 密码只通过环境变量 `PGPASSWORD` 或权限受控的 `.pgpass` 提供；`PGHOST/PGPORT/PGUSER` 也按 libpq 环境变量读取，不在命令行或仓库保存口令。
- 对 `verify-restore.sh`，可选 `PGDATABASE` 仅作为 libpq 默认维护连接库（`export PGDATABASE="${PGDATABASE:-postgres}"`），**实际恢复与全部校验始终通过 `-d/--dbname` 针对 `RESTORE_DATABASE` 目标库**。目标库只通过该环境变量指定，没有第二位置参数；标准用法就是上面的 `RESTORE_DATABASE=campusqa_restore_xxx sh verify-restore.sh /path/to/backup.dump`。
- 如需固定迁移版本门禁，可在标准恢复命令前追加 `EXPECTED_REVISION=<明确版本>`；不追加即采用上述“存在、非空并报告实际版本”语义。可用 `COUNTS_FILE=/path/to/backup.dump.counts` 覆盖默认清单位置。

## 实际演练证据（2026-12-24，本地隔离 PostgreSQL 16.16 + pgvector 0.8.6 + pg_trgm 1.6）

1. 专用 CTR 测试库 `campusqa_ctr_test` 在确认其他会话数为 0 后，以迁移账号执行 `DROP SCHEMA public CASCADE`、`CREATE SCHEMA public` 与两个扩展，再从干净库运行 Alembic 到当前唯一 head `0006_feedbacks_quality`。为避免全零计数只走过场，插入明确合成的 1 份文档、1 个版本、1 个 1024 维向量块及 1 条引用；不是个人数据或真实验收语料。
2. 按上述标准命令实跑 `sh backup-database.sh /e/实训/CampusQA-RAG-main/.worktrees/pr15/backups/g5c-review`，`backup_rc=0`，生成 `campusqa-20261224T025632Z.dump`、`.dump.list`、`.dump.sha256`、`.dump.counts`；独立 `Get-FileHash -Algorithm SHA256` 复算结果 `sha256_match=True`。清单原文：

```text
documents=1
document_versions=1
chunks=1
message_citations=1
```

3. 通过本机 bootstrap 角色创建独立空白库 `campusqa_restore_ok_5f1ad339`（OWNER `campusqa_migrate`），未设置 `PGDATABASE` 或 `EXPECTED_REVISION`，执行标准环境变量形式的 `sh verify-restore.sh <dump>`，`verify_unset_expected_rc=0`。真实汇总行：

```text
restore_ok revision=0006_feedbacks_quality tables=18 indexes=62 constraints=165 extensions=pg_trgm,vector chunks=1 citations=1 vector_dims=1024
```

这同时证明未设 `EXPECTED_REVISION` 时会报告实际版本而非默认强绑 0006，且 `.dump.counts` 四项比对通过。恢复保留迁移版本、扩展、18 张业务/迁移表、62 个索引、165 个约束、四表数据及运行角色最小权限边界。

4. 非空白库前置拒绝：在新建 `campusqa_restore_nonempty_5f1ad339` 中仅创建 `nonempty_probe` 表后运行相同恢复命令，返回 7；随后查询仍只有该探针表，证明未执行恢复：

```text
目标库 public schema 非空白（表数=1），拒绝恢复
verify_nonempty_rc=7
post_reject_tables=nonempty_probe
```

5. 显式错误版本强校验：对独立空白库 `campusqa_restore_badrev_5f1ad339` 设置 `EXPECTED_REVISION=9999_bad`，返回 3：

```text
恢复后迁移版本=0006_feedbacks_quality，期望=9999_bad
verify_bad_revision_rc=3
```

6. 清理：CTR 源库合成数据已删除，四表行数回到 0，迁移版本保留为 `0006_feedbacks_quality`。通过 bootstrap 连接依次 DROP 上述三个临时恢复库均失败，真实错误为 `InternalServerError: could not signal for checkpoint: Operation not permitted`；这是当前沙箱 signal 限制。`campusqa_restore_ok_5f1ad339`、`campusqa_restore_nonempty_5f1ad339`、`campusqa_restore_badrev_5f1ad339` 仍待主代理或具备权限的环境清理，不记为已清理。

## 尚未完成与边界

- **未包含文件卷同批次备份与恢复验证**：本次 custom dump 不覆盖 `storage/` 中的原件与预览 PDF 文件，未做数据库与文件卷同批次一致性、缺失对象核对或恢复后预览可用性验证（对应 05 L524、02 L375 的文件卷要求）。不得把数据库恢复成功解释为文件附件也可恢复、可预览。
- 虽自动核对了四表行数、备份/恢复清单一致性与 1024 维向量，**未完成人工抽样引用内容比对**，未逐条核验引用快照、原文与预览定位，故不满足 01 NF05 的“抽样引用”要求。
- 未在生产/准生产独立主机执行定时备份、异地加密存储、保留周期、PITR/WAL 或 RTO/RPO 压测；仅在隔离测试集群实测逻辑备份与单事务恢复。
- 恢复演练脚本依赖同版本 `pg_dump/pg_restore/psql`、目标空白库已由 DBA 创建，且集群含相同角色与扩展安装文件；恢复后应用启动、真实问答回归仍需在部署环境执行。
- G5-C 的盲测金标复核需要正式封存题集/金标与双人复核材料，目前未提供，不以合成数据冒充。**当前演练不得作为满足完整 NF05 的证据**。接口状态仍按 8.4 保持 `TODO`，任务 `进行中`，跨阶段提前启动准备，待项目负责人确认放行。
