"""由 Backend/scripts/generate_contracts.py 自动生成，请勿手工编辑。

来源：docs/Api/api-todo.csv（管理端 ctr-client，共 53 个接口）。
"""

from __future__ import annotations

from typing import TypedDict


class Endpoint(TypedDict):
    id: str
    group: str
    method: str
    path: str
    purpose: str
    requirements: str
    priority: str
    stage: str
    owner: str
    status: str
    notes: str


ENDPOINTS: tuple[Endpoint, ...] = ({'id': 'API-032',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/upload',
  'purpose': '批量上传 1～10 份、每份≤50 MB；逐件校验、部分受理 202',
  'requirements': 'FR-A01',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': 'multipart; 仅文本 PDF/DOCX/PPTX，不 OCR；D-28 契约备注（D3 后端已落地，前端表单归 PR-D4）：Form 新增可选 issuer（trim 非空 '
           '1～200 字）与 docKind（默认 policy，取值 policy/guide/reference/form），deptId/topicId 仍必填且 deptId 校验 '
           'departments 启用行（含新增 4 个字典部门）；非法 docKind 或超长/纯空白 issuer 返回 422（field 分别为 docKind/issuer）；幂等 '
           'fingerprint 按规范化后 docKind=policy 默认值与 issuer（null 或 trim 后值）计算；响应 DTO 同步返回 issuer/docKind'},
 {'id': 'API-033',
  'group': '管理端·文档与知识块',
  'method': 'GET',
  'path': '/admin/documents',
  'purpose': '按关键词/解析状态/发布状态/部门/主题分页筛选',
  'requirements': 'FR-A01',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': 'D-28 契约备注（D3 后端已落地，前端筛选归 PR-D4）：管理筛选新增可选 docKind 查询参数（默认不过滤，非法值 422 且 '
           'details[].field=docKind）；列表项新增 issuer 与 docKind'},
 {'id': 'API-034',
  'group': '管理端·文档与知识块',
  'method': 'GET',
  'path': '/admin/documents/{id}',
  'purpose': '读取处理稿状态、线上版本、任务进度与错误',
  'requirements': 'FR-A01',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': 'versionNo 为当前处理/候选稿版本号，publishedVersionNo 为线上发布版本号（未发布为 null），publishStatus 为主表发布状态（D-10）；D-28 '
           '契约备注（D3 后端已落地，前端展示归 PR-D4）：详情及版本对象返回 issuer 与 docKind'},
 {'id': 'API-035',
  'group': '管理端·文档与知识块',
  'method': 'PATCH',
  'path': '/admin/documents/{id}',
  'purpose': '局部更新元数据/policy；仅作用于候选稿',
  'requirements': 'FR-A10',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': 'D-28 契约备注（D3 后端已落地，前端表单归 PR-D4）：草稿/候选版本元数据可改 issuer 与 docKind（沿用 If-Match 乐观锁，冲突 409 '
           'REVISION_CONFLICT，非法值 422）；已发布定稿版本不可原地改 docKind（返回 409），变更须走新版本流程；审计 detail 记录 issuer/docKind '
           '变更前后值'},
 {'id': 'API-036',
  'group': '管理端·文档与知识块',
  'method': 'DELETE',
  'path': '/admin/documents/{id}',
  'purpose': '软删文档，退出检索与浏览，30 天后清理',
  'requirements': 'FR-A10',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': ''},
 {'id': 'API-037',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/publish',
  'purpose': '校验 versionNo、ready、证据与索引后原子发布',
  'requirements': 'FR-A10',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': '受影响块向量在发布事务外重算齐备后才可发布；发布事务只复核完整性并原子切指针（见基线 B.3 发布事务）；本切片已将发布收敛为只复核向量完整性、非空正文与 DB 激活 '
           'embedding_model 一致并原子切指针（G3-A 切量切片，实测证据待独立测试模型回填）；D-28 契约备注（发布门禁 D3 后端已实现，前端确认弹窗归 PR-D4）：Body '
           '新增可选布尔 longTermValidConfirmed 与 scopeVerified（默认均 false）；严格档 policy/guide/reference 发布门禁要求合法 '
           'http(s) sourceUrl、非空 issuedOn、validTo 与 longTermValidConfirmed=true 二选一、scopeVerified=true，缺失返回 '
           '422 VALIDATION_ERROR（details[].field 为 sourceUrl/issuedOn/validTo/scopeVerified）且事务回滚不动指针；form '
           '档必填合法 sourceUrl 与 scopeVerified=true、豁免 issuedOn/validTo；无跳过门禁参数，发布事务同步 documents 的 '
           'issuer/docKind'},
 {'id': 'API-038',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/disable',
  'purpose': '填写原因并即时停用；相关 FAQ 转复核',
  'requirements': 'FR-A10',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': ''},
 {'id': 'API-039',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/reprocess',
  'purpose': '为文档重建候选稿并返回 202；占用时 409',
  'requirements': 'FR-A01',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': ''},
 {'id': 'API-040',
  'group': '管理端·文档与知识块',
  'method': 'GET',
  'path': '/admin/documents/{id}/chunks',
  'purpose': '按 chunkIndex 升序分页查看草稿块与 revision',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-041',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/chunks',
  'purpose': '按 versionNo+码点范围从原文新增知识块',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '改动块在事务外重新向量化并核验一致后才可发布；本切片已落实 CRUD 事务内零嵌入 HTTP、Worker 事务外按 md5 守卫回填且不递增块 revision（G3-A '
           '切量切片，实测证据待独立测试模型回填）；8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-042',
  'group': '管理端·文档与知识块',
  'method': 'PATCH',
  'path': '/admin/chunks/{id}',
  'purpose': '编辑草稿块，reason 必填，保留原始片段',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '改动块在事务外重新向量化并核验一致后才可发布；本切片已落实 CRUD 事务内零嵌入 HTTP、Worker 事务外按 md5 守卫回填且不递增块 revision（G3-A '
           '切量切片，实测证据待独立测试模型回填）；8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-043',
  'group': '管理端·文档与知识块',
  'method': 'DELETE',
  'path': '/admin/chunks/{id}',
  'purpose': '软删草稿块，不破坏已发布版本或历史快照',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-044',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/chunks/merge',
  'purpose': '合并同文同版有序相邻块并重算位置',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '改动块在事务外重新向量化并核验一致后才可发布；本切片已落实 CRUD 事务内零嵌入 HTTP、Worker 事务外按 md5 守卫回填且不递增块 revision（G3-A '
           '切量切片，实测证据待独立测试模型回填）；8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-045',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/chunks/{id}/split',
  'purpose': '按块内码点 offset 拆为两个新块',
  'requirements': 'FR-A02',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '改动块在事务外重新向量化并核验一致后才可发布；本切片已落实 CRUD 事务内零嵌入 HTTP、Worker 事务外按 md5 守卫回填且不递增块 revision（G3-A '
           '切量切片，实测证据待独立测试模型回填）；8.4 收口：接口负责人梁展榕复核确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217193408；实现作者曾谞炫确认 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/204#issuecomment-8217246027；PR #201 merge '
           'main 96f592e / 精确 head 8d2eb88c CI 5/5（ctr 603 passed/0 skipped，user 1700 passed/0 '
           'skipped，platform 116 passed/0 skipped）；API-040～045 真实契约与 If-Match/Idempotency-Key/版本级 revision '
           '测试通过。'},
 {'id': 'API-046',
  'group': '管理端·文档与知识块',
  'method': 'GET',
  'path': '/admin/documents/{id}/versions',
  'purpose': '查看历史版本降序分页、来源、摘要与可恢复性',
  'requirements': 'FR-A03',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': ''},
 {'id': 'API-047',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/versions',
  'purpose': '上传替代原件，仅创建候选稿，不覆盖线上版本',
  'requirements': 'FR-A01',
  'priority': 'P0',
  'stage': 'G2',
  'owner': '梁展榕',
  'status': 'TODO',
  'notes': ''},
 {'id': 'API-048',
  'group': '管理端·文档与知识块',
  'method': 'POST',
  'path': '/admin/documents/{id}/versions/{v}/rollback',
  'purpose': '从指定版本复制新候选稿；reason、If-Match、幂等',
  'requirements': 'FR-A03',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '202 任务号，非原地覆盖；PR #13 分支实现见 Backend/ctr-client/app/modules/documents/router.py 与 '
           'service.py（同事务复制历史 ready '
           '活动块快照保留人工编辑/合并/拆分正文、chunkIndex、page_no/page_end/char_start/char_end/source_locator 与向量；资产不完整 409 '
           'NOT_READY 不建新候选；Worker 对 rollback 校验快照收尾 ready 不重解析原件；跨文档同键按完整 path 独立作用域不回放他文档 taskId），测试见 '
           'tests/test_documents_api.py（含人工块快照 Worker 与资产负例/跨文档同键用例）及 AdminDocDetailView.vue / '
           'AdminDocsView.spec.ts；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #13，merge commit df5bb62，2026-12-24，分支 '
           'head a76facd），复核人 曾谞炫（GitHub Review Approve 2026-12-24，commit a76facd，PR #13，该 PR 另获王祎豪 '
           'Approve；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 '
           '后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-049',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/qa-records',
  'purpose': '按时间/用户/主题/关键词/满意度/终态分页审计问答',
  'requirements': 'FR-A04',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '已随 PR #12 合入主干（23f5946）GET '
           '/admin/qa-records：from/to/userId/topicId/keyword/satisfaction/outcome/status/page/pageSize '
           '交集、北京日界、软删标识与 qa_record.list 访问审计；真实库测试通过，仍 TODO 待复核签字。覆盖：时间/用户/主题/关键词/满意度/终态交集筛选、北京日界、软删标识、分页与 '
           'qa_record.list 访问审计及鉴权负例；前端 AdminReviewView 已真实接线。解除 TODO 复核签署（基线 8.4，2026-12-28）：① '
           '负责人梁展榕代码已合入主干（PR #12 merge 23f5946，PR #33 点踩自动归集缺口增量 merge 35130c6）；② 复核人王祎豪在最新主干基点 5989195 '
           '用一次性隔离 PG16 沙箱（PostgreSQL 16.14、迁移至当前单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）实跑：管理端 '
           'tests/test_qa_records_api.py 7 passed/0 skipped、用户端 tests/test_feedback_api.py + '
           'test_run_idempotent_postgres.py 8 passed/0 skipped；③ 历史签署：王祎豪在 PR #12 head 1b2e8a95 曾 Review '
           'Approve（后因主干推进被 GitHub 标 DISMISSED），PR #33 head 44f774e0 已 Review Approve。本次复核人王祎豪于 2026-12-28 '
           '补签同意解除 TODO（负责人交付见上述合并 PR，本收口 PR 同步请负责人核对确认）。'},
 {'id': 'API-050',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/qa-records/{messageId}',
  'purpose': '查看单轮问答、引用和已有标记的只读详情',
  'requirements': 'FR-A04',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': '已随 PR #12 合入主干（23f5946）GET '
           '/admin/qa-records/{messageId}：仅助手消息，返回完整问答、citations、qualityMarks、corrections 并写 qa_record.read '
           '审计；真实库测试通过，仍 TODO 待复核签字。覆盖：仅助手消息详情、引用快照/标记/纠错聚合返回、非本人或不存在 404 与 qa_record.read 读审计；前端 '
           'AdminReviewView 已真实接线。解除 TODO 复核签署（基线 8.4，2026-12-28）：① 负责人梁展榕代码已合入主干（PR #12 merge 23f5946，PR '
           '#33 点踩自动归集缺口增量 merge 35130c6）；② 复核人王祎豪在最新主干基点 5989195 用一次性隔离 PG16 沙箱（PostgreSQL 16.14、迁移至当前单 '
           'head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）实跑：管理端 tests/test_qa_records_api.py 7 '
           'passed/0 skipped、用户端 tests/test_feedback_api.py + test_run_idempotent_postgres.py 8 passed/0 '
           'skipped；③ 历史签署：王祎豪在 PR #12 head 1b2e8a95 曾 Review Approve（后因主干推进被 GitHub 标 DISMISSED），PR #33 '
           'head 44f774e0 已 Review Approve。本次复核人王祎豪于 2026-12-28 补签同意解除 TODO（负责人交付见上述合并 PR，本收口 PR '
           '同步请负责人核对确认）。'},
 {'id': 'API-051',
  'group': '管理端·审计与治理',
  'method': 'POST',
  'path': '/admin/qa-records/{messageId}/mark',
  'purpose': '提交低质量标记（原因白名单+备注）',
  'requirements': 'FR-A05',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 POST：UUID '
           'Idempotency-Key必填；reason四值白名单/note≤1000；仅未软删会话助手消息可标（否则404）；同消息同原因open冲突含并发唯一冲突统一409 '
           'MARK_EXISTS；写quality_mark.create审计。证据 docs/G4-C-知识缺口实施记录.md 与 '
           'tests/test_qa_records_api.py；feat/g4c-auto-gap-events（已随 PR #33 合入主干，merge commit '
           '35130c6）补强：新建开放质量标记后自动将对应done回答（outcome answered/refused/partial、启用主题、脱敏提问摘要）归并进 knowledge_gaps '
           '并写 gap_occurrences(reason=quality) 与 gap.create/contribute 审计；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR '
           '#14，merge commit 2006629，2026-12-24，分支 head 7c7f5b9），复核人 王祎豪（GitHub Review Approve '
           '2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-052',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/qa-records/{messageId}/trace',
  'purpose': '只读检索过程：阶段耗时、双路名次、RRF、重排、引用',
  'requirements': 'FR-A12',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a-stats-trace 已挂载真实实现（CSV 仍 TODO）：GET /admin/qa-records/{messageId}/trace 按助手消息只读投影历史 '
           'trace 白名单字段与不可变引用快照，固定 5 阶段区分 completed/skipped/degraded/error/cancelled/unknown（重排关闭 ms=null '
           '且候选重排分强制 null、clarify/超范围短路跳过、真实零结果 retrieve 仍 completed），FAQ 直答 path=faq_direct '
           '不合成虚构候选，candidates 与 message_citations 双向回填 citationIds/citationRanks，缺失或非助手消息 404 '
           'TRACE_NOT_FOUND、普通用户 403、存储异常 503，同事务写 qa_record.trace 审计且 detail 不含问题/检索词原文；用户端 trace 增量记录 '
           'candidates/stageTimingsMs/policyFilter/llmCalled/path（零新增迁移，旧 trace 降级为 null 与 '
           'citations_fallback 不补造名次）；详细设计 docs/运行统计与检索过程接口详细设计.md；实测被测 e7fae42 全量实测：管理端无库 243 passed, 57 '
           'skipped, 0 failed / 真库严格 300 passed, 0 skipped, 0 failed；用户端无库 682 passed, 90 skipped, 0 failed '
           '/ 真库严格 772 passed, 0 skipped, 0 failed；平台真库 113 passed, 0 skipped, 0 failed（17 subtests '
           'passed）；前端 Vitest 32 files / 192 tests passed（0 skipped）与 vue-tsc/oxlint/eslint/vite build 全过；容器 '
           'campusqa-g4a-st-pg（端口 55498）实测 alembic_version=0011_rag_configs，角色 campusqa_app / '
           'campusqa_migrate；解除 TODO 签署（基线 8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 '
           '出具正式签署评论 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-053',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/quality-marks',
  'purpose': '按状态/原因分页处理低质量标记',
  'requirements': 'FR-A05',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 GET：status/reason白名单交集分页，返回adminId/note/createdAt等，非法筛选422，写quality_mark.list审计。证据 '
           'docs/G4-C-知识缺口实施记录.md；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #14，merge commit 2006629，2026-12-24，分支 '
           'head 7c7f5b9），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-054',
  'group': '管理端·审计与治理',
  'method': 'PATCH',
  'path': '/admin/quality-marks/{id}',
  'purpose': '解决或重开质量标记，备注需写明依据',
  'requirements': 'FR-A05',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '后端代码实现归曾谞炫（06 交叉分工，D-11）；调用梁展榕审计写入函数；A05 业务牵头仍按交接清单；已挂载真实实现并合入主干（PR #42 等）：管理员 PATCH '
           '/admin/quality-marks/{id}；If-Match 必填正整数 revision（缺失/非法/重复头 400、不符 409 REVISION_CONFLICT）；body '
           '严格 {status:open 或 resolved, note} 且 note 去除空白后 1～1000 字（422）；行锁后仅允许 open↔resolved 状态转移，同状态 409 '
           'INVALID_TRANSITION；resolved 写 resolved_by/resolved_at、重开清空；revision+1 并写 '
           'quality_mark.resolve/reopen 审计；不存在 404；未登录 401、非管理员 403、存储异常 503、no-store。证据 '
           'tests/test_governance_review_api.py、tests/test_governance_review_postgres.py（隔离 PG16 真库 '
           'campusqa_app 实测）；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，#42 原 Approve 人与 #45 '
           '指定治理复核人，与负责人不同人）于 2026-12-28 在 Issue #93 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/93#issuecomment-8140252869 ，逐项明确“同意解除 '
           'TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_governance_review_api.py 与 '
           'test_governance_review_postgres.py 共 11 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review '
           'Approve 核对转写后合并'},
 {'id': 'API-055',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/corrections',
  'purpose': '分页查看用户纠错/补充记录',
  'requirements': 'FR-A05 / FR-U07',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '后端代码实现归曾谞炫（见 06 交叉分工与基线 D-11）；梁展榕保留纠错后台规则审核与审计组件；已挂载真实实现并合入主干（PR #42 等）：管理员 GET '
           '/admin/corrections；status 可选 pending/accepted/rejected（非法 422）、page 1～1000000、pageSize 1～100 默认 '
           '20，未知/重复查询参数 422；按 created_at DESC,id DESC 分页，返回 '
           'id/messageId/userId/kind/content/status/handledBy/handledAt/reply/createdAt/updatedAt/revision（resolution '
           '映射为 reply）；只读 repeatable_read 事务、普通翻页不写审计；未登录 401、非管理员 403、存储异常 503、no-store。证据 '
           'tests/test_governance_review_api.py、tests/test_governance_review_postgres.py（隔离 PG16 真库 '
           'campusqa_app 实测）；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，#42 原 Approve 人与 #45 '
           '指定治理复核人，与负责人不同人）于 2026-12-28 在 Issue #93 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/93#issuecomment-8140252869 ，逐项明确“同意解除 '
           'TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_governance_review_api.py 与 '
           'test_governance_review_postgres.py 共 11 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review '
           'Approve 核对转写后合并'},
 {'id': 'API-056',
  'group': '管理端·审计与治理',
  'method': 'PATCH',
  'path': '/admin/corrections/{id}',
  'purpose': '接受或驳回纠错并填写回复、触发本人通知',
  'requirements': 'FR-A05 / FR-U07',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '后端代码实现归曾谞炫（见 06 交叉分工与基线 D-11）；裁决触发通知按 event_key 去重并尊重 notifyEnabled，调用梁展榕审计写入函数；已挂载真实实现并合入主干（PR '
           '#42 等）：管理员 PATCH /admin/corrections/{id}；If-Match 必填正整数 revision（缺失/非法/重复头 400、不符 409 '
           'REVISION_CONFLICT）；body 严格 {status:accepted 或 rejected, reply} 且 reply 去除空白后 1～1000 字（422）；仅 '
           'pending 可裁决，重复裁决 409 ALREADY_HANDLED；行锁内同事务更新 handled_by/handled_at/resolution/revision+1 并写 '
           'correction.accept/reject 审计；按 users.notify_enabled 决定是否插入 '
           'notifications（event_key=correction_result:{id} 去重、category/kind=correction_result、content '
           '为不含原文/回复的固定脱敏摘要 1～300 字、correction_id 关联）；关闭通知不新增仍可查处理结果；不存在 404；未登录 401、非管理员 403、存储异常 '
           '503、no-store。证据 tests/test_governance_review_api.py、tests/test_governance_review_postgres.py（隔离 '
           'PG16 真库 campusqa_app 实测）；后续补强 feat/g4c-correction-gap（已随 PR #43 合入主干）：仅 status=accepted '
           '的裁决在更新纠错/通知/审计后于同一事务调用自动缺口归并，将原助手回答（outcome answered/refused/partial、启用主题、脱敏提问摘要）写入 '
           'knowledge_gaps/gap_occurrences(reason=correction) 与 gap.create/contribute 审计；pending/rejected 与 '
           'clarify/unsupported 不自动登记；旁路 savepoint 隔离不阻断裁决事务；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 '
           '梁展榕（DGLZR，#42 原 Approve 人与 #45 指定治理复核人，与负责人不同人）于 2026-12-28 在 Issue #93 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/93#issuecomment-8140252869 ，逐项明确“同意解除 '
           'TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_governance_review_api.py 与 '
           'test_governance_review_postgres.py 共 11 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review '
           'Approve 核对转写后合并'},
 {'id': 'API-057',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/audit-logs',
  'purpose': '按操作者/动作/时间分页查看脱敏审计日志',
  'requirements': 'FR-A04（审计扩展）',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 '
           'GET：actorId/action/from/to交集筛选与北京时间日界分页；detail键名+字符串内容正则双重脱敏（手机号/学号/JWT/Bearer/sk-密钥）；幂等缓存审计行保留不隐藏但缓存正文仅回statusCode与redacted标记；证据 '
           'docs/G4-C-知识缺口实施记录.md；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #14，merge commit 2006629，2026-12-24，分支 '
           'head 7c7f5b9），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-058',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/gaps',
  'purpose': '按状态/主题/时间分页查看脱敏知识缺口，频次降序',
  'requirements': 'FR-A11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 GET：status/topicId/from/to筛选分页，按有效不同message频次降序，仅返回脱敏摘要不含学生身份与完整提问；证据 '
           'docs/G4-C-知识缺口实施记录.md；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #14，merge commit 2006629，2026-12-24，分支 '
           'head 7c7f5b9），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-059',
  'group': '管理端·审计与治理',
  'method': 'POST',
  'path': '/admin/gaps',
  'purpose': '从消息建立或合并知识缺口',
  'requirements': 'FR-A11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 POST：OpenAPI显式201新建与200合并响应模型、标题先校验并脱敏（手机号/学号/邮箱等脱敏占位，纯手机号422），UUID '
           'Idempotency-Key；拒绝clarify/unsupported返回422，answered须有点踩/纠错/开放质量标记信号；同主题规范化摘要合并、同消息同原因不重复计数；证据 '
           'docs/G4-C-知识缺口实施记录.md；实现状态仍TODO；同主题同归一键采用ON '
           'CONFLICT原子行锁并发自动归并（独立幂等键不抛409给客户端）；feat/g4c-auto-gap-events（基于 main '
           'fec5dc4，待复核合入）补强：真实拒答/partial终态（G3-A）、点踩down、管理员开放质量标记自动调用同一规范化脱敏归并逻辑写入knowledge_gaps/gap_occurrences；clarify/unsupported/error/cancel与待审纠错不自动登记；correction待API-055/056管理员裁决确认后接入；CSV仍TODO待复核签字；后续 '
           'feat/g4c-correction-gap 已在 API-056 accepted 裁决事务接入 correction 自动归并（仅 accepted '
           '触发，pending/rejected 不登记；基于 PR42 head f2bca70，待合入）；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #14，merge '
           'commit 2006629，2026-12-24，分支 head 7c7f5b9），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit '
           '7c7f5b9，PR #14；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 '
           'skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-060',
  'group': '管理端·审计与治理',
  'method': 'GET',
  'path': '/admin/gaps/{id}',
  'purpose': '查看缺口详情、责任人、频次、关联消息与状态',
  'requirements': 'FR-A11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 GET并接前端详情：返回脱敏字段、有效messageIds、resolution/verification及审计history（含变更前验证结论/出处）；证据 '
           'docs/G4-C-知识缺口实施记录.md；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #14，merge commit 2006629，2026-12-24，分支 '
           'head 7c7f5b9），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-061',
  'group': '管理端·审计与治理',
  'method': 'PATCH',
  'path': '/admin/gaps/{id}',
  'purpose': '按状态机处理/复测/关闭/重开，非法跳转 409',
  'requirements': 'FR-A11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #14分支已实现挂载 '
           'PATCH：If-Match必填；严格状态机与合法退回/重开；稳定claimed_at（不受新贡献updated_at干扰），复测须为claimed_at后新提问且回答在其后的同主题有引用answered，且提问与原问题及摘要公共子串匹配；同事务写gap.verify '
           'request/result成对审计并以verifyRequestId绑定；重开保留before验证出处。证据 docs/G4-C-知识缺口实施记录.md；解除 TODO 签署（基线 '
           '8.4）：负责人 梁展榕（实现合入 PR #14，merge commit 2006629，2026-12-24，分支 head 7c7f5b9），复核人 王祎豪（GitHub Review '
           'Approve 2026-12-24，commit 7c7f5b9，PR #14；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 '
           '实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-062',
  'group': '管理端·标准问与 FAQ',
  'method': 'GET',
  'path': '/admin/standard-questions',
  'purpose': '按主题/启用状态分页查看标准问题',
  'requirements': 'FR-U05 / FR-A06',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'G3-B 本分支挂载真实 PostgreSQL（standard_questions/service.py）：仅管理员（未登录 401、普通用户 403）；支持 '
           'topicId/enabled/page/pageSize（未知/重复/越界 422），回 id/question/topicId/enabled/revision 与 '
           'page/pageSize/total，按 sort_order/id 升序；未配置或连接失败 503；按基线 8.4 完成接口复核签署；解除 TODO 签署（基线 8.4）：负责人 '
           '曾谞炫（实现合入 PR #28，merge commit 28b5ec7，2026-12-24，分支 head e773e3b），复核人 梁展榕（GitHub Review Approve '
           '2026-12-24，commit e773e3b，PR #28；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-063',
  'group': '管理端·标准问与 FAQ',
  'method': 'POST',
  'path': '/admin/standard-questions',
  'purpose': '新建标准问题；人工审核后才可启用',
  'requirements': 'FR-U05 / FR-A06',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'G3-B 本分支挂载真实 PostgreSQL：仅管理员；Idempotency-Key 必填 UUID（缺失/非法/重复头 400），24h 同键同体回放原 201 回执、异体 409 '
           'IDEMPOTENCY_CONFLICT；body question（trim 1～500 字、拒绝手机号/身份证号/邮箱等个人信息）+ topicId（主题须存在且 enabled，否则 '
           '422）+ enabled（默认 false 的严格布尔）；启用时记录当前管理员 '
           'reviewed_by，normalized_key（统一空白/非关键标点/大小写并保留否定/数字比较符）唯一冲突 409 CONFLICT；同事务写 '
           'standard_question.create 审计；按基线 8.4 完成接口复核签署；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（实现合入 PR #28，merge commit '
           '28b5ec7，2026-12-24，分支 head e773e3b），复核人 梁展榕（GitHub Review Approve 2026-12-24，commit e773e3b，PR '
           '#28；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 '
           '后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-064',
  'group': '管理端·标准问与 FAQ',
  'method': 'PATCH',
  'path': '/admin/standard-questions/{id}',
  'purpose': '修改问题/主题/启用状态，禁止写入个人提问原话',
  'requirements': 'FR-U05 / FR-A06',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'G3-B 本分支挂载真实 PostgreSQL：仅管理员；If-Match 必填正整数 revision（缺失/非法/重复头 400），行锁校验不符 409 '
           'REVISION_CONFLICT；body 至少提交 question/topicId/enabled 一项且拒绝 null/未知字段（422），问题规范化与个人信息拦截、主题须 '
           'enabled、启用记录管理员 reviewed_by；禁止写入用户提问原文；成功 revision+1 并写 standard_question.update 审计；未配置/连接失败 '
           '503；按基线 8.4 完成接口复核签署；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（实现合入 PR #28，merge commit 28b5ec7，2026-12-24，分支 '
           'head e773e3b），复核人 梁展榕（GitHub Review Approve 2026-12-24，commit e773e3b，PR #28；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-065',
  'group': '管理端·标准问与 FAQ',
  'method': 'GET',
  'path': '/admin/faqs',
  'purpose': '按关键词/主题/状态分页查看 FAQ 审核工作区',
  'requirements': 'FR-A06',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '原分支 feat/g4b-faqs 已挂载真实 PostgreSQL 实现并已合并主干（PR #81，合并提交 432bd0e）：仅管理员；keyword 1～100 字匹配问题或答案（非法 '
           '422）、topicId 十进制正整数、status 限 draft/published/review/disabled、page/pageSize 1～100，未知/重复参数 422；按 '
           'updated_at DESC、id DESC 分页返回来源文档/版本/有序 '
           'chunkIds/citationCount/状态/revision/创建审核人，Cache-Control:no-store；未配置或连接失败 503；证据 '
           'tests/test_faqs_api.py、tests/test_faqs_postgres.py（云端隔离 PG16 1 '
           'passed）、tests/test_faqs_service.py；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，G4-B '
           '复核人，与负责人不同人）于 2026-12-28 在 Issue #88 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/88#issuecomment-8139578147 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=430e412（含已合并 PR #81 merge 432bd0e），复核人在全新隔离 PG16 库组（从空 schema 升至 '
           '0014_faqs 单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_faqs_api.py / '
           'test_faqs_service.py / test_faqs_postgres.py / test_embedding_space_switch_migration.py 共 65 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 PASS；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-066',
  'group': '管理端·标准问与 FAQ',
  'method': 'POST',
  'path': '/admin/faqs',
  'purpose': '提交有来源版本、知识块与角标对应的 FAQ 草稿',
  'requirements': 'FR-A06',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '原分支 feat/g4b-faqs 已挂载真实 PostgreSQL 实现并已合并主干（PR #81，合并提交 432bd0e）：仅管理员；Idempotency-Key 必填 '
           'UUID（缺失/非法/重复头 400），24h 同键同体回放 201；创建 status=draft、enabled=false、revision=1；question 1～500 '
           '字并拦截个人信息、答案 1～10000 字且 [n] 角标与有序 chunkIds（1～50 个无重复）一一对应，来源文档版本 ready 且全部 chunk 属于该修订，主题 '
           'enabled、可选 standardQuestionId 存在；同事务写 faq.create 审计且不记录答案正文；未配置或连接失败 503；证据 '
           'tests/test_faqs_api.py、tests/test_faqs_postgres.py；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 '
           '梁展榕（DGLZR，G4-B 复核人，与负责人不同人）于 2026-12-28 在 Issue #88 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/88#issuecomment-8139578147 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=430e412（含已合并 PR #81 merge 432bd0e），复核人在全新隔离 PG16 库组（从空 schema 升至 '
           '0014_faqs 单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_faqs_api.py / '
           'test_faqs_service.py / test_faqs_postgres.py / test_embedding_space_switch_migration.py 共 65 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 PASS；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-067',
  'group': '管理端·标准问与 FAQ',
  'method': 'GET',
  'path': '/admin/faqs/{id}',
  'purpose': '读取 FAQ 完整问题、答案、来源、状态与版本',
  'requirements': 'FR-A06',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '原分支 feat/g4b-faqs 已挂载真实 PostgreSQL 实现并已合并主干（PR #81，合并提交 432bd0e）：仅管理员；路径 ID 必须为十进制正整数字符串（非法 '
           '422），不存在 404，Cache-Control:no-store；返回完整问题/答案/来源文档 ID 与版本/有序 '
           'chunkIds/citationCount/status/enabled/revision/hitCount/创建人与审核人/审核时间；证据 '
           'tests/test_faqs_api.py、tests/test_faqs_postgres.py；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 '
           '梁展榕（DGLZR，G4-B 复核人，与负责人不同人）于 2026-12-28 在 Issue #88 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/88#issuecomment-8139578147 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=430e412（含已合并 PR #81 merge 432bd0e），复核人在全新隔离 PG16 库组（从空 schema 升至 '
           '0014_faqs 单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_faqs_api.py / '
           'test_faqs_service.py / test_faqs_postgres.py / test_embedding_space_switch_migration.py 共 65 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 PASS；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-068',
  'group': '管理端·标准问与 FAQ',
  'method': 'PATCH',
  'path': '/admin/faqs/{id}',
  'purpose': '修改 FAQ；答案或来源变更后进入重新审核',
  'requirements': 'FR-A06',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '原分支 feat/g4b-faqs 已挂载真实 PostgreSQL 实现并已合并主干（PR #81，合并提交 432bd0e）：仅管理员；If-Match 必填正整数 '
           'revision（缺失/重复/非法 400，失配 409 REVISION_CONFLICT），内容修改与状态流转分提交；已发布 FAQ 修改问题/答案/主题/来源/知识块自动转 '
           'review、enabled=false、清审核人并写 faq.review；draft/review 可发布，发布前校验答案角标与 chunk 映射、来源为当前 '
           'published+ready+有效期且 chunk 未删除，失败 409 SOURCE_STALE，成功记录 '
           'reviewed_by=actor、reviewed_at、enabled=true；支持停用/转 review，revision+1 并写审计；证据 '
           'tests/test_faqs_api.py、tests/test_faqs_service.py、tests/test_faqs_postgres.py；解除 TODO 签署（基线 '
           '8.4）：负责人 曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，G4-B 复核人，与负责人不同人）于 2026-12-28 在 Issue #88 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/88#issuecomment-8139578147 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=430e412（含已合并 PR #81 merge 432bd0e），复核人在全新隔离 PG16 库组（从空 schema 升至 '
           '0014_faqs 单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_faqs_api.py / '
           'test_faqs_service.py / test_faqs_postgres.py / test_embedding_space_switch_migration.py 共 65 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 PASS；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-069',
  'group': '管理端·标准问与 FAQ',
  'method': 'DELETE',
  'path': '/admin/faqs/{id}',
  'purpose': '停用/删除 FAQ，退出后续匹配，历史引用不变',
  'requirements': 'FR-A06',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '原分支 feat/g4b-faqs 已挂载真实 PostgreSQL 实现并已合并主干（PR #81，合并提交 432bd0e）：仅管理员；If-Match 必填正整数 '
           'revision（缺失/重复/非法 400，失配 409 REVISION_CONFLICT）；已发布 FAQ 拒绝删除 409 '
           'INVALID_TRANSITION（须先停用），draft/review/disabled 软删除归档（置 status=disabled、enabled=false、deleted_at '
           '非空，运行角色无物理 DELETE 权限）并返回 204、写 faq.delete 审计；归档记录退出列表/详情查询（过滤 deleted_at IS '
           'NULL）；chat_messages.faq_id 外键 ON DELETE RESTRICT，绝不触碰终态 '
           'chat_messages，历史回答与引用快照原样保留；文档发布新版本/停用/删除由迁移 0014_faqs 触发器将关联已发布 FAQ 转 review、enabled=false 并写 '
           'faq.review 审计；证据 '
           'tests/test_faqs_api.py、tests/test_faqs_postgres.py、tests/test_embedding_space_switch_migration.py（0014 '
           '升降级）、tests/test_chat_core_migration.py；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 '
           '梁展榕（DGLZR，G4-B 复核人，与负责人不同人）于 2026-12-28 在 Issue #88 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/88#issuecomment-8139578147 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=430e412（含已合并 PR #81 merge 432bd0e），复核人在全新隔离 PG16 库组（从空 schema 升至 '
           '0014_faqs 单 head、运行角色 campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 test_faqs_api.py / '
           'test_faqs_service.py / test_faqs_postgres.py / test_embedding_space_switch_migration.py 共 65 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 PASS；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-070',
  'group': '管理端·配置、统计与模型',
  'method': 'GET',
  'path': '/admin/rag-configs',
  'purpose': '读取整组 RAG 参数、集合 revision 与当前值',
  'requirements': 'FR-A07',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '7 键白名单见 8.4；分支 feat/g4a-rag-configs 已挂载真实 PostgreSQL 实现（CSV 仍 TODO，待合并与复核签署）：D-03 两表迁移 '
           '0011_rag_configs（version_no 全局正数唯一、部分唯一索引至多一行 is_active、JSONB 严格七键 CHECK 函数、快照内容不可变触发器、初始默认快照 '
           'version_no=1 种子、campusqa_app 仅 SELECT 与列级 INSERT/UPDATE(is_active)）；D-03 '
           '迁移链已顺接主干：down_revision=0010_notifications（PR #31 已合入），当前迁移唯一 head 为 '
           '0011_rag_configs（合并主干解冲突后串接）；PUT 必带集合级 If-Match（当前 version_no，支持裸数字或双引号，缺失/多值/非法 400、不符 409 '
           'REVISION_CONFLICT）与 {values, changeReason}（七键 strict 精确键集合防默认值补齐、布尔拒串/整数、浮点拒非有限值、温度限 0～2 '
           '供应商区间、changeReason trim 后 1～300 字，缺/多键或越界 422 整批拒绝零部分写入）；pg_advisory_xact_lock '
           '事务级咨询锁串行写不阻塞读（无需表级 UPDATE 权限，兼容列级最小授权），每次合法提交必生成新快照并同事务写 audit_logs '
           'action=rag_config.update（含恢复默认/相同值，detail 记前后值与 changedKeys），不写 operation_keys 不要求 '
           'Idempotency-Key；用户端 ask_repository.load_rag_config_snapshot 直接读激活行，实现 AC-A07-02 在途不变与 AC-A07-03 '
           '下轮生效，TC39 与 AC-A07-04 真库覆盖；证据 tests/test_rag_configs_api.py、test_rag_configs_postgres.py 与前端 '
           'AdminSettingsRagConfig.spec.ts；本合并树（merge main 含 #31/#33/#34/#36 并顺接迁移后）隔离 PG16 实测：管理端 262 '
           'passed/0 skipped（含迁移升降级回环）、用户端 659 passed/0 skipped、平台 113 '
           'passed（CAMPUSQA_REQUIRE_DB_TESTS=1，alembic_version=0011_rag_configs 单 head）；解除 TODO 签署（基线 '
           '8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-071',
  'group': '管理端·配置、统计与模型',
  'method': 'PUT',
  'path': '/admin/rag-configs',
  'purpose': 'If-Match 整组校验、保存快照并写审计',
  'requirements': 'FR-A07',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a-rag-configs 已挂载真实 PostgreSQL 实现（CSV 仍 TODO，待合并与复核签署）：D-03 两表迁移 '
           '0011_rag_configs（version_no 全局正数唯一、部分唯一索引至多一行 is_active、JSONB 严格七键 CHECK 函数、快照内容不可变触发器、初始默认快照 '
           'version_no=1 种子、campusqa_app 仅 SELECT 与列级 INSERT/UPDATE(is_active)）；D-03 '
           '迁移链已顺接主干：down_revision=0010_notifications（PR #31 已合入），当前迁移唯一 head 为 '
           '0011_rag_configs（合并主干解冲突后串接）；PUT 必带集合级 If-Match（当前 version_no，支持裸数字或双引号，缺失/多值/非法 400、不符 409 '
           'REVISION_CONFLICT）与 {values, changeReason}（七键 strict 精确键集合防默认值补齐、布尔拒串/整数、浮点拒非有限值、温度限 0～2 '
           '供应商区间、changeReason trim 后 1～300 字，缺/多键或越界 422 整批拒绝零部分写入）；pg_advisory_xact_lock '
           '事务级咨询锁串行写不阻塞读（无需表级 UPDATE 权限，兼容列级最小授权），每次合法提交必生成新快照并同事务写 audit_logs '
           'action=rag_config.update（含恢复默认/相同值，detail 记前后值与 changedKeys），不写 operation_keys 不要求 '
           'Idempotency-Key；用户端 ask_repository.load_rag_config_snapshot 直接读激活行，实现 AC-A07-02 在途不变与 AC-A07-03 '
           '下轮生效，TC39 与 AC-A07-04 真库覆盖；证据 tests/test_rag_configs_api.py、test_rag_configs_postgres.py 与前端 '
           'AdminSettingsRagConfig.spec.ts；本合并树（merge main 含 #31/#33/#34/#36 并顺接迁移后）隔离 PG16 实测：管理端 262 '
           'passed/0 skipped（含迁移升降级回环）、用户端 659 passed/0 skipped、平台 113 '
           'passed（CAMPUSQA_REQUIRE_DB_TESTS=1，alembic_version=0011_rag_configs 单 head）；解除 TODO 签署（基线 '
           '8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-072',
  'group': '管理端·配置、统计与模型',
  'method': 'GET',
  'path': '/admin/stats/overview',
  'purpose': '总览：提问量、活跃用户、成功/覆盖、主题分布等',
  'requirements': 'FR-A09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a-stats-trace 已挂载真实实现（CSV 仍 TODO）：GET /admin/stats/overview 排除软删会话、按提问创建时间北京时间界左闭右开 '
           '[from,to) 单 SQL 快照统计 '
           'questionCount/activeUsers/successCount/coveredCount/coverage/refusedCount/refusalRate/errorCount/cancelledCount/streamingCount/avgLatencyMs/topicCounts，coveredCount '
           '用 EXISTS 防多引用相乘、分子含 answered/partial 有据（含 FAQ），分母为 5 类成功终态 N（排除 error/cancelled）且为 0 时 coverage '
           '与 refusalRate 回 null，Cache-Control no-store；详细设计 docs/运行统计与检索过程接口详细设计.md；实测被测 e7fae42 全量实测：管理端无库 '
           '243 passed, 57 skipped, 0 failed / 真库严格 300 passed, 0 skipped, 0 failed；用户端无库 682 passed, 90 '
           'skipped, 0 failed / 真库严格 772 passed, 0 skipped, 0 failed；平台真库 113 passed, 0 skipped, 0 failed（17 '
           'subtests passed）；前端 Vitest 32 files / 192 tests passed（0 skipped）与 vue-tsc/oxlint/eslint/vite '
           'build 全过；容器 campusqa-g4a-st-pg（端口 55498）实测 alembic_version=0011_rag_configs，角色 campusqa_app / '
           'campusqa_migrate；解除 TODO 签署（基线 8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 '
           '出具正式签署评论 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-073',
  'group': '管理端·配置、统计与模型',
  'method': 'GET',
  'path': '/admin/stats/trends',
  'purpose': '按日/周返回提问量、成功数、覆盖率趋势',
  'requirements': 'FR-A09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a-stats-trace 已挂载真实实现（CSV 仍 TODO）：GET /admin/stats/trends granularity 仅 day/week（默认 '
           'day、周一为周起点，非法 422），北京时区 generate_series 日历脊柱补齐空桶（计数 0 且 coverage=null），桶内按提问时间左闭右开统计 '
           'questionCount/successCount/coveredCount 与 0～1 coverage（分母 0 回 null），排除软删会话、窗口上限 366 '
           '天、拒绝未知/重复查询参数；详细设计 docs/运行统计与检索过程接口详细设计.md；实测被测 e7fae42 全量实测：管理端无库 243 passed, 57 skipped, 0 '
           'failed / 真库严格 300 passed, 0 skipped, 0 failed；用户端无库 682 passed, 90 skipped, 0 failed / 真库严格 772 '
           'passed, 0 skipped, 0 failed；平台真库 113 passed, 0 skipped, 0 failed（17 subtests passed）；前端 Vitest '
           '32 files / 192 tests passed（0 skipped）与 vue-tsc/oxlint/eslint/vite build 全过；容器 '
           'campusqa-g4a-st-pg（端口 55498）实测 alembic_version=0011_rag_configs，角色 campusqa_app / '
           'campusqa_migrate；解除 TODO 签署（基线 8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 '
           '出具正式签署评论 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-074',
  'group': '管理端·配置、统计与模型',
  'method': 'GET',
  'path': '/admin/stats/satisfaction',
  'purpose': '赞/踩/未评及满意度（分母为有效投票）',
  'requirements': 'FR-A09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a-stats-trace 已挂载真实实现（CSV 仍 TODO）：GET /admin/stats/satisfaction 在统一非软删 rounds 基座上关联本人 '
           'feedbacks 最新票，返回 up/down/unrated/validVotes/questionCount/satisfaction，恒等式 '
           'up+down+unrated=questionCount，satisfaction=up/(up+down) 且分母为 0 时返回 null（页面显示 —），改票 UPDATE 与撤票 '
           'DELETE 及会话软删实时反映重算；详细设计 docs/运行统计与检索过程接口详细设计.md；实测被测 e7fae42 全量实测：管理端无库 243 passed, 57 skipped, '
           '0 failed / 真库严格 300 passed, 0 skipped, 0 failed；用户端无库 682 passed, 90 skipped, 0 failed / 真库严格 '
           '772 passed, 0 skipped, 0 failed；平台真库 113 passed, 0 skipped, 0 failed（17 subtests passed）；前端 '
           'Vitest 32 files / 192 tests passed（0 skipped）与 vue-tsc/oxlint/eslint/vite build 全过；容器 '
           'campusqa-g4a-st-pg（端口 55498）实测 alembic_version=0011_rag_configs，角色 campusqa_app / '
           'campusqa_migrate；解除 TODO 签署（基线 8.4）：负责人 王祎豪，复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #83 '
           '出具正式签署评论 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/83#issuecomment-8138783285 ，逐项同意解除 '
           'TODO→已实现；复核基点 origin/main=b2923a0（含已合并 PR #85 merge fc23d95），复核人在隔离 PG16 '
           'campusqa_pr82a_ctr_test（迁移 head 0013_embedding_space_switch、运行角色 campusqa_app）独立复跑 6 个测试文件共 116 '
           'passed/0 skipped/0 failed/0 error（RC=0），generate_contracts.py --check 与 '
           'check_docs_consistency.py 均 [OK]；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-075',
  'group': '管理端·配置、统计与模型',
  'method': 'GET',
  'path': '/admin/model-routes',
  'purpose': '按 priority 升序查看主备路由与健康状态',
  'requirements': 'FR-A08',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': 'TODO',
  'notes': '按 (priority, id) 升序返回表内 items（含 healthStatus/revision/baseUrl/apiKeyRef，不返回密钥原文）；环境主路由 '
           'priority=1 在运行时合并、不落表（D-16）；证据：test_model_routes_api.py（隔离 PostgreSQL 受限运行角色）；PR #6 '
           '已合入主干（d30b3c4），待 8.4 复核签署回填，真实备用资源与正式验收未闭环，保持 TODO；2026-12-28 台账核对：路由 CRUD/健康探测代码与测试已在主干，但 '
           'FR-A08 真实备用模型主链切换证据尚未闭环；按基线 8.4 第③签署暂缓，已在 Issue #83 B 节知会复核人梁展榕协同真实备用资源后补测补签，保持 TODO'},
 {'id': 'API-076',
  'group': '管理端·配置、统计与模型',
  'method': 'POST',
  'path': '/admin/model-routes',
  'purpose': '登记路由；apiKeyRef 仅允许 LLM_* 或显式 DEEPSEEK_API_KEY/AGNES_API_KEY，启用项 priority 不重复（priority=1 保留主路由）',
  'requirements': 'FR-A08',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': 'TODO',
  'notes': 'UUID Idempotency-Key；201，enabled 默认 false，extra=forbid；apiKeyRef 仅允许 LLM_* 或显式 '
           'DEEPSEEK_API_KEY/AGNES_API_KEY，硬黑名单 JWT_SECRET/DATABASE_URL/CAMPUSQA_*/A08_* 等绝不读取；须与 Settings '
           '严格校验的 CAMPUSQA_MODEL_ROUTE_KEYS 登记地址配对且密钥非空，否则 422 INVALID_ROUTE；启用 priority=1 或启用 priority/名称冲突 '
           '409 ROUTE_CONFLICT；启用前事务外单次探测，失败 409 NOT_READY；保存、启用探测、/test 与运行时共用 Settings '
           '解析的密钥源（D-22）；写入、审计与幂等指针同事务；PR #6 已合入主干（d30b3c4），待 8.4 复核签署回填，保持 TODO；2026-12-28 台账核对：路由 '
           'CRUD/健康探测代码与测试已在主干，但 FR-A08 真实备用模型主链切换证据尚未闭环；按基线 8.4 第③签署暂缓，已在 Issue #83 B '
           '节知会复核人梁展榕协同真实备用资源后补测补签，保持 TODO'},
 {'id': 'API-077',
  'group': '管理端·配置、统计与模型',
  'method': 'PATCH',
  'path': '/admin/model-routes/{id}',
  'purpose': 'If-Match 修改路由；保护最后健康启用路由集合非空',
  'requirements': 'FR-A08',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': 'TODO',
  'notes': 'If-Match 缺失/非法 400，版本不符 409；条件更新 revision 自增；保护最后健康启用路由集；连接参数变更探测失败保留旧值旧健康；停用后 health_status 重置 '
           'unknown；apiKeyRef 读取遵循 D-22；PATCH 与审计同事务；PR #6 已合入主干（d30b3c4），待 8.4 复核签署回填，保持 TODO；2026-12-28 '
           '台账核对：路由 CRUD/健康探测代码与测试已在主干，但 FR-A08 真实备用模型主链切换证据尚未闭环；按基线 8.4 第③签署暂缓，已在 Issue #83 B '
           '节知会复核人梁展榕协同真实备用资源后补测补签，保持 TODO'},
 {'id': 'API-078',
  'group': '管理端·配置、统计与模型',
  'method': 'POST',
  'path': '/admin/model-routes/{id}/test',
  'purpose': '主动连通探测，返回 healthy、latencyMs、checkedAt、errorCode',
  'requirements': 'FR-A08',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': 'TODO',
  'notes': '仅 POST；空对象 {} + UUID Idempotency-Key，24h 幂等回放；不要求 If-Match，探测不递增 revision；开始记录 revision，健康写回条件 '
           'id+revision，不匹配则丢弃并返回 409 REVISION_CONFLICT，同时释放幂等预留；停用重置 health_status=unknown；前置鉴权/参数失败按真实 '
           'HTTP 401/403/400/404/422，探测执行完成返回 200 四字段（healthy、latencyMs、checkedAt、errorCode）；探测接收 Settings '
           '已解析密钥，不二次读 env；不泄密钥/上游原文；PR #6 已合入主干（d30b3c4），待 8.4 复核签署回填，保持 TODO；2026-12-28 台账核对：路由 '
           'CRUD/健康探测代码与测试已在主干，但 FR-A08 真实备用模型主链切换证据尚未闭环；按基线 8.4 第③签署暂缓，已在 Issue #83 B '
           '节知会复核人梁展榕协同真实备用资源后补测补签，保持 TODO'},
 {'id': 'API-079',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'GET',
  'path': '/admin/documents/{id}/versions/diff',
  'purpose': '比较两个正整数版本：新增/删除/变化块、条件差异、关联 FAQ 数',
  'requirements': 'FR-A03',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'V3.0 新增接口；PR #13 分支实现见 router.py 与 service.py（from/to 必填正整数漏传 '
           '422、response_model=VersionDiffOut；changed 按 chunkIndex 比较 '
           'content/sectionTitle/pageStart/pageEnd/charStart/charEnd 并输出 changedFields 与前后定位 from/to；FAQ 表已随 '
           '0014_faqs/PR #81 合入，relatedFaqCount 统计基准版本 from 上 deleted_at IS NULL 的未归档关联 FAQ 数（含 '
           '0），faqComparisonAvailable=true），测试见 tests/test_documents_api.py（含仅 pageEnd 与 charStart/charEnd '
           '位置变化断言）及 AdminDocsView.spec.ts；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #13，merge commit '
           'df5bb62，2026-12-24，分支 head a76facd），复核人 曾谞炫（GitHub Review Approve 2026-12-24，commit a76facd，PR '
           '#13，该 PR 另获王祎豪 Approve；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 '
           'passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）；2026-12-28 增量 '
           'feat/version-diff-faq-count：API-079 接入真实 faqs 计数并同步前端差异/回滚确认弹窗与真库断言'},
 {'id': 'API-081',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'GET',
  'path': '/admin/experiments',
  'purpose': '按创建人/状态分页查看实验批次，区分 sandbox 与已解封 offline',
  'requirements': 'FR-A13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a13-experiments 已挂载真实实现（CSV 仍 TODO，待合并与复核签署）：GET /admin/experiments 按 '
           'createdBy/status/kind 分页（query 白名单拒绝 mode 等未知或重复参数），sandbox 仅本人可见、offline 共享归档，返回 '
           'items/currentSnapshot/runtimeDefaults（含预计调用数/模型标识/单价与费用折算参数），Cache-Control no-store；详细设计 '
           'docs/对照实验台接口详细设计.md；实测数字：被测起始 a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 '
           'test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 '
           'alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 '
           'campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 '
           '293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 '
           '684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests '
           'passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 '
           'vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入主干 PR '
           '#55，merge commit f4b642fffbe11b79b10c995c0b1a5116f6ec17ab，分支 head '
           '21dcbed9be48a6794d7c46a577da92cba457a919），复核人 梁展榕（PR #55 GitHub Review Approve '
           '2026-12-25T07:49:13Z，Approved head 21dcbed；台账 delivery-plan G4-A13 复核人已同步为梁展榕）；三要件齐备：①代码已合入 '
           'main（f4b642f）②独立测试模型隔离 PG16 真库实测通过（见本备注上方实测数字，0 skipped）且主干 CI test-pg 通过③负责人王祎豪与复核人梁展榕签署确认'},
 {'id': 'API-082',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'POST',
  'path': '/admin/experiments',
  'purpose': '提交固定条件与 B～F 至少两组；202 返回 runId 与状态',
  'requirements': 'FR-A13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a13-experiments 已挂载真实实现（CSV 仍 TODO）：POST /admin/experiments 创建在线 sandbox 批次，仅 B～F 至少 2 '
           '组（夹带 A 或不足 2 组 422，重复组 422 不去重），必带 UUID Idempotency-Key（24h operation_keys 回放），冻结 A07 '
           '七键/configVersionNo/语料 csnap 快照/prompt/预算 frozen_spec，同事务写审计返回 202 runId（replayed 标记回放）；单列派生重跑带 '
           'parentRunId+rerunGroups（子请求 groups 仍传父完整组集）；#202 终审扩展（feat/exp-custom-rerank-arms，2026-12-30）：新增 '
           'customArms 2～6 与旧 groups 二选一互斥（旧 B～F 2～5 与重跑语义不变）；armKey 唯一且匹配 ^[a-z][a-z0-9_-]{1,31}$，scheme '
           '仅允许 retrieval=rrf、rerankEngine∈{disabled,bge_reranker_v2_m3,bm25_rrf}、topK 1～20、bm25Alpha '
           '[0,1]（仅 bm25_rrf），拒绝 e4_*、URL、密钥、configSnapshot、rerankThreshold 与未知字段；规范化方案写入 '
           'frozen_spec（mode=custom、customSchemaVersion=custom-arm-v1），custom 响应 '
           'groups=[]、targetGroups=armKey 列表；终审 8215649707 否决 B～F 假槽位，新增迁移 0020_experiment_custom_arms 放宽 '
           'CHECK 真存 armKey（不加列、不改 0012）；实现与隔离 PG16 实测、双签前 FR-A13 记未执行；详细设计 docs/对照实验台接口详细设计.md；实测数字：被测起始 '
           'a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 '
           'test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 '
           'alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 '
           'campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 '
           '293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 '
           '684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests '
           'passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 '
           'vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入主干 PR '
           '#55，merge commit f4b642fffbe11b79b10c995c0b1a5116f6ec17ab，分支 head '
           '21dcbed9be48a6794d7c46a577da92cba457a919），复核人 梁展榕（PR #55 GitHub Review Approve '
           '2026-12-25T07:49:13Z，Approved head 21dcbed；台账 delivery-plan G4-A13 复核人已同步为梁展榕）；三要件齐备：①代码已合入 '
           'main（f4b642f）②独立测试模型隔离 PG16 真库实测通过（见本备注上方实测数字，0 skipped）且主干 CI test-pg 通过③负责人王祎豪与复核人梁展榕签署确认'},
 {'id': 'API-083',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'GET',
  'path': '/admin/experiments/{id}',
  'purpose': '查看固定条件、分组输出、证据、耗时；盲测解封前屏蔽金标与组名',
  'requirements': 'FR-A13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a13-experiments 已挂载真实实现（CSV 仍 TODO）：GET /admin/experiments/{id} '
           '读取冻结条件白名单投影、items（citationsSnapshot/stageMetrics 六阶段可空耗时）、评分与重跑谱系；他人私有 sandbox 返回 404；offline '
           '盲测未解封 groupMasked=true 时 groupCode/finalVerdict 为 null、groups 空、仅下发本人评分与 needsArbitration '
           '布尔，解封仅受控内部函数双人评分加必要仲裁后执行；#202 终审扩展（feat/exp-custom-rerank-arms，2026-12-30）：custom 模式 '
           'groups=[]，严禁把 armKey 放入 groups；详情以 '
           'customArms（armKey/label/scheme/enabled/unavailableReason）展示方案，并以 offlineReferences 单独展示 E2/E3/E4 '
           '离线只读归档（source=archive、online=false、fixed_pool10，不可与在线延迟直接比较）；在线引擎白名单仅 '
           'disabled/bge_reranker_v2_m3/bm25_rrf，E4 保持 enabled=false 并附中文原因；items.groupCode 为真实 armKey，旧 B～F '
           '详情响应保持兼容；详细设计 docs/对照实验台接口详细设计.md；实测数字：被测起始 a35b51f：容器 campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 '
           'test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 '
           'alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 '
           'campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 '
           '293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 '
           '684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests '
           'passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 '
           'vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入主干 PR '
           '#55，merge commit f4b642fffbe11b79b10c995c0b1a5116f6ec17ab，分支 head '
           '21dcbed9be48a6794d7c46a577da92cba457a919），复核人 梁展榕（PR #55 GitHub Review Approve '
           '2026-12-25T07:49:13Z，Approved head 21dcbed；台账 delivery-plan G4-A13 复核人已同步为梁展榕）；三要件齐备：①代码已合入 '
           'main（f4b642f）②独立测试模型隔离 PG16 真库实测通过（见本备注上方实测数字，0 skipped）且主干 CI test-pg 通过③负责人王祎豪与复核人梁展榕签署确认'},
 {'id': 'API-084',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'POST',
  'path': '/admin/experiments/{id}/cancel',
  'purpose': '仅取消未完成项；已结束重复操作保留原状态',
  'requirements': 'FR-A13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a13-experiments 已挂载真实实现（CSV 仍 TODO）：POST /admin/experiments/{id}/cancel 仅取消 sandbox 中 '
           'queued/running 未完成项保留成功与失败列，终态或重复取消幂等返回 changed=false 不改 revision 与 updated_at，offline 只读不改写，豁免 '
           'If-Match 与 Idempotency-Key；详细设计 docs/对照实验台接口详细设计.md；实测数字：被测起始 a35b51f：容器 '
           'campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 '
           'test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 '
           'alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 '
           'campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 '
           '293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 '
           '684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests '
           'passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 '
           'vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入主干 PR '
           '#55，merge commit f4b642fffbe11b79b10c995c0b1a5116f6ec17ab，分支 head '
           '21dcbed9be48a6794d7c46a577da92cba457a919），复核人 梁展榕（PR #55 GitHub Review Approve '
           '2026-12-25T07:49:13Z，Approved head 21dcbed；台账 delivery-plan G4-A13 复核人已同步为梁展榕）；三要件齐备：①代码已合入 '
           'main（f4b642f）②独立测试模型隔离 PG16 真库实测通过（见本备注上方实测数字，0 skipped）且主干 CI test-pg 通过③负责人王祎豪与复核人梁展榕签署确认'},
 {'id': 'API-085',
  'group': '管理端·版本差异与对比实验（V3.0 新增）',
  'method': 'POST',
  'path': '/admin/experiments/{id}/ratings',
  'purpose': '保存人工 verdict/reason；同复核人同项重复提交不新增记录，版本冲突 409',
  'requirements': 'FR-A13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/g4a13-experiments 已挂载真实实现（CSV 仍 TODO）：POST /admin/experiments/{id}/ratings 保存人工 verdict '
           '四值/reason/scores（四键 camelCase 整数计数分子不超分母，规范化 camelCase 键入库），reviewer_id 取 token 不取 body；首次 '
           '201、同内容幂等 200 不改行、异内容需 If-Match 当前评分 revision（缺或非法 400、不符 409 REVISION_CONFLICT）；第 3 '
           '位不同复核人首次评分一次性写 final_verdict，触发器放行单次仲裁写；详细设计 docs/对照实验台接口详细设计.md；实测数字：被测起始 a35b51f：容器 '
           'campusqa-g4a13-pg（PG16，实测端口 63638），四库互异 '
           'test_ctr_g4a13、test_mig_g4a13、test_user_g4a13、test_auth_g4a13，四库实测 '
           'alembic_version=0012_experiment_tables，alembic heads 单行输出 0012_experiment_tables (head)，运行角色 '
           'campusqa_app、迁移角色 campusqa_migrate；ctr 真库严格 365 passed, 0 skipped, 0 failed, 0 error / ctr 无库 '
           '293 passed, 72 skipped, 0 failed；user 真库严格 780 passed, 0 skipped, 0 failed, 0 error / user 无库 '
           '684 passed, 96 skipped, 0 failed；platform 真库 113 passed, 0 skipped, 0 failed（另 17 subtests '
           'passed）；前端 Vitest 35 files / 218 tests passed（0 skipped, 0 failed, Unhandled 0）与 '
           'vue-tsc、oxlint(0 warnings, 0 errors)、eslint、vite build 全过；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入主干 PR '
           '#55，merge commit f4b642fffbe11b79b10c995c0b1a5116f6ec17ab，分支 head '
           '21dcbed9be48a6794d7c46a577da92cba457a919），复核人 梁展榕（PR #55 GitHub Review Approve '
           '2026-12-25T07:49:13Z，Approved head 21dcbed；台账 delivery-plan G4-A13 复核人已同步为梁展榕）；三要件齐备：①代码已合入 '
           'main（f4b642f）②独立测试模型隔离 PG16 真库实测通过（见本备注上方实测数字，0 skipped）且主干 CI test-pg 通过③负责人王祎豪与复核人梁展榕签署确认'})
