import type { ExperimentSummary } from '@/api/experiments'

/**
 * 仅供管理端页面开发预览的示例数据。
 * 仅在预览构建开关打开时加载；所有内容均为示意，不代表真实校园政策、真实用户数据或真实评测结果。
 */

export interface AdminCorrection {
  id: string
  userLabel: string
  messageId: string
  type: '纠错' | '补充依据' | '过期反馈' | '其他'
  content: string
  status: 'pending' | 'accepted' | 'rejected'
  createdAt: string
  reply?: string
}

export interface AdminGap {
  id: string
  title: string
  topicId: string
  frequency: number
  status: 'new' | 'investigating' | 'resolved' | 'closed'
  owner: string
  createdAt: string
  lastSeenAt: string
  description: string
  relatedMessageId?: string
}

export interface StandardQuestion {
  id: string
  question: string
  topicId: string
  enabled: boolean
  revision?: string
  updatedAt: string
  owner: string
  note: string
}

export interface FaqDraft {
  id: string
  question: string
  answer: string
  topicId: string
  documentId: string
  versionNo: number
  chunkIds: string[]
  status: 'draft' | 'review' | 'published' | 'disabled'
  citations: number
  revision: number
  updatedAt: string
  owner: string
}

export interface QualityFlag {
  id: string
  messageId: string
  question: string
  reason: 'unsupported' | 'inaccurate' | 'outdated' | 'incomplete' | 'other'
  note: string
  status: 'open' | 'resolved'
  createdAt: string
}

export interface AdminAnswerRecord {
  id: string
  question: string
  answer: string
  userLabel: string
  topicId: string
  outcome: 'answered' | 'partial' | 'clarify' | 'refused' | 'unsupported'
  satisfaction: 'up' | 'down' | null
  citationCount: number
  latencyMs: number
  createdAt: string
  flagged: boolean
  stages: { rewrite: number; retrieve: number; rerank: number; generate: number; verify: number }
}

export interface RagConfigRow {
  key: string
  label: string
  type: 'integer' | 'float' | 'boolean'
  defaultValue: number | boolean
  min?: number
  max?: number
  step?: number
  unit?: string
  description: string
}

export interface ModelRoute {
  id: string
  name: string
  provider: string
  model: string
  apiKeyRef: string
  priority: number
  baseUrl: string
  enabled: boolean
  healthy: boolean
  latencyMs: number
  checkedAt: string
}

export interface ExperimentGroup {
  id: string
  label: string
  summary: string
}

export type Experiment = ExperimentSummary

export const PREVIEW_CORRECTIONS: AdminCorrection[] = [
  {
    id: 'corr-preview-01',
    userLabel: '用户 #1024',
    messageId: 'msg-preview-101',
    type: '补充依据',
    content: '示例：所在学院通知里的申请材料与回答列的清单略有不同，链接附在补充说明中。',
    status: 'pending',
    createdAt: '2026-12-21 09:40',
  },
  {
    id: 'corr-preview-02',
    userLabel: '用户 #1188',
    messageId: 'msg-preview-077',
    type: '过期反馈',
    content: '示例：办事地点本学期已调整，请核对最新服务指南。',
    status: 'accepted',
    createdAt: '2026-12-19 16:12',
    reply: '示例回复：已核实并更新责任部门，感谢反馈。',
  },
  {
    id: 'corr-preview-03',
    userLabel: '用户 #1205',
    messageId: 'msg-preview-089',
    type: '纠错',
    content: '示例：回答中的办理时间与预览示例文档不一致。',
    status: 'rejected',
    createdAt: '2026-12-18 11:05',
    reply: '示例回复：原回答与当日有效版本一致，问题中的日期属于另一学年。',
  },
]

export const PREVIEW_GAPS: AdminGap[] = [
  {
    id: 'gap-preview-01',
    title: '研修室预约超时后的释放规则没有可引用依据',
    topicId: 'campus',
    frequency: 12,
    status: 'new',
    owner: '待指派',
    createdAt: '2026-12-20 08:30',
    lastSeenAt: '2026-12-21 10:20',
    description: '示例：多名用户询问预约后未签到多久释放，现有知识库没有明确条款。',
    relatedMessageId: 'msg-preview-145',
  },
  {
    id: 'gap-preview-02',
    title: '辅修课程退费比例跨部门口径不一致',
    topicId: 'academic',
    frequency: 8,
    status: 'investigating',
    owner: '教务处 · 周老师',
    createdAt: '2026-12-14 13:10',
    lastSeenAt: '2026-12-20 09:02',
    description: '示例：财务处与学院指引中的退费比例不同，需要确认适用对象和生效日期。',
    relatedMessageId: 'msg-preview-152',
  },
  {
    id: 'gap-preview-03',
    title: '校园卡补办期间能否借用临时卡',
    topicId: 'campus',
    frequency: 5,
    status: 'resolved',
    owner: '后勤保障部 · 陈老师',
    createdAt: '2026-12-02 10:00',
    lastSeenAt: '2026-12-18 15:30',
    description: '示例：已补充服务指南并发布，复查回答已可正确引用。',
  },
]

export const PREVIEW_STANDARD_QUESTIONS: StandardQuestion[] = [
  {
    id: 'sq-preview-01',
    question: '国家励志奖学金的申请条件是什么？',
    topicId: 'scholarship',
    enabled: true,
    updatedAt: '2026-12-18',
    owner: '学生工作部',
    note: '示例：已人工审核，对应正式发布的资助细则。',
  },
  {
    id: 'sq-preview-02',
    question: '缓考申请最晚什么时候提交？',
    topicId: 'academic',
    enabled: true,
    updatedAt: '2026-12-17',
    owner: '教务处',
    note: '示例：与现行版本第三章一致。',
  },
  {
    id: 'sq-preview-03',
    question: '校园卡丢了怎么挂失？',
    topicId: 'campus',
    enabled: true,
    updatedAt: '2026-12-14',
    owner: '后勤保障部',
    note: '示例：服务指南近期更新。',
  },
  {
    id: 'sq-preview-04',
    question: '毕业生离校需要准备哪些材料？',
    topicId: 'career',
    enabled: false,
    updatedAt: '2026-12-20',
    owner: '学生工作部',
    note: '示例：对应文档仍为草案，待正式发布后再启用。',
  },
]

export const PREVIEW_FAQS: FaqDraft[] = [
  {
    id: 'faq-preview-01',
    question: '国家励志奖学金每年什么时候可以申请？',
    topicId: 'scholarship',
    documentId: 'doc-preview-03',
    versionNo: 1,
    chunkIds: ['chunk-preview-01'],
    answer: '按学年评审，学校通常在秋季学期开学后启动申请。具体时间以当年通知为准。',
    status: 'published',
    citations: 1,
    revision: 1,
    updatedAt: '2026-12-18',
    owner: '学生工作部',
  },
  {
    id: 'faq-preview-02',
    question: '缓考申请需要准备什么材料？',
    topicId: 'academic',
    documentId: 'doc-preview-01',
    versionNo: 1,
    chunkIds: ['chunk-preview-02', 'chunk-preview-03'],
    answer: '示例草稿：需提交缓考申请表及相关证明材料，具体清单请以现行办法和学院通知为准。',
    status: 'review',
    citations: 2,
    revision: 2,
    updatedAt: '2026-12-20',
    owner: '教务处',
  },
  {
    id: 'faq-preview-03',
    question: '校园卡补办需要多长时间？',
    topicId: 'campus',
    documentId: 'doc-preview-02',
    versionNo: 1,
    chunkIds: ['chunk-preview-04'],
    answer: '示例草稿：补办申请受理后按服务中心告知的时间领取。',
    status: 'draft',
    citations: 1,
    revision: 1,
    updatedAt: '2026-12-19',
    owner: '后勤保障部',
  },
]

export const PREVIEW_QUALITY_FLAGS: QualityFlag[] = [
  {
    id: 'mark-preview-01',
    messageId: 'msg-preview-145',
    question: '研修室预约超时后会立即释放吗？',
    reason: 'unsupported',
    note: '示例：回答没有给出依据，只提示需要咨询管理中心。',
    status: 'open',
    createdAt: '2026-12-21 10:25',
  },
  {
    id: 'mark-preview-02',
    messageId: 'msg-preview-152',
    question: '辅修退费按什么比例？',
    reason: 'inaccurate',
    note: '示例：回答混用了两个不同文件的退费口径。',
    status: 'open',
    createdAt: '2026-12-20 09:05',
  },
  {
    id: 'mark-preview-03',
    messageId: 'msg-preview-101',
    question: '缓考需要哪些材料？',
    reason: 'incomplete',
    note: '示例：材料清单未覆盖学院附加要求。',
    status: 'resolved',
    createdAt: '2026-12-19 14:30',
  },
]

export const PREVIEW_QA_RECORDS: AdminAnswerRecord[] = [
  {
    id: 'msg-preview-101',
    question: '缓考申请需要准备哪些材料？',
    answer: '申请书、证明材料……',
    userLabel: '用户 #1024',
    topicId: 'academic',
    outcome: 'partial',
    satisfaction: 'down',
    citationCount: 2,
    latencyMs: 2480,
    createdAt: '2026-12-21 09:32',
    flagged: true,
    stages: { rewrite: 85, retrieve: 112, rerank: 360, generate: 1660, verify: 263 },
  },
  {
    id: 'msg-preview-102',
    question: '国家励志奖学金什么时候申请？',
    answer: '按学年评审，通常在秋季学期开学后启动。',
    userLabel: '用户 #1188',
    topicId: 'scholarship',
    outcome: 'answered',
    satisfaction: 'up',
    citationCount: 2,
    latencyMs: 1920,
    createdAt: '2026-12-21 09:05',
    flagged: false,
    stages: { rewrite: 62, retrieve: 94, rerank: 285, generate: 1250, verify: 229 },
  },
  {
    id: 'msg-preview-103',
    question: '校外人员可以预约图书馆研修室吗？',
    answer: '当前证据不足以判断校外人员是否可以预约。',
    userLabel: '用户 #1192',
    topicId: 'campus',
    outcome: 'unsupported',
    satisfaction: null,
    citationCount: 0,
    latencyMs: 1830,
    createdAt: '2026-12-20 16:44',
    flagged: false,
    stages: { rewrite: 60, retrieve: 86, rerank: 0, generate: 1420, verify: 264 },
  },
  {
    id: 'msg-preview-104',
    question: '帮我写一份学生会纳新策划案',
    answer: '这类请求超出校园公开资料问答范围。',
    userLabel: '用户 #1205',
    topicId: 'policy',
    outcome: 'refused',
    satisfaction: null,
    citationCount: 0,
    latencyMs: 410,
    createdAt: '2026-12-20 15:18',
    flagged: false,
    stages: { rewrite: 55, retrieve: 0, rerank: 0, generate: 250, verify: 105 },
  },
]

export const RAG_CONFIG_ROWS: RagConfigRow[] = [
  {
    key: 'topK',
    label: '最终证据块上限',
    type: 'integer',
    defaultValue: 5,
    min: 1,
    max: 20,
    unit: '块',
    description: '最终送给大模型的最大证据块数；不得大于重排候选数 20。',
  },
  {
    key: 'similarityThreshold',
    label: '向量召回相似度下限',
    type: 'float',
    defaultValue: 0.45,
    min: 0,
    max: 1,
    step: 0.01,
    description: '向量路余弦相似度下限；低于阈值的候选不进入融合。',
  },
  {
    key: 'rerankThreshold',
    label: '重排相关分下限',
    type: 'float',
    defaultValue: 0.35,
    min: 0,
    max: 1,
    step: 0.01,
    description: '重排归一化相关分下限；仅在启用重排时生效。',
  },
  {
    key: 'rerankEnabled',
    label: '启用重排',
    type: 'boolean',
    defaultValue: true,
    description: '是否使用重排服务。关闭时按基线的降级约定记录原因并评估。',
  },
  {
    key: 'faqHitThreshold',
    label: 'FAQ 近似匹配阈值',
    type: 'float',
    defaultValue: 0.92,
    min: 0,
    max: 1,
    step: 0.01,
    description: '先精确匹配标准问，未命中再以该阈值判断近似匹配；不得改变主 RAG 评测口径。',
  },
  {
    key: 'contextTurns',
    label: '携带历史成功轮数',
    type: 'integer',
    defaultValue: 5,
    min: 0,
    max: 10,
    unit: '轮',
    description: '仅延续当前会话中最近的成功对话；0 表示本轮不继承历史。',
  },
  {
    key: 'temperature',
    label: '生成采样温度',
    type: 'float',
    defaultValue: 0.2,
    min: 0,
    max: 2,
    step: 0.05,
    description: '超出现有模型供应商支持范围时应整组拒绝，不部分生效。',
  },
]

export const PREVIEW_MODEL_ROUTES: ModelRoute[] = [
  {
    id: 'route-preview-01',
    name: '主力问答模型',
    provider: 'OpenAI 兼容网关',
    model: 'qwen2.5-32b-instruct',
    apiKeyRef: 'LLM_PRIMARY_API_KEY',
    priority: 10,
    baseUrl: '由环境变量提供（示例）',
    enabled: true,
    healthy: true,
    latencyMs: 620,
    checkedAt: '2026-12-22 10:40',
  },
  {
    id: 'route-preview-02',
    name: '备用问答模型',
    provider: 'OpenAI 兼容网关',
    model: 'deepseek-chat',
    apiKeyRef: 'LLM_BACKUP_API_KEY',
    priority: 20,
    baseUrl: '由环境变量提供（示例）',
    enabled: true,
    healthy: true,
    latencyMs: 890,
    checkedAt: '2026-12-22 10:40',
  },
  {
    id: 'route-preview-03',
    name: '低频改写模型',
    provider: 'OpenAI 兼容网关',
    model: 'qwen-turbo',
    apiKeyRef: 'LLM_REWRITE_API_KEY',
    priority: 30,
    baseUrl: '由环境变量提供（示例）',
    enabled: false,
    healthy: false,
    latencyMs: 0,
    checkedAt: '2026-12-21 18:05',
  },
]

export const PREVIEW_EXPERIMENTS: Experiment[] = [
  {
    runId: '900001',
    question: '示例：学生奖学金申请条件对照（仅全文与仅向量及混合检索）',
    kind: 'sandbox',
    status: 'succeeded',
    groups: ['B', 'C', 'D'],
    groupCount: 3,
    blind: false,
    groupMasked: false,
    unlockedAt: null,
    parentRunId: null,
    estimatedCalls: 5,
    revision: 4,
    itemCount: 3,
    succeededItemCount: 3,
    failedItemCount: 0,
    cancelledItemCount: 0,
    progress: 100,
    createdBy: '3',
    createdByName: '示例评测员',
    createdAt: '2026-12-22T10:00:00+08:00',
    startedAt: '2026-12-22T10:00:05+08:00',
    finishedAt: '2026-12-22T10:02:10+08:00',
    updatedAt: '2026-12-22T10:02:10+08:00',
    note: '本地预览示意数据（非实测结果）：在线隔离沙盒批次，不进入线上历史与统计。',
  },
  {
    runId: '900002',
    question: '示例：混合检索与重排及完整主链对照（部分列失败保留）',
    kind: 'sandbox',
    status: 'partial_failed',
    groups: ['D', 'E', 'F'],
    groupCount: 3,
    blind: false,
    groupMasked: false,
    unlockedAt: null,
    parentRunId: null,
    estimatedCalls: 8,
    revision: 6,
    itemCount: 3,
    succeededItemCount: 2,
    failedItemCount: 1,
    cancelledItemCount: 0,
    progress: 100,
    createdBy: '3',
    createdByName: '示例评测员',
    createdAt: '2026-12-22T11:00:00+08:00',
    startedAt: '2026-12-22T11:00:05+08:00',
    finishedAt: '2026-12-22T11:03:00+08:00',
    updatedAt: '2026-12-22T11:03:00+08:00',
    note: '本地预览示意数据（非实测结果）：单列失败保留原状态，不整批记为全部成功。',
  },
  {
    runId: '900003',
    question: '示例：离线盲测对照封存批次（未解封前隐藏组名）',
    kind: 'offline',
    status: 'running',
    groups: [],
    groupCount: 5,
    blind: true,
    groupMasked: true,
    unlockedAt: null,
    parentRunId: null,
    estimatedCalls: 11,
    revision: 2,
    itemCount: 5,
    succeededItemCount: 2,
    failedItemCount: 0,
    cancelledItemCount: 0,
    progress: 40,
    createdBy: '4',
    createdByName: '离线评测组',
    createdAt: '2026-12-23T09:30:00+08:00',
    startedAt: '2026-12-23T09:30:05+08:00',
    finishedAt: null,
    updatedAt: '2026-12-23T09:35:00+08:00',
    note: '本地预览示意数据（非实测结果）：盲测封存中，组名匿名化。',
  },
  {
    runId: '900004',
    question: '示例：已解封离线归档对照（含 A 组仅模型直答基线）',
    kind: 'offline',
    status: 'succeeded',
    groups: ['A', 'B'],
    groupCount: 2,
    blind: false,
    groupMasked: false,
    unlockedAt: '2026-12-21T15:00:00+08:00',
    parentRunId: null,
    estimatedCalls: 1,
    revision: 8,
    itemCount: 2,
    succeededItemCount: 2,
    failedItemCount: 0,
    cancelledItemCount: 0,
    progress: 100,
    createdBy: '4',
    createdByName: '离线评测组',
    createdAt: '2026-12-21T14:00:00+08:00',
    startedAt: '2026-12-21T14:00:05+08:00',
    finishedAt: '2026-12-21T14:05:00+08:00',
    updatedAt: '2026-12-21T15:00:00+08:00',
    note: '本地预览示意数据（非实测结果）：A 组仅离线归档只读展示，在线不重跑。',
  },
]

export const PREVIEW_STATS = {
  overview: {
    questions: 1284,
    activeUsers: 317,
    answerCoverage: 0.82,
    answeredRate: 0.68,
    satisfaction: 0.9,
    avgLatencyMs: 2260,
    lowQualityOpen: 3,
  },
  topics: [
    { topicId: 'academic', count: 384 },
    { topicId: 'scholarship', count: 286 },
    { topicId: 'campus', count: 231 },
    { topicId: 'student', count: 159 },
    { topicId: 'career', count: 124 },
    { topicId: 'policy', count: 100 },
  ],
  trends: [
    { label: '12-16', questions: 138, answered: 94, coverage: 0.79 },
    { label: '12-17', questions: 165, answered: 112, coverage: 0.8 },
    { label: '12-18', questions: 195, answered: 132, coverage: 0.82 },
    { label: '12-19', questions: 176, answered: 119, coverage: 0.81 },
    { label: '12-20', questions: 168, answered: 115, coverage: 0.83 },
    { label: '12-21', questions: 142, answered: 97, coverage: 0.84 },
    { label: '12-22', questions: 300, answered: 209, coverage: 0.82 },
  ],
  satisfaction: { up: 318, down: 36, unrated: 930, rate: 0.898 },
}

export const PREVIEW_TRACE_STAGES = [
  { key: 'rewrite', label: '查询规范化 / 改写', ms: 85, note: '保留原问回退，补全“缓考”主题。' },
  { key: 'retrieve', label: '混合召回', ms: 112, note: '向量 18 条 + 全文 14 条，合并后 21 条。' },
  { key: 'rerank', label: '重排', ms: 360, note: '对 20 条融合候选打分，9 条过阈值。' },
  { key: 'generate', label: '受控生成', ms: 1660, note: '仅向模型提交已校验编号证据。' },
  { key: 'verify', label: '引用与回答校验', ms: 263, note: '检查引用映射、实体约束与句级依据。' },
]

export const PREVIEW_TRACE_CANDIDATES = [
  { rank: 1, doc: '本科生课程考核与缓考管理办法（预览示例）', chunk: 'chunk-preview-041', vectorRank: 2, lexicalRank: 1, rrf: 0.031, rerank: 0.71, kept: true },
  { rank: 2, doc: '本科生课程考核与缓考管理办法（预览示例）', chunk: 'chunk-preview-042', vectorRank: 1, lexicalRank: 4, rrf: 0.029, rerank: 0.64, kept: true },
  { rank: 3, doc: '学生手册 · 考试纪律（预览示例）', chunk: 'chunk-preview-077', vectorRank: 4, lexicalRank: 2, rrf: 0.022, rerank: 0.41, kept: true },
  { rank: 4, doc: '校历与考试安排（预览示例）', chunk: 'chunk-preview-018', vectorRank: 7, lexicalRank: 3, rrf: 0.019, rerank: 0.26, kept: false },
]
