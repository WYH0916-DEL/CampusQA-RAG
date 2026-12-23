# CampusQA-RAG 文档中心

本目录是项目开发、接口契约、任务追踪与验收证据的文档入口。本次复核以只读归档 **CampusRAG v3.0** 为唯一规范依据；工程对齐稿、接口登记表与验收证据分层维护且禁止相互漂移，任何工程记录都不得静默改写归档口径。

## 1. 权威文档与职责

| 层级 | 文档 / 目录 | 作用与维护规则 |
|---|---|---|
| 本次复核规范依据 | [CampusRAG v3.0 归档规范](../archive/main-baseline/Markdown/) | 用户指定的 01～07 需求、设计、页面、接口、数据、分工与评测规范；只读不改，与本仓库其他说明冲突时以归档为准 |
| 工程对齐参考 | [企业级软件开发基线 v1.1 对齐稿](CampusQA-RAG-企业级软件开发基线-v1.0.md) | 架构、模块、阶段与实现约束的索引；附录 C 的 D-xx 只记录工程裁决与待确认事项，未获用户或评审确认的差异不得覆盖归档规范 |
| 接口契约清单（生成器输入源） | [api-todo.csv](Api/api-todo.csv) | 84 个唯一“方法+路径”接口的唯一 CSV 源；修改后须运行代码生成器同步后端注册表与前端契约 |
| 任务计划与证据 | [delivery-plan.csv](Api/delivery-plan.csv) | 25 项任务牵头人/复核人、交付边界、优先级、窗口与状态（前九列与基线 6.3 机器同步） |
| 需求追踪矩阵 | [requirements-traceability.csv](Api/requirements-traceability.csv) | 29 项 FR（14 P0/15 P1）、133 条 AC、TC01～TC62（62 个回归场景）映射与整项验收结论 |
| 模型连通与适配契约记录 | [G1-A 模型脱敏连通记录](G1-A-模型脱敏连通记录.md) | G1-A 脱敏自检与首句前主备切换实测证据；模型环境变量、重试边界与 `attempts` 口径说明 |
| G1-C 认证与迁移复核 | [G1-C 验收记录](G1-C-验收记录.md) | 按归档 v3.0 对登录、退出、就绪探针、受限数据库角色、A08 审计幂等及政策规则的实测结论与阻塞边界 |
| 项目运行与启动说明 | [根 README.md](../README.md) | 本地依赖安装、开发预览、三个进程启动命令与质量检查命令 |
| 只读原始归档 | [archive/main-baseline/](../archive/main-baseline/) | 01～07 Markdown（`Markdown/` 子目录）、08 Word、V3.0 工作簿与课程要求 PDF；规范依据，**只读不改** |

## 2. 按角色的阅读顺序

- **全体新成员**：根 README（跑通认证与开发预览） → [归档规范](../archive/main-baseline/Markdown/)（唯一业务与验收依据） → 本基线的第 0～2 章与第六、七章（实现索引、计划与代码分片） → 附录 C（已记录的工程差异，未确认项不得覆盖归档）。
- **前端开发**：`Frontend/src/router/index.ts`（已冻结路由）与本基线 2.2、3.2～3.3、4.1～4.3、8.1、8.3（SSE 与幂等/取消协议）。
- **后端开发**：本基线 2.3、2.5～2.7、3.5～3.6、第五章（RAG 规则）、8.1～8.6 与附录 B（字段/约束/状态机/保留期），以及 `Backend/shared` 已实现的 LLM 适配与模型路由规则。
- **测试与评测**：归档 07 的夹具与验收设计、本基线 5.8～5.9、8.4～8.5、9.5、附录 B/C，加上 `requirements-traceability.csv`；如工程说明与归档冲突，以归档为准并将差异登记为待确认。

## 3. 状态与完成口径（防虚报）

- **接口 `实现状态`**：只按当前代码、契约/权限正反向实测与登记表证据更新。当前 `api-todo.csv` 中 **8 项为 `已实现`**（API-001～004 就绪/认证、API-075～078 模型路由管理），其余 **76 项为 `TODO`**；受保护的业务占位接口通过鉴权后返回 501 `NOT_IMPLEMENTED`，权限不足仍先返回 403。接口级 `已实现` 不等于对应 FR 整项验收通过，G1-C 与 G4-A08 仍按真实业务联调及复核签字状态如实登记为进行中/阻塞。
- **进程探针 vs 契约探针**：`GET /livez` 是进程存活探针；公开的 `GET /api/v1/health`（API-001）已实现，依赖就绪返回 200 `{"status":"ok"}`，未就绪返回 503 `{"status":"unavailable"}`，且不暴露密钥、数据库地址或堆栈。
- **任务状态**：`未开始 / 进行中 / 待复核 / 已完成 / 阻塞`（定义见基线 6.1）。FR 的 `当前结论` 只允许 `未执行 / 通过 / 失败 / 阻塞`，外部资源缺失或未执行记未执行/阻塞，不计入通过。

## 4. 修改与校验流程（提交前必做）

在仓库根目录执行（脚本仅用 Python 标准库；项目运行与测试使用 Python 3.12）：

```bash
# 1. 若修改了 docs/Api/api-todo.csv：同步生成两份后端 registry.py 与前端 endpoints.ts
python Backend/scripts/generate_contracts.py

# 2. 若接口/任务表字段变化：将 CSV 同步进基线 6.3 与 8.1/8.2 表格，再做只读一致性检查
python Backend/scripts/check_docs_consistency.py --fix
python Backend/scripts/check_docs_consistency.py

# 3. 后端代码/生成物变更后运行对应测试与静态检查
cd Backend/user-client && uv run ruff check app tests
cd ../ctr-client && uv run ruff check app tests
# 全量 pytest：先准备独立 PostgreSQL 16 测试库，并按 Backend/platform/README.md 设置 A08_* / CAMPUSQA_AUTH_TEST_* 环境变量后执行 uv run pytest
# 未配置测试库时数据库用例跳过，仅代表非数据库用例结论，不得把跳过写成全量集成通过：
# user-client: uv run pytest --noconftest tests/test_scaffold.py tests/test_rag_scaffold.py tests/test_health_gate.py tests/test_llm_adapter.py tests/test_llm_self_check.py tests/test_llm_spec_alignment.py
# ctr-client:  uv run pytest --noconftest tests/test_scaffold.py
```

规则提醒：

- 生成文件（两份 `app/api/registry.py`、`Frontend/src/api/generated/endpoints.ts`）**禁止手工编辑**。
- 归档 `archive/main-baseline/Markdown/` 是本次复核的规范依据；本目录基线对齐稿与任何新增 D-xx 若与其冲突，不得自行宣称已取代归档，应先取得用户或评审确认。
- `archive/main-baseline/` 的原始 01～08 与工作簿**禁止修改**；如确需改变历史规则，先取得用户或评审确认，再在对齐稿正文与证据中记录并新增下一个顺序 `D-xx`（当前已用到 D-19，下一个为 D-20），写明被变更的原条款与影响的 AC/TC。编号 `API-080` 永久作废不复用。
- 不得提交 `.env`、密钥、个人数据、盲题金标、文件卷产物或临时脚本。
