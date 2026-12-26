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

# 兼容早期 Compose 部署的 BGE 开发容器：仅在带可核对的 Compose 项目/配置文件标签时清理，
# 绝不按同名误删用户手动 run 或其他来源的容器。
if docker ps -a --format '{{.Names}}' | grep -Fxq 'bge-reranker-dev'; then
    legacy_project=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' bge-reranker-dev 2>/dev/null || true)
    legacy_files=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.config_files" }}' bge-reranker-dev 2>/dev/null || true)
    case "$legacy_files" in
        *dev-evir*|*docker-compos-bge*) legacy_match=1 ;;
        *) legacy_match=0 ;;
    esac
    if [ -n "$legacy_project" ] && { [ "$legacy_project" = "$PROJECT" ] || [ "$legacy_match" = "1" ]; }; then
        echo "清理带 Compose 项目标签的遗留容器 bge-reranker-dev（project=${legacy_project}）..."
        docker rm -f bge-reranker-dev
    else
        echo "同名容器 bge-reranker-dev 无匹配 Compose 项目标签，已跳过保护。" >&2
    fi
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
