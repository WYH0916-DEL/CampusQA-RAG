#!/usr/bin/env sh
# 将备份恢复到已创建的空白演练库，并校验迁移版本、表/索引/约束、角色权限与数据计数。
# 绝不针对已有业务库执行；RESTORE_DATABASE 必须以 campusqa_restore_ 开头。
# 恢复后核验失败时严禁在该库原地重跑或手工删表；用 cleanup-restore.sh 清理后换新空白库重跑。
set -eu

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:=postgres}"
: "${PGUSER:?请设置具备恢复权限的 PGUSER}"
: "${RESTORE_DATABASE:?请设置新建空白恢复库 campusqa_restore_*}"
export PGHOST PGPORT PGDATABASE PGUSER
case "$RESTORE_DATABASE" in
  campusqa_restore_*) ;;
  *) echo "RESTORE_DATABASE 必须以 campusqa_restore_ 开头，拒绝潜在覆盖" >&2; exit 2;;
esac
BACKUP_FILE="${1:?用法: RESTORE_DATABASE=campusqa_restore_xxx sh verify-restore.sh /path/to/backup.dump}"
EXPECTED_REVISION="${EXPECTED_REVISION:-}"
STAGE="prepare"
on_exit() {
  rc=$?
  if [ "$rc" -ne 0 ] && [ "$STAGE" != "prepare" ] && [ "$STAGE" != "done" ]; then
    echo "恢复/核验失败，目标库 $RESTORE_DATABASE 可能已含数据。禁止原地二次恢复或手工删表；先执行 sh cleanup-restore.sh $RESTORE_DATABASE（无权限交 DBA），排查备份与预期后换新空白目标重跑。" >&2
  fi
}
trap on_exit 0

psql_val() { psql -X -v ON_ERROR_STOP=1 -w -d "$RESTORE_DATABASE" -Atq -c "$1"; }
TABLES_BEFORE="$(psql_val "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public'")"
if [ "$TABLES_BEFORE" != "0" ]; then
  echo "目标库 public schema 非空白（表数=$TABLES_BEFORE），拒绝恢复" >&2
  exit 7
fi

STAGE="restore"
pg_restore --exit-on-error --single-transaction --no-password \
  --dbname="$RESTORE_DATABASE" "$BACKUP_FILE"
STAGE="verify"

REVISION="$(psql_val "SELECT version_num FROM public.alembic_version")"
if [ -n "$EXPECTED_REVISION" ]; then
  if [ "$REVISION" != "$EXPECTED_REVISION" ]; then
    echo "恢复后迁移版本=$REVISION，期望=$EXPECTED_REVISION" >&2
    exit 3
  fi
  echo "已按 EXPECTED_REVISION 强校验迁移版本=$REVISION" >&2
elif [ -z "$REVISION" ]; then
  echo "恢复后 public.alembic_version.version_num 为空" >&2
  exit 3
else
  echo "提示：未设置 EXPECTED_REVISION，跳过指定迁移版本强校验（实际恢复迁移版本=$REVISION）" >&2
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

restored_count() {
  table="$1"
  if [ "$table" = "message_citations" ]; then
    present="$(psql_val "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public' AND tablename='message_citations'")"
    if [ "$present" = "0" ]; then
      printf '0\n'
      return 0
    fi
  fi
  psql_val "SELECT count(*) FROM public.$table"
}
DOCUMENTS="$(restored_count documents)"
DOCUMENT_VERSIONS="$(restored_count document_versions)"
CHUNKS="$(restored_count chunks)"
MESSAGE_CITATIONS="$(restored_count message_citations)"
for count in "$DOCUMENTS" "$DOCUMENT_VERSIONS" "$CHUNKS" "$MESSAGE_CITATIONS"; do
  case "$count" in
    ''|*[!0-9]*) echo "恢复后行数不是非负整数: $count" >&2; exit 8;;
  esac
done

if [ -n "${COUNTS_FILE:-}" ]; then
  COUNTS_PATH="$COUNTS_FILE"
elif [ -f "${BACKUP_FILE}.counts" ]; then
  COUNTS_PATH="${BACKUP_FILE}.counts"
else
  COUNTS_PATH="${BACKUP_FILE%.dump}.counts"
fi
if [ -f "$COUNTS_PATH" ]; then
  EXPECTED_DOCUMENTS=""
  EXPECTED_DOCUMENT_VERSIONS=""
  EXPECTED_CHUNKS=""
  EXPECTED_MESSAGE_CITATIONS=""
  while IFS='=' read -r key value || [ -n "$key" ]; do
    case "$key" in
      documents) EXPECTED_DOCUMENTS="$value";;
      document_versions) EXPECTED_DOCUMENT_VERSIONS="$value";;
      chunks) EXPECTED_CHUNKS="$value";;
      message_citations) EXPECTED_MESSAGE_CITATIONS="$value";;
    esac
  done < "$COUNTS_PATH"
  for expected in "$EXPECTED_DOCUMENTS" "$EXPECTED_DOCUMENT_VERSIONS" "$EXPECTED_CHUNKS" "$EXPECTED_MESSAGE_CITATIONS"; do
    case "$expected" in
      ''|*[!0-9]*) echo "行数清单缺少有效的四项非负整数: $COUNTS_PATH" >&2; exit 8;;
    esac
  done
  if [ "$DOCUMENTS" -ne "$EXPECTED_DOCUMENTS" ] || \
     [ "$DOCUMENT_VERSIONS" -ne "$EXPECTED_DOCUMENT_VERSIONS" ] || \
     [ "$CHUNKS" -ne "$EXPECTED_CHUNKS" ] || \
     [ "$MESSAGE_CITATIONS" -ne "$EXPECTED_MESSAGE_CITATIONS" ]; then
    echo "恢复后行数与备份清单不一致: actual documents=$DOCUMENTS document_versions=$DOCUMENT_VERSIONS chunks=$CHUNKS message_citations=$MESSAGE_CITATIONS; expected documents=$EXPECTED_DOCUMENTS document_versions=$EXPECTED_DOCUMENT_VERSIONS chunks=$EXPECTED_CHUNKS message_citations=$EXPECTED_MESSAGE_CITATIONS" >&2
    exit 8
  fi
else
  echo "警告: 未找到行数清单 $COUNTS_PATH；仅执行非负行数与向量维度核对" >&2
fi

VECTOR_DIMS="$(psql_val "SELECT coalesce(string_agg(DISTINCT d::text, ',' ORDER BY d::text), '') FROM (SELECT vector_dims(embedding) AS d FROM public.chunks WHERE embedding IS NOT NULL) t")"
if [ -n "$VECTOR_DIMS" ] && [ "$VECTOR_DIMS" != "1024" ]; then
  echo "恢复后向量维度异常: $VECTOR_DIMS（只允许 1024 或无向量）" >&2
  exit 9
fi

echo "restore_ok revision=$REVISION tables=$TABLES indexes=$INDEXES constraints=$CONSTRAINTS extensions=$EXTENSIONS chunks=$CHUNKS citations=$MESSAGE_CITATIONS vector_dims=${VECTOR_DIMS:-none}"
STAGE="done"
