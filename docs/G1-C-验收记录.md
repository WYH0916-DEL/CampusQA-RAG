# G1-C 认证与工程基础复核记录

本轮以 CampusRAG v3.0 归档七册为准，复核范围为上一轮交付的 G1-C、G2-C 政策规则和 A08 接入。2026 年 12 月 23 日（北京时间），以 GitHub 主干 `587facd` 和本地变更复测，归档原件保持原样。[归档规范](../archive/main-baseline/Markdown/) · [GitHub 基线](https://github.com/WYH0916-DEL/CampusQA-RAG/commit/587facd0f906b14024543334ecfb6151ee724068)

## 规范对照与实测

| 条目 | 修正与核验 | 本地结论 |
|---|---|---|
| FR-C01、TC01 | 滚动 5 分钟内第 5 次失败触发 15 分钟锁定。已知、未知及停用账号的失败与锁定响应一致。相同登录尝试标识通过口令校验后复用有效会话，撤销后重放被拒。三个预置账号通过真实 HTTP 登录，退出返回 204，旧令牌访问会话入口和另一服务均返回 401。 | 通过 |
| AC-C01-01、AC-C01-04 | 前端组件实测空密码定位焦点且无请求。`Retry-After` 倒计时结束后等待用户提交。同账号重登恢复内存草稿且无自动发问，换账号清空。退出接口故障时保留原状态供用户重试。 | 通过 |
| API-001、第四册请求号与错误 | 真实 HTTP 就绪时返回 200 与 `status=ok`，无数据库连接时返回 503 与 `status=unavailable`。服务端生成新的 `X-Request-Id`，错误响应、拒绝日志和审计使用相同标识。 | 通过 |
| FR-C02、TC02 | 匿名访问知识库列表、搜索、预览均返回 401。普通用户访问管理上传和模型路由返回 403。管理员经真实登录可操作管理路由。 | 通过 TC02 |
| FR-C02、TC03 | 会话、收藏、历史引用和问答审计仍是业务占位。真实资源归属、跨账号读改删和原数据未变待主责模块联调。 | 阻塞 |
| 第五册迁移与初始化 | 单链升级至 `0003_operation_records`。空库安装、已有 A08 数据和权限保留、旧 G1 锁定信息回填、回退和重建均在隔离库验证。两个种子进程并发重跑保留已有数据和序列。用受限运行账号验证未授权写入被拒。 | 通过 |
| 第四、五册 A08 管理与接纳 | 管理写入与追加审计、幂等指针同事务。使用真实 API、PostgreSQL 和本地替身证明同键仅探测一次、新请求旧版本返回 409，三类审计记录和对应响应请求号一致。选路测试验证连续两次成功后接纳，失败或版本变化后重新累计。 | 通过隔离回归 |
| FR-A08、TC47、TC52、TC53 的正式环境 | 流与探测自动化使用本地替身或 `MockTransport`。真实授权备用服务、正式问答入口及断流后的历史保存仍待联调。 | 阻塞 |
| FR-A10、TC09～TC13 的规则部分 | 25 项合成政策测试覆盖北京时间日期闭区间、对象和年级、校区、限定范围的替代关系及同条件冲突出处。真实入库、发布与问答仍待接通。 | 通过独立规则回归 |

认证客户端使用可选 `X-Login-Attempt-Id` 区分一次逻辑重试和另一次登录。第四册正文与路由清单给出 `POST /admin/model-routes/{id}/test`，末尾补表另列同义 GET。本轮按正文和 84 项唯一接口清单保留 POST 口径。[第四册](<../archive/main-baseline/Markdown/04 前后端接口契约.md>) · [第六册](<../archive/main-baseline/Markdown/06 四人开发任务分解与进度计划.md>)

## 环境与验证方式

- 使用 Windows Python 3.12.11、Node.js 24.19.0 和 WSL 隔离 PostgreSQL 16.16。数据库扩展为 pgvector 0.8.7、pg_trgm 1.6。业务请求以 `campusqa_app` 执行，迁移与清理使用独立账号。测试使用合成资料、口令、令牌和模型结果。[数据库说明](../Backend/platform/README.md)
- 通过数据库引导的 12 组错配口令检查、SCRAM 登录及健康 SQL。Compose 配置解析通过。宿主 Docker 引擎离线，容器启动保留为未执行。两个 API 测试套件各报告一条 Starlette 测试客户端弃用提示。
- 两个 API 目录用 `uv run --locked pytest`，平台目录用 `uv run --locked --extra migrations pytest`，前端目录用 `pnpm test` 和 `pnpm build`。真实数据库用例依各服务说明提供独立测试库和对应的迁移、运行账号连接。[用户端](../Backend/user-client/README.md) · [管理端](../Backend/ctr-client/README.md)

G1-C 仍为进行中。完成 TC03 后需用两名普通用户和一名管理员复核真实资源的读取、更新、删除和审计，再由对应成员签收。[交付任务表](Api/delivery-plan.csv) · [需求追踪](Api/requirements-traceability.csv) · [第七册](<../archive/main-baseline/Markdown/07 系统测试与 RAG 评测方案.md>)

## 最终复核结果

在并入上游文档基线提交 `575206f` 后，使用上述隔离 PostgreSQL 16.16 测试库重新执行全套校验：用户端 Ruff 通过、pytest **91 passed**；管理端 Ruff 通过、pytest **33 passed**；平台认证与政策规则 **39 passed、17 subtests passed**；前端 **11 passed**（3 个测试文件），生产构建与类型检查通过，oxlint 0 warnings/0 errors、eslint 通过；`check_docs_consistency.py` 通过。两套 API 测试各有一条 Starlette 测试客户端弃用提示，非失败。以上仅覆盖已实现和可隔离验证的范围，不解除 TC03、正式 U02 问答主链、真实授权备用资源或复核签字的阻塞。
