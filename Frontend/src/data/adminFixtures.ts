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
  updatedAt: string
  owner: string
  note: string
}

export interface FaqDraft {
  id: string
  question: string
  answer: string
  topicId: string
  status: 'draft' | 'pending_review' | 'published' | 'disabled'
  citations: number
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

export interface Experiment {
  id: string
  name: string
  status: 'draft' | 'running' | 'completed' | 'cancelled'
  mode: 'sandbox' | 'offline'
  creator: string
  createdAt: string
  finishedAt?: string
  progress?: number
  groups: ExperimentGroup[]
  note: string
  blind: boolean
}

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
    answer: '按学年评审，学校通常在秋季学期开学后启动申请。具体时间以当年通知为准。',
    status: 'published',
    citations: 1,
    updatedAt: '2026-12-18',
    owner: '学生工作部',
  },
  {
    id: 'faq-preview-02',
    question: '缓考申请需要准备什么材料？',
    topicId: 'academic',
    answer: '示例草稿：需提交缓考申请表及相关证明材料，具体清单请以现行办法和学院通知为准。',
    status: 'pending_review',
    citations: 2,
    updatedAt: '2026-12-20',
    owner: '教务处',
  },
  {
    id: 'faq-preview-03',
    question: '校园卡补办需要多长时间？',
    topicId: 'campus',
    answer: '示例草稿：补办申请受理后按服务中心告知的时间领取。',
    status: 'draft',
    citations: 1,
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
    id: 'exp-preview-01',
    name: 'FAQ 阈值与缺失依据回答对比',
    status: 'completed',
    mode: 'sandbox',
    creator: '算法评测组',
    createdAt: '2026-12-16 10:00',
    finishedAt: '2026-12-16 15:20',
    progress: 100,
    groups: [
      { id: 'B', label: 'B 组 · 阈值 0.92', summary: '示例：仅调整 FAQ 命中阈值，其余条件固定。' },
      { id: 'C', label: 'C 组 · 阈值 0.88', summary: '示例：观察下降阈值后覆盖率与误判率变化。' },
      { id: 'D', label: 'D 组 · 无 FAQ 路径', summary: '示例：仅走主 RAG 路径作对照。' },
    ],
    note: '示例批次：仅用于展示对比实验台的分组结构。',
    blind: true,
  },
  {
    id: 'exp-preview-02',
    name: '重排开启与关闭的离线对照',
    status: 'running',
    mode: 'offline',
    creator: 'RAG 研发',
    createdAt: '2026-12-21 09:30',
    progress: 42,
    groups: [
      { id: 'B', label: 'B 组 · 开启重排', summary: '示例：使用 rerankThreshold=0.35。' },
      { id: 'C', label: 'C 组 · 关闭重排', summary: '示例：记录降级标记并单独统计。' },
    ],
    note: '示例批次：离线评测，解封前不展示金标与组名对照结论。',
    blind: true,
  },
  {
    id: 'exp-preview-03',
    name: '分块长度探索（已取消）',
    status: 'cancelled',
    mode: 'offline',
    creator: '算法评测组',
    createdAt: '2026-12-08 14:00',
    finishedAt: '2026-12-08 14:40',
    progress: 18,
    groups: [{ id: 'B', label: 'B 组 · 300 字符', summary: '示例：批次因标注集更新而取消。' }],
    note: '示例：取消不会覆盖既有评测集。',
    blind: true,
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
