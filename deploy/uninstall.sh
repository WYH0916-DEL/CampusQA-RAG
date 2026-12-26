#!/usr/bin/env bash
# 清理此前部署到本机的 CampusQA Compose 栈。
# 默认只删除本项目容器与网络，保留 PostgreSQL/BGE 数据卷。
# 使用 --purge 才会删除本项目数据卷（不可恢复）。
set -Eeuo pipefail

PROJECT="${CAMPUSQA_PROJECT:-campusqa}"
PURGE=0

usage() {
    cat <<'EOF'
用法：bash uninstall.sh [--purge]

默认：删除本项目所有容器、网络和孤儿容器，保留数据库/BGE 数据卷。
--purge：在上述基础上删除本项目命名数据卷（会清空知识库、向量和模型缓存）。
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "未知参数：$1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

command -v docker >/dev/null 2>&1 || { echo "未找到 docker 命令。" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker daemon 不可用，请先检查 Docker 服务。" >&2; exit 1; }
cd "$(dirname "$0")"

echo "清理项目 ${PROJECT} 的容器..."
containers=$(docker ps -aq --filter "label=com.docker.compose.project=${PROJECT}")
if [ -n "$containers" ]; then
    # shellcheck disable=SC2086
    docker rm -f $containers
else
    echo "没有发现 ${PROJECT} 的容器。"
fi

# 兼容早期单独部署过的 BGE 开发容器（docker-compos-bge.yml）。
if docker ps -a --format '{{.Names}}' | grep -Fxq 'bge-reranker-dev'; then
    docker rm -f bge-reranker-dev
fi

echo "清理项目 ${PROJECT} 的网络..."
networks=$(docker network ls -q --filter "label=com.docker.compose.project=${PROJECT}")
if [ -n "$networks" ]; then
    # shellcheck disable=SC2086
    docker network rm $networks
else
    echo "没有发现 ${PROJECT} 的独立网络。"
fi

if [ "$PURGE" = 1 ]; then
    echo "清理项目 ${PROJECT} 的数据卷（不可恢复）..."
    volumes=$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT}")
    if [ -n "$volumes" ]; then
        # shellcheck disable=SC2086
        docker volume rm $volumes
    else
        echo "没有发现 ${PROJECT} 的命名数据卷。"
    fi
else
    echo "已保留数据卷；如需连同数据一起删除，请执行：bash uninstall.sh --purge"
fi

echo "卸载完成。"
