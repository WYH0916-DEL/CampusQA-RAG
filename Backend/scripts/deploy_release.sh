#!/usr/bin/env bash
# CampusQA-RAG 生产原子发布器（root 属主，管理员在服务器一次性安装维护；CI 只调用不覆盖）。
# 调用方式：sudo -n /usr/local/sbin/campusqa-deploy /tmp/campusqa-release-<sha>-<run_id>.tar.gz <40位sha>
# 边界：迁移必须先向后兼容（expand/contract 第一阶段），脚本绝不执行数据库 downgrade；
# 健康检查或重启失败只回滚代码软链接与 DEPLOYED_SHA，回滚健康同样轮询验证。

set -euo pipefail

readonly EXPECTED_SCRIPT="/usr/local/sbin/campusqa-deploy"
readonly BASE="/var/www/campusqa"
readonly RELEASES="$BASE/releases"
readonly MIRROR="https://mirrors.aliyun.com/pypi/simple/"

fail_early() {
  echo "ERROR: $1" >&2
  exit 2
}

[ "$(id -u)" -eq 0 ] || fail_early "must run as root (via restricted sudo)"
[ "$#" -eq 2 ] || fail_early "Usage: $0 <release.tar.gz> <commit_sha>"

SELF_REAL="$(realpath "$0")"
[ "$SELF_REAL" = "$EXPECTED_SCRIPT" ] || fail_early "must execute installed root script $EXPECTED_SCRIPT"
[ "$(stat -c %u "$SELF_REAL")" = "0" ] || fail_early "root script must be owned by root"
if find "$SELF_REAL" -perm /022 -print -quit | grep -q .; then
  fail_early "root script must not be group/world writable"
fi

SHA="$2"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || fail_early "invalid commit sha format"

RAW_ARCHIVE="$1"
[ ! -L "$RAW_ARCHIVE" ] || fail_early "archive must not be a symlink"
REAL_ARCHIVE="$(realpath "$RAW_ARCHIVE")"
[[ "$REAL_ARCHIVE" =~ ^/tmp/campusqa-release-[0-9a-f]{40}-[0-9]+\.tar\.gz$ ]] || fail_early "archive path not allowed"
ARCHIVE_OWNER="$(stat -c %u "$REAL_ARCHIVE")"
DEPLOY_UID="$(id -u deploy 2>/dev/null || echo -1)"
if [ "$ARCHIVE_OWNER" != "0" ] && [ "$ARCHIVE_OWNER" != "$DEPLOY_UID" ]; then
  fail_early "archive owner must be root or deploy"
fi

SUM_FILE="${REAL_ARCHIVE}.sha256"
[ -f "$SUM_FILE" ] && [ ! -L "$SUM_FILE" ] || fail_early "sha256 sidecar missing or symlink"
(cd /tmp && sha256sum -c --strict "$(basename "$SUM_FILE")") || fail_early "archive sha256 mismatch"

for required_env in /etc/campusqa/migrate.env /etc/campusqa/ctr.env /etc/campusqa/user.env; do
  [ -f "$required_env" ] || fail_early "$required_env missing"
done
if find /etc/campusqa/migrate.env -perm /022 -print -quit | grep -q .; then
  fail_early "migrate.env must not be group/world writable"
fi

mkdir -p "$RELEASES" /run/lock
exec 9>/run/lock/campusqa-deploy.lock
flock -w 60 9 || fail_early "deploy lock timeout"

RELEASE_DIR="$RELEASES/$SHA"
PREV_BACKEND_LINK="$(readlink "$BASE/Backend" 2>/dev/null || true)"
PREV_DIST_LINK="$(readlink "$BASE/Frontend/dist" 2>/dev/null || true)"
[ -n "$PREV_BACKEND_LINK" ] && [ -n "$PREV_DIST_LINK" ] || fail_early "current symlinks missing"
PREV_RELEASE_DIR="$(readlink -f "$BASE/Backend")"
PREV_RELEASE_DIR="${PREV_RELEASE_DIR%/Backend}"
[ -d "$PREV_RELEASE_DIR" ] || fail_early "previous release dir missing"
PREV_SHA="$(cat "$BASE/DEPLOYED_SHA" 2>/dev/null || true)"
if [[ ! "$PREV_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  PREV_SHA="$(basename "$PREV_RELEASE_DIR")"
fi

CREATED_RELEASE=0
SWITCHED=0

atomic_link() {
  local target="$1" link="$2" tmp="$2.lnk.$$"
  ln -s "$target" "$tmp"
  mv -Tf "$tmp" "$link"
}

write_deployed_sha() {
  local value="$1"
  printf '%s\n' "$value" > "$BASE/DEPLOYED_SHA.tmp.$$"
  mv -f "$BASE/DEPLOYED_SHA.tmp.$$" "$BASE/DEPLOYED_SHA"
  chmod 0644 "$BASE/DEPLOYED_SHA"
}

poll_health() {
  local ok=0
  for _ in $(seq 1 45); do
    if curl -fsS -m 3 http://127.0.0.1:8101/livez >/dev/null 2>&1 \
       && curl -fsS -m 3 http://127.0.0.1:8102/livez >/dev/null 2>&1 \
       && curl -fsS -m 3 http://127.0.0.1/api/v1/health >/dev/null 2>&1 \
       && curl -fsS -m 3 http://127.0.0.1/ >/dev/null 2>&1; then
      ok=1
      break
    fi
    sleep 1
  done
  [ "$ok" -eq 1 ]
}

rollback_and_exit() {
  local reason="$1"
  set +e
  echo "ERROR: rolling back to previous release $PREV_SHA ($reason)" >&2
  atomic_link "$PREV_BACKEND_LINK" "$BASE/Backend"
  atomic_link "$PREV_DIST_LINK" "$BASE/Frontend/dist"
  write_deployed_sha "$PREV_SHA"
  systemctl restart campusqa-user.service campusqa-ctr.service
  local restart_rc=$?
  systemctl reload nginx
  local health_ok=1
  if [ "$restart_rc" -eq 0 ] && poll_health; then
    health_ok=1
  else
    health_ok=0
  fi
  SWITCHED=0
  if [ "$CREATED_RELEASE" -eq 1 ] && [ "$(readlink -f "$BASE/Backend")" != "$RELEASE_DIR/Backend" ]; then
    case "$RELEASE_DIR" in "$RELEASES"/*) rm -rf -- "$RELEASE_DIR" ;; esac
  fi
  if [ "$health_ok" -eq 1 ]; then
    echo "ROLLBACK_RESULT=OK reason=$reason restored_sha=$PREV_SHA" >&2
  else
    echo "ROLLBACK_RESULT=FAILED reason=$reason restored_sha=$PREV_SHA (manual intervention required)" >&2
  fi
  exit 1
}

cleanup_on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "$CREATED_RELEASE" -eq 1 ] && [ "$SWITCHED" -eq 0 ]; then
    if [ -d "$RELEASE_DIR" ] && [ "$(readlink -f "$BASE/Backend")" != "$RELEASE_DIR/Backend" ]; then
      case "$RELEASE_DIR" in "$RELEASES"/*) rm -rf -- "$RELEASE_DIR" ;; esac
    fi
  fi
  if [ -n "${REAL_ARCHIVE:-}" ] && [[ "$REAL_ARCHIVE" =~ ^/tmp/campusqa-release-[0-9a-f]{40}-[0-9]+\.tar\.gz$ ]]; then
    rm -f -- "$REAL_ARCHIVE" "$REAL_ARCHIVE.sha256"
  fi
}
trap cleanup_on_exit EXIT

# 不可变同 SHA 幂等重试：绝不 mv 正在运行或已存在的发布目录；直接复用并在健康失败时回滚软链。
if [ -e "$RELEASE_DIR" ]; then
  [ -d "$RELEASE_DIR/Backend" ] && [ -f "$RELEASE_DIR/Frontend/dist/index.html" ] \
    || fail_early "existing release dir is corrupt: $RELEASE_DIR"
  echo "REUSE_IMMUTABLE_RELEASE sha=$SHA"
else
  CREATED_RELEASE=1
  mkdir -p "$RELEASE_DIR"
  # tar 成员安全校验：拒绝绝对路径、.. 路径分量、软链与硬链接（防解包越界）
  python3 - "$REAL_ARCHIVE" <<'PY'
import sys, tarfile

with tarfile.open(sys.argv[1], "r:gz") as tf:
    for m in tf.getmembers():
        name = m.name.replace("\\", "/")
        parts = [p for p in name.split("/") if p]
        if name.startswith("/") or ".." in parts or m.issym() or m.islnk():
            raise SystemExit(f"unsafe tar member: {name}")
PY
  tar -xzf "$REAL_ARCHIVE" -C "$RELEASE_DIR" --no-same-owner
  [ -d "$RELEASE_DIR/Backend/ctr-client" ] && [ -f "$RELEASE_DIR/Frontend/dist/index.html" ] \
    || fail_early "archive layout invalid"

  export UV_PYTHON_INSTALL_DIR=/opt/uv-python
  export PATH="/usr/local/bin:$PATH"
  export UV_HTTP_TIMEOUT=120
  for svc in ctr-client user-client; do
    SVC_DIR="$RELEASE_DIR/Backend/$svc"
    uv venv "$SVC_DIR/.venv" --python 3.13 --clear >/dev/null
    if [ "$svc" = "ctr-client" ]; then
      uv pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
        "$SVC_DIR" "$RELEASE_DIR/Backend/shared" "$RELEASE_DIR/Backend/platform" alembic uvicorn >/dev/null
    else
      uv pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
        "$SVC_DIR" "$RELEASE_DIR/Backend/shared" "$RELEASE_DIR/Backend/platform" uvicorn >/dev/null
    fi
    # 在最终目录直接构建且原地验证控制台脚本 shebang，杜绝移动 venv 造成 ENOENT。
    "$SVC_DIR/.venv/bin/uvicorn" --version >/dev/null
  done

  mkdir -p /var/www/campusqa/shared-storage
  if [ -d "$PREV_RELEASE_DIR/ctr-client/storage" ]; then
    cp -rn "$PREV_RELEASE_DIR/ctr-client/storage/." /var/www/campusqa/shared-storage/ 2>/dev/null || true
  fi
  if [ -f /etc/campusqa/ctr.env ]; then
    sed -i '/^FILE_ROOT=/d' /etc/campusqa/ctr.env
    printf 'FILE_ROOT=/var/www/campusqa/shared-storage\n' >> /etc/campusqa/ctr.env
  fi

  # 可选管理员预迁移备份钩子：仅允许 root 属主且非组/他人可写的 /etc/campusqa/deploy-policy.env 提供。
  if [ -f /etc/campusqa/deploy-policy.env ] && [ "$(stat -c %u /etc/campusqa/deploy-policy.env)" = "0" ] \
     && ! find /etc/campusqa/deploy-policy.env -perm /022 -print -quit | grep -q .; then
    set -a
    # shellcheck disable=SC1091
    . /etc/campusqa/deploy-policy.env
    set +a
    if [ -n "${PRE_MIGRATION_BACKUP_CMD:-}" ]; then
      echo "RUNNING_ADMIN_PRE_MIGRATION_BACKUP"
      bash -c "$PRE_MIGRATION_BACKUP_CMD" || fail_early "admin pre-migration backup failed"
    fi
  fi

  # 迁移失败绝不触碰软链接与运行中服务；绝不执行 downgrade。
  export MIGRATE_ENV_FILE=/etc/campusqa/migrate.env
  export REL_BACKEND="$RELEASE_DIR/Backend"
  if ! "$RELEASE_DIR/Backend/ctr-client/.venv/bin/python" - <<'PY'
import os, subprocess, sys
from dotenv import dotenv_values

env = {k: v for k, v in dotenv_values(os.environ["MIGRATE_ENV_FILE"]).items() if v is not None}
merged = {**os.environ, **env}
backend = os.environ["REL_BACKEND"]
p = subprocess.run(
    [sys.executable, "-m", "alembic", "-c", f"{backend}/alembic.ini", "upgrade", "head"],
    cwd=backend, env=merged, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
if p.returncode != 0:
    print(p.stdout[-3000:], file=sys.stderr)
sys.exit(p.returncode)
PY
  then
    fail_early "alembic upgrade head failed; previous release still running"
  fi

  # 切换前用真实环境文件预检两端 Settings（提前暴露 URL 白名单/配置错误，不进切换）。
  for pair in "ctr-client:ctr.env" "user-client:user.env"; do
    svc="${pair%%:*}"; ef="${pair##*:}"
    export SVC_DIR="$RELEASE_DIR/Backend/$svc" ENV_FILE_PATH="/etc/campusqa/$ef"
    "$RELEASE_DIR/Backend/$svc/.venv/bin/python" - <<'PY'
import os
from dotenv import dotenv_values
from app.core.config import Settings
vals = {k: v for k, v in dotenv_values(os.environ["ENV_FILE_PATH"]).items() if v is not None}
for k, v in vals.items():
    os.environ[k] = v
Settings(_env_file=None)
PY
  done

  chown -R campusqa:campusqa "$RELEASE_DIR"
fi

switch_to_and_restart() {
  atomic_link "$RELEASE_DIR/Backend" "$BASE/Backend"
  atomic_link "$RELEASE_DIR/Frontend/dist" "$BASE/Frontend/dist"
  write_deployed_sha "$SHA"
  SWITCHED=1
  if ! systemctl restart campusqa-user.service campusqa-ctr.service; then
    rollback_and_exit "systemd_restart_failed"
  fi
  systemctl reload nginx || true
  if ! poll_health; then
    rollback_and_exit "health_check_failed"
  fi
}

switch_to_and_restart

# 清理旧发布目录：仅纯 40 位十六进制非软链目录，保留最近 3 个且绝不删当前运行目录。
CURRENT_REL="$(readlink -f "$BASE/Backend")"
mapfile -t OLD_DIRS < <(ls -1dt "$RELEASES"/* 2>/dev/null | grep -E '/[0-9a-f]{40}$' || true)
count=0
for d in "${OLD_DIRS[@]}"; do
  base_name="$(basename "$d")"
  [[ "$base_name" =~ ^[0-9a-f]{40}$ ]] || continue
  [ ! -L "$d" ] || continue
  case "$d" in "$RELEASES"/*) ;; *) continue ;; esac
  count=$((count + 1))
  if [ "$count" -le 3 ] || [ "$d" = "$CURRENT_REL" ]; then
    continue
  fi
  rm -rf -- "$d"
done

trap - EXIT
cleanup_on_exit
echo "DEPLOY_OK sha=$SHA previous=$PREV_SHA release=$RELEASE_DIR"
exit 0
