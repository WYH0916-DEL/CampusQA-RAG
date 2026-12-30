# CampusQA 云组件部署（数据库 + BGE 重排）

本目录只部署云服务器上的共享组件，**不再部署前端、用户端或管理端应用**：

- `db`：PostgreSQL 16 + pgvector + pg_trgm，数据卷 `campusqa_pgdata`
- `bge-model`：一次性下载并校验固定版本 `bge-reranker-v2-m3`
- `bge-reranker`：CPU 版 TEI，提供 `POST /rerank`

前端和两个后端服务在本地运行，访问云组件有两种方式，**默认推荐 SSH 隧道**：

| 组件 | 容器端口 | SSH 隧道方式（默认推荐） | 公网直连备选（需显式改绑定+安全组） |
|---|---|---|---|
| PostgreSQL | `5432` | 本地 `127.0.0.1:15432`（本地 PC 经 SSH 加密转发到云回环） | 云服务器绑定 IP 的 `5432`（须安全组仅放行本机精确 IP） |
| BGE reranker | `8000`（容器内 80） | 本地 `127.0.0.1:18000` | 云服务器绑定 IP 的 `8000`（BGE 无鉴权，严禁 `0.0.0.0/0` 公网开放） |

- **SSH 隧道方式（安全组只需放行 `22`）**：compose 与 `.env.example` 默认 `DB_BIND_ADDR=127.0.0.1`、`BGE_BIND_ADDR=127.0.0.1` 只绑云服务器回环，`5432/8000` 对公网完全不可见。本地 PC 运行 `ssh -N -L 15432:127.0.0.1:5432 -L 18000:127.0.0.1:8000 <登录用户>@<云服务器IP>` 保持窗口开启即可；隧道把流量加密，且本地地址是回环 `127.0.0.1`，自动符合主干 D-27 推理 URL 规则（无需明文 HTTP 白名单）。
- **公网直连备选**：把 `.env` 中 `DB_BIND_ADDR` / `BGE_BIND_ADDR` 改为云服务器公网可达地址（或 `0.0.0.0`），云安全组**仅放行本机当前精确公网 IP/32**（绝不对 `0.0.0.0/0` 开放），且本地 `.env` 的 `RERANKER_BASE_URL` 使用 `http://<云服务器IP>:8000` 时**必须同时配置** `MODEL_SERVICE_INSECURE_HOSTS=<云服务器IP>`，否则主干 D-27 出站校验会在 `Settings` 构造期直接拒绝启动。`8080/8001/8002` 不需要开放。

## 首次部署

```bash
cd deploy   # 在服务器仓库目录（历史路径如 /dev-evir/deploy 亦可）
cp .env.example .env
# 编辑 .env：填写三个互不相同的数据库口令；默认绑定 127.0.0.1 配合 SSH 隧道无需改绑定
docker compose up -d
docker compose ps -a
docker compose logs --tail=80 bge-reranker
```

重排服务验证（在云服务器本机 curl 回环地址，或在本地 PC 建好隧道后 curl `127.0.0.1:18000`）：

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/rerank \
  -H 'Content-Type: application/json' \
  -d '{"query":"入住需要什么表？","texts":["设备采购办法","入住申请表"]}'
```

### 本地 PC 连接配置（默认 SSH 隧道方式）

先在本地 PC 开一个独立终端保持隧道运行（口令替换为 `.env` 中填写的值）：

```bash
ssh -N -L 15432:127.0.0.1:5432 -L 18000:127.0.0.1:8000 <登录用户>@<云服务器IP>
```

迁移与演示账号初始化（本地终端临时设置环境变量，不写入仓库）：

```powershell
$env:CAMPUSQA_MIGRATION_DATABASE_URL='postgresql://campusqa_migrate:<迁移口令>@127.0.0.1:15432/campusqa'
cd Backend/ctr-client
uv run --locked alembic -c ../alembic.ini upgrade head
cd ../platform
uv run --locked campusqa-seed --demo
```

本地 `Backend/user-client/.env` 和 `Backend/ctr-client/.env` 至少设置（隧道地址全是回环，符合 D-27 规则）：

```dotenv
DATABASE_URL=postgresql+asyncpg://campusqa_app:<运行口令>@127.0.0.1:15432/campusqa
RERANKER_BASE_URL=http://127.0.0.1:18000
MODEL_SERVICE_TIMEOUT_SECONDS=60
EMBEDDING_BASE_URL=
```

若改用公网直连备选，把主机端口换成 `<云服务器IP>:5432` 和 `<云服务器IP>:8000`，并在 `.env` 额外加 `MODEL_SERVICE_INSECURE_HOSTS=<云服务器IP>`。`EMBEDDING_BASE_URL` 留空时沿用 `local-hash-v1`（注意切到 BGE 嵌入需配合 `embedding_space_state` 向量空间一致）；`RERANKER_BASE_URL` 只写到主机端口，`HttpReranker` 自动追加 `/rerank`。本地两端 `JWT_SECRET` 必须一致；`FILE_ROOT` 指向本地两端可访问的同一受控目录。

管理端 Worker 处理 DOCX/PPTX 时需要隔离的 LibreOffice headless 转换器；本机需安装 LibreOffice（含 Writer 与 Impress），并在 `Backend/ctr-client/.env` 配置 `LIBREOFFICE_BINARY`（默认 `soffice`，Windows 也会查找标准安装目录）。凭据与预览文件仍只保存在本机受控目录，不写入本仓库。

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

`--purge` 会删除项目数据卷且**不可恢复，执行前务必确认已备份 `pg_dump` 并再次核对环境**。卸载脚本主体只按 `com.docker.compose.project=<PROJECT>` 标签操作；对同名遗留容器 `bge-reranker-dev` 也只在带可匹配的 Compose 项目标签或 `dev-evir`/`docker-compos-bge` 配置文件标签时才删除，否则跳过保护。若旧部署目录已删除，可单独把本目录 `uninstall.sh` 上传到服务器执行。

## 日常维护

```bash
docker compose ps -a
docker compose logs --tail=80 db bge-reranker
docker compose pull
docker compose up -d
```

`bge-reranker` 仅使用 CPU，默认 2 线程；4 GB 内存服务器建议保持默认 `BGE_CPU_THREADS=2`，不要在同机运行前后端。BGE 权重下载失败时检查服务器访问 `modelscope.cn` / `hf-mirror.com` 的出站网络和磁盘空间。不要把 `.env` 或真实口令提交到 Git。

## 独立 8082 重排迁移（#187）

仅当按 #187 将独立 ONNX 重排服务迁至腾讯云主机时参考 [rerank-8082.md](rerank-8082.md) 和
[campusqa-rerank-8082.service](campusqa-rerank-8082.service)。该服务不替换本目录的 8000 TEI，
模板未部署；须先完成安全组白名单核对，由机器所有者手动启动。不要把临时 SSH 公钥或私钥提交到 Git。
