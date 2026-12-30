# #187：8082 重排迁移（手动执行，未部署）

本目录的 `campusqa-rerank-8082.service` 是独立 ONNX 服务模板，不替换 `docker-compose.yml` 的 8000 TEI，不修改数据库或应用机配置。不要运行卸载、重置或清卷脚本。

1. 实例 `106.55.155.93` 的安全组仅允许 `8.138.168.223/32` 访问 TCP 8082。检查所有关联安全组，确保没有其他规则放行该端口。服务没有应用层鉴权，未核实白名单前不要启动。
2. 通过可信渠道核对 #187 的临时公钥指纹和来源。若采用负责人推送方式，仅允许迁移所需的访问，优先使用受限传输或由自己拉取。不要把临时公钥当作长期登录授权。传输结束即撤销该条授权并请负责人清理临时私钥。
3. 在目标机核对传输包。校验失败则停止，不解压。检查归档清单与脚本，确认没有绝对路径、越界路径或额外文件。只在独立、空的 `/home/ubuntu/campusqa-rerank` 内解压，以 `ubuntu` 身份执行，禁止覆盖现有服务文件。

```sh
sha256sum /tmp/rerank-bundle-cqa.tar.gz
tar -tzf /tmp/rerank-bundle-cqa.tar.gz
```

预期 SHA-256：`9b69a1dd2040cab94d65463588ea6fcda4d54413a13f70b902952e06e79355a0`。以 #187 实际交付包为准，先核对 `rerank_server.py` 导出 `app`、模型路径和 `requirements-rerank.txt`，再使用 Python 3.12 创建独立 `.venv`。模板假设代码、模型和 `.venv` 均在上述工作目录，模型仅需读取。

4. 检查 `free -h`、`docker stats --no-stream` 和 8082 端口占用。模板为单进程，内存软限制 1800 MiB、硬限制 2 GiB，未做目标机实测。若与现有服务并行运行余量不足，先协调，不动数据库。将单个 unit 文件传至机器后由机主核对并手动启动：

```sh
sudo systemd-analyze verify ./campusqa-rerank-8082.service
sudo install -m 0644 ./campusqa-rerank-8082.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start campusqa-rerank-8082.service
curl -fsS http://127.0.0.1:8082/health
systemctl show campusqa-rerank-8082.service -p ActiveState -p MemoryCurrent -p NRestarts
```

5. 仅本机健康检查成功不等于验收。由廖沅恒从授权应用机核对 `/rerank` 输出和延迟；王祎豪决定切换，保留旧机热备。未通过时只停止新 unit：`sudo systemctl stop campusqa-rerank-8082.service`。不要自行改业务地址。
