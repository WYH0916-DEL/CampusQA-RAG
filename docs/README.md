# CampusQA-RAG 文档中心

本目录是项目开发、接口契约、任务追踪与验收证据的文档入口。项目执行**单一事实源（SSOT）**分层治理，禁止多套并行规范各自漂移。

## 1. 权威文档与职责

| 层级 | 文档 / 目录 | 作用与维护规则 |
|---|---|---|
| 规范总纲（唯一开发入口） | [企业级软件开发基线 v1.1](CampusQA-RAG-企业级软件开发基线-v1.0.md) | 架构、模块、RAG 方案、阶段与分工、接口通则与开发规范；与历史资料冲突时按附录 C 的 D-xx 台账执行 |
| 接口契约清单（生成器输入源） | [api-todo.csv](Api/api-todo.csv) | 84 个唯一“方法+路径”接口的唯一 CSV 源；修改后须运行代码生成器同步后端注册表与前端契约 |
| 任务计划与证据 | [delivery-plan.csv](Api/delivery-plan.csv) | 25 项任务牵头人/复核人、交付边界、优先级、窗口与状态（前九列与基线 6.3 机器同步） |
| 需求追踪矩阵 | [requirements-traceability.csv](Api/requirements-traceability.csv) | 29 项 FR（14 P0/15 P1）、133 条 AC、TC01～TC62（62 个回归场景）映射与整项验收结论 |
| 模型连通与适配契约记录 | [G1-A 模型脱敏连通记录](G1-A-模型脱敏连通记录.md) | G1-A 脱敏自检与首句前主备切换实测证据；模型环境变量、重试边界与 `attempts` 口径说明 |
| 项目运行与启动说明 | [根 README.md](../README.md) | 本地依赖安装、开发预览、三个进程启动命令与质量检查命令 |
| 历史资料归档 | [archive/main-baseline/](../archive/main-baseline/) | 01～07 Markdown（`Markdown/` 子目录，已按 v1.1 基线清理过时冲突条款）；08 Word、V3.0 工作簿与课程要求 PDF **只读保留**；开发统一以基线与 CSV 为准 |

## 2. 按角色的阅读顺序

- **全体新成员**：根 README（跑通脚手架与开发预览） → 本基线第 0～2 章（范围、术语、架构） → 第六章与第七章（计划与本人任务/代码分片） → 附录 C（哪些历史口径已被正式取代）。
- **前端开发**：`Frontend/src/router/index.ts`（已冻结路由）与本基线 2.2、3.2～3.3、4.1～4.3、8.1、8.3（SSE 与幂等/取消协议）。
- **后端开发**：本基线 2.3、2.5～2.7、3.5～3.6、第五章（RAG 规则）、8.1～8.6 与附录 B（字段/约束/状态机/保留期），以及 `Backend/shared` 已实现的 LLM 适配与模型路由规则。
- **测试与评测**：本基线 5.8～5.9、8.4～8.5、9.5、附录 B/C，加上 `requirements-traceability.csv` 与 07 的测试夹具、TC01～TC62 步骤（FT01 已按 D-12 同步为技术 error 断言，未决项查附录 C）。

## 3. 状态与完成口径（防虚报）

- **接口 `实现状态`**：在“代码合并 + 契约/权限正反向实测证据 + 负责人和复核人签字”三者闭环前统一为 `TODO`。当前 78 项是返回 501 的脚手架骨架（其中 API-001、API-002 公开直接返回 501，其余 76 项受保护接口鉴权通过后返回 501）；API-075～078（模型路由）虽已合入真实实现，仍因统一鉴权撤销、库内审计幂等、复核与真实备用资源验收未闭环而保留 `TODO`；API-025、API-027（知识库部门/文档查询，G2-D）已挂载路由实现，真实 PostgreSQL 仓储待 G2-C 接入（接入前带鉴权请求返回 503），同样保留 `TODO`。
- **进程探针 vs 契约探针**：`GET /livez` 是已实现的进程存活探针；`GET /api/v1/health`（API-001）是目标就绪契约，当前按测试约定返回 501 TODO，不得伪造成功。
- **任务状态**：`未开始 / 进行中 / 待复核 / 已完成 / 阻塞`（定义见基线 6.1）。FR 的 `当前结论` 只允许 `未执行 / 通过 / 失败 / 阻塞`，外部资源缺失或未执行记未执行/阻塞，不计入通过。

## 4. 修改与校验流程（提交前必做）

在仓库根目录执行（脚本仅用 Python 标准库；推荐 Python 3.13）：

```bash
# 1. 若修改了 docs/Api/api-todo.csv：同步生成两份后端 registry.py 与前端 endpoints.ts
python Backend/scripts/generate_contracts.py

# 2. 若接口/任务表字段变化：将 CSV 同步进基线 6.3 与 8.1/8.2 表格，再做只读一致性检查
python Backend/scripts/check_docs_consistency.py --fix
python Backend/scripts/check_docs_consistency.py

# 3. 后端代码/生成物变更后运行对应测试与静态检查
cd Backend/user-client && uv run ruff check app tests
cd ../ctr-client && uv run ruff check app tests
# 全量 pytest：两端 conftest 均依赖 localhost:55432 的测试 PostgreSQL 容器（先启动容器并建测试库再执行 uv run pytest）
# 未启动数据库时只跑纯单测与脚手架契约（显式加 --noconftest 跳过自动迁移 fixture，不得把结果写成全量通过）：
# user-client: uv run pytest --noconftest tests/test_scaffold.py tests/test_rag_scaffold.py tests/test_health_gate.py tests/test_llm_adapter.py tests/test_llm_self_check.py tests/test_llm_spec_alignment.py
# ctr-client:  uv run pytest --noconftest tests/test_scaffold.py
```

规则提醒：

- 生成文件（两份 `app/api/registry.py`、`Frontend/src/api/generated/endpoints.ts`）**禁止手工编辑**。
- `archive/main-baseline/` 的 08 Word、V3.0 工作簿与课程 PDF **禁止修改**；01～07 Markdown 中已废止的冲突字面已按基线清理，后续需要改变规则时直接在本基线正文修改并在附录 C 新增下一个顺序 `D-xx`（当前已用到 D-21，下一个为 D-22），写明原条款与影响的 AC/TC，并同步清理分册中的旧字面。编号 `API-080` 永久作废不复用。
- 不得提交 `.env`、密钥、个人数据、盲题金标、文件卷产物或临时脚本。
