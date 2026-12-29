# 当前时间问句 `asOf` 继承优先级切片详细设计（#140 Top 5）

## 1. 缺陷与根因
Issue #140 交叉验证 Top 5 实测：恢复历史有效日期 `asOf=2024-03-01` 后，用户追问“借书逾期现在怎么处理”，全文检索与向量检索两路的 `effective_date` 过滤参数仍为 `2024-03-01`——拿旧日期生效的政策去回答“现在”的办事问题，且原生成提示中未体现该旧日期。

代码根因（`campusqa_shared/rag/frame.py` `FrameResolver.resolve_turn`）：
- 基准帧 `base` 深拷贝自 `base_frame`（带历史 `as_of` 与 `confirmed["asOf"]`）；
- 只有 `explicit_as_of is not None` 时才覆盖 `base.as_of`（`frame.py:336–338`），没有任何分支清理历史继承的 `as_of`；换主题或换事项虽然会重置 `SemanticFrame` 顺带清掉 `as_of`，但**同主题/同事项下问“现在”不会触发该重置**，于是旧日期一直粘滞。

## 2. 调研参考（均实测 HTTP 200）
1. Python `datetime` / `date` 日期语义参考：https://docs.python.org/3/library/datetime.html
2. PostgreSQL 16 日期时间类型与比较语义（政策 `valid_from`/`valid_to` 闭区间过滤）：https://www.postgresql.org/docs/16/datatype-datetime.html

## 3. 优先级规则（最小改动，仅改 `resolve_turn` 与审计 `trace`）
`asOf` 解析优先级定稿（由高到低）：
1. **本轮显式 `explicit_as_of`（API `asOf` 参数）**：最高优先，写入 `base.as_of` 与 `confirmed["asOf"]`（原逻辑不变，即使正文含“现在”也以用户显式传参为准）。
2. **本轮正文含窄词表当前时间指示词 `_CURRENT_DATE_CUE_RE = 现在|目前|当前` 且 `explicit_as_of is None`**：清除从 `base_frame` 继承的 `base.as_of`（置 `None`）并 `base.confirmed.pop("asOf", None)`。主链 `effective_date` 在 `as_of is None` 时本就走 `datetime.now(BEIJING_TZ).date()`（真实今天北京时间日期），全文与向量两路共用同一 `effective_date` 参数因此天然一致。
3. **普通省略追问（不含上述 3 个当前词、未显式传 `asOf`）**：保留历史 `as_of` 继承不变（如基线已锁定的 `"那金额是多少"` 继承 `2024-03-01`，本设计不打破）。
- **审计展示**：在 `ask_service.py` 计算 `effective_date` 后统一写入 `state.trace_parts["effectiveDate"] = effective_date.isoformat()`（合并入消息 `trace` JSONB），审计与排查可直接看到本轮实际用于过滤的生效日期；`frame_effective.asOf` 保持 `None` 语义（代表默认按今天）。
- **不改范围**：`extract_slots` 文本日期解析（如把“2023年”解析成 `asOf`）不在本片新增；词表冻结 3 词（`现在/目前/当前`，不含“最近”等模糊词）防误清历史时点查询；无迁移、84 接口与 SSE `done` 载荷零变化、CSV 不动。

## 4. 测试矩阵与实测
新增 `Backend/user-client/tests/test_as_of_current_date_boundary.py`（纯离线）：
1. 3 个当前词（`现在/目前/当前`）在**同事项非重置路径**（断言 `frame.matter` 仍为原事项防止换事项重置假绿）下清除继承 `as_of` 与 `confirmed["asOf"]`，且不改传入的 `base_frame` 原对象；
2. 纯省略追问 `"那金额是多少"` 仍继承 `2024-03-01`（历史底数锁定）；
3. 显式 `asOf` 与“现在”同现时显式参数最高优先（`2025-05-01`）；
4. 服务级双路 spy（`vector_search` / `fulltext_search` `AsyncMock`）：两路 `effective_date` 参数完全相等且当前性问句落今天、省略追问落 `2024-03-01`、显式参数落指定日，且落库 `trace["effectiveDate"]` 与实际检索日期 ISO 完全一致。
