# G5-C 迁移、备份与恢复演练记录

> 状态：**进行中**。本记录只证明本地隔离 PostgreSQL 16 上可执行逻辑备份、校验和生成与恢复验证，不等同生产 RPO/RTO 或正式验收签字；盲测金标复核仍待提供正式标注集。

## 本轮新增

- `Backend/platform/deploy/backup-database.sh`：`pg_dump --format=custom --compress=6 --no-password --lock-wait-timeout=30s`，保留 owner、授权、扩展与迁移版本；生成 `.dump`、`.list`、SHA-256 校验文件；限制备份目录/文件权限（支持生产 `sha256sum/shasum`，测试环境可用 `PYTHON_BIN` 指定 Python hashlib）。
- `Backend/platform/deploy/verify-restore.sh`：仅允许目标库名以 `campusqa_restore_` 开头，防误覆盖业务库；`pg_restore --exit-on-error --single-transaction` 恢复到新建空白库；校验迁移 head、`vector/pg_trgm` 扩展、表/索引/约束数量下限及运行角色 `campusqa_app` 对 `documents` 无 DELETE 权限。
- 脚本使用 libpq 环境变量（PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD 或 `.pgpass`），不在命令行或仓库保存口令。

## 实际演练证据（2026-12-24，本地隔离 PostgreSQL 16.16 + pgvector 0.8.6 + pg_trgm 1.6）

1. 备份源为隔离 `campusqa_ctr_test`（当前迁移链唯一 head `0006_feedbacks_quality`），运行 `backup-database.sh` 返回码 0，产出 custom dump、`.list`、`.sha256` 三文件；checksum、权限与格式均由脚本生成。
2. 通过本机 bootstrap 角色创建独立空白库 `campusqa_restore_drill_*`（未触碰现有四套测试库），执行 `verify-restore.sh <dump> <目标blank库>` 返回码 0，输出：

```text
restore_ok revision=0006_feedbacks_quality tables=18 indexes=62 constraints=165 extensions=pg_trgm,vector
```

3. 恢复保留迁移 head、扩展、18 张业务/迁移表、62 个索引、165 个约束，以及运行角色最小权限边界；备份保留当前表数据/owner/授权而非仅 schema。

## 尚未完成与边界

- 未在生产/准生产独立主机执行定时备份、异地加密存储、保留周期、PITR/WAL 或 RTO/RPO 压测；仅在隔离测试集群实测逻辑备份与单事务恢复。
- 恢复演练脚本依赖同版本 `pg_dump/pg_restore/psql`、目标空白库已由 DBA 创建且含相同角色/扩展；恢复后应用启动、真实问答回归仍需在部署环境执行。
- G5-C 的盲测金标复核需要正式封存题集/金标与双人复核材料，目前未提供，不以合成数据冒充。接口状态仍按 8.4 保持 `TODO`，任务 `进行中`。
