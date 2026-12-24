#!/usr/bin/env sh
# CampusQA PostgreSQL 逻辑备份（custom format，保留 owner/权限/扩展/迁移版本）。
# 必需环境：PGHOST/PGDATABASE/PGUSER，以及 PGPASSWORD 或 ~/.pgpass；PGPORT 默认 5432。
set -eu
umask 077

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:?请设置 PGDATABASE}"
: "${PGUSER:?请设置 PGUSER}"
export PGHOST PGPORT PGDATABASE PGUSER
BACKUP_DIR="${1:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/campusqa-${STAMP}.dump"

pg_dump --format=custom --compress=6 --no-password --lock-wait-timeout=30s \
  --dbname="$PGDATABASE" --file="$FILE"
pg_restore --list "$FILE" > "${FILE}.list"

psql_source() { psql -X -v ON_ERROR_STOP=1 -w -d "$PGDATABASE" -Atq -c "$1"; }
source_count() {
  table="$1"
  if [ "$table" = "message_citations" ]; then
    present="$(psql_source "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname='public' AND tablename='message_citations'")"
    if [ "$present" = "0" ]; then
      printf '0\n'
      return 0
    fi
  fi
  psql_source "SELECT count(*) FROM public.$table"
}
DOCUMENTS="$(source_count documents)"
DOCUMENT_VERSIONS="$(source_count document_versions)"
CHUNKS="$(source_count chunks)"
MESSAGE_CITATIONS="$(source_count message_citations)"
{
  printf 'documents=%s\n' "$DOCUMENTS"
  printf 'document_versions=%s\n' "$DOCUMENT_VERSIONS"
  printf 'chunks=%s\n' "$CHUNKS"
  printf 'message_citations=%s\n' "$MESSAGE_CITATIONS"
} > "${FILE}.counts"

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
  chmod 600 "$FILE" "${FILE}.list" "${FILE}.sha256" "${FILE}.counts"
fi
echo "$FILE"
