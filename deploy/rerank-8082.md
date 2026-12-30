# #187：8082 独立重排容器迁移记录

本文件记录 2026-12-30 在 `106.55.155.93` 实际部署的独立重排服务，不替代 `docker-compose.yml` 中的
PostgreSQL 和 8000 TEI。部署已完成；以下信息供维护和复验，不是自动部署脚本。

- 容器：`campusqa-rerank`；镜像：`campusqa-rerank-cqa:v1`；基础环境 Python 3.13，依赖锁定。
- 运行边界：`--memory=2g --cpus=1.8 --restart=always`，模型目录只读挂载，不占用目标机系统 Python。
- 8082 未设置应用层鉴权：安全组仅允许应用机 `8.138.168.223/32` 入站，其他来源连接必须失败。不要开放 `0.0.0.0/0`。
- 迁移包 SHA-256、白名单通断、抽样分数一致性和验收命令以 Issue #187 记录为准；不把临时 SSH 公钥、私钥或口令写入仓库。

本机只读核验：

```sh
docker ps --filter name=^/campusqa-rerank$
curl -fsS http://127.0.0.1:8082/health
sudo docker stats --no-stream campusqa-rerank
free -m
```

若 `docker stats` 或系统内存出现异常，先停止验收并通知负责人，不改数据库或生产配置。验收由负责人在授权主机
用合成文本通过回环执行，并对完整输出独立复核；无授权的公网访问不应被当作成功。

切流只由负责人修改应用机 `reranker_base_url`，旧机 `129.204.148.252:8082` 保留热备；线上错误率或质量异常时
改回旧地址。不要自行重启、退出或重建 `campusqa-db-1` 或其他无关容器。
