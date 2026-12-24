<!-- CampusQA-RAG Pull Request 模板：实现完成或复核 Approve 时，请顺手登记台账（规则见下） -->

## 1. 变更摘要与关联任务
- 任务编号（对应 `docs/Api/delivery-plan.csv` 的 `任务编号`，如 G4-C）：
- 变更说明（改了什么、为什么改）：

## 2. 本次涉及接口登记表（无接口改动填“无”）
| 接口 ID | 负责人 | 自测命令与真实结果 | 合并前建议状态（未获复核前填 TODO） |
|---|---|---|---|
| API-xxx | | 例：隔离 PG16 用户端 xxx passed / 0 skipped | TODO |

## 3. 台账登记三规则（提交 PR 与复核 Approve 前请逐项勾选）
1. **谁实现谁登记，只改自己的行**
   - 在 `docs/Api/api-todo.csv` 的 `契约备注` 中填写本接口的真实测试证据（命令、通过数、是否 skipped），未拿到非本人复核 Approve 前 `实现状态` 保持 `TODO`（备注可写“已实现待复核”）。
   - [ ] 只改了本 PR 负责的接口行；**未用脚本全量重写 CSV、未带 UTF-8 BOM、未改他人行或分工列（`负责人`/`计划阶段` 等）**。
   - [ ] 未擅自修改 `delivery-plan.csv` 的负责人/复核人；如需变更分工已在 PR 描述单独说明并取得老师或全队确认。
   - 注意：**接口解除 `TODO` ≠ 任务阶段验收**。任务 `状态` 只用基线 6.1 五档（`未开始 / 进行中 / 待复核 / 已完成 / 阻塞`），不得自造“已验收”等词。
2. **复核人 Approve 时同步签署接口状态**
   - 基线 8.4 解除三要件：① 代码合入主干（或 PR 即将合入且基准为最新主干）；② 契约字段、鉴权/归属与正反向用例有真库实测通过证据；③ 负责人与非本人复核人签字（GitHub Review Approve 即复核签名，本人不能给自己的代码批 Approve）。
   - [ ] 复核人 Approve 时已核对上述三要件；满足时在收口/合并前把对应接口 `实现状态` 改为 `已实现`，并在 `契约备注` 写明原 PR 号、复核人姓名、Approve 日期与 commit sha（或 merge commit）。
   - [ ] 仅代码挂载但未拿到非本人 Approve 的接口（如无 Review 记录的历史 PR）不提前解除 `TODO`。
3. **改完 CSV 必跑同步与一致性门禁（全绿再提交）**
   - [ ] 已在本地依次运行并通过：
     ```bash
     python Backend/scripts/generate_contracts.py
     python Backend/scripts/check_docs_consistency.py --fix
     python Backend/scripts/generate_contracts.py --check
     python Backend/scripts/check_docs_consistency.py
     ```
   - [ ] 只 `git add` 预期修改的文件（不含 pytest 临时目录/env 文件）；README 手写汇总数字由收口/维护统一核对，避免多 PR 互相覆盖撞车（但自己接口行描述需保持一致）。

## 4. 验证与合并检查
- 后端测试（注明是否 `CAMPUSQA_REQUIRE_DB_TESTS=1` 真库、0 skipped）：
- Ruff / 前端 `vitest run` / `vue-tsc --build`：
- Alembic 迁移（如有新增迁移）：`down_revision` 已接最新主干 head，且 `alembic heads` 为单 head：☐ 不适用 / ☐ 已确认
- 是否修改 `api-todo.csv` / `delivery-plan.csv`：☐ 否 / ☐ 是（若是，合并前请 rebase 或 merge 最新 `main` 解冲突后再请复核）