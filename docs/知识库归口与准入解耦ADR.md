# 知识库归口与语料准入解耦 ADR（ADR-KB-01）

- **状态**：提案（对应基线附录 C 决策 `D-28`；评审签署前状态为 `待外部确认`，正式签署并合入后由负责人更新为已定稿）
- **适用范围**：CampusQA-RAG 知识库领域模型、语料准入规则、RAG 检索准入边界、文件转换边界、相关接口契约与数据库演进
- **关联文档**：[企业级软件开发基线 v1.1](CampusQA-RAG-企业级软件开发基线-v1.0.md)（D-11、D-18、D-24、D-28、FR-U04、FR-U11、FR-A01、FR-A02、FR-A10）、[知识库领域模型与语料准入演进详细设计](知识库领域模型与语料准入演进详细设计.md)、[DGUT 公开材料分类反馈单](corpus/dgut-official/feedback.md)、[DGUT 归档 README](corpus/dgut-official/README.md)
- **本 PR（设计阶段）边界**：仅提交 ADR、详细设计文档、基线 `D-28` 提案登记与 `docs/README.md` 索引同步；**不改代码、不改数据库迁移、不改三份 CSV 台账、不解除任何接口 `TODO`、不连接生产环境**。

## 1. 背景与问题陈述

归档目录 `docs/corpus/dgut-official/` 收录学校官网公开文件 **77 份**（`feedback.md` §二），按归档时采用的现行口径（4 个规定部门 + 6 主题 + 仅文本 PDF/DOCX）筛后只剩 **17 份**可读候选，其中真正属于本校制度或实质报告的估计约 **7 份**，学生工作部 3 份均为空白申请表。该现象直接冲击基线 D-18"正式知识库语料目标 ≥30 份核验公开材料"的闭环，也让大量学生实际提问缺乏本校原文支撑。

本 ADR 基于对当前代码与迁移脚本的实读，回答一个根本问题：**问题出在"筛选规则太严"，还是出在"规则作用错了维度"？** 结论是后者为主、前者为辅。

## 2. 代码与数据现状证据（设计事实基线）

以下事实均直接核自当前主干代码与 Alembic 迁移，作为本设计的不可辩驳事实基线：

| # | 事实 | 精确位置 | 设计推论 |
|---|---|---|---|
| F1 | **AI 问答 RAG 检索从不按部门过滤**。基础过滤只有已发布、当前版本、版本就绪、有知识块、块未删除 | `Backend/shared/src/campusqa_shared/rag/retrieve.py` `_BASE_FILTERS`（L25–31） | 学生提问不需要知道部门；部门不是问答检索维度 |
| F2 | **检索硬过滤维度已有时间、显式主题、人群、年级、校区**：`valid_from <= asOf <= valid_to`、`explicit_topic_id`、`audience`、`grade`、`campus` | `retrieve.py` `_hard_filter_sql`（L69–101） | 防"过期政策答现行问题""跨年级穿透"的正确闸门已存在，重点是把元数据填真填准 |
| F3 | 普通提问只有在用户显式手选主题时才传 `explicit_topic_id` 硬过滤；自动分类的主题只用于上下文语义帧与记录，不作硬过滤 | `retrieve.py` L82–84 及 `chat/ask_service.py` 中 `explicit_topic_id=pre["explicit_tid"]` 链路（PR #77 口径） | 主题筛选仅服务显式浏览/导航，不应成为语料入库或主检索瓶颈 |
| F4 | **`dept_id` 只存在于 `documents` 与 `document_versions` 两张表**，均为 `bigint NOT NULL REFERENCES departments(id) ON DELETE RESTRICT` | `Backend/migrations/versions/0005_documents.py` L17、L57 | 部门纯属文档管理/快照标签，改动爆炸半径仅限文档域，不涉及聊天/FAQ/缺口表 |
| F5 | `departments` 表为开放字典结构（`id, name UNIQUE, sort_order, enabled, created_at, updated_at`），运行角色 `campusqa_app` 仅有 `SELECT` 权限；初始种子 `DEPARTMENTS` 只有 4 项 | `0001_platform.py` L97–111、L188；`Backend/platform/src/campusqa_platform/seed.py` L21 | 部门表本来就是可扩充字典，写死 4 个是种子数据+归档口径限制，不是表结构只能有 4 个 |
| F6 | **业务元数据列早已存在**：`policy_no`、`source_url`、`issued_on`、`valid_from`、`valid_to`、`audiences`、`grades`、`campuses`、`supersedes_id` | `0005_documents.py` L65–73 | 不需要重复造元数据列，缺的是**发布时强制核验门禁**与正确填充流程 |
| F7 | 文件类型受 CHECK 限制为 `('pdf','docx','pptx')`；API 契约不做 OCR | `0005_documents.py` L96、API-032 契约备注 | 文件格式直接扩枚举会连带改动 PDF.js 预览、页码锚点、原件下载与不可变快照链路，须评估清楚再动 |
| F8 | **`topic_id` 被 5 张表外键共享**：`documents`、`document_versions`、`knowledge_gaps`（含 `UNIQUE(topic_id, normalized_key)`）、`standard_questions`、`faqs`；另 `chat_messages.topic_id` 受终态不可变触发器保护 | `0004`～`0014` 迁移 | 把 `topic_id` 强改多对多会触碰不可变触发器、唯一键与多个已验收接口，收益与风险严重不匹配 |
| F9 | 发布器先执行 `alembic upgrade head` 再切软链重启，**代码回滚只回代码与软链、不回滚数据库 schema** | `Backend/scripts/deploy_release.sh` 与 CD 运维手册 §3 | 所有迁移必须满足 **expand/contract**：迁移后旧版本代码仍能运行且可被安全回滚 |
| F10 | 发布事务会把版本快照冗余写回 `documents`（`title, dept_id, topic_id`），草稿期元数据可改 | `Backend/ctr-client/app/modules/documents/service.py` 发布/修改 SQL | 新增 `issuer`、`doc_kind` 沿用既有"版本快照字段 → 发布时冗余同步到 `documents`"模式，架构风格一致 |

## 3. 根因归纳（四个结构性错位）

1. **后台管理标签与检索维度混绑**：`dept_id` 原本只是"哪类部门归口管理这份文件"的后台标签，却被归档规则当成"非这 4 个部门就不能进正式语料"的红线。58 份分类外材料（研究生院 28、国际交流处 19、学校及财务公开 11）因此直接被挡，尽管检索端根本不按部门查。
2. **把种子字典当不可变枚举**：`departments` 本是一张可增改的字典表，但初始 seed 只有 4 项，就被当成固定白名单使用，后续单位材料一律无合法外键可挂。
3. **缺少"内容性质"分类，只能拿部门/主题硬凑**：空白申请表模板（全归档约 25 份）与正式制度正文没有类型区分。为了不让空白表污染问答主证据，只能粗暴限制部门/文件来源，结果误伤正常制度。真正该区分的是"这是制度条款，还是空白表格"。
4. **元数据责任后置且无发布硬闸**：当前发布流程只把 `valid_from/valid_to` 当作可选字段，`NULL` 在检索中代表"不限时间"，于是未核验有效期的招生材料可以冒充长期有效进入现行检索。真正该卡的是**发布时的元数据真实性**，而不是**上传时的部门牌子**。

## 4. 备选方案与权衡对比

| 维度 | 方案 A：只把 4 个部门 seed 名单补几行 + 放宽归档文字 | 方案 B：大改领域模型——`topic_id` 改多对多、删除 `dept_id` 强外键、直接扩 `file_type` 收 HTML/XLSX | **方案 C（本 ADR 采纳）：归口标签开放化 + 溯源 `issuer` 独立 + 内容性质 `doc_kind` + 发布元数据门禁 + 边界转换适配** |
|---|---|---|---|
| 解决本次根因 | 部分解决（只解 58 份部门卡死，不解决空白表混主检索与元数据缺失） | 能解但夹带大量非根因改动 | **完整覆盖四个结构性错位** |
| 数据库爆炸半径 | 极小（无迁移），但下次新单位又要改 | 极大（5 张表外键、`chat_messages` 不可变触发器、`knowledge_gaps` 唯一键、PDF 预览与页锚点全链重写） | **可控（仅 `documents` / `document_versions` 两张表加列 + 字典 INSERT）** |
| Expand/Contract 与回滚兼容 | 兼容，但模型仍错位 | 破坏性强（删约束/改类型导致旧代码回滚失败风险高） | **严格 expand-only（仅加带默认值列/可空列 + 幂等字典数据），旧代码回滚 100% 兼容** |
| 对 API/CSV 契约冲击 | 小 | 巨大（大量 DTO 字段与查询参数结构变更） | **向后兼容增量演进（既有字段保留，仅加可选字段与备注，不新增接口编号，84 接口规模不变）** |
| 对检索准确率的实质贡献 | 低（只看归口标签） | 中（但主要收益来自主题过滤，而普通提问并不按主题过滤） | **高（内容类型准入 + 生效区间/适用条件元数据真正被核验后强制生效）** |

**不选方案 B 的关键理由（工程纪律说明）**：大厂设计追求"最小充分正确"，不是"重构动作越大越彻底"。`topic_id` 在普通问答中并不硬过滤（F3），把它改成多对多对提升普通问答准确率几乎没有直接收益，却要惊动 5 张表的外键、不可变审计触发器与唯一约束；`file_type` 直接塞入 `html/xlsx` 会让 PDF 页码锚点与预览契约失真。把这些复杂度收在**独立的边界转换适配器**里，主干保持干净。

## 5. 决策总览（ADR-KB-01 D1～D7）

### D1：三个"归属"概念彻底分离

- **上传责任人 `uploaded_by`**（已有字段）：表示谁在后台上传/维护该文档，用于审计与操作追溯；不作为检索条件。
- **归口管理标签 `dept_id`**（保留列名与 FK）：语义明确收敛为**后台管理归口标签**，供管理端列表筛选、文档详情归属展示、知识库用户端按部门浏览使用；**永远禁止出现在 AI 问答 RAG 检索 SQL 的过滤条件中**（用架构守护测试锁定）。
- **原文发文机构 `issuer`**（新增 `varchar(200) NULL`）：原文落款/红头单位名称（如"研究生院"、"教务处、学生工作部"），纯文本、不过滤、不做字典白名单约束，用于引用卡片与文档详情展示真实出处，支持联合发文原样记录。

### D2：部门字典开放化，正式废止"归口白名单准入"采集口径

- `departments` 保持字典表机制与 `enabled` 软启停，**保持 `dept_id NOT NULL` 外键不变**（保证旧代码写入和回滚读取 `str(row.dept_id)` 永不遇到 NULL 而显示 `"None"`）。
- 通过数据库迁移以幂等方式补充真实归口部门行（一期明确清单见详细设计 §3.3），同步更新 `seed.py` 的 `DEPARTMENTS` 常量使全新初始化与迁移后字典一致。
- 以 D-28 正式废止"`feedback.md` 中非 4 个规定部门即列为分类外、不入正式语料"的口径。任何来源单位的真实公开政策文件均可登记，上传时必须选择合法启用的归口管理标签（字典内现有部门），**找不到匹配归口时先扩充字典，不得因为不在白名单而拒绝文件本身**。
- 遵守最小权限（D-24）：`campusqa_app` 对 `departments` 继续只有 `SELECT` 权限；字典扩充只通过受评审的 Alembic 迁移（由 `campusqa_migrate` 执行）写入，不向运行账号开放字典写权限。

### D3：引入内容性质 `doc_kind`，让"空白表"和"制度正文"各归其位

在 `document_versions`（并快照冗余到 `documents`）新增 `doc_kind text NOT NULL DEFAULT 'policy'`，枚举值：

| `doc_kind` | 含义 | 是否进 AI 问答 RAG 主检索池 | 知识库浏览/全文搜索是否可见 | 引用展示要求 |
|---|---|---|---|---|
| `policy` | 本校正式规章制度/办法/条例/细则 | **是** | 是（标类型徽标） | 标注"本校制度" |
| `guide` | 办事指南/流程说明/含办事条款的指引正文 | **是** | 是 | 标注生效/核验日期 |
| `reference` | 上级法规、外部标准或官方转发文件（非本校直接印发制度） | **是**（有真实条款，优于拒答，但须标来源层级） | 是 | 必须显著标注"上级/外部参考文件"，不得冒充本校直接规定 |
| `form` | 空白表单、申请表模板、评分表模板等字段空壳 | **否**（写入检索 SQL 硬过滤排除） | **是**（保留给学生按标题搜到并下载，展示"空白表单模板，非政策依据"提示） | 不作为问答主证据引用 |

- **默认 `'policy'` 的兼容性**：迁移为存量与未传新字段的写入默认 `'policy'`，使现有已发布文档与旧客户端上传行为 100% 不变，不产生上线即"老文档消失"的回归。
- **引用快照同步落关系列**：`message_citations` 同步新增可空快照列 `doc_kind` 与 `issuer`（仅随 INSERT 写入，补列级 INSERT 授权、绝不授 UPDATE），SSE 与历史 `CitationOut` 同源返回 `docKind`（存量 NULL 回退 `'policy'`）与 `issuer`，不回 JOIN 当前版本破坏快照不可变性；实验台 `CitationRefOut` 与 API-030 独立查询契约不变。
- **问答主检索过滤 vs 全文搜索保留**：AI 问答（`retrieve.py`）加 `v.doc_kind <> 'form'`（等价 `v.doc_kind IN ('policy','guide','reference')`）；而用户端 `GET /kb/search`（API-031）**保留检索 `form` 类型**，让学生问/找"缓考申请表模板在哪下载"时能在知识库搜到模板并直接下载，只是不让 AI 拿空白表当政策条款去论证。这一分离是本设计兼顾"找材料"与"答政策"的关键。

### D4：发布元数据硬门禁（卡在发布时，不卡在草稿上传时）

上传草稿应尽量轻（元数据允许后台草稿期后补），**发布动作（API-037 `POST /admin/documents/{id}/publish`）是正式语料进入线上检索的唯一闸门**，必须满足：

1. `source_url` 非空且为合法 `https?://` 来源地址（保证可追溯公开来源，落实 D-18 核验公开资料口径）；
2. `issued_on` 非空（核定发布/印发日期）；
3. **有效期显式核验**：`valid_to` 非空（明确失效日期）与请求参数 `longTermValidConfirmed=true`（发布人显式声明长期有效）**至少满足其一**；两者皆无返回 `422 VALIDATION_ERROR`（字段错误指向 `validTo`），杜绝"未核验日期默默当永久有效"。当 `valid_from` 非空而 `valid_to` 非空时继续满足既有 `valid_from <= valid_to` CHECK；年度招生简章等时效材料必须填 `valid_to`；
4. `audiences`、`grades`、`campuses` 三个数组已显式核验（空数组在本系统语义中代表"明确不限人群/年级/校区"而非"未知"，发布人必须在确认页勾选确认已核对适用范围后才允许勾选发布；API 层面通过必填布尔 `scopeVerified: true` 显式确认）；
5. `policy_no` 有则填，无文号文档允许为空（很多办事指南无文号），详情与引用中如实不展示或标"无文号"，不伪造；
6. `doc_kind` 为 `form` 时适用**精确表单档口径**（与详细设计 §4.3 死表完全一致）：**必填**合法 `source_url` 与 `scopeVerified=true`，**豁免** `issued_on`、`valid_to` 与 `longTermValidConfirmed`（均可空不要求）；`form` 永不进入 RAG 主检索。服务端不设任何跳过门禁的开关参数。

以上发布门禁只对**迁移合入并部署新版代码后的新发布/重发布动作**生效；线上已发布存量文档不强制立即下架，但由语料治理脚本生成核验清单补录 `valid_to`/适用范围（补齐前若属明显过期的 2024 年度材料，按既定核验结果修正 `valid_to` 或停用旧版并注明原因，修正过程留审计与快照）。

### D5：外部文件格式走"边界采集适配器"，核心存储与 PDF 预览内核保持稳定

- 一期保持 `file_type CHECK IN ('pdf','docx','pptx')` 不变。
- 对官网 **HTML 网页正文**、**`.doc`**、**`.xls`/`.xlsx`** 等原始来源，在**入库前边界转换层（Ingestion Adapter）**统一规范化为文本型 PDF（网页正文用无头浏览器打印为含文本层 PDF；Office 附件用受控 LibreOffice headless 转换；需人工核对页数与抽取文本完整性）：
  - 原始文件作为只读归档证据保留，记录**原始文件 SHA256、原始下载 URL、转换工具与版本、转换后 PDF SHA256、转换时间**；
  - 转换后 PDF 作为正式 `document_versions` 上传对象，页码锚点、PDF.js 预览、Range 流式下载、引用定位全部沿用成熟现有链路，零特殊分支。
- 扫描件 OCR 不混入一期自动主流程，列为后续独立迭代（必须带"OCR 识别文本未经校对不得直接发布"门禁）。

### D6：`topic_id` 与六主题枚举本期冻结，不做多对多重构

- 保持 `documents.topic_id`、`document_versions.topic_id` 及 FAQ/标准问/知识缺口/聊天消息的既有 `topic_id` 结构不变。
- 用户普通问答继续不因主题自动分类而硬过滤（仅用户手选主题卡片才传 `explicit_topic_id`，保持 F3 口径）。
- 主题下拉/字典本期不为"研究生"强塞新枚举，避免冲击 FR-U04 六主题契约与 5 张共享表；区分度由 `issuer`（发文机构展示）与知识库 `deptId` 开放字典筛选承担。

### D7：严格遵循"契约/基线先行"与 Expand-only 演进顺序

1. 业务规则变更严格按基线规定的顺序执行：**先基线附录 C（D-28）与受影响正文口径 → 再三份 CSV 契约备注与官方生成物（`generate_contracts.py`）/基线表同步 → 再前后端 DTO/类型、Alembic 迁移、业务代码与测试**（01:L421 流程）。
2. 所有接口变更只做**向后兼容增量**（新增可选请求字段/响应只读字段/备注口径更新），**不新增、不删除、不重排接口编号**，`api-todo.csv` 继续保持 **84 个接口**（31 user + 53 admin），`check_docs_consistency.py` 的 `EXPECTED_*` 常量无需改动。
3. 所有被改接口原有的 `实现状态`（含 `TODO`/`已实现`）与负责人/复核人分工（D-11）**保持不变**；设计定稿与代码合入本身均不解除任何接口 `TODO`，必须按 8.4 三要件另行签署。
4. 一期迁移采用纯 expand 操作，保证线上旧代码在新 schema 上健康运行、回滚无需降级数据库。

## 6. 影响面与在途并行协作窗口

- **直接受影响的后端代码模块**：`ctr-client/app/modules/documents/{router,schemas,service}.py`（上传、草稿/版本元数据编辑、发布、管理列表/详情 DTO 与审计 payload）、`user-client/app/modules/knowledge/{router,schemas,service,repository}.py`（可选只读返回字段与类型展示，不改变查询参数白名单）、`shared/src/campusqa_shared/rag/retrieve.py`（仅 `_BASE_FILTERS` 增加 `doc_kind` 过滤、`_SELECT_COLUMNS` 增加 `v.doc_kind` 供引用标记）。
- **直接受影响的前端文件**：`Frontend/src/api/knowledge.ts`、`Frontend/src/types/domain.ts`、`AdminDocDetailView.vue`、`AdminDocsView.vue`、`KbView.vue`（展示徽标与上传可选字段；筛选参数向后兼容保留）。
- **在途 PR 协作窗口纪律**：当前仓库存在并行推进的 `topicId`/主题下拉相关在途 PR（设计提交时点观察到如显式主题传参、FAQ 主题下拉等方向的 PR）。为避免 ADR-5 所述"大面积并行冲突"：
  - 本设计拆分为 4 个顺序小 PR（契约+迁移 → 后端 → 前端 → 采集治理），每个 PR 独立全量测试通过、可独立 revert；
  - 迁移 revision 号在实际开工时先 `git fetch` 取最新 `main` 的 `alembic heads` 顺延（不预设死 revision 编号）；
  - 任何触及 `topic_id` 的在途 PR 与第 1～3 个 PR 无冲突（本设计不改 `topic_id` 逻辑），涉及 `documents/service.py` 上传/发布函数的 PR 按先到先合、后合者 merge 最新 main 重跑真库全量的原则处理。

## 7. 可度量验收目标（设计验收北极星）

1. **部门白名单误拒 = 0**：除 4 个初始部门外，归口为研究生院、国际交流处、财务处等的公开文件可合法通过上传校验（字典内有对应启用行）并发布。
2. **主检索证据纯度**：RAG 检索结果中 `doc_kind='form'`（空白表单模板）命中数恒为 0；API-031 全文搜索对同一 `form` 文档仍可命中并给出下载入口。
3. **有效期门禁 100% 生效**：未填 `valid_to` 且未显式确认 `longTermValidConfirmed=true` 的政策类发布请求返回 `422`；过期材料（`valid_to < asOf`）在现行日期 `asOf` 下 RAG 命中数为 0（已有 SQL 保障，补端到端发布链路测试锁定）。
4. **正式语料规模推进 D-18**：按新口径对 77 份归档重核并发布 + 补采图书馆/就业制度后，核验发布的真实公开政策/指南文档数达到 **≥30 份**目标（未达前如实保持未达标/阻塞，禁止合成顶替）；RAG 检索 SQL 永不含 `dept_id`。
5. **回滚演练通过**：迁移后新版运行→人为触发健康检查失败自动回滚到旧版代码，旧版在新 schema 上正常运行（验证 expand-only 承诺）。

## 8. 回滚方式

- **设计 PR 回滚**：直接 `git revert` 本设计 PR 即可（无代码/迁移/CSV 变更，但需同步 revert 附录 C 的 D-28 时须按"D-xx 只增不改"规则改为在 D-29 标记 D-28 废止，而不能物理删除 D-28 行）。
- **实现 PR 回滚**：所有实现 PR 均可独立 revert；由于一期迁移只加带默认值列/可空列与幂等字典行，回滚代码无需执行任何 `alembic downgrade`；字典新增行 `enabled=true` 不删除（旧代码不受影响），若业务确需停用某字典项可通过管理员受控 SQL 置 `enabled=false`。
