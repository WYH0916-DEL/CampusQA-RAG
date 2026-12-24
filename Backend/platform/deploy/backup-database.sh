#!/usr/bin/env sh
# CampusQA PostgreSQL 逻辑备份（custom format，保留 owner/权限/扩展/迁移版本）。
# 必需环境：PGHOST/PGPORT/PGDATABASE/PGUSER，以及 PGPASSWORD 或 ~/.pgpass。
set -eu
umask 077

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:?请设置 PGDATABASE}"
: "${PGUSER:?请设置 PGUSER}"
BACKUP_DIR="${1:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/campusqa-${STAMP}.dump"

pg_dump --format=custom --compress=6 --no-password --lock-wait-timeout=30s \
  --file="$FILE"
pg_restore --list "$FILE" > "${FILE}.list"
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$FILE" > "${FILE}.sha256"
elif command -v shasum >/dev/null 2>&1; then
  shasum -a 256 "$FILE" > "${FILE}.sha256"
elif [ -n "${PYTHON_BIN:-}" ]; then
  "$PYTHON_BIN" -c 'import hashlib,sys; p=sys.argv[1]; print(hashlib.sha256(open(p,"rb").read()).hexdigest()+"  "+p)' \
    "$FILE" > "${FILE}.sha256"
elif command -v python3 >/dev/null 2>&1; then
  python3 -c 'import hashlib,sys; p=sys.argv[1]; print(hashlib.sha256(open(p,"rb").read()).hexdigest()+"  "+p)' \
    "$FILE" > "${FILE}.sha256"
elif command -v python >/dev/null 2>&1; then
  python -c 'import hashlib,sys; p=sys.argv[1]; print(hashlib.sha256(open(p,"rb").read()).hexdigest()+"  "+p)' \
    "$FILE" > "${FILE}.sha256"
else
  echo "缺少 sha256sum/shasum/python，无法生成校验和" >&2
  exit 1
fi
if command -v chmod >/dev/null 2>&1; then
  chmod 600 "$FILE" "${FILE}.list" "${FILE}.sha256"
fi
echo "$FILE"
