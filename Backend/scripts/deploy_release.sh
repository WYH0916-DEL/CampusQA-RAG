#!/usr/bin/env bash
# CampusQA-RAG 应用机原子发布脚本（在应用机以 root 执行，由 CI CD 通过受限 sudo 调用）。
# 纪律：迁移失败不动软链接与运行中服务；切换后健康检查失败自动回滚到上一版本目录。

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: deploy_release.sh must run as root (via sudo)" >&2
  exit 1
fi
if [ "$#" -ne 2 ]; then
  echo "Usage: $0 <release.tar.gz> <commit_sha>" >&2
  exit 2
fi

ARCHIVE="$1"
SHA="$2"
BASE="/var/www/campusqa"
RELEASES="$BASE/releases"
MIRROR="https://mirrors.aliyun.com/pypi/simple/"

if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "ERROR: invalid commit sha format" >&2
  exit 2
fi
if [ ! -f "$ARCHIVE" ]; then
  echo "ERROR: archive not found: $ARCHIVE" >&2
  exit 2
fi
if [ ! -f /etc/campusqa/migrate.env ]; then
  echo "ERROR: /etc/campusqa/migrate.env missing" >&2
  exit 1
fi

mkdir -p "$RELEASES" /run/lock
exec 9>/run/lock/campusqa-deploy.lock
flock 9

STAGE="$RELEASES/.staging.${SHA}.$$"
BACKUP_DIR="$RELEASES/.replaced.${SHA}.$$"
RELEASE_DIR="$RELEASES/$SHA"
PREV_BACKEND="$(readlink /var/www/campusqa/Backend || true)"
PREV_DIST="$(readlink /var/www/campusqa/Frontend/dist || true)"
PREV_SHA="$(cat "$BASE/DEPLOYED_SHA" 2>/dev/null || echo unknown)"

cleanup_stage() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ -d "$STAGE" ] && [[ "$STAGE" == "$RELEASES/.staging."* ]]; then
    rm -rf -- "$STAGE"
  fi
  if [ -f "/tmp/campusqa-release-$SHA.tar.gz" ]; then
    rm -f -- "/tmp/campusqa-release-$SHA.tar.gz"
  fi
  exit "$rc"
}
trap cleanup_stage EXIT

if [ -e "$RELEASE_DIR" ]; then
  mv -- "$RELEASE_DIR" "$BACKUP_DIR"
fi
mkdir -p "$STAGE"
tar -xzf "$ARCHIVE" -C "$STAGE"
if [ ! -d "$STAGE/Backend/ctr-client" ] || [ ! -f "$STAGE/Frontend/dist/index.html" ]; then
  echo "ERROR: release archive missing Backend or Frontend/dist layout" >&2
  exit 1
fi

export UV_PYTHON_INSTALL_DIR=/opt/uv-python
export PATH="/usr/local/bin:$PATH"
export UV_HTTP_TIMEOUT=60

for svc in ctr-client user-client; do
  SVC_DIR="$STAGE/Backend/$svc"
  uv venv "$SVC_DIR/.venv" --python 3.13 --clear
  if [ "$svc" = "ctr-client" ]; then
    uv pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
      "$SVC_DIR" "$STAGE/Backend/shared" "$STAGE/Backend/platform" alembic uvicorn
  else
    uv pip install --python "$SVC_DIR/.venv/bin/python" --index-url "$MIRROR" \
      "$SVC_DIR" "$STAGE/Backend/shared" "$STAGE/Backend/platform" uvicorn
  fi
done

mkdir -p /var/www/campusqa/shared-storage "$STAGE/Backend/ctr-client/storage"
# 首次从非持久目录迁移上传文件到持久目录（只补不存在的文件）
if [ -d "$PREV_BACKEND/ctr-client/storage" ]; then
  cp -rn "$PREV_BACKEND/ctr-client/storage/." /var/www/campusqa/shared-storage/ 2>/dev/null || true
fi
if ! grep -q '^FILE_ROOT=/var/www/campusqa/shared-storage$' /etc/campusqa/ctr.env; then
  sed -i '/^FILE_ROOT=/d' /etc/campusqa/ctr.env
  echo 'FILE_ROOT=/var/www/campusqa/shared-storage' >> /etc/campusqa/ctr.env
fi

# 数据库升级在切换软链接前完成；失败立即退出且不触碰运行中的旧服务。
set -a
source /etc/campusqa/migrate.env
set +a
MIG_LOG="/tmp/campusqa-migrate-${SHA}.$$.log"
if ! (cd "$STAGE/Backend" && "$STAGE/Backend/ctr-client/.venv/bin/alembic" -c "$STAGE/Backend/alembic.ini" upgrade head) >"$MIG_LOG" 2>&1; then
  echo "ERROR: alembic upgrade head failed; keeping previous release running" >&2
  tail -20 "$MIG_LOG" >&2 || true
  rm -f "$MIG_LOG"
  exit 1
fi
rm -f "$MIG_LOG"

chown -R campusqa:campusqa "$STAGE" /var/www/campusqa/shared-storage
mv -- "$STAGE" "$RELEASE_DIR"
trap - EXIT

atomic_link() {
  local target="$1" link="$2" tmp="$2.lnk.$$"
  ln -s "$target" "$tmp"
  mv -Tf "$tmp" "$link"
}

switch_to() {
  atomic_link "$1/Backend" "$BASE/Backend"
  atomic_link "$1/Frontend/dist" "$BASE/Frontend/dist"
}

rollback_and_exit() {
  echo "ERROR: health check failed after switch; rolling back to $PREV_BACKEND" >&2
  if [ -n "$PREV_BACKEND" ] && [ -n "$PREV_DIST" ]; then
    atomic_link "$PREV_BACKEND" "$BASE/Backend"
    atomic_link "$PREV_DIST" "$BASE/Frontend/dist"
    systemctl restart campusqa-user.service campusqa-ctr.service
    sleep 4
  fi
  if [ -d "$BACKUP_DIR" ]; then
    rm -rf -- "$BACKUP_DIR"
  fi
  exit 1
}

switch_to "$RELEASE_DIR"
echo "$SHA" > "$BASE/DEPLOYED_SHA"
chmod 644 "$BASE/DEPLOYED_SHA"
systemctl restart campusqa-user.service campusqa-ctr.service
systemctl reload nginx || true

ok=0
for _ in $(seq 1 30); do
  if curl -fsS -m 3 http://127.0.0.1:8101/livez >/dev/null \
     && curl -fsS -m 3 http://127.0.0.1:8102/livez >/dev/null \
     && curl -fsS -m 3 http://127.0.0.1/api/v1/health >/dev/null \
     && curl -fsS -m 3 http://127.0.0.1/ >/dev/null; then
    ok=1
    break
  fi
  sleep 1
done

if [ "$ok" -ne 1 ]; then
  rollback_and_exit
fi

if [ -d "$BACKUP_DIR" ]; then
  rm -rf -- "$BACKUP_DIR"
fi
if [ -f "/tmp/campusqa-release-$SHA.tar.gz" ]; then
  rm -f -- "/tmp/campusqa-release-$SHA.tar.gz"
fi

# 仅清理旧的纯 SHA 发布目录，保留最近 3 个与当前运行目录；绝不跟随软链接删除目标。
CURRENT_REL="$(dirname "$(readlink -f "$BASE/Backend")")"
mapfile -t OLD_DIRS < <(ls -1dt "$RELEASES"/[0-9a-f]* 2>/dev/null | grep -E '/[0-9a-f]{40}$' || true)
count=0
for d in "${OLD_DIRS[@]}"; do
  count=$((count + 1))
  if [ "$count" -le 3 ] || [ "$d" = "$CURRENT_REL" ] || [ -L "$d" ]; then
    continue
  fi
  case "$d" in
    "$RELEASES"/[0-9a-f]*) rm -rf -- "$d" ;;
  esac
done

echo "DEPLOY_OK sha=$SHA previous=$PREV_SHA release=$RELEASE_DIR"
