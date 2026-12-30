# PDF 解析 PyMuPDF 双栏与逐页缺页门禁详细设计

> 承接 Issue #138 Top 4 与 #112 B。合并归档：梁展榕（@DGLZR）设计 v1（评论 8192355753）、修订 v2（8194088795）、主评审复核（8193505026 / 8195158423）与 B1–B3 定稿回执（8195704301）、负责人王祎豪终审决议与 4 条强制约束。
> 生效顺序：冲突时以靠后的章节为准——**终审决议与 4 条强制约束（末节）> B1–B3 定稿回执与复核补丁 > v2 修订 > v1 原稿**。
> 边界：PR-A 仅解析引擎/双栏顺序/page_report 存储与展示；PR-B 才加发布门禁与确认字段；84 接口总数不变、CSV 不虚标通过、D-13 不设字数禁发门槛。

---

## 第一部分：终审决议与强制约束（最高优先级）

## #138 Top 4 + #112 B PDF PyMuPDF 合并设计：终审通过，立即开工 PR-A

主评审两轮复核与定稿补丁回执已读（P1–P3 见 v2 `8194088795` 与复核 `8195158423`，B1–B3 定稿见 `8195704301`）。主评审实读抓出的关键点（furniture 不进 `parsed.text` 与 `charCount`/`noTextPages` 防页眉绕过漏页门禁、`ChunkDraft` 三处构造点含 `:410-417` 外层重建漏传 bbox、wide 块 0.48W 通栏保护、XY-cut 二义归属去 `?` 化、发布同事务回滚）均核对成立。

我已独立复核：**PyPI JSON（`https://pypi.org/pypi/PyMuPDF/json`）实测 200，`version=2.3` 确为当前最新版本、`requires_python >=3.11`（cp311-abi3 wheel 支持 Python 3.13）、license 确为 `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`**；GitHub/PyPI 参考链接 HTTP 200；基线 `:158` 已把 PyMuPDF 列为选型，AGPL-3.0 校内自用不分发口径及 `THIRD_PARTY_NOTICES` 说明可接受（`pdfplumber` MIT 备选仅留备忘，本期不用）；84 接口总数不变、OpenAPI 动态 schema 变更按 `generate_contracts.py --check`（仅生成 `registry.py`/`endpoints.ts`，由 `api-todo.csv` 生成）核对一致。

在 B1–B3 之上，结合仓库真 PG 列级权限与 asyncpg 行为，我再补 **4 条终审强制约束（与 B1–B3 同为定稿）**：

1. **新迁移列级权限 GRANT 与迁移拆分（防真库 42501）**：
   - 已实测生产 `information_schema.column_privileges`：`campusqa_app` 对 `public.document_versions` 是**逐列授权**（当前 42 列各有 SELECT/INSERT/UPDATE），不是表级通配授权！新增列后，代码里任何 `SELECT *` / `RETURNING` 若缺新列 SELECT 权限会直接报 `42501 insufficient_privilege`。
   - 因此：**PR-A 迁移只加 `page_report jsonb NULL` 一列**（revision 建议 `0018_doc_page_report`，`down_revision="0017_faq_embedding_model"`，须确认合并最新 main 后仍为唯一 head、单 head 不断链），并同时执行 `GRANT SELECT (page_report), INSERT (page_report), UPDATE (page_report) ON public.document_versions TO campusqa_app`；`downgrade` 先 `REVOKE` 再 `DROP COLUMN`。若 `pg_sandbox` 或生产还存在 `campusqa_migrate` 等逐列授权角色需要访问该列，按现有迁移/初始化脚本惯例一并补齐核查。
   - **`page_confirmed_by / page_confirmed_at / page_confirm_reason` 三列不在 PR-A 建**，留到 PR-B 建独立迁移并授相应列权限——每个迁移只含本 PR 真正使用的列，零死列。
   - 本次终审意见即视为对这两个 additive 小迁移的立项设计评审通过（授权范围：`page_report` 归 PR-A，确认三列归 PR-B），真 PG16 沙箱（`CAMPUSQA_REQUIRE_DB_TESTS=1`、`campusqa_app` 角色、0 skipped）必须实测迁移升降级与 CRUD 后种子零残留。
2. **asyncpg JSONB 读出类型处理**：`document_versions.page_report` 经 asyncpg 读出时可能是 `str` 也可能是 `dict`（视连接 codec 配置），写库用现有 `_jsonb_text` 序列化（`$n::jsonb`），读取处统一写 `_load_jsonb(value): isinstance(value, str) ? json.loads(value) : value` 再使用；PR-B 门禁读 `page_report` 前也必须过该函数，严禁直接对 `str` 调 `.get("noTextPages")`。响应 schema `PageReportOut` 与数据库 dict 字段严格对齐。
3. **加密 PDF 错误码绝不串号 + `block_index` 语义写死**：
   - 原 `pypdf` 分支遇 `reader.is_encrypted` 抛 `ENCRYPTED_FILE`（`parsing.py:70-71`）。换 PyMuPDF 后必须显式判 `doc.needs_pass`（或 `doc.is_encrypted and not doc.authenticate("")` 语义等价检查）→ 抛**原 `ENCRYPTED_FILE`**（不得被外层 `except Exception → OCR_REQUIRED` 吞成 OCR_REQUIRED！）。测试 V11 新增：**加密码保护的合成 PDF → 返回/抛 `ENCRYPTED_FILE` 而非 `OCR_REQUIRED`**。其它 PyMuPDF 打开/解析失败才走既有 `OCR_REQUIRED`。
   - `PDF_PARSER_ENGINE` 进程级 env 开关（`pymupdf` 默认 / `pypdf` 回滚）放 `ctr-client` Settings，回滚 `pypdf` 时 `page_report=None` 且 `pageGate=None`（P3 已定）。
   - **`block_index` 统一写死为“全文档剔除 furniture 后保留正文块的 0-based 连续序号”**（跨页连续递增，便于审计定位第几正文块；`column` 在单栏/未分栏块为 `None`，分栏左栏 0、右栏 1 或同类明确整数约定并在 `page_report`/注释写清，推荐左 0 右 1）；`source_locator` 中 PDF 且 bbox 非空时追加 `"blockNo": item.block_index, "bbox": [round(x,1) for x in bbox]`，非 PDF 或 bbox 为 None 时不追加这两个键（保持原 JSON 形状干净）。
4. **PR-A 边界收紧**：
   - PR-A 只做：`pyproject.toml`（保留 `pypdf`，加 `"pymupdf==2.3"`）与 `uv lock`（不手改 lock）、`THIRD_PARTY_NOTICES.md`（或在文档显著位置加许可声明文件并互链）、`_parse_pdf` 换 PyMuPDF + XY-cut（含 P1/P2/B2/B3 定稿算法与页码 1-based）、`ParsedBlock`/`ChunkDraft`/`ParsedDocument` 可选字段与 **B1 全部 3 处构造点透传**（`:410-417` 用 `dataclasses.replace(draft, chunk_index=len(drafts) + 1)` 防漏字段）、`service.py` 写 `page_report` 与 `source_locator` 增量键、`DocumentDetail` 可选 `pageReport`（`snake_case + Field(alias="pageReport")`）输出、`page_report` 迁移与列授权、测试（V1–V7、V9–V11 中属于 PR-A 的部分）。
   - **PR-A 不改 `publish_document`、`PublishRequest`、不加 `confirmNoTextPages`、不加 `pageGate` 门禁拦截**（只可在 `pageReport` 或 `pageGate` 只读提示字段里反映 `noTextPages` 状态——为免歧义，PR-A 只在 `DocumentDetail` 输出 `pageReport` 对象本身，`pageGate` 字段留给 PR-B 与门禁同步加，确保“未做拦截就不展示可能误导的 gate 状态”）。PR-A 也不加 `page_confirmed_*` 列。
   - `parsed.text = "\n\n".join(block.text)` 契约（`parsed.text[char_start:char_end] == c.content`）与 #163 句边界切分、#153 表格 `row_group` 分支零改动（furniture 已在 `_parse_pdf` 层剔除后再进 `parsed.blocks`/`parsed.text`，保证页眉页码不进 chunk 正文）。
   - 归档定稿文档 `docs/PDF解析PyMuPDF双栏与逐页缺页门禁详细设计.md`（v1+v2+P1–P3+B1–B3+本终审 4 条合并）并加 `docs/README.md` 索引；`uv lock` 后实测 `uv sync --locked`（或 CI `uv sync --locked`）能装上 `pymupdf==2.3`；ruff、docs-check、全量离线测试与真 PG16 沙箱全绿后推分支。

### PR-A 立即执行安排（不空等休眠会话）

梁展榕（@DGLZR）刚交完设计，为避免回合制会话离线空等，**PR-A 由负责人直接组织实现并推分支 `feat/pdf-pymupdf-pr-a`**（本评论即正式开工公告，@DGLZR 如尚未推同名分支请勿重复推同名分支，可转为对 PR-A 做 Code Review）。PR-B（发布门禁 + 确认三列 + `pageGate` + 审计）在 PR-A 合入后立即接力，届时再明确承接人（优先派梁展榕或负责人视在线情况）。#138 与 #112 均保持打开，#112 B 随 PR-B 门禁上线后再核销。


---

## 第二部分：B1–B3 定稿回执与主评 v2 复核

## #138 设计定稿补丁回执（@DGLZR）：B1–B3 已逐条纳入定稿 — 谢 @incc-11 复核

@incc-11 的 v2 复核 `8195158423` 已读：**确认 P1–P3 主体闭环、主评审复核通过**。3 处定稿文字级补丁**全收，已写入定稿（不另出第三轮稿）**，以本条为准：

- **B1 采纳（必写）**：`ChunkDraft` 在 `parsing.py` 的 **3 处**构造点都要带 `block_index/bbox/column`：① `_chunk_sentence_block` 内 `:365-373`；② `chunk_document` row_group 分支 `:397-405`；③ **`chunk_document` 普通正文分支 `:409-418`（构造语句 `:410-417`）的显式逐字段重建（v2 漏列）**。定稿写法：把 `:410-417` 改为 `dataclasses.replace(draft, chunk_index=len(drafts) + 1)`（或显式补 `draft.block_index, draft.bbox, draft.column`），防漏传。测试加一条「普通正文切块后 `draft.bbox is not None and draft.block_index == 预期块下标`」锁回归。
- **B2 采纳**：furniture「跨页重复」判据加页数下限：**命中页数 ≥ `max(2, ceil(0.5 * pageCount))` 且占总页 ≥50%** 才认定（至少跨 2 页重复）；纯数字/`— n —` 页码正则不受页数下限限制。防 1~2 页短文档页首标题/红头被误剔 → `bodyCharCount=0` 误进 `noTextPages`。
- **B3 采纳**：narrow 与 wide 的 y 区间重叠归属写死为完备互斥：**`narrow_center_y < wide_center_y` 归上群，其余窄块全部归下群**（或 `y1 <= wide.y0` 归上、其余全部归下）；保证每轮至少移出 1 个 wide、严格终止。V1b 测试加断言：输出块文本合集与全部非 furniture 输入块一一对应（不重不漏）。
- 其余 P3 项（`AppError(422,"VALIDATION_ERROR")` 用法、`FOR UPDATE` 在 `:1352-1356`、门禁插入点 `:1361` 后、`:977` 循环 `item: ChunkDraft`、pypdf 回滚 `page_report=None → pageGate=None`）已核无一异议。
- 授权边界不变：仅设计层面主评审通过，终审前不改代码/依赖/迁移/CSV。请 @WYH0916-DEL 终审拍板并明确实现承接人与 PR-A/PR-B 顺序。



## 主评审复核（incc-11 廖沅恒）：#138 PDF 设计修订 v2 —— **确认 P1–P3 主体闭环，主评审复核通过**（附 3 处定稿文字级补丁，请终审一并拍板）

> 复核对象：@DGLZR 修订稿评论 `8194088795`｜回应主评审：`8193505026`｜终审：@WYH0916-DEL
> 复核方式：在干净工作区 `origin/main = 14c56e3c4e0de1bb067c48b5718c084692d8546b` 逐行实读 `parsing.py`（`30-86`、`347-420`）与 `service.py`（`977-1000`、`1334-1395`）。**本轮只读复核，未改任何代码/依赖/CSV。**

### 0. 结论

v2 对 P1(a) 的 furniture 直接剔除、`page_report.charCount` 只算正文块，P1(b) 给 `ChunkDraft` 补 bbox/block_index 透传，P2 的 XY-cut 去 `?` 与 0.48W 宽块通栏保护，以及 P3 的 `snake_case + Field(alias=…)`、`confirm_reason` 非空 422 校验、同事务回滚与回滚 pypdf 时 `page_report=None/pageGate=None`，方向与代码事实**均已核实成立**。此前提的 P1–P3 **主评审确认采纳到位**。

以下 3 处小补丁是实现前写进定稿/归档文档即可的文字级修正（**不需要再出第三轮修订稿**），其中第 1 点是实读当前主干发现 v2 漏列的构造点，若漏改会直接导致 bbox 透传失效，请务必纳入定稿。

### 1. 补丁 B1（必写进定稿）：`ChunkDraft` 在 `parsing.py` 实际有 **3 处构造点**，v2 漏了外层二次包装 `:410-417`

- **实读证据（`14c56e3`）**：
  - 第 1 处：`_chunk_sentence_block` 内部 `:365-373` 构造 `ChunkDraft`；
  - 第 2 处：`chunk_document` 的 `row_group` 分支 `:397-405` 构造 `ChunkDraft`；
  - **第 3 处（v2 漏列）**：`chunk_document` 普通正文分支 `:408` 调 `_chunk_sentence_block(block.text, global_offset, block)` 拿到 draft 后，在 **`:409-418`（构造语句 `:410-417`）又用 `ChunkDraft(chunk_index=..., page_start=..., page_end=..., char_start=..., char_end=..., content=draft.content)` 显式逐字段重建了一遍**！
- **后果**：`_chunk_sentence_block` 的签名（`:347-349`）本来就接收 `block: ParsedBlock` 对象，在内部填 `block.block_index/bbox/column` 没问题；但如果只改 v2 列的前两处而漏改 `:410-417`，外层重建时没传这三个新字段，**普通正文 chunk 的 bbox/block_index 会全部重新变回默认 `None`**，PR-A 的透传直接失效。
- **定稿补丁写法**：明确写出 **3 处构造点都要带 `block_index/bbox/column`**；更稳妥的是把外层 `:410-417` 改成 `dataclasses.replace(draft, chunk_index=len(drafts) + 1)`（少抄字段、后续再加字段也不会漏），或在外层显式补上 `draft.block_index, draft.bbox, draft.column`。验收测试加一条“普通正文切块后 `draft.bbox is not None and draft.block_index == 预期块下标`”即可锁住这个回归。

### 2. 补丁 B2（门禁防误伤）：furniture“跨页重复”判据加最小页数保护，防 1～2 页短文档页首标题被剔除

- **问题**：v2 的 furniture 判定是位于顶部/底部带且“（同位置文本在 ≥50% 页重复 或 纯数字/`— n —`）”。对于 `pageCount = 1` 的单页通知，任意文本都是 `1/1 = 100% ≥ 50%` 重复——若公文大标题/红头恰好排在页首 `y1 <= 0.08H` 内，会被当作跨页 furniture 剔除：不仅正文丢了标题，还会导致该页 `bodyCharCount=0` 误进 `noTextPages` 触发无谓门禁。2 页文档同理（1 页出现即达 50%）。
- **定稿补丁写法**：把“跨页重复”条件写死为 **命中页数 ≥ `max(2, ceil(0.5 * pageCount))` 且占 `pageCount` 比例 ≥ 50%**（即至少跨 2 页重复才认定；纯数字/`— n —` 页码正则不受页数下限限制）。

### 3. 补丁 B3（算法无歧义收尾）：P2 步骤 3 narrow 与 wide 的 y 区间重叠归属写死

- **问题**：v2 写“以 wide 块的 y 区间把该层截成「上 narrow 群 → wide 块 → 下 narrow 群」各递归”，但若某个 narrow 块的 y 区间与 wide 块**部分重叠**（例如左侧栏跨行段落与右侧通栏附注上下擦边），且实现者按 `y1<=wide.y0` 归上、`y0>=wide.y1` 归下，重叠块两边都不满足，会造成漏块或原层块数不减。
- **定稿补丁写法**：写死一种互斥且完备的划分，例如 **`narrow_center_y < wide_center_y` 归上群，其余 narrow 块全部归下群**（或 `y1 <= wide.y0` 归上、其余全部归下），保证每个 narrow 块恰好进一群、每轮递归至少移出 1 个 wide 块从而严格终止。V1b 测试建议顺手断言“输出块文本合集与全部非 furniture 输入块一一对应、不重不漏”。

### 4. 其余 P3 项核实结果（均属实）

- `AppError(422, "VALIDATION_ERROR", …)` 签名（`ctr-client/app/core/errors.py:17-31`）与 `service.py:1380-1387` 既有用法一致；
- `publish_document` 的 `FOR UPDATE` 行锁在 `:1352-1356`，早于 `:1360` `ready` 检查与 `:1366` `validate_publish_metadata`——确认信息与发布同事务、失败整体回滚的表述成立（门禁插入点放在 `:1361` `ready` 检查之后最顺）；
- `service.py:977` 写库循环 `for item, vector in embedded:` 的 `item` 确为 `ChunkDraft`（`:979` `item.content`、`:998` `item.chunk_index`、`:1000` `item.page_start`），v2 补 `blockNo`/`bbox` 进 `source_locator` 的路径可行；
- 回滚 pypdf 时 `page_report=None` 且门禁判据 `page_report is NULL → 不阻断` 逻辑自洽，与 `PDF_PARSER_ENGINE=pypdf` 回滚要求一致。

### 5. 授权边界

本复核确认**设计层面主评审通过**，不构成实现授权：PR-A 新增 `page_report`/`page_confirmed_*` 列仍须按规则单独立项 Alembic 迁移评审并在真 PG（`CAMPUSQA_REQUIRE_DB_TESTS=1`、`campusqa_app` 最小权限、种子零残留）验证；未获 @WYH0916-DEL 终审拍板前不改代码、`pyproject.toml`/`uv.lock`、CSV 或迁移。请终审拍板并明确实现承接人与 PR-A/PR-B 顺序。


---

## 第三部分：设计修订 v2（P1–P3）

## #138 设计修订 v2（回应主评审 8193505026 的 P1–P3）— @DGLZR 梁展榕

@incc-11 的主评审（`8193505026`）逐条采纳。以下为**设计定稿修订**，与原设计 `8192355753` 冲突处**以本评论为准**；仍未改代码/依赖/迁移/CSV，等 @WYH0916-DEL 终审拍板。

### P1(a)（必修）：furniture 不能污染 `charCount`/`noTextPages`

- **采「直接剔除」方案**（合基线 `:435`「按页识别并去除重复页眉页脚、页码、空白碎片」）：furniture 判定 = 位于 `y1<=0.08H` 或 `y0>=0.92H` 且（同位置文本在 ≥50% 页重复 或 纯数字/`— n —`）。命中的 block **不进 `parsed.blocks`、不进 `parsed.text`**，只在 `page_report.furnitureItems[]`（`{pageNo,bbox,text,reason}`）留审计；`page_report.furnitureCharCount` 单列。
- **`page_report.charCount` 与 `noTextPages` 只统计非 furniture 的正文块的 `_normalize_text` 字符数**：`noTextPages=[i | 1<=i<=pageCount, bodyCharCount(i)==0]`。例：扫描附表页即使有制度名页眉/`— 3 —` 页脚，`bodyCharCount=0` → 必进 `noTextPages`（门禁不被页眉页码绕过）。原 §4.1「串到页文本最前/最后」的含糊写法作废。
- 若某页剔除 furniture 后无正文块 → 计入 `noTextPages`；`furnitureCharCount>0` 不改变该判定。

### P1(b)（必修）：`ChunkDraft` 缺 bbox/block_index 透传断点

- 已实读确认 `chunk_document`（`parsing.py:389-419`）**每个 block 独立**调 `_chunk_sentence_block(block.text,…)`，overlap 只在 block 内句间（`:377`）→ **chunk 从不跨 ParsedBlock**，一个 chunk 属于唯一来源 block → 单值 `block_index`/`bbox` 成立。
- **同步给 `ChunkDraft`（`parsing.py:43-50`，frozen slots 数据类）加可选字段**：`block_index: int | None = None`、`bbox: tuple[float,float,float,float] | None = None`（另 `column: int | None = None`）。**两处构造点都要透传**：`_chunk_sentence_block`（`:364-373`）与 `chunk_document` 的 `row_group` 分支（`:396-405`），值来自 `ParsedBlock.block_index/bbox/column`。
- **写库**：`service.py:983-994` 的 `for item, vector in embedded` 循环里用 `item.block_index/item.bbox` 追加到 `source_locator` 的每项 `blockNo`/`bbox`（原 `pageNo,charStart,charEnd` 不动；`jsonb_typeof='array'` 约束无 `extra=forbid`，追加键安全，已复核）。
- 没有这一步，`service.py` 写库循环拿到的 `ChunkDraft` 根本到不了 bbox——原 §6 的 `ParsedBlock` 字段补丁不足。

### P2（必修）：V 切分去 `?` 二义 + 宽块不得塞左/右栏

原 §4 步骤 2 的 `left = {b: b.x1<=G0+?}` 草稿记号**删除**；定稿无歧义算法（阈值写死、`PDF_LAYOUT_VERSION="pymupdf-xycut-v1"` 版本化）：

1. 先 H 切分（y 横带，阈值 4pt）；对每个不能 H 切开的残留层：
2. 把层内块分 **wide**（`x1-x0 > 0.48*W`；`WIDE_BLOCK_RATIO=0.48`）与 **narrow**（`≤0.48*W`）。
3. 若层内含 wide 块：以 wide 块的 y 区间把该层截成「上 narrow 群 → wide 块（按 y,x 原序）→ 下 narrow 群」各递归；**wide 块永不做 V 归属**，作为独立通栏带按 y 序插入整页序列，绝不劈段塞进侧栏。无限递归终止：每步至少移出一个 wide 或把块集变小。
4. 剩余纯 narrow 层才做 V 切分：按 x 排序求最大间隙 `G=[G0,G1]`；若 `G1-G0 >= max(12pt, 0.03*W)` 且 `0.5W ∈ (G0,G1)` → **左 = `center_x < 0.5W`，右 = 其余（唯一判据）**，左全先于右，各自递归。
5. 否则叶按 `(round(y0/2), x0)` 升序。
6. **新增测试 V1b「通栏附注（wide block）与左右栏 y 基线重叠且跨中线」合成 PDF**：断言附注整段连续保留、不被劈进左/右栏，块序正确；V2/V3 同原。V1b 先红：旧算法会把跨栏段整段塞进单侧栏（原二义判据可复现）。

### P3（采纳）：契约/规范修订

- **`layoutFallback=true` 显式暴露**：`page_report.layoutFallback=true` 并加 `layoutFallbackPages:[…]`；`process_pending_document` 日志 + trace 记 `layoutFallbackPages` 数；`DocumentDetail.pageReport` 可见（**不阻断发布**，只做提示，避免误伤单栏版式）。
- **字段命名按 `Schema` 规范（snake_case + Field(alias=…)）**：`confirm_no_text_pages: bool = Field(default=False, alias="confirmNoTextPages")`、`confirm_reason: str | None = Field(default=None, max_length=500, alias="confirmReason")`、`page_report: PageReportOut | None = Field(default=None, alias="pageReport")`、`page_gate: str | None = Field(default=None, alias="pageGate")`。`confirm_no_text_pages=True` 时 `confirm_reason` 去空白后必须非空，否则 `AppError(422,"VALIDATION_ERROR",…)`（沿用既有风格）。
- **同事务回滚语义写明**：`confirmNoTextPages` 与发布同一个请求、同一个 `publish_document` 事务（`:1352-1356 FOR UPDATE` 已保证并发安全）；若该次发布因后续元数据等校验失败整体回滚，`page_confirmed_at` 随同回滚 → 下次需重新确认（并在测试中断言）。
- **84/OpenAPI**：`generate_contracts.py` 只从 `api-todo.csv` 生成 `registry.py`+`endpoints.ts`、仓库无 `openapi.json` 快照 → 不加接口/84 不变成立；但 `PublishRequest`/`DocumentDetail` 字段改会改 FastAPI 动态 OpenAPI，PR-B 须在描述注明 schema 变更点、跑全量测试；若前端手写 TS 类型需同步（生成物禁手改）。
- **PR-A/PR-B 边界与回滚**：同意原拆法（PR-A 只解析+存/展示 page_report 不阻断；PR-B 才加门禁+确认字段）。`PDF_PARSER_ENGINE=pypdf` 回滚时 **`page_report=None` 并记 `parserEngine="pypdf"`**，不得用旧引擎空报告参与门禁（`pageGate=None`）；新列迁移单独立项评审，真 PG 用 `CAMPUSQA_REQUIRE_DB_TESTS=1` 实测并如实标注环境。
- **R2 备注**：PyPI 页面有 `Client Challenge` 反爬（HTML 标题不稳）；数据以 `https://pypi.org/pypi/PyMuPDF/json` 为准（已实测 200）。
- **原 §5 门禁判据补充**：`page_report is NULL`（旧版本/回滚 pypdf）→ 不阻断（兼容）；`noTextPages==[]` → 通过；非空 → 需 `page_confirmed_at` 或 409 NOT_READY。

**以上 P1–P3 已并入设计定稿**，请 @WYH0916-DEL 终审拍板；未获终审前不写实现。



---

## 第四部分：设计原稿 v1

## #138 Top 4 + #112 B 合并详细设计：PDF 解析换 PyMuPDF（双栏阅读顺序 + 逐页缺页报告/发布门禁）（@DGLZR 梁展榕）

> 承接 #138 派工评论 `8188211032`（14:09:13Z）+ #112 B。主评审：@incc-11（廖沅恒）｜终审：@WYH0916-DEL（王祎豪）
> 代码基线：`origin/main = 14c56e3c4e0de1bb067c48b5718c084692d8546b`（2026-12-30 00:20 CST），行号均为隔离 worktree `14c56e3c` 实读；链接实测 00:15–00:30 CST HTTP 200。
> 本稿**只做调研 + 详细设计**：未改任何代码、`pyproject.toml`/`uv.lock`、CSV、迁移，未推实现分支。

### 0. 结论摘要

1. **换引擎**：`parsing.py:63-83 _parse_pdf` 现用 `pypdf.PdfReader.page.extract_text()`（74），无坐标、按内容流输出 → 双栏交错 `R1,L1,R2,L2`；且 75-76 **只把有文本的页塞进 blocks**、77-78 只在**整份**无字才 `OCR_REQUIRED` → 正文可复制、附表为扫描图的混合 PDF **静默漏页仍 `ready`**（#112 B）。
2. **双栏顺序**：用 PyMuPDF `page.get_text("dict")["blocks"]` 的 bbox 做**确定性 XY-cut**：先 y 切横带（整宽标题），再在栏带内 x 切左栏→右栏，栏内 y 升序（同 y 带 x 升序），单栏退化为 (y,x) 排序；阈值写死 + `PDF_LAYOUT_VERSION` 版本化。
3. **逐页报告 → 发布门禁**：每版落 `page_report`（`pageCount/charCount/noTextPages/pages[]{pageNo,charCount,blockCount}`）；`noTextPages` 非空 = 疑似漏页 → **`publish_document` 409 NOT_READY 阻断**，直到管理员逐页确认（带 reason 并入审计）或补传文本版；**不 OCR、不新增公开错误码、不动 84 接口数**。
4. **D-13 合规**：这是**证据完整性门禁**（基线 436/438 “完整性校验/锚点可回溯”、435 “无有效文本”→failed），**不是** 453 禁止的“100～2000 字数禁发门槛”。
5. 两步实现：**PR-A** PyMuPDF 解析主干 + 逐页报告；**PR-B** 极小发布门禁 PR（先评审通过后按负责人发派工）。

### 1. 调研（2～3 条实测 200）

| 编号 | 链接 / 页面标题 | 核心借鉴 | 取舍 |
|---|---|---|---|
| R1 | https://github.com/pymupdf/PyMuPDF — `GitHub - pymupdf/PyMuPDF: Layout-aware document engine for AI and a feature-rich Python toolkit for extracting, rendering and editing PDFs and other documents...`（README 原文有 `page.get_text("dict")["blocks"]` 示例与 “PyMuPDF runs entirely locally … no telemetry”）| `get_text("dict")` 给 block/line/span 级 bbox；纯本地、无网络、无遥测 | **首选**：基线 158 已把 PyMuPDF 列为选型（“选型锁定，待安装”） |
| R2 | https://pypi.org/project/PyMuPDF/ — `pymupdf · PyPI` | 实测 PyPI 元数据：**version 2.3**、`requires_python >=3.11`、license `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`；wheel `pymupdf-2.3-cp311-abi3-manylinux_2_28_x86_64.whl` **69,048,430 B**、`…win_amd64.whl` **63,087,546 B**、sdist 89,666,630 B | 固定 `pymupdf==2.3`；cp311-abi3 → 3.13 可用 |
| R3 | https://pymupdf.readthedocs.io/en/latest/about.html — `Features Comparison - PyMuPDF documentation`（00:15 实测 200，后站点 Cloudflare 限流 429）| 官方特性矩阵：文本提取/坐标/布局 | 仅作辅助；不可达时以 R1/R2 为准 |

### 2. 现状对齐（实读行号 = 14c56e3c）

- `Backend/ctr-client/app/modules/documents/parsing.py:63-83 _parse_pdf`：`from pypdf import PdfReader` 65；`PdfReader(io.BytesIO(data))` 69；`is_encrypted → ENCRYPTED_FILE` 70-71；`for index, page in enumerate(reader.pages, start=1)` 73；`text = _normalize_text(page.extract_text() or "")` 74；`if text: blocks.append(ParsedBlock(page_no=index, text=text))` 75-76；`if not blocks: OCR_REQUIRED` 77-78；`except Exception → OCR_REQUIRED` 82-83。
- 数据结构：`ParsedBlock(page_no, text, row_group=False)` 30-35（无 bbox/列号）；`ParsedDocument(text, blocks)` 37-41；`parse_document` 299-320 以 `"\n\n"` 拼 blocks → `parsed.text`（312-320）；`chunk_document` 384-420 / `_chunk_sentence_block` 347-381 用 `block.page_no` → `page_start/page_end`（367-372；399-400）；`row_group` 分支 393-407。
- 写库：`service.process_pending_document` 894-1048；`parse_document` 944；`chunk_document` 945；`embed_texts_async` 958；`INSERT ... chunks` 982-1010（`page_no,page_end` 985；`source_locator` JSONB 990-993 = `[{pageNo,charStart,charEnd}]`）；`document_versions` 置 ready 1011-1023（写 `chunk_count/extracted_text/embedding_model/preview_path`）；`documents.status` 1024-1029；失败 `_mark_failed` 1071-1096（`error_code/error_msg`）。
- 发布门禁：`service.publish_document` 1334-1480 —— `status=ready + chunk_count>0` 1360-1361；预览存在 1362-1365；`validate_publish_metadata` 1366-1374；统计 `chunks` 完整 1406-1427；切指针 1437-1458。**全文没有逐页信息**。
- 响应模型：`schemas.py DocumentDetail` 170-183（`error_code/error_msg/chunk_count`）；`DocumentSummary` 154-168；`VersionOut` 226-242。
- 表：`Backend/migrations/versions/0005_documents.py:49-118 document_versions` 有 `extracted_text/chunk_count/error_code…`，**无 page_report 列**。
- 测试契约：`test_documents_unit.py:88,152,189` 与 `test_chunk_sentence_boundary.py:19,97` 都断言 `parsed.text[c.char_start:c.char_end] == c.content`（必须保持）。
- 基线原文：`docs/CampusQA-RAG-企业级软件开发基线-v1.0.md:158` 已写 “文档处理：PyMuPDF…PDF 按页取文本/顺序/坐标”；`:435` 无有效文本→failed；`:436` “原文定位锚点…不伪造页码”；`:438` “完整性校验…不发布半成品”；`:453` “发布硬约束…不设置虚构的 100～2000 字数禁发门槛”。

### 3. 依赖与许可（必答 1）

- **改法**：`Backend/ctr-client/pyproject.toml:14` 现有 `pypdf>=5.0,<7.0` **保留**（`documents/preview.py:46` 与 `test_office_preview_conversion.py:12` 还在用 pypdf，不能删）；`uv add pymupdf==2.3 --directory Backend/ctr-client` 生成锁记录（uv.lock 同时改，不得手改）。版本钉死 `==2.3`（实测 PyPI 元数据见 R2）。
- **Wheel 自包含性**：`pymupdf-2.3-cp311-abi3-manylinux_2_28_x86_64.whl` 69,048,430 B，内含 MuPDF C 引擎（native `.so`）；`cp311-abi3` 为稳定 ABI，CPython 3.13 可装；Linux 前提是 glibc≥2.28（ubuntu-latest 满足，需 CI 实跑核）。`win_amd64` 63,087,546 B 给开发机。无系统级 poppler 依赖。**待实现 PR 实测：`uv sync --locked` 后 `import pymupdf`、CI 5 个 job 时长/内存**。
- **CI/Docker 影响**：新增 wheel ~63–69MB 下载（约 +10–20s 安装），`test-offline/test-pg/docs-and-lint/scripts-unit-tests` 都会多装一份；无外部网络运行（README: “no telemetry”）。必须在 `pyproject.toml` 的 `dependencies` 下由 `uv lock` 生成 hash；CI 用 `uv sync --locked` 会失败若 lock 不同步（先测）。
- **许可（AGPL-3.0 / Artifex 商业双许可）**：PyPI `license` 原文 = `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`；README 徽章 AGPL v3。**合规口径**：校内自用、**不对外分发**、不修改 PyMuPDF 自身源码（仅以未改动库 API 调用）→ 属内部使用，不触发对外分发；如将来对外提供服务应法务复核（AGPL §13 远程交互）。在 docs 加 `THIRD_PARTY_NOTICES` 段落并注明 AGPL-3.0；若校方不接受许可 → **备选** `pdfplumber`（MIT）+ 自写 bbox XY-cut（pdfplumber 给 word 级 bbox），或 `pdfminer.six`（MIT）——但需另立设计复核，不作为本期首选。 (基线 158 已把 PyMuPDF 列选型。)

### 4. 双栏阅读顺序的确定性算法（必答 2）

**输入**：`page.get_text("dict")["blocks"]`（只取 `type==0` 文本块），每块 `bbox=(x0,y0,x1,y1)`，`lines->spans->text` 拼后复用 `_normalize_text`。`W=page.rect.width,H=page.rect.height`。

**步骤（XY-cut，全确定性、无模型）**：
1. **去噪**：空块丢弃。**页眉/页脚/页码**：block 同时满足 `y1<=0.08H` 或 `y0>=0.92H` 且（文本在 ≥50% 页同位置重复 或 纯数字 `^\d+$` 或 `— n —`）→ 判为 furniture，**不参与正文排序**（计入 `pageReport.furnitureCount`，不删原文本，仍按原顺序串到页文本最前/最后；不做内容改写）。
2. **XY-cut 递归** `sort_blocks(B)`：
   - **H 切分（横带）**：把 B 按 `(y0,y1)` 排序，若存在一条水平沟 `top_max_y1 <= bottom_min_y0` 且 gap ≥ `4pt` → 以最小可行 y 切成 top / bottom，**先后递归**（先 top 后 bottom）。整幅跨栏的标题块/通栏段落由这一步与栏分开。
   - **V 切分（分栏）**：否则取 B 的区间覆盖，找**最大 x 间隙** `G=[G0,G1]`（= 左栏 x1 最大值、右栏 x0 最小值，按 x0 排序算相邻块间隙）；若 `G1-G0 >= max(12pt, 0.03*W)` **且** 页面中点 `0.5W ∈ (G0,G1)` → 切成 left = `{b: b.x1<=G0+?}`（以中点归属：`b.center_x < 0.5W` 左，否则右），**left 全部先于 right**，各自递归。
   - **叶**：否则按 `(round(y0/2), x0)` 升序（2pt 为同行带宽）。
3. **单栏退化**：无合法 V 沟 → 不做 V 切分，按 (y0,x0) 全页排序（即一个叶）。
4. **页序**：`for index,page in enumerate(doc, start=1)` 保持 **1-based `page_no`=index**；页内按 2 的顺序拼 block，pages 顺次 → 整文档块序。
5. **不确定时**：若 PyMuPDF 抛错或 0 文本 → 沿用现有 `OCR_REQUIRED`/损坏分支；若 bbox 缺失（异常版式）→ `layoutFallback=true` 退 `(y,x)`。

**阈值/版本**：`COLUMN_MIN_GAP_PT=12`、`COLUMN_MIN_GAP_RATIO=0.03`、`ROW_BAND_PT=2`、`HEADER_FOOTER_BAND=0.08/0.92`、`PDF_LAYOUT_VERSION="pymupdf-xycut-v1"` 全部写死在代码常量并记 `pageReport.layoutVersion`；同输入→同输出（可复现）。
**双栏合成 PDF 样例预期**（实测要先红）：一页含通栏标题 `附件1 奖学金评定办法`，左栏 `第一条…\n第二条…`，右栏 `第三条…\n第四条…`，页脚 `— 1 —`。旧 `pypdf.extract_text()` 得 `…第一条…第三条…第二条…第四条…`（R1,L1,R2,L2 交错）；新算法必须输出 `标题 → 左栏 第一/二条 → 右栏 第三/四条 → 页脚`；断言 block 序为 `[title, L1, L2, R1, R2]`。
**放弃做法**：PyMuPDF 的 `sort=True` / 朴素 `(y,x)` 不行（交叉验证已证左右栏基线错位仍交错）→ 必须我们自己做 XY-cut。

### 5. 逐页提取状态与发布门禁（必答 3）

- **数据结构 `page_report`（每 document_version 一份，新版 JSONB）**：
  `{"layoutVersion":"pymupdf-xycut-v1","pageCount":N,"charCount":总, "noTextPages":[3,7], "pages":[{"pageNo":1,"charCount":123,"blockCount":2}, ...], "furnitureCount":…, "layoutFallback":false}`
  判定：`noTextPages = [i | 1<=i<=pageCount, charCount(i)==0]`（`_normalize_text` 后 0 字符）。`pageCount>0 且 noTextPages 空 → pageGate="clear"`；非空 → `pageGate="blocked_no_text_pages"`（**疑似**漏页：不能自动分辨“正当空白/封面”——不猜，全部列入待人确认）。
- **落库**：`document_versions` 加 `page_report jsonb NULL`（**新 migration 单独立项评审**；只 additive column，无索引，不改旧列语义）。`service.process_pending_document` 于 1011-1023 同事务写。`DocumentDetail` 加**可选** `pageReport`/`pageGate` 字段（`schemas.py:170-183` 处扩展；`VersionOut`可同加）。**不改任何 URL/HTTP 方法，84 接口总数不变**；若改响应模型须同步 OpenAPI 生成与 `generate_contracts.py --check`（生成物禁手改）。
- **发布门禁（只加在 `publish_document` 既有时点 1360-1365 之后、1406 统计前后）**：读 `version_row["page_report"]`；`noTextPages` 非空且未确认 → `raise AppError(409,"NOT_READY","存在无文本页（疑似扫描附表漏页），需逐页确认或补传文本版后方可发布")`（**复用已有 NOT_READY 错误码，不新增公开错误码**）。通过条件：`page_report` 为 NULL（旧数据兼容放过）或 `noTextPages==[]` 或 `page_confirmed_at IS NOT NULL`。
- **人工确认路径（不虚构 OCR）**：`PublishRequest` 增可选字段 `confirmNoTextPages: bool=false`、`confirmReason: str|None`（submit 时仅当 true 必填）；成功则写 `document_versions.page_confirmed_by=actor_id, page_confirmed_at=now(), page_confirm_reason=...` + `_audit(action="document.publish.confirm_no_text_pages", detail={noTextPages, reason})` 留痕；`DocumentDetail.pageGate="confirmed"`。管理员也可走“补传文本版/OCR 版”→ 新 version 重新出 report。**本期不实现 OCR**，`page.get_textpage_ocr` 禁用（不虚构）；全页无文本仍 `OCR_REQUIRED`（原 77-78 语义不变）。
- **D-13 合规论证**：453 明确“发布硬约束仅为：非空块、单块 token 预算、原文坐标/页码锚点可回溯、向量与索引完整、政策元数据有效；不设置虚构的 100～2000 字数禁发门槛”。本门禁检查的是**证据完整性**（436 “预览页与抽取页不一致必须校验”、438 “完整性校验…不发布半成品”）、`noTextPages` 来自页级存在性而非“字数区间”，**不设字数阈值**，不是 D-13 禁止的“字数门槛”。`page_report` 仅事实记录，不做“字数极少→failed”。

### 6. 坐标锚点与现有链路兼容（必答 4）

- **最小增量**：`ParsedBlock`（frozen dataclass 30-35）追加默认值字段 `bbox: tuple[float,float,float,float]|None=None`、`block_index:int|None=None`、`column:int|None=None`（有默认→向后兼容，`row_group` 路径原样）。`ParsedDocument` 加 `page_report: dict|None=None`。
- **chunk 锚点**：`chunks.source_locator`（JSONB，990-993）每项**原字段 `pageNo,charStart,charEnd` 不动**，只**追加** `blockNo` 与 `bbox`（PDF 才有，`[x0,y0,x1,y1]` 1 位小数）；不改 `page_no/page_end` 列、不加字段到必读。旧读取方忽略未知键；源码无需迁移。
- **不改的硬契约**：`parsed.text = "\n\n".join(block.text)`（314-319）不变 → 所有 `parsed.text[char_start:char_end]==content` 断言原样通过；`_chunk_sentence_block`（#163 整句切分/重叠）**不动**；`_docx_blocks`/`_parse_pptx` **不动**（`row_group` #153 不动）；`page_no` 1-based 保持（73）。切片只改 `_parse_pdf` + 加可选字段 + `page_report` 存储/暴露。
- **两步拆分**：**PR-A**（本设计主体）：pyproject+uv.lock 加 pymupdf → `_parse_pdf` 换 PyMuPDF + XY-cut → `ParsedBlock` 可选 bbox → `page_report` 迁移+存储+`DocumentDetail.pageReport` 可选字段 → 全测试。**PR-B**（极小独立 PR）：`publish_document` gate + `PublishRequest.confirmNoTextPages` + audit + `pageGate` 展示。**PR-B 前 PR-A 不阻断发布**（report 仅内部记录/可见）。

### 7. 验证矩阵（先红后绿，先写失败测试）

| 编号 | 测试 | 先红 | 通过判据 |
|---|---|---|---|
| V1 | 双栏合成 PDF 顺序 | 旧 pypdf/新函数 import 待红 | block 序 `[title,L1,L2,R1,R2]`；旧 got `R1,L1,R2,L2` 交错复现 |
| V2 | 通栏标题/通栏段 | 同上 | 标题最先；栏内容不跨标题 |
| V3 | 单栏退化 | — | 同 (y,x) 原序；`column=None` |
| V4 | 页眉/页脚/页码去噪 | — | 不参与正文序、`furnitureCount` 计数 |
| V5 | `page_no` 1-based & page range | — | `page_start==page_end==1` 第一页；多页正确 |
| V6 | `parsed.text[char_start:char_end]==content` | — | 全 chunk 断言通过（既有 88/152/189/19/97 全绿） |
| V7 | `page_report` 计数 | — | pageCount/charCount/noTextPages=[2]/pages[] 精值；全无字→既有 OCR_REQUIRED 不变 |
| V8 | 发布门禁 | 无实现 | noTextPages 非空→409 NOT_READY；`confirmNoTextPages=true+reason` 后可发布 + audit 留痕；`pageGate`；clean 不受影响；NULL 旧数据放过 |
| V9 | 真 PG16（`CAMPUSQA_REQUIRE_DB_TESTS=1`）| — | 迁移 page_report、publish 事务、audit 0 skipped、清理零残留 |
| V10 | 回归不破 | — | `test_documents_unit`/`test_chunk_sentence_boundary`/`test_office_preview_conversion`/docx row_group 全量；`uv lock` 可复现；`generate_contracts.py --check` 84；`check_docs_consistency.py`；ruff；`git diff --check` |

**验收**：V1-V10 全绿；旧 `pypdf` 用法 `preview.py` 不受影响（保留依赖）；无新 API、84 不变、无新错误码；CI 5/5。**纪律**：先红后绿不改旧断言；不碰 G5-A；不 OCR；不改 `chunk` 切分/`row_group`。
**潜在风险**：PyMuPDF 与 pypdf 抽取文本字符（换行/连字符）差异会改变既有内容类断言 → 要跑全量并逐条评审；thresholds 需真实 CSV 合成测。

### 8. 台账/文档与落地

实现 PR 归档 `docs/PDF解析PyMuPDF双栏与逐页缺页门禁详细设计.md` 加 `docs/README.md` 索引；过 `generate_contracts.py --check`（31+53=84）、`check_docs_consistency.py`、ruff、`git diff --check`；按 8.4 同步台账**不虚标 FR/AC 通过**、生成物禁手改、84 接口总数不变；新 migration 单独立项。若 PyMuPDF 抽检异常 → 回退 `PDF_PARSER_ENGINE=pypdf`（保留 pypdf 于 deps）无需改代码（env 开关回滚）。

### 9. 请主评审/终审拍板

1. 同意 `pymupdf==2.3` + AGPL 内部自用口径（加 THIRD_PARTY_NOTICES）？备选 pdfplumber 是否只留 back-pocket？
2. 同意 XY-cut 阈值（12pt/0.03W/2pt/页眉带 8%）与 `PDF_LAYOUT_VERSION` 版本化（先在合成 PDF 上定版）？
3. 同意 `document_versions.page_report jsonb` 新列 + `DocumentDetail` 可选 `pageReport/pageGate`（84 不变）？
4. 同意 PR-A / PR-B 两步拆分与 `confirmNoTextPages+confirmReason`→audit 的人工确认路径（不 OCR，不新增错误码）？


### 10. PR-B 实施落地记录

- **迁移 `0019_doc_page_confirm`**（`down_revision = "0018_doc_page_report"`）：`document_versions` 仅新增 `page_confirmed_by bigint NULL`、`page_confirmed_at timestamptz NULL`、`page_confirm_reason text NULL` 三列；对 `campusqa_app` 逐列授予 `SELECT/INSERT/UPDATE`（三列共三条 GRANT），downgrade 先 REVOKE 再 DROP 三列。同步全部最新 head 断言至 `0019`（`test_chat_core_schema.py` 线性链改为 `chain[-20:]`），`test_pdf_page_report_postgres.py` 拆分当前 head 常量 `_CURRENT_HEAD` 与降级目标 `_PREV = "0017_faq_embedding_model"`。
- **接口字段（84 接口总数不变、无新错误码）**：`PublishRequest` 增 `confirmNoTextPages: bool = false`、`confirmReason: str | None`（`max_length=500`）；`DocumentDetail` 增 `pageGate: str | None`（`compute_page_gate` 纯函数推导：`page_report` 非 dict/NULL 为 `None`，`noTextPages` 空为 `clear`，非空且 `page_confirmed_at` 非空为 `confirmed`，否则 `blocked_no_text_pages`），`_DETAIL_SELECT` 补 `v.page_confirmed_at`。
- **发布门禁（`publish_document` 行锁事务内）**：Office 预览检查后先校验入参一致性——`confirmNoTextPages=true` 时 `confirmReason` 去空白后须 1～500 字，否则 `422 VALIDATION_ERROR`（`field=confirmReason`），无论该稿有无无文本页。`noTextPages` 非空且未确认时：未勾选确认抛 `409 NOT_READY`（消息列页码，details `field=confirmNoTextPages`）；勾选且原因合法时同事务写确认三列并调用既有 `_audit` 写 `action="document.publish.confirm_no_text_pages"`（detail 含 `versionNo`、`noTextPages`、`confirmReason`），随后继续 `validate_publish_metadata` 等既有流程；后续校验失败整体回滚确认更新与审计。已确认版本不覆盖原确认信息，`noTextPages` 为空或 `page_report` NULL 直接放行且不写确认列。
- **管理端确认路径（`AdminDocDetailView.vue`）**：发布弹窗在 `pageGate === 'blocked_no_text_pages'` 时显示 `data-testid="publish-no-text-warning"` 提示块，列出顿号分隔页码；提供真实核对入口（“前往分块审核核对提取内容”关闭弹窗、切到分块审核页、调用 `chunksResult.reload()` 并滚动至 `#doc-chunks-panel`，以及 `sourceUrl` 合法时新窗口打开来源网页链接）。勾选 `publishConfirmNoTextPages` 与原因输入（`maxlength=500`）在每次打开弹窗时重置，并纳入幂等签名数组；前端在勾选后先校验 trim 后原因非空且不超过 500 字（不通过不发请求并显示字段错误），通过时 body 带 `confirmNoTextPages: true` 与 trim 后 `confirmReason`；未勾选省略可选字段（后端默认 false）。后端返回 409 时弹窗保持打开、展示后端具体 message 与字段详情并后台 `documentResult.reload()` 同步 `pageGate`。
