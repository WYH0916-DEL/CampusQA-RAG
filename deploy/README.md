# CampusQA 云组件部署（数据库 + BGE 重排）

本目录只部署云服务器上的共享组件，**不再部署前端、用户端或管理端应用**：

- `db`：PostgreSQL 16 + pgvector + pg_trgm，数据卷 `campusqa_pgdata`
- `bge-model`：一次性下载并校验固定版本 `bge-reranker-v2-m3`
- `bge-reranker`：CPU 版 TEI，提供 `POST /rerank`

前端和两个后端服务在本地运行，通过下面两个端口访问云组件：

| 端口 | 组件 | 用途 |
|---|---|---|
| `5432` | PostgreSQL | 本地 `user-client` / `ctr-client` 连接云数据库 |
| `8000` | BGE reranker | 本地 `user-client` 调用 `http://<服务器地址>:8000/rerank` |

仅需在云安全组放行 `22`、`5432`、`8000`；其中 `5432` 和 `8000` 仅放行你本机当前的公网 IP（或使用 SSH 隧道），不要对 `0.0.0.0/0` 开放。`8080`、`8001`、`8002` 不再需要。

## 首次部署

```bash
cd /dev-evir/deploy
cp .env.example .env
# 编辑 .env：填写三个不同的数据库口令，确认 DB_BIND_ADDR/BGE_BIND_ADDR
docker compose up -d
docker compose ps -a
docker compose logs --tail=80 bge-reranker
```

验证重排服务：

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/rerank \
  -H 'Content-Type: application/json' \
  -d '{"query":"入住需要什么表？","texts":["设备采购办法","入住申请表"]}'
```

数据库迁移和演示账号初始化在本地仓库执行，使用云数据库地址，例如：

```powershell
$env:CAMPUSQA_MIGRATION_DATABASE_URL='postgresql://campusqa_migrate:<迁移口令>@<云服务器IP>:5432/campusqa'
cd Backend/ctr-client
uv run --locked alembic -c ../alembic.ini upgrade head
cd ../platform
uv run --locked campusqa-seed --demo
```

本地 `Backend/user-client/.env` 和 `Backend/ctr-client/.env` 至少设置：

```dotenv
DATABASE_URL=postgresql+asyncpg://campusqa_app:<运行口令>@<云服务器IP>:5432/campusqa
RERANKER_BASE_URL=http://<云服务器IP>:8000
MODEL_SERVICE_TIMEOUT_SECONDS=60
EMBEDDING_BASE_URL=
```

`EMBEDDING_BASE_URL` 留空时沿用 `local-hash-v1`；只有另部署 BGE-M3 嵌入服务时才填写。`RERANKER_BASE_URL` 只写到主机端口，`HttpReranker` 会自动追加 `/rerank`。本地前端和两个后端的 `JWT_SECRET`、数据库口令必须一致；`FILE_ROOT` 指向本地 user-client 与 ctr-client 都能访问的同一受控目录。

## 卸载之前的完整部署

之前部署过 `db + user-client + ctr-client + frontend` 的服务器，先运行：

```bash
cd /dev-evir/deploy
bash uninstall.sh
```

默认删除项目 `campusqa` 的全部旧容器和网络，**保留** `campusqa_pgdata`、`campusqa_bge_cache` 数据卷，适合直接升级到本目录的轻量 Compose。确认不再需要旧演示数据时再执行：

```bash
bash uninstall.sh --purge
```

`--purge` 会删除项目数据卷且不可恢复。卸载脚本只按 `com.docker.compose.project=campusqa` 标签操作，不会删除其他 Docker 项目。若旧部署目录已删除，可单独把本目录 `uninstall.sh` 上传到服务器执行。

## 日常维护

```bash
docker compose ps -a
docker compose logs --tail=80 db bge-reranker
docker compose pull
docker compose up -d
```

`bge-reranker` 仅使用 CPU，默认 2 线程；4 GB 内存服务器建议保持默认 `BGE_CPU_THREADS=2`，不要在同机运行前后端。BGE 权重下载失败时检查服务器访问 `modelscope.cn` / `hf-mirror.com` 的出站网络和磁盘空间。不要把 `.env` 或真实口令提交到 Git。
