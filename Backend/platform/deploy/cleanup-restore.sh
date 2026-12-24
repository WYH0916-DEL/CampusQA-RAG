#!/usr/bin/env sh
# 清理演练/恢复隔离库。只接受严格 campusqa_restore_<安全字符> 名称。
# 在 postgres 等维护库执行，无 DROP DATABASE 权限时须交由 DBA 执行同等 SQL。
set -eu

DB_NAME="${1:?用法: sh cleanup-restore.sh <campusqa_restore_目标库>}"
case "$DB_NAME" in
  campusqa_restore_?*) ;;
  *) echo "拒绝清理: 目标库必须以 campusqa_restore_ 开头且有非空后缀" >&2; exit 2;;
esac
case "$DB_NAME" in
  *[!A-Za-z0-9_]*) echo "拒绝清理: 库名只允许字母、数字和下划线" >&2; exit 2;;
esac

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:=postgres}"
: "${PGUSER:?请设置具备 DROP DATABASE 权限的 PGUSER}"
export PGHOST PGPORT PGDATABASE PGUSER
# 避免异常锁等待无限占用清理会话；调用者可通过环境变量调整。
PGOPTIONS="${PGOPTIONS:+$PGOPTIONS }-c statement_timeout=${CLEANUP_TIMEOUT_MS:-30000}"
export PGOPTIONS

psql_admin() { psql -X -v ON_ERROR_STOP=1 -w -d "$PGDATABASE" "$@"; }

if FORCE_OUTPUT="$(psql_admin -q -c "DROP DATABASE IF EXISTS \"$DB_NAME\" WITH (FORCE);" 2>&1)"; then
  echo "cleanup_ok database=$DB_NAME mode=force"
  exit 0
fi

echo "WITH (FORCE) 清理失败: $DB_NAME" >&2
printf '%s\n' "$FORCE_OUTPUT" >&2
case "$FORCE_OUTPUT" in
  *"syntax error"*) ;;
  *) echo "cleanup_failed database=$DB_NAME（非语法错误，不盲目终止连接或重试）：请由 DBA/管理员在维护库执行 DROP DATABASE \"$DB_NAME\" WITH (FORCE)" >&2; exit 1;;
esac

echo "当前 psql/服务器不支持 FORCE 语法，改用终止残留连接后普通 DROP" >&2
if psql_admin -q -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$DB_NAME' AND pid<>pg_backend_pid();" >/dev/null 2>&1 && \
   psql_admin -q -c "DROP DATABASE IF EXISTS \"$DB_NAME\";" >/dev/null; then
  echo "cleanup_ok database=$DB_NAME mode=terminate_then_drop"
  exit 0
fi
echo "cleanup_failed database=$DB_NAME：请由 DBA/管理员在维护库执行 DROP DATABASE" >&2
exit 1
