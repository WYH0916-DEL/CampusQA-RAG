#!/usr/bin/env bash
# CampusQA-RAG 生产原子发布器（root 属主，管理员一次性安装维护；CI 只调用不覆盖）。
# 安全边界设计：
#   1) deploy 上传的归档与 sha256 只是完整性校验，不能当来源可信证明；
#      因此 tar 解包、venv 创建、PEP 517 构建与 uv pip install 全部在 deploy 降权子进程（env -i）执行；
#   2) 构建完成后 root 只做纯文件元数据操作（收回 root:root、规范 0755/0644、校验零组/他人可写）；
#      alembic 迁移与 Settings 预检同样放进 campusqa 降权子进程（env -i）执行，root 绝不执行归档内 Python；
#   3) root 脚本自身与 uv/python 解释器二进制及其全部祖先目录必须 root 属主且非组/他人可写，防目录链提权；
#   4) /etc/campusqa/deploy-policy.env 与其 PRE_MIGRATION_BACKUP_CMD 等价于 root 权限，只允许 root 维护。
# 迁移边界：只执行向后兼容的 alembic upgrade head，绝不执行 downgrade；回滚只回代码与指针并复验健康。

set -euo pipefail

readonly EXPECTED_SCRIPT="/usr/local/sbin/campusqa-deploy"
readonly BASE="/var/www/campusqa"
readonly RELEASES="$BASE/releases"
readonly MIRROR="https://mirrors.aliyun.com/pypi/simple/"
readonly BUILD_USER="deploy"

fail_early() {
  echo "ERROR: $1" >&2
  exit 2
}

assert_root_owned_ancestors() {
  local dir="$1" cur
  [ -n "$dir" ] || fail_early "ancestor start dir empty"
  cur="$(realpath "$dir")"
  while :; do
    [ -d "$cur" ] || fail_early "ancestor directory missing: $cur"
    [ "$(stat -L -c %u "$cur")" = "0" ] || fail_early "ancestor directory must be root-owned: $cur"
    if find "$cur" -maxdepth 0 -type d -perm /022 -print -quit | grep -q .; then
      fail_early "ancestor directory must not be group/world writable: $cur"
    fi
    [ "$cur" = "/" ] && break
    cur="$(dirname "$cur")"
  done
}

[ "$(id -u)" -eq 0 ] || fail_early "must run as root (via restricted sudo)"
[ "$#" -eq 2 ] || fail_early "Usage: $0 <release.tar.gz> <commit_sha>"

SELF_REAL="$(realpath "$0")"
[ "$SELF_REAL" = "$EXPECTED_SCRIPT" ] || fail_early "must execute installed root script $EXPECTED_SCRIPT"
[ "$(stat -L -c %u "$SELF_REAL")" = "0" ] || fail_early "root script must be owned by root"
if find "$SELF_REAL" -type f -perm /022 -print -quit | grep -q .; then
  fail_early "root script must not be group/world writable"
fi
assert_root_owned_ancestors "$(dirname "$SELF_REAL")"

SHA="$2"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || fail_early "invalid commit sha format"

RAW_ARCHIVE="$1"
[ ! -L "$RAW_ARCHIVE" ] || fail_early "archive must not be a symlink"
REAL_ARCHIVE="$(realpath "$RAW_ARCHIVE")"
[[ "$REAL_ARCHIVE" =~ ^/tmp/campusqa-release-[0-9a-f]{40}-[0-9]+\.tar\.gz$ ]] || fail_early "archive path not allowed"
ARCHIVE_OWNER="$(stat -L -c %u "$REAL_ARCHIVE")"
DEPLOY_UID="$(id -u "$BUILD_USER" 2>/dev/null || echo -1)"
[ "$DEPLOY_UID" -ge 0 ] || fail_early "build user deploy missing"
if [ "$ARCHIVE_OWNER" != "0" ] && [ "$ARCHIVE_OWNER" != "$DEPLOY_UID" ]; then
  fail_early "archive owner must be root or deploy"
fi

SUM_FILE="${REAL_ARCHIVE}.sha256"
[ -f "$SUM_FILE" ] && [ ! -L "$SUM_FILE" ] || fail_early "sha256 sidecar missing or symlink"
SUM_OWNER="$(stat -L -c %u "$SUM_FILE")"
if [ "$SUM_OWNER" != "0" ] && [ "$SUM_OWNER" != "$DEPLOY_UID" ]; then
  fail_early "sha256 sidecar owner must be root or deploy"
fi
(cd /tmp && sha256sum -c --strict "$(basename "$SUM_FILE")") || fail_early "archive sha256 mismatch"

# 检查 uv 二进制与解释器目录链不可被非 root 写（防止 PATH/二进制劫持）。
UV_BIN="$(realpath "$(command -v uv 2>/dev/null || true)" 2>/dev/null || true)"
[ -n "$UV_BIN" ] && [ -f "$UV_BIN" ] || fail_early "uv binary not found"
[ "$(stat -L -c %u "$UV_BIN")" = "0" ] || fail_early "uv binary must be root-owned"
if find "$UV_BIN" -type f -perm /022 -print -quit | grep -q .; then
  fail_early "uv binary must not be group/world writable"
fi
assert_root_owned_ancestors "$(dirname "$UV_BIN")"

for required_env in /etc/campusqa/migrate.env /etc/campusqa/ctr.env /etc/campusqa/user.env; do
  [ -f "$required_env" ] || fail_early "$required_env missing"
done
if find /etc/campusqa/migrate.env -type f -perm /022 -print -quit | grep -q .; then
  fail_early "migrate.env must not be group/world writable"
fi
if [ -f /etc/campusqa/deploy-policy.env ]; then
  [ "$(stat -L -c %u /etc/campusqa/deploy-policy.env)" = "0" ] || fail_early "deploy-policy.env must be root-owned"
  if find /etc/campusqa/deploy-policy.env -type f -perm /022 -print -quit | grep -q .; then
    fail_early "deploy-policy.env must not be group/world writable (root-equivalent config)"
  fi
fi

mkdir -p "$RELEASES" /run/lock
exec 9>/run/lock/campusqa-deploy.lock
flock -w 60 9 || fail_early "deploy lock timeout"

RELEASE_DIR="$RELEASES/$SHA"
PREV_BACKEND_LINK="$(readlink "$BASE/Backend" 2>/dev/null || true)"
PREV_DIST_LINK="$(readlink "$BASE/Frontend/dist" 2>/dev/null || true)"
[ -n "$PREV_BACKEND_LINK" ] && [ -n "$PREV_DIST_LINK" ] || fail_early "current symlinks missing"
PREV_RELEASE_REAL="$(readlink -f "$BASE/Backend")"
PREV_RELEASE_ROOT="${PREV_RELEASE_REAL%/Backend}"
[ -d "$PREV_RELEASE_ROOT" ] || fail_early "previous release dir missing"
PREV_SHA="$(cat "$BASE/DEPLOYED_SHA" 2>/dev/null || true)"
if [[ ! "$PREV_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  PREV_SHA="$(basename "$PREV_RELEASE_ROOT")"
fi

# 使用已有系统 python 解释器绝对路径构建（避免 deploy 用户写 /opt/uv-python 或下载解释器）。
BASE_PYTHON="$(readlink -f "$PREV_RELEASE_ROOT/Backend/user-client/.venv/bin/python" 2>/dev/null || true)"
[ -n "$BASE_PYTHON" ] && [ -f "$BASE_PYTHON" ] || fail_early "base python interpreter not found"
[ "$(stat -L -c %u "$BASE_PYTHON")" = "0" ] || fail_early "base python must be root-owned"
if find "$BASE_PYTHON" -type f -perm /022 -print -quit | grep -q .; then
  fail_early "base python must not be group/world writable"
fi
assert_root_owned_ancestors "$(dirname "$BASE_PYTHON")"

CREATED_RELEASE=0
SWITCHED=0
BUILD_TMP=""

cleanup_build_tmp() {
  if [ -n "${BUILD_TMP:-}" ] && [[ "$BUILD_TMP" =~ ^/var/tmp/campusqa-build-[0-9a-f]{40}\.[A-Za-z0-9]+$ ]] && [ -d "$BUILD_TMP" ]; then
    rm -rf -- "$BUILD_TMP"
  fi
  BUILD_TMP=""
}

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
  local health_ok=0
  if [ "$restart_rc" -eq 0 ] && poll_health; then
    health_ok=1
  fi
  SWITCHED=0
  if [ "$CREATED_RELEASE" -eq 1 ] && [ "$(readlink -f "$BASE/Backend")" != "$RELEASE_DIR/Backend" ] && [ -d "$RELEASE_DIR" ]; then
    case "$RELEASE_DIR" in "$RELEASES"/*) rm -rf -- "$RELEASE_DIR" ;; esac
  fi
  cleanup_build_tmp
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
  cleanup_build_tmp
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
  chown "$DEPLOY_UID:$(id -g "$BUILD_USER")" "$RELEASE_DIR"

  BUILD_TMP="$(mktemp -d "/var/tmp/campusqa-build-${SHA}.XXXXXX")"
  chown "$DEPLOY_UID:$(id -g "$BUILD_USER")" "$BUILD_TMP"
  chmod 0700 "$BUILD_TMP"

  # 核心防提权：整段脚本通过 stdin 交给降权后的 deploy 子 bash 执行，env -i 清空 root 环境与导出函数；
  # root 只按位置参数传已校验路径，归档内容（含 PEP 517 构建后端）全程在 deploy 权限下运行。
  runuser -u "$BUILD_USER" -- env -i \
    PATH="/usr/local/bin:/usr/bin:/bin" \
    HOME="$BUILD_TMP" TMPDIR="$BUILD_TMP" UV_CACHE_DIR="$BUILD_TMP/uv-cache" \
    MIRROR="$MIRROR" \
    bash --noprofile --norc -s -- \
    "$REAL_ARCHIVE" "$RELEASE_DIR" "$BASE_PYTHON" "$UV_BIN" "$BUILD_TMP" <<'BUILD_EOF'
set -euo pipefail
ARCHIVE="$1"; DEST="$2"; BASE_PY="$3"; UV="$4"; TMPD="$5"

# tar 成员严格类型检查：只允许普通文件与目录；拒绝绝对路径、..、软/硬链接、设备/FIFO、setuid/setgid。
/usr/bin/python3 - "$ARCHIVE" <<'PY'
import sys, tarfile

with tarfile.open(sys.argv[1], "r:gz") as tf:
    for m in tf.getmembers():
        name = m.name.replace("\\", "/")
        parts = [p for p in name.split("/") if p]
        if (
            name.startswith("/")
            or ".." in parts
            or not (m.isfile() or m.isdir())
            or (m.mode & 0o6000)
        ):
            raise SystemExit(f"unsafe tar member (type/mode/path): {name}")
PY

tar -xzf "$ARCHIVE" -C "$DEST" --no-same-owner
[ -d "$DEST/Backend/ctr-client" ] && [ -f "$DEST/Frontend/dist/index.html" ]

export PATH="/usr/local/bin:/usr/bin:/bin"
export UV_PYTHON_INSTALL_DIR="$TMPD/uv-python"
export UV_HTTP_TIMEOUT=120

for svc in ctr-client user-client; do
  SVC_DIR="$DEST/Backend/$svc"
  "$UV" venv "$SVC_DIR/.venv" --python "$BASE_PY" --clear >/dev/null
  if [ "$svc" = "ctr-client" ]; then
    "$UV" pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
      "$SVC_DIR" "$DEST/Backend/shared" "$DEST/Backend/platform" alembic uvicorn >/dev/null
  else
    "$UV" pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
      "$SVC_DIR" "$DEST/Backend/shared" "$DEST/Backend/platform" uvicorn >/dev/null
  fi
  "$SVC_DIR/.venv/bin/uvicorn" --version >/dev/null
done
BUILD_EOF

  # 构建结束立即由 root 收回全部属主并固定权限：deploy 与运行用户从此均无法改写代码。
  chown -h -R root:root "$RELEASE_DIR"
  find "$RELEASE_DIR" -type d -exec chmod 0755 {} +
  find "$RELEASE_DIR" -type f -perm /0100 -exec chmod 0755 {} +
  find "$RELEASE_DIR" -type f ! -perm /0100 -exec chmod 0644 {} +
  if find "$RELEASE_DIR" -type f -perm /022 -print -quit | grep -q . \
     || find "$RELEASE_DIR" -type d -perm /022 -print -quit | grep -q .; then
    fail_early "post-build root lock failed: release still group/world writable"
  fi
  cleanup_build_tmp

  mkdir -p /var/www/campusqa/shared-storage
  chown campusqa:campusqa /var/www/campusqa/shared-storage
  if [ -d "$PREV_RELEASE_ROOT/ctr-client/storage" ]; then
    cp -rn "$PREV_RELEASE_ROOT/ctr-client/storage/." /var/www/campusqa/shared-storage/ 2>/dev/null || true
  fi
  for env_file in /etc/campusqa/ctr.env /etc/campusqa/user.env; do
    if [ -f "$env_file" ]; then
      sed -i '/^FILE_ROOT=/d' "$env_file"
      printf 'FILE_ROOT=/var/www/campusqa/shared-storage\n' >> "$env_file"
      chown root:campusqa "$env_file"
      chmod 0640 "$env_file"
    fi
  done

  # 预迁移备份是管理员显式配置的 root 策略钩子（与归档代码无关），执行后才进入降权迁移。
  if [ -f /etc/campusqa/deploy-policy.env ]; then
    set -a
    # shellcheck disable=SC1091
    . /etc/campusqa/deploy-policy.env
    set +a
    if [ -n "${PRE_MIGRATION_BACKUP_CMD:-}" ]; then
      echo "RUNNING_ADMIN_PRE_MIGRATION_BACKUP"
      bash -c "$PRE_MIGRATION_BACKUP_CMD" || fail_early "admin pre-migration backup failed"
    fi
  fi

  # 纯 sed 解析 root-only migrate.env（不 source、不用 Python），DSN 只经环境变量传给 campusqa 降权子进程。
  MIG_DSN="$(sed -n 's/^CAMPUSQA_MIGRATION_DATABASE_URL=//p' /etc/campusqa/migrate.env | tail -n 1)"
  MIG_DSN="${MIG_DSN%\"}"; MIG_DSN="${MIG_DSN#\"}"
  MIG_DSN="${MIG_DSN%\'}"; MIG_DSN="${MIG_DSN#\'}"
  [ -n "$MIG_DSN" ] || fail_early "CAMPUSQA_MIGRATION_DATABASE_URL missing in migrate.env"

  # 降权迁移：OS 身份为非 root 的 campusqa（DB 角色由 DSN 指定为迁移角色）；root 绝不执行归档 Python。
  if ! runuser -u campusqa -- env -i \
    PATH="/usr/local/bin:/usr/bin:/bin" \
    HOME=/tmp TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 \
    CAMPUSQA_MIGRATION_DATABASE_URL="$MIG_DSN" \
    REL_BACKEND="$RELEASE_DIR/Backend" \
    bash --noprofile --norc -s <<'MIGRATE_EOF'
set -euo pipefail
cd "$REL_BACKEND"
set +e
MIG_OUT="$(./ctr-client/.venv/bin/python -m alembic -c "$REL_BACKEND/alembic.ini" upgrade head 2>&1)"
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
  printf '%s\n' "$MIG_OUT" | tail -c 3000 >&2
  exit "$rc"
fi
printf '%s\n' "$MIG_OUT" | tail -n 20
MIGRATE_EOF
  then
    fail_early "alembic upgrade head failed (unprivileged); previous release still running"
  fi
  unset MIG_DSN

  # 降权 Settings 预检：campusqa 组可读 0640 root:campusqa 的 env 文件；导入归档包也只在非 root 权限下发生。
  for pair in "ctr-client:ctr.env" "user-client:user.env"; do
    svc="${pair%%:*}"; ef="${pair##*:}"
    runuser -u campusqa -- env -i \
      PATH="/usr/local/bin:/usr/bin:/bin" \
      HOME=/tmp TMPDIR=/tmp PYTHONDONTWRITEBYTECODE=1 \
      SVC_DIR="$RELEASE_DIR/Backend/$svc" ENV_FILE_PATH="/etc/campusqa/$ef" \
      bash --noprofile --norc -s <<'PRECHECK_EOF' || fail_early "Settings precheck failed (unprivileged): $svc"
set -euo pipefail
cd "$SVC_DIR"
"$SVC_DIR/.venv/bin/python" - <<'PY'
import os
from dotenv import dotenv_values
from app.core.config import Settings
vals = {k: v for k, v in dotenv_values(os.environ["ENV_FILE_PATH"]).items() if v is not None}
os.environ.update(vals)
Settings(_env_file=None)
PY
PRECHECK_EOF
  done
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
