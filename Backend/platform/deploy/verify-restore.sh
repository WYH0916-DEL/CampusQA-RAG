#!/usr/bin/env sh
# 将备份恢复到已创建的空白演练库，并校验迁移版本、表/索引/约束、角色权限与数据计数。
# 绝不针对已有业务库执行；RESTORE_DATABASE 必须以 campusqa_restore_ 开头。
set -eu

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:?请设置 PGUSER 对应的维护连接库，例如 postgres}"
: "${PGUSER:?请设置具备恢复权限的 PGUSER}"
: "${RESTORE_DATABASE:?请设置新建空白恢复库 campusqa_restore_*}"
case "$RESTORE_DATABASE" in
  campusqa_restore_*) ;;
  *) echo "RESTORE_DATABASE 必须以 campusqa_restore_ 开头，拒绝潜在覆盖" >&2; exit 2;;
esac
BACKUP_FILE="${1:?用法: verify-restore.sh <backup.dump>}"
EXPECTED_REVISION="${EXPECTED_REVISION:-0006_feedbacks_quality}"

pg_restore --exit-on-error --single-transaction --no-password \
  --dbname="$RESTORE_DATABASE" "$BACKUP_FILE"

psql_val() { psql -X -v ON_ERROR_STOP=1 -w -d "$RESTORE_DATABASE" -Atq -c "$1"; }
REVISION="$(psql_val "SELECT version_num FROM public.alembic_version")"
if [ "$REVISION" != "$EXPECTED_REVISION" ]; then
  echo "恢复后迁移版本=$REVISION，期望=$EXPECTED_REVISION" >&2
  exit 3
fi
EXTENSIONS="$(psql_val "SELECT string_agg(extname,',' ORDER BY extname) FROM pg_extension WHERE extname IN ('vector','pg_trgm')")"
if [ "$EXTENSIONS" != "pg_trgm,vector" ]; then
  echo "恢复后扩展不完整: $EXTENSIONS" >&2
  exit 4
fi
TABLES="$(psql_val "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public'")"
INDEXES="$(psql_val "SELECT count(*) FROM pg_catalog.pg_indexes WHERE schemaname='public'")"
CONSTRAINTS="$(psql_val "SELECT count(*) FROM pg_catalog.pg_constraint c JOIN pg_catalog.pg_class r ON r.oid=c.conrelid JOIN pg_catalog.pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND c.contype IN ('c','f','u','p')")"
if [ "$TABLES" -lt 18 ] || [ "$INDEXES" -lt 60 ] || [ "$CONSTRAINTS" -lt 160 ]; then
  echo "恢复结构不完整 tables=$TABLES indexes=$INDEXES constraints=$CONSTRAINTS" >&2
  exit 5
fi
RUNTIME_DOC_DELETE="$(psql_val "SELECT has_table_privilege('campusqa_app','public.documents','DELETE')")"
if [ "$RUNTIME_DOC_DELETE" != "f" ]; then
  echo "恢复后 campusqa_app 对 documents 权限异常" >&2
  exit 6
fi
echo "restore_ok revision=$REVISION tables=$TABLES indexes=$INDEXES constraints=$CONSTRAINTS extensions=$EXTENSIONS"
