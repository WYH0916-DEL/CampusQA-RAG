"""由 Backend/scripts/generate_contracts.py 自动生成，请勿手工编辑。

来源：docs/Api/api-todo.csv（用户端 user-client，共 31 个接口）。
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


ENDPOINTS: tuple[Endpoint, ...] = ({'id': 'API-001',
  'group': '平台基础',
  'method': 'GET',
  'path': '/health',
  'purpose': '公开探活；依赖未就绪返回 503，不暴露密钥/地址/堆栈',
  'requirements': '基础设施',
  'priority': 'P0',
  'stage': 'G1',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'PR #6 已有真实就绪探测实现（校验 JWT 签名配置并检查认证相关表可读；依赖未就绪 503），隔离测试见 docs/G1-C-验收记录.md（最新隔离实测（合并 main '
           '7e48b42..22a6f9c，含 PR #7/PR #8 与 G1-A 复核）：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 '
           'passed/17 subtests/0 skipped、前端 12 passed（3 test files）；详见 docs/G1-C-验收记录.md）；已合入主干（d30b3c4）；解除 '
           'TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #6 由梁展榕提交，merge commit d30b3c4，2026-12-23，分支 head e00cb12），复核人 '
           '梁展榕（本收口 PR #35 指定复核人，GitHub Review Approve 确认后生效），收口证据【王祎豪 2026-12-25 在合并 main 9648dd5 的最终合并树隔离 '
           'PG16 真库实跑 API-001 健康探针专项 2 passed/0 skipped；复核人梁展榕独立全量基线（PR #32 合并树实测）用户端 747 passed/0 '
           'skipped、管理端 267 passed/0 skipped，均 0 skipped（非最终树逐项重跑）】（详见本 PR 最新评论）'},
 {'id': 'API-002',
  'group': '认证与权限',
  'method': 'POST',
  'path': '/auth/login',
  'purpose': '账号密码登录，签发 8 小时访问令牌',
  'requirements': 'FR-C01',
  'priority': 'P0',
  'stage': 'G1',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #6 已实现账号密码登录（Argon2id 校验、8 小时访问令牌），同次网络重试可复用 X-Login-Attempt-Id UUID v4；隔离测试见 '
           'docs/G1-C-验收记录.md（最新隔离实测（合并 main 7e48b42..22a6f9c，含 PR #7/PR #8 与 G1-A 复核）：用户端 173 passed/0 '
           'skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 12 passed（3 test files）；详见 '
           'docs/G1-C-验收记录.md）；已合入主干（d30b3c4）；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR #6，merge commit '
           'd30b3c4，2026-12-23，分支 head e00cb12），复核人 王祎豪（GitHub Review Approve 2026-12-23，commit e00cb12，PR '
           '#6；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 '
           '267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-003',
  'group': '认证与权限',
  'method': 'POST',
  'path': '/auth/logout',
  'purpose': '立即撤销当前令牌，重复使用旧令牌 401',
  'requirements': 'FR-C01',
  'priority': 'P0',
  'stage': 'G1',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #6 已实现当前令牌撤销，重复使用旧令牌返回 401；隔离测试见 docs/G1-C-验收记录.md（最新隔离实测（合并 main 7e48b42..22a6f9c，含 PR #7/PR '
           '#8 与 G1-A 复核）：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 '
           'skipped、前端 12 passed（3 test files）；详见 docs/G1-C-验收记录.md）；已合入主干（d30b3c4）；解除 TODO 签署（基线 8.4）：负责人 '
           '梁展榕（实现合入 PR #6，merge commit d30b3c4，2026-12-23，分支 head e00cb12），复核人 王祎豪（GitHub Review Approve '
           '2026-12-23，commit e00cb12，PR #6；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-004',
  'group': '认证与权限',
  'method': 'GET',
  'path': '/auth/me',
  'purpose': '读取当前账号、角色与可访问范围',
  'requirements': 'FR-C02',
  'priority': 'P0',
  'stage': 'G1',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'PR #6 已实现读取当前账号、角色与可访问范围；隔离测试见 docs/G1-C-验收记录.md（最新隔离实测（合并 main 7e48b42..22a6f9c，含 PR #7/PR #8 与 '
           'G1-A 复核）：用户端 173 passed/0 skipped、管理端 79 passed/0 skipped、平台 96 passed/17 subtests/0 skipped、前端 '
           '12 passed（3 test files）；详见 docs/G1-C-验收记录.md）；已合入主干（d30b3c4）；解除 TODO 签署（基线 8.4）：负责人 梁展榕（实现合入 PR '
           '#6，merge commit d30b3c4，2026-12-23，分支 head e00cb12），复核人 王祎豪（GitHub Review Approve '
           '2026-12-23，commit e00cb12，PR #6；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-005',
  'group': '会话与流式问答',
  'method': 'GET',
  'path': '/chat/sessions',
  'purpose': '本人会话分页/搜索；置顶优先、更新时间倒序',
  'requirements': 'FR-U08',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'REPEATABLE READ 只读快照分页/标题与正文 ILIKE 搜索（转义反斜杠、百分号、下划线），置顶优先排序与 query 白名单，证据 '
           'tests/test_chat_sessions_postgres.py PG-09/PG-10；分支 feat/chat-sessions-crud 已挂载真实实现；实测：无库用户端 334 '
           'passed/28 skipped，独立 PG16 容器迁移至 0006_feedbacks_quality 并以 campusqa_app 运行 '
           'CAMPUSQA_REQUIRE_DB_TESTS=1 全量 362 passed/0 skipped；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #19，merge '
           'commit 9cdc765，2026-12-24，分支 head f596ba9），复核人 曾谞炫（GitHub Review Approve 2026-12-24，commit '
           'f596ba9，PR #19，另含契约对齐修复 PR #23（merge commit 4a4f9e8，曾谞炫 Approve on f942f5d）；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-006',
  'group': '会话与流式问答',
  'method': 'POST',
  'path': '/chat/sessions',
  'purpose': '新建会话；未传标题暂用“新会话”，首问落库时默认标题自动改为脱敏前20字',
  'requirements': 'FR-U01',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '手动标题（1～80字）不被自动改名覆盖；默认标题规则见 04 会话节与基线 B.2；operation_keys 同事务预留+result_ref 存会话 ID+同事务标 done（不写 '
           'audit_logs），支持空体/默认新会话/201 回放/409 异体冲突/5 路并发只建 1 行，证据 PG-02～PG-04；分支 feat/chat-sessions-crud '
           '已挂载真实实现；实测：无库用户端 334 passed/28 skipped，独立 PG16 容器迁移至 0006_feedbacks_quality 并以 campusqa_app 运行 '
           'CAMPUSQA_REQUIRE_DB_TESTS=1 全量 362 passed/0 skipped；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #19，merge '
           'commit 9cdc765，2026-12-24，分支 head f596ba9），复核人 曾谞炫（GitHub Review Approve 2026-12-24，commit '
           'f596ba9，PR #19，另含契约对齐修复 PR #23（merge commit 4a4f9e8，曾谞炫 Approve on f942f5d）；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-007',
  'group': '会话与流式问答',
  'method': 'PATCH',
  'path': '/chat/sessions/{id}',
  'purpose': '重命名或置顶本人会话',
  'requirements': 'FR-U08',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'If-Match（裸数字或引号）先 FOR UPDATE 锁会话行再校验 revision，只改 title/is_pinned 并由触发器刷新 updated_at，证据 '
           'PG-06/PG-07；分支 feat/chat-sessions-crud 已挂载真实实现；实测：无库用户端 334 passed/28 skipped，独立 PG16 容器迁移至 '
           '0006_feedbacks_quality 并以 campusqa_app 运行 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 362 passed/0 skipped；解除 '
           'TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #19，merge commit 9cdc765，2026-12-24，分支 head f596ba9），复核人 '
           '曾谞炫（GitHub Review Approve 2026-12-24，commit f596ba9，PR #19，另含契约对齐修复 PR #23（merge commit '
           '4a4f9e8，曾谞炫 Approve on f942f5d）；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-008',
  'group': '会话与流式问答',
  'method': 'DELETE',
  'path': '/chat/sessions/{id}',
  'purpose': '软删本人会话；生成中返回 409 SESSION_BUSY',
  'requirements': 'FR-U08',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'If-Match 乐观锁+锁内 streaming 忙碌检查 409 SESSION_BUSY+软删写 is_deleted/deleted_at 返回 204，重复删 404，证据 '
           'PG-05/PG-08；分支 feat/chat-sessions-crud 已挂载真实实现；实测：无库用户端 334 passed/28 skipped，独立 PG16 容器迁移至 '
           '0006_feedbacks_quality 并以 campusqa_app 运行 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 362 passed/0 skipped；解除 '
           'TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #19，merge commit 9cdc765，2026-12-24，分支 head f596ba9），复核人 '
           '曾谞炫（GitHub Review Approve 2026-12-24，commit f596ba9，PR #19，另含契约对齐修复 PR #23（merge commit '
           '4a4f9e8，曾谞炫 Approve on f942f5d）；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-009',
  'group': '会话与流式问答',
  'method': 'GET',
  'path': '/chat/sessions/{id}/messages',
  'purpose': '按时间升序取消息；可按 clientRequestId 精确查一轮',
  'requirements': 'FR-U01 / FR-U08',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'seq_no 升序分页与 clientRequestId 整轮查询（助手行回填提问键）、引用批量一次 SQL 且 citationId 取引用 id、section 回退、清理后 '
           'chunkId=null/excerpt 保留，证据 PG-11/PG-12；分支 feat/chat-sessions-crud 已挂载真实实现；实测：无库用户端 334 passed/28 '
           'skipped，独立 PG16 容器迁移至 0006_feedbacks_quality 并以 campusqa_app 运行 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 '
           '362 passed/0 skipped；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR #19，merge commit 9cdc765，2026-12-24，分支 '
           'head f596ba9），复核人 曾谞炫（GitHub Review Approve 2026-12-24，commit f596ba9，PR #19，另含契约对齐修复 PR '
           '#23（merge commit 4a4f9e8，曾谞炫 Approve on f942f5d）；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 '
           '2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-010',
  'group': '会话与流式问答',
  'method': 'POST',
  'path': '/chat/sessions/{id}/messages',
  'purpose': '提交问题并建立 SSE；同会话仅一轮生成中',
  'requirements': 'FR-U01 / FR-U02 / FR-U14',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': 'fetch POST SSE；仅连接失败/429/503有限重试；流中依据失效按5.6停止；重排无佐证故障记技术error（D-12）；分支 feat/chat-sse-ask 已挂载真实 '
           'SSE 实现（CSV 仍 TODO，待合并与复核签署）：两段短事务会话锁受理（先 404/查重/忙碌后模型准入预检再复查插两行）+ clientRequestId 部分唯一去重（同键同体 '
           '409 DUPLICATE_REQUEST 带 details.messageId、异体 409 IDEMPOTENCY_CONFLICT、新键 busy 409 '
           'SESSION_BUSY）；SSE 仅发已校验整句 token（方向/无据数字拦截与 rank 重编号），终态条件 UPDATE 与引用同事务提交 COMMIT 后再发 '
           'citation/done；取消/断流走 shield 清理置 cancelled 直接关流不发 done/error（D-15）；D-12 重排无独立佐证记技术 error '
           'UNAVAILABLE；A07 表未建前 to_regclass 回退默认七键，嵌入默认 local-hash-v1 如实入 trace（未接真实 '
           'BGE-M3/reranker）；实测：无库用户端 367 passed/44 skipped（新增纯单测 33 项），独立 PG16 容器迁移至 0006_feedbacks_quality '
           '以 campusqa_app 运行 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 411 passed/0 skipped（新增真实 PG 集成测试 16 项）；G3-A '
           '真实检索主链切片 feat/g3a-real-rag-cutover 已挂载共享端口工厂与按 DB embedding_space_state.active_model_id '
           '选编码器的查询协议（同事务 MVCC 复核指针、指针漂移按单路降级、HNSW ef_search 不足扩大重查、单路降级佐证过滤），重排原始 logit 与阈值通过布尔入 trace 并经 '
           'API-052 可选白名单输出，含迁移 0013 影子向量与切量批次；待独立全量测试、真实远端 ONNX 联调与复核签署，按基线 8.4 实现状态保持 TODO，设计见 '
           'docs/G3-A-真实检索主链切换与向量空间迁移详细设计.md；独立测试复核：GitHub CI 五项于 74045ec 全绿（docs/test-offline/test-pg(0 '
           'skipped)/frontend/scripts），真实远端 BGE-M3/reranker 隔离库联调通过（影子重算+公开标题探针 docRecallAt5=1.0、原子 switch 至 '
           'BAAI/bge-m3、API-010 SSE embeddingModelId=BAAI/bge-m3 且 vectorCount=3、原始 logit 单次 sigmoid '
           '核验通过、API-052 白名单新字段正常、D-12 重排故障 error/UNAVAILABLE 且零新增缺口、rollback 恢复 local-hash-v1；API-010 '
           '待合入主干与 8.4 签署解除 TODO）；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现已合入主干 PR #64 merge 26e2d7b 及 PR #65 '
           '合并树，并在生产应用机 26e2d7b/e5c8f69 受控部署验证），复核人 曾谞炫（delivery-plan G3-A 台账复核人；本收口 PR（分支 '
           'docs/api-010-signoff）GitHub Review Approve 确认后生效；梁展榕已在 PR #64 Review Approve on a046e04 '
           '完成代码复核与空白库全量 0 skipped 实测）；证据：云端 CI 5 项全绿（含 test-pg 严格 0 skipped）、真实远端 BGE/reranker 联调 '
           'docRecallAt5=1.0 与原始 logit 单次 sigmoid 误差 0.0 及 D-12 故障 error/UNAVAILABLE 零新增缺口；生产最新 main e5c8f69 '
           '真实全链冒烟 API-010 SSE HTTP 200 done/answered、真实外部 LLM deepseek-flash llmCalled=true、BGE '
           'embeddingModelId=BAAI/bge-m3 vectorCount=7、rerankModelId=BAAI/bge-reranker-v2-m3 '
           'scoreSource=rerank_sigmoid、落库引用 2 条，临时冒烟会话/消息/令牌已清理且冒烟用户已物理删除零残留；D-28 契约备注（D3 后端已落地，前端展示归 '
           'PR-D4；本备注不改实现状态）：CitationOut 新增可选只读 docKind（policy/guide/reference，存量 message_citations.doc_kind '
           '为 NULL 时回退 policy）与 issuer（可空 string，默认 null）；SSE citation 事件与历史消息查询共用同一序列化；RAG 向量与全文双路已过滤排除 '
           'doc_kind=form 表单模板'},
 {'id': 'API-011',
  'group': '会话与流式问答',
  'method': 'POST',
  'path': '/chat/sessions/{id}/cancel',
  'purpose': '用 clientRequestId 取消当前轮，不覆盖已成功终态',
  'requirements': 'FR-U02',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '取消置cancelled（error_code=NULL），关闭SSE不再发done（D-15）；分支 feat/chat-cancel-recovery '
           '已挂载真实取消实现：两段短事务+会话行锁归属校验，本进程 ActiveTurnRegistry 信号优先+1.5s 有界等待让流侧自写已验证片段，跨进程/超时走非破坏式 CAS '
           '兜底（content/latency CASE 保留、first_token_ms COALESCE、trace 字段合并保留旧字段，不持 DB 连接等待）；已终态幂等返回真实 '
           'done/error/cancelled 不改写不发信号，响应 status 类型排除 streaming；取消不调用模型 provider/健康门，未登录 401、越权/软删/不存在键 '
           '404；前端新增 api/chatRecovery.ts 纯函数有界可中止轮询与权威快照字段合并（取消/断流强制 citations=[] 与清 '
           'outcome/errorCode、DUPLICATE_REQUEST 查原轮），ChatView.vue 接入取消收敛/提前 EOF/传输异常恢复与手动刷新状态按钮，绝不自动重发模型 '
           'POST；测试文件 tests/test_chat_cancel_contract.py（纯单测）、tests/test_chat_cancel_postgres.py（真实 PG）与前端 '
           'chatRecovery.spec.ts、ChatView.spec.ts；另修复 test_chat_ask_postgres 主题字典清理与主干 '
           'FavoritesAndButton.spec 的 3 处 oxlint 告警；合并主干前旧记录（提交 73bc6f9，仅作历史对照）：用户端无库全量 416 passed/61 '
           'skipped、独立 PG16 全量 477 passed/0 skipped/0 failed、管理端无库 74 passed/29 skipped/0 failed、前端 Vitest '
           '17 files/113 passed；旧记录（提交 9f376cf，仅作历史参考）：用户端无库 441 passed, 64 skipped, 0 failed、真库严格 505 '
           'passed, 0 skipped, 0 failed（当时迁移 0007_favorites）、管理端无库 74 passed, 29 skipped, 0 failed、前端 Vitest '
           '19 files / 128 tests passed；本轮最新实测：本轮实测（提交 c7ff724，2026-12-24）：用户端无库 472 passed, 68 skipped, 0 '
           'failed（68 条均为缺 A08_USER 测试库 DSN 的预期跳过）；独立 PG16 容器 campusqa-cancel-verify（端口 55497，库 '
           'test_cancel_chat，实测 alembic_version=0008_knowledge_gaps，运行角色 campusqa_app，实测 '
           'current_user=campusqa_app）下 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 540 passed, 0 skipped, 0 failed（含 '
           'API-011 14 项纯单测与 14 项真 PG 测试，以及主干 API-028、资料纠错等新增测试）；用户端与管理端 Ruff 0 错误，管理端 ctr-client 无库 74 '
           'passed, 34 skipped, 0 failed；前端 Node v24.22.3 Vitest 21 files / 140 tests passed（guards.spec.ts '
           '全量并行 189ms），vue-tsc、oxlint、eslint、vite build 四项门禁全部通过。；解除 TODO 签署（基线 8.4）：负责人 王祎豪（实现合入 PR '
           '#30，merge commit fec5dc4，2026-12-24，分支 head 1e4657a），复核人 梁展榕（GitHub Review Approve '
           '2026-12-24，commit 1e4657a，PR #30；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-012',
  'group': '推荐、反馈与收藏',
  'method': 'GET',
  'path': '/questions/hot',
  'purpose': '近 7 天审核标准问 Top10，不返回用户原话',
  'requirements': 'FR-U05',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'G3-B 本分支挂载真实 PostgreSQL 读仓储（questions/repository.py）：统计近 7 天未软删会话中用户提问且对应助手回复 done/outcome 为 '
           'answered/partial 的 standard_question_id 次数，按次数降序、sort_order/id 升序取 Top10；不足由 enabled 且主题 enabled '
           '的标准问以 source=preset 补足，有匹配为 hot；仅回 id/question/topicId/source，不返回用户原话；不接受任何 query 参数（未知/重复 '
           '422），未登录 401，未配置或连接失败 503；后续 G3 阶段门禁验收另按任务表推进；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（实现合入 PR #28，merge '
           'commit 28b5ec7，2026-12-24，分支 head e773e3b），复核人 梁展榕（GitHub Review Approve 2026-12-24，commit '
           'e773e3b，PR #28；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 '
           'skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-013',
  'group': '推荐、反馈与收藏',
  'method': 'GET',
  'path': '/questions/recommended',
  'purpose': '按主题/本人历史推荐；冷启动退回热榜或预置题库',
  'requirements': 'FR-U05',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'G3-B 本分支挂载真实 PostgreSQL 读仓储：topicId 可选（十进制 bigint 字符串）；显式 topicId 仅返回该启用主题的 enabled '
           '标准问，source=topic；未传时按本人未软删会话的历史提问主题频次/最近时间取候选（source=topic），不足按 hot 顺序去重补入 hot/preset 至最多 10 '
           '条；冷启动退回 hot/preset，不返回用户原话；未知/重复 query 与非法 topicId 422，未登录 401，未配置或连接失败 503；后续 G3 '
           '阶段门禁验收另按任务表推进；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（实现合入 PR #28，merge commit 28b5ec7，2026-12-24，分支 head '
           'e773e3b），复核人 梁展榕（GitHub Review Approve 2026-12-24，commit e773e3b，PR #28；台账经本收口 PR #35 核对），合并树隔离 '
           'PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 '
           'skipped）'},
 {'id': 'API-014',
  'group': '推荐、反馈与收藏',
  'method': 'POST',
  'path': '/messages/{id}/feedback',
  'purpose': '赞、踩或撤票；仅本人已完成助手消息，同票幂等',
  'requirements': 'FR-U06',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '梁展榕',
  'status': '已实现',
  'notes': 'type取up/down/null；撤票删投票行；仅本人status=done助手消息可投，否则409 MESSAGE_NOT_READY；已随 PR #12 合入主干（合并提交 '
           '23f5946）API：POST /messages/{id}/feedback，up/down/null 同票幂等/改票单行/撤票删行，仅本人未删会话 done 助手，409 '
           'MESSAGE_NOT_READY，422 校验；真实库测试2项，仍 TODO 待复核签字；feat/g4c-auto-gap-events（基于 main '
           'fec5dc4，待复核合入）补强：真实投票从非down改为down且发生变化时，自动以脱敏提问摘要归并 knowledge_gaps 并写 '
           'gap_occurrences(reason=down) 与 gap.create/contribute '
           '审计（detail.source=auto）；up/撤票/同票重放不新增，历史发生事实只追加；自动旁路异常不阻断点踩主事务；CSV仍TODO待复核签字。覆盖：up/down/null '
           '同票幂等、改票单行、撤票删行、非本人/非 done 409/404、If-Match/UUID 幂等与点踩自动归集 knowledge_gaps 旁路审计。解除 TODO 复核签署（基线 '
           '8.4，2026-12-28）：① 负责人梁展榕代码已合入主干（PR #12 merge 23f5946，PR #33 点踩自动归集缺口增量 merge 35130c6）；② '
           '复核人王祎豪在最新主干基点 5989195 用一次性隔离 PG16 沙箱（PostgreSQL 16.14、迁移至当前单 head、运行角色 '
           'campusqa_app、CAMPUSQA_REQUIRE_DB_TESTS=1）实跑：管理端 tests/test_qa_records_api.py 7 passed/0 '
           'skipped、用户端 tests/test_feedback_api.py + test_run_idempotent_postgres.py 8 passed/0 skipped；③ '
           '历史签署：王祎豪在 PR #12 head 1b2e8a95 曾 Review Approve（后因主干推进被 GitHub 标 DISMISSED），PR #33 head 44f774e0 '
           '已 Review Approve。本次复核人王祎豪于 2026-12-28 补签同意解除 TODO（负责人交付见上述合并 PR，本收口 PR 同步请负责人核对确认）。'},
 {'id': 'API-015',
  'group': '推荐、反馈与收藏',
  'method': 'POST',
  'path': '/messages/{id}/correction',
  'purpose': '提交纠错或补充依据，进入管理员审核',
  'requirements': 'FR-U07',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '提交纠错或补充依据，进入管理员审核；已由 PR #27 挂载真实 PostgreSQL 实现并通过隔离真库测试（merge commit 817ab1b）；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（实现合入 PR #27，merge commit 817ab1b，2026-12-24，分支 head 5ee2252），复核人 曾谞炫（GitHub Review '
           'Approve 2026-12-24，commit 5ee2252，PR #27；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 '
           '实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-016',
  'group': '推荐、反馈与收藏',
  'method': 'GET',
  'path': '/favorites',
  'purpose': '分页查看本人收藏，返回目标是否仍可用',
  'requirements': 'FR-U09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'G3-D 已在 PR #20 挂载真实代码（favorites/router.py GET，D-26）：targetType/page/pageSize 参数校验与实时重鉴权；最小 5 '
           '字段外补 createdAt/invalidatedAt/sessionId/summary（互斥与失效清空规则已经曾谞炫复核确认），响应 Cache-Control: no-store；真 '
           'PG16 CAMPUSQA_REQUIRE_DB_TESTS=1 全量 0 skip 通过，正式接口验收归 P1/G4；解除 TODO 签署（基线 8.4）：负责人 廖沅恒（实现合入 PR '
           '#20，merge commit 1c1416c，2026-12-24，分支 head 8d8f89e），复核人 王祎豪（GitHub Review Approve '
           '2026-12-24，commit 8d8f89e，PR #20；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 '
           '747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-017',
  'group': '推荐、反馈与收藏',
  'method': 'POST',
  'path': '/favorites',
  'purpose': '收藏问答或文档；已收藏返回原项 200',
  'requirements': 'FR-U09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'G3-D 已在 PR #20 挂载真实代码（favorites/router.py POST，D-26）：body {targetType,targetId}，须单个 UUID '
           'Idempotency-Key；单事务原子幂等（预留键+favorites 写入+favorite.add 审计+极简回执同一事务提交，回执 detail 仅存 '
           '{statusCode,favoriteId}，不含正文摘要），首次 201、重复同目标 200 '
           '不取消；同键重放按当前归属与可见性实时组装原状态码与最新响应（失效目标回放为失效占位、原收藏已取消回放 404 NOT_FOUND，不新增收藏或审计）；message 非 done '
           '或本人已删会话 409 MESSAGE_NOT_READY，越权/草稿/停用文档 404 NOT_FOUND；补 4 响应字段（D-26），Cache-Control: '
           'no-store，正式验收归 P1/G4；解除 TODO 签署（基线 8.4）：负责人 廖沅恒（实现合入 PR #20，merge commit 1c1416c，2026-12-24，分支 '
           'head 8d8f89e），复核人 王祎豪（GitHub Review Approve 2026-12-24，commit 8d8f89e，PR #20；台账经本收口 PR #35 '
           '核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 '
           'skipped（均 0 skipped）'},
 {'id': 'API-018',
  'group': '推荐、反馈与收藏',
  'method': 'DELETE',
  'path': '/favorites/{id}',
  'purpose': '解除本人收藏关系，不删除原问答或文档',
  'requirements': 'FR-U09',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'G3-D 已在 PR #20 挂载真实代码（favorites/router.py DELETE，D-26）：204 空响应，仅物理删除本人 favorites '
           '关系行（不删原问答/文档），他人或不存在 404 NOT_FOUND；campusqa_app 对 favorites 具 DELETE 与列级 '
           'UPDATE(invalidated_at)、无 TRUNCATE（D-26）；响应 Cache-Control: no-store，正式验收归 P1/G4；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（实现合入 PR #20，merge commit 1c1416c，2026-12-24，分支 head 8d8f89e），复核人 王祎豪（GitHub Review '
           'Approve 2026-12-24，commit 8d8f89e，PR #20；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 '
           '实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-019',
  'group': '个人中心与通知',
  'method': 'GET',
  'path': '/profile',
  'purpose': '读取本人昵称、头像、咨询身份、通知偏好',
  'requirements': 'FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '读取本人昵称、头像、咨询身份、通知偏好；已由 PR #27 挂载真实 PostgreSQL 实现并通过隔离真库测试（merge commit 817ab1b）；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（实现合入 PR #27，merge commit 817ab1b，2026-12-24，分支 head 5ee2252），复核人 曾谞炫（GitHub Review '
           'Approve 2026-12-24，commit 5ee2252，PR #27；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 '
           '实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-020',
  'group': '个人中心与通知',
  'method': 'PATCH',
  'path': '/profile',
  'purpose': '修改昵称/咨询身份/通知开关；不能改账号或角色',
  'requirements': 'FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '修改昵称/咨询身份/通知开关；不能改账号或角色；已由 PR #27 挂载真实 PostgreSQL 实现并通过隔离真库测试（merge commit 817ab1b）；解除 TODO '
           '签署（基线 8.4）：负责人 廖沅恒（实现合入 PR #27，merge commit 817ab1b，2026-12-24，分支 head 5ee2252），复核人 曾谞炫（GitHub '
           'Review Approve 2026-12-24，commit 5ee2252，PR #27；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 '
           '2026-12-25 实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-021',
  'group': '个人中心与通知',
  'method': 'POST',
  'path': '/profile/avatar',
  'purpose': 'multipart 上传 JPG/PNG/WebP 头像，≤2 MB',
  'requirements': 'FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '已合并主干（PR #39，合并提交 45bb85b）：multipart JPG/PNG/WebP 头像上传（≤2MB）、换扩展名清理旧文件、24h 幂等回放与防串图鉴权媒体读取；证据 '
           'tests/test_profile_avatar_api.py、tests/test_profile_avatar_postgres.py；解除 TODO 签署（基线 8.4）：负责人 '
           '廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 2026-12-28 在 Issue #91 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 （签署正文创建/更新于 '
           '2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人独立复跑离线相关测试 198 '
           'passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 head、campusqa_app 运行角色，测后已 DROP 且核验残留 '
           '0）22 passed/0 skipped/0 failed（RC=0）、前端 ProfileView/KbView/DocumentDetailApi028 共 3 files 33 '
           'passed；另核对已合入主干 #72/#74 严格全量回归 1349 passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR '
           '另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-022',
  'group': '个人中心与通知',
  'method': 'GET',
  'path': '/profile/corrections',
  'purpose': '分页查看本人纠错/补充及处理结果',
  'requirements': 'FR-U07 / FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '分页查看本人纠错/补充及处理结果；已由 PR #27 挂载真实 PostgreSQL 实现并通过隔离真库测试（merge commit 817ab1b）；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（实现合入 PR #27，merge commit 817ab1b，2026-12-24，分支 head 5ee2252），复核人 曾谞炫（GitHub Review '
           'Approve 2026-12-24，commit 5ee2252，PR #27；台账经本收口 PR #35 核对），合并树隔离 PG16 真库回归参考：复核人梁展榕 2026-12-25 '
           '实测用户端基线 747 passed/0 skipped、#43 后管理端全量 267 passed/0 skipped（均 0 skipped）'},
 {'id': 'API-023',
  'group': '个人中心与通知',
  'method': 'GET',
  'path': '/notifications',
  'purpose': '站内纠错处理通知；支持未读筛选',
  'requirements': 'FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'G4-D 通知消费端已合并主干（PR #31，合并提交 5420993）：0010_notifications 迁移建表与 campusqa_app '
           '列级权限（SELECT、UPDATE(read_at)、限定列 INSERT，无 DELETE/TRUNCATE，(user_id,event_key) 唯一）；unreadOnly '
           '严格布尔、page/pageSize 分页按 created_at DESC/id DESC、仅本人可见、未知/重复查询参数 422、Cache-Control '
           'no-store；ProfileView 改按 summary/readAt/correctionId 渲染并支持仅看未读；触发源 API-056 与本切片解耦且已另行交付；详见 '
           'docs/G4-D-站内通知消费端实施记录.md；解除 TODO 签署（基线 8.4）：负责人 廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 '
           '2026-12-28 在 Issue #91 出具正式 8.4 复核签署 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 '
           '（签署正文创建/更新于 2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 '
           'origin/main=025d279，复核人独立复跑离线相关测试 198 passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 '
           'head、campusqa_app 运行角色，测后已 DROP 且核验残留 0）22 passed/0 skipped/0 failed（RC=0）、前端 '
           'ProfileView/KbView/DocumentDetailApi028 共 3 files 33 passed；另核对已合入主干 #72/#74 严格全量回归 1349 '
           'passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-024',
  'group': '个人中心与通知',
  'method': 'PATCH',
  'path': '/notifications/{id}',
  'purpose': '标记本人通知已读并保留首次已读时间',
  'requirements': 'FR-U10',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'G4-D 通知消费端已合并主干（PR #31，合并提交 5420993）：严格只收 {"read": true}（read=false/1/字符串或多余字段均 '
           '422）；notifications 无 revision 列且依 G1-D ISO-17 不要求 If-Match 或 Idempotency-Key，SQL '
           'COALESCE(read_at,...) 保留首次 readAt（ISO-17）；非本人/不存在/非法 ID 统一 '
           '404（AC-U10-08/ISO-13），notifyEnabled=false 不影响查询与已读；前端点击在本人纠错区定位不跳管理端（AC-U10-09）；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 2026-12-28 在 Issue #91 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 （签署正文创建/更新于 '
           '2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人独立复跑离线相关测试 198 '
           'passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 head、campusqa_app 运行角色，测后已 DROP 且核验残留 '
           '0）22 passed/0 skipped/0 failed（RC=0）、前端 ProfileView/KbView/DocumentDetailApi028 共 3 files 33 '
           'passed；另核对已合入主干 #72/#74 严格全量回归 1349 passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR '
           '另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-025',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/departments',
  'purpose': '部门选项（id、name、sortOrder）',
  'requirements': 'FR-U11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '按FR-U11定P1（D-11）；G2-D仅做查询服务准备，正式接口验收归G4；裸数组，仅启用项按 sortOrder、id 升序；不接受任何查询参数，未知/重复参数 422；PR '
           '#7；G2-C 已接真实 PostgreSQL 仓储，仅数据库未配置或连接失败返回 503；证据 '
           'tests/test_kb_navigation.py、tests/test_knowledge_repository_postgres.py；解除 TODO 签署（基线 8.4）：负责人 '
           '廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 2026-12-28 在 Issue #91 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 （签署正文创建/更新于 '
           '2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人独立复跑离线相关测试 198 '
           'passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 head、campusqa_app 运行角色，测后已 DROP 且核验残留 '
           '0）22 passed/0 skipped/0 failed（RC=0）、前端 ProfileView/KbView/DocumentDetailApi028 共 3 files 33 '
           'passed；另核对已合入主干 #72/#74 严格全量回归 1349 passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR '
           '另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-026',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/topics',
  'purpose': '主题选项；首页读取，不硬编码编号',
  'requirements': 'FR-U04',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': 'PR #16（feat/g3b-recommendations-faq-p0）已挂载真实 PostgreSQL '
           '仓储（PostgresKnowledgeRepository.list_topics，仅 enabled=true 按 sort_order 与 id 升序，裸数组字段 '
           'id/name/sortOrder 且 id 为十进制字符串）；鉴权后可用，未配置数据库或连接失败 503，未知/重复查询参数 422；证据 '
           'tests/test_kb_navigation.py、tests/test_knowledge_repository_postgres.py；解除 TODO 签署（基线 8.4）：负责人 '
           '曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #92 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/92#issuecomment-8140252505 ，逐项明确“同意解除 '
           'TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 '
           'test_kb_document_preview.py、test_kb_search.py、test_kb_navigation.py、test_knowledge_repository_postgres.py '
           '共 135 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-027',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/documents',
  'purpose': '按部门/主题分页浏览当前可见文档（按发布指针 current_version）',
  'requirements': 'FR-U11',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': 'P1/G4 正式验收（D-11）；G2-D 可提前实现查询服务但不计入 G2 的 15 项接口验收；deptId/topicId 交集；未知/重复参数 422；按可见性规则读取当前发布且 '
           'ready、有块、有效期覆盖的文档（不读 documents.status）；PR #7；G2-C 已接真实 PostgreSQL 仓储，仅未配置或连接失败返回 503；证据 '
           'tests/test_kb_navigation.py、tests/test_knowledge_repository_postgres.py；解除 TODO 签署（基线 8.4）：负责人 '
           '廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 2026-12-28 在 Issue #91 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 （签署正文创建/更新于 '
           '2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人独立复跑离线相关测试 198 '
           'passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 head、campusqa_app 运行角色，测后已 DROP 且核验残留 '
           '0）22 passed/0 skipped/0 failed（RC=0）、前端 ProfileView/KbView/DocumentDetailApi028 共 3 files 33 '
           'passed；另核对已合入主干 #72/#74 严格全量回归 1349 passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR '
           '另请复核人 Review Approve 核对转写后合并；D-28 契约备注（D3 后端字段已落地，前端展示归 PR-D4，不改动既有实现状态与签署）：列表项新增可选只读 '
           'issuer（string 或 null）与 '
           'docKind（policy/guide/reference/form）；查询参数不变（deptId/topicId/page/pageSize），deptId 支持开放字典新增部门 '
           'ID；form 在知识库列表正常可见并标表单模板'},
 {'id': 'API-028',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/documents/{id}',
  'purpose': '文档摘要、policy、版本、可预览性与章节',
  'requirements': 'FR-U11 / FR-U13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '廖沅恒',
  'status': '已实现',
  'notes': '已合并主干（PR #26，合并提交 61f07aa）：文档详情摘要、policy、版本、可预览性与章节元数据读取，按可见性规则对不可见或停用后旧地址返回 404；证据 '
           'tests/test_kb_document_detail.py、tests/test_kb_document_detail_postgres.py；解除 TODO 签署（基线 '
           '8.4）：负责人 廖沅恒（incc-11），复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 2026-12-28 在 Issue #91 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/91 （签署正文创建/更新于 '
           '2026-12-28T05:16:19Z，无后续更正评论），逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人独立复跑离线相关测试 198 '
           'passed/0 failed、全新隔离 PG16 库 campusqa_g4d_sign_test（迁移至单 head、campusqa_app 运行角色，测后已 DROP 且核验残留 '
           '0）22 passed/0 skipped/0 failed（RC=0）、前端 ProfileView/KbView/DocumentDetailApi028 共 3 files 33 '
           'passed；另核对已合入主干 #72/#74 严格全量回归 1349 passed/0 skipped/0 failed 与前端 234 passed 覆盖相关 FR 边界；本收口 PR '
           '另请复核人 Review Approve 核对转写后合并；D-28 契约备注（D3 后端字段已落地，前端展示归 PR-D4）：详情新增 issuer 与 '
           'docKind（取当前发布版本快照值）；其余查询参数与可见性口径不变'},
 {'id': 'API-029',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/documents/{id}/preview',
  'purpose': '鉴权流式返回 application/pdf；支持单段 Range',
  'requirements': 'FR-U13',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '已挂载真实路由并合入主干（PR #36）：鉴权读取当前可见线上版本的 PDF 预览流；优先 preview_path，原生 PDF 缺预览件时回退 storage_path，DOCX/PPTX '
           '无预览 PDF 返回 409 PREVIEW_UNAVAILABLE；支持单段 bytes Range（206/416 + Content-Range）与 versionNo 版本校验（409 '
           'VERSION_CHANGED）；受控文件卷解析并拒绝绝对路径/盘符/UNC/../NUL/越界符号链接，流式分块读取且不泄露路径；Cache-Control private no-store '
           '与 nosniff；无文件卷或不可访问 503；不可见/未就绪统一 '
           '404。证据：Backend/user-client/tests/test_kb_document_preview.py、Frontend/src/api/__tests__/preview.spec.ts、Frontend/src/components/__tests__/PdfPreview.spec.ts、Frontend/src/views/__tests__/DocumentReaderPdf.spec.ts '
           '与 docs/API-029-PDF预览实施记录.md；合并 #31 后离线用户端 585 passed/74 skipped、管理端 159 passed/34 skipped、前端 26 '
           'files/164 passed；隔离 PG 未在本机复跑（DGLZR 早期对合并前 head 103d60c 复核 628 passed/0 skipped，本次基点 025d279 '
           '复审见下）；解除 TODO 签署（基线 8.4）：负责人 曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #92 '
           '出具正式 8.4 复核签署 https://github.com/WYH0916-DEL/CampusQA-RAG/issues/92#issuecomment-8140252505 '
           '，逐项明确“同意解除 TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 '
           'test_kb_document_preview.py、test_kb_search.py、test_kb_navigation.py、test_knowledge_repository_postgres.py '
           '共 135 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-030',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/chunks/{id}',
  'purpose': '取可用原文；带 citationId 时校验归属并降级快照',
  'requirements': 'FR-U03',
  'priority': 'P0',
  'stage': 'G3',
  'owner': '王祎豪',
  'status': '已实现',
  'notes': '分支 feat/kb-chunk-detail 已挂载真实 PostgreSQL 实现（已合并最新主干含 #33/#31/#34/#36，CSV 暂保持 TODO 待按 8.4 '
           '复核签署）：默认返回当前线上可用块原文 content（publish_status=published、current_version=version_no、ready、未软删、有效期按 '
           'Asia/Shanghai 当天含首尾，不读 documents.status 候选任务态），snapshot=false 且附线上版本 policy；带 citationId '
           '时校验本人未软删会话归属、assistant done 且 outcome 为 answered/partial、原块与路径块 ID 匹配（FK 置空后防跨文档错配）及 365 天保留期 '
           'SQL 硬过滤，失效/停用/版本更新/软删/物理清理时降级返回引用快照 '
           'excerpt（snapshot=true、stale=true、staleReason、policy=null、保留历史 versionNo 不改跳新版）；无合法引用或越权/错配统一 404 '
           'NOT_FOUND，未知/重复查询参数或非法 ID 422，无库/连接异常 503 UNAVAILABLE；响应 Cache-Control: no-store，不写 '
           'audit_logs，零新增迁移；证据 tests/test_kb_chunk_detail.py、test_kb_chunk_detail_postgres.py 与前端 '
           'ChunkDetailApi030.spec.ts；本合并树隔离 PG16 实测：用户端 724 passed/0 skipped/0 '
           'failed（CAMPUSQA_REQUIRE_DB_TESTS=1）；解除 TODO 签署（基线 8.4）：负责人 王祎豪，复核人 曾谞炫（AEngr-Koria，与负责人不同人）于 '
           '2026-12-28 在 Issue #84 出具正式签署评论 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/84#issuecomment-8138202906 ，同意 API-030 解除 '
           'TODO（状态改已实现）；复核基点 origin/main=0d856c5，复核人独立复跑 test_kb_chunk_detail.py 55 passed/0 skipped 及隔离 '
           'PG16 campusqa_review030_test 下 test_kb_chunk_detail_postgres.py 10 passed/0 skipped（合计 65 '
           'passed，测试库已删零残留），PR #85 五项 CI 全 success；本收口 PR 另请复核人 Review Approve 核对转写后合并'},
 {'id': 'API-031',
  'group': '知识库只读',
  'method': 'GET',
  'path': '/kb/search',
  'purpose': '全文检索；q≥2 字，可叠加部门/主题，返回高亮片段',
  'requirements': 'FR-U12',
  'priority': 'P1',
  'stage': 'G4',
  'owner': '曾谞炫',
  'status': '已实现',
  'notes': '已挂载真实实现并合入主干：鉴权全文检索当前可见已发布有效文档知识块；q 清洗后 2～100 字，可叠加 deptId/topicId/page/pageSize；复用中文二元切分 '
           'search_vector 与 ts_rank_cd 相关度排序并按 chunkId 稳定排序；仅查当前发布版本未软删块并按今日过滤有效期；结果总数上限 20、pageSize 1～20；返回 '
           'documentId/title/chunkId/section/pageStart/pageEnd/snippet/highlights（片段内码点左闭右开区间且纯文本不返回 '
           'HTML）；未登录 401、非法参数 422、存储不可用 503。证据 tests/test_kb_search.py；离线用户端 608 passed/74 skipped；隔离 PG '
           '未在本机复跑；前端交互分支 feat/g4b-kb-search-ui 实现 KbView 全文检索表单/结果/码点安全高亮/筛选分页/迟到响应防护/空态与去智能咨询（证据 '
           'KbViewSearch.spec.ts 与 highlight.spec.ts；前端全量 29 files/172 passed，已合入主干）；解除 TODO 签署（基线 8.4）：负责人 '
           '曾谞炫（AEngr-Koria），复核人 梁展榕（DGLZR，与负责人不同人）于 2026-12-28 在 Issue #92 出具正式 8.4 复核签署 '
           'https://github.com/WYH0916-DEL/CampusQA-RAG/issues/92#issuecomment-8140252505 ，逐项明确“同意解除 '
           'TODO（→已实现）”；复核基点 origin/main=025d279，复核人在全新隔离 PG16（迁移至 0014_faqs 单 head、campusqa_app '
           '运行角色、CAMPUSQA_REQUIRE_DB_TESTS=1）独立复跑 '
           'test_kb_document_preview.py、test_kb_search.py、test_kb_navigation.py、test_knowledge_repository_postgres.py '
           '共 135 passed/0 skipped/0 failed/0 error；本收口 PR 另请复核人 Review Approve 核对转写后合并；D-28 契约备注（D3 '
           '后端字段已落地，前端提示归 PR-D4）：命中项新增只读 docKind（policy/guide/reference/form，form 命中时前端提示表单模板）；全文搜索 SQL 不排除 '
           'form，仅排除非当前发布/不可见/过期不可见文档'})
