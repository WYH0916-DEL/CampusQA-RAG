/** FR-A09 / FR-A12 统计与检索诊断的前端类型、空值安全格式化与响应映射。 */

export type RateValue = number | null

export function formatRate(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

export function formatNullableMs(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${value} ms`
}

export function formatNullableNumber(value: number | null | undefined, digits = 4): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toFixed(digits)
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function asNullableNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function asNullableInt(value: unknown): number | null {
  const parsed = asNullableNumber(value)
  return parsed === null ? null : Math.trunc(parsed)
}

function asCount(value: unknown): number {
  const parsed = asNullableInt(value)
  return parsed !== null && parsed >= 0 ? parsed : 0
}

function asNullableText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

export function formatGeneratedAt(value: string): string {
  if (!value) return '—'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}

export interface TopicCountItem {
  topicId: string | null
  topicName: string | null
  count: number
}

export interface OverviewViewData {
  fromAt: string
  toAt: string
  generatedAt: string
  questionCount: number
  activeUsers: number
  successCount: number
  coveredCount: number
  coverage: RateValue
  refusedCount: number
  refusalRate: RateValue
  errorCount: number
  cancelledCount: number
  streamingCount: number
  avgLatencyMs: number | null
  topicCounts: TopicCountItem[]
}

export interface TrendItemData {
  start: string
  questionCount: number
  successCount: number
  coveredCount: number
  coverage: RateValue
}

export interface TrendsViewData {
  granularity: 'day' | 'week'
  generatedAt: string
  items: TrendItemData[]
}

export interface SatisfactionViewData {
  generatedAt: string
  up: number
  down: number
  unrated: number
  validVotes: number
  questionCount: number
  satisfaction: RateValue
}

export function normalizeOverviewData(value: unknown): OverviewViewData {
  const raw = asRecord(value)
  const rawTopics = Array.isArray(raw.topicCounts) ? raw.topicCounts : []
  return {
    fromAt: typeof raw.fromAt === 'string' ? raw.fromAt : '',
    toAt: typeof raw.toAt === 'string' ? raw.toAt : '',
    generatedAt: typeof raw.generatedAt === 'string' ? raw.generatedAt : '',
    questionCount: asCount(raw.questionCount),
    activeUsers: asCount(raw.activeUsers),
    successCount: asCount(raw.successCount),
    coveredCount: asCount(raw.coveredCount),
    coverage: asNullableNumber(raw.coverage),
    refusedCount: asCount(raw.refusedCount),
    refusalRate: asNullableNumber(raw.refusalRate),
    errorCount: asCount(raw.errorCount),
    cancelledCount: asCount(raw.cancelledCount),
    streamingCount: asCount(raw.streamingCount),
    avgLatencyMs: asNullableInt(raw.avgLatencyMs),
    topicCounts: rawTopics.map((entry) => {
      const item = asRecord(entry)
      const topicId = item.topicId === null || item.topicId === undefined ? null : String(item.topicId)
      return {
        topicId,
        topicName: asNullableText(item.topicName),
        count: asCount(item.count),
      }
    }),
  }
}

export function normalizeTrendsData(value: unknown, fallbackGranularity: 'day' | 'week'): TrendsViewData {
  const raw = asRecord(value)
  const granularity = raw.granularity === 'week' ? 'week' : raw.granularity === 'day' ? 'day' : fallbackGranularity
  const rawItems = Array.isArray(raw.items) ? raw.items : []
  return {
    granularity,
    generatedAt: typeof raw.generatedAt === 'string' ? raw.generatedAt : '',
    items: rawItems.map((entry) => {
      const item = asRecord(entry)
      return {
        start: typeof item.start === 'string' ? item.start : '',
        questionCount: asCount(item.questionCount),
        successCount: asCount(item.successCount),
        coveredCount: asCount(item.coveredCount),
        coverage: asNullableNumber(item.coverage),
      }
    }),
  }
}

export function normalizeSatisfactionData(value: unknown): SatisfactionViewData {
  const raw = asRecord(value)
  const up = asCount(raw.up)
  const down = asCount(raw.down)
  return {
    generatedAt: typeof raw.generatedAt === 'string' ? raw.generatedAt : '',
    up,
    down,
    unrated: asCount(raw.unrated),
    validVotes: typeof raw.validVotes === 'number' ? asCount(raw.validVotes) : up + down,
    questionCount: asCount(raw.questionCount),
    satisfaction: asNullableNumber(raw.satisfaction),
  }
}

export const STAGE_LABELS: Record<string, string> = {
  rewrite: '查询改写与上下文',
  retrieve: '双路召回与过滤',
  rerank: '重排筛选',
  generate: '受控生成',
  verify: '句级证据校验',
}

export const STAGE_STATUS_LABELS: Record<string, string> = {
  completed: '已执行',
  skipped: '已跳过',
  degraded: '已降级',
  error: '异常终止',
  cancelled: '已取消',
  unknown: '未采集',
}

export const STAGE_REASON_LABELS: Record<string, string> = {
  rerank_disabled_by_config: '重排按当次配置关闭（未运行）',
  clarify_short_circuit: '触发服务端澄清，未进入重排',
  no_fused_candidates: '政策过滤后无融合候选，未执行重排',
  unsupported_scope_short_circuit: '超范围守卫短路，未执行检索',
  faq_direct_answer: 'FAQ 直答路径，跳过该阶段',
  controlled_reply_no_llm: '服务端受控文案，未调用模型生成',
  turn_cancelled: '本轮被取消，阶段未完整执行',
  timing_not_recorded: '阶段已执行但历史记录未采集耗时',
  trace_not_recorded: '历史记录未采集该阶段明细',
  partial_route_degraded: '单路召回故障，已按剩余通道降级',
  both_routes_failed: '向量与全文两路召回均失败',
  stage_not_executed: '阶段未执行',
  no_verified_output_before_terminal: '终态前无可校验输出',
  llm_stream_failed: '模型流式生成异常终止',
}

export const DROP_REASON_LABELS: Record<string, string> = {
  fusion_top20_cutoff: '融合前 20 截断',
  policy_filter: '政策适用条件过滤',
  rerank_disabled_topk_cutoff: '重排关闭后 Top-K 截断',
  rerank_threshold_or_topk_cutoff: '重排阈值或 Top-K 淘汰',
  clarify_short_circuit: '澄清短路未入模',
  no_fused_candidates: '融合候选为空',
}

export const PATH_LABELS: Record<string, string> = {
  rag: 'RAG 检索链路',
  faq_direct: 'FAQ 直答',
  scope_guard: '范围守卫短路',
}

export interface TraceStageViewItem {
  key: string
  label: string
  status: string
  statusLabel: string
  ms: number | null
  degraded: boolean
  reason: string | null
  note: string
}

export interface TraceCandidateViewItem {
  chunkId: string
  documentId: string | null
  docTitle: string
  vecRank: number | null
  vecScore: number | null
  textRank: number | null
  textScore: number | null
  rrfScore: number | null
  rrfRank: number | null
  rerankScore: number | null
  rerankLogit?: number | null
  rerankPassed?: boolean | null
  kept: boolean
  cited: boolean
  citationRanks: number[]
  dropReasonLabel: string
}

export interface TraceCitationViewItem {
  id: string
  chunkId: string | null
  docTitle: string
  versionNo: number
  rank: number
  score: number | null
}

export interface TraceAttemptViewItem {
  routeName: string
  model: string
  ok: boolean
  status: number | null
  category: string
  latencyMs: number | null
  totalTokens: number | null
  selected: boolean
}

export interface TraceSummaryView {
  messageId: string
  status: string
  outcome: string | null
  errorCode: string | null
  sessionDeleted: boolean
  path: string
  pathLabel: string
  completeness: string
  completenessLabel: string
  faqId: string | null
  rewrittenQuery: string | null
  configVersionNo: number | null
  clarifyRuleVersion: string | null
  stages: TraceStageViewItem[]
  vectorCount: number | null
  fulltextCount: number | null
  vectorDegraded: boolean
  fulltextDegraded: boolean
  retrievalDegraded?: boolean
  vectorExpanded?: boolean
  rerankModelId?: string | null
  rrfTopCount: number | null
  policyExcludedCount: number | null
  rerankSkippedByConfig: boolean
  candidates: TraceCandidateViewItem[]
  citations: TraceCitationViewItem[]
  unmatchedCitationCount: number
  verifyPassed: number | null
  verifyBlocked: number | null
  blockedReasons: Record<string, number>
  model: string | null
  modelRouteName: string | null
  latencyMs: number | null
  firstTokenMs: number | null
  tokenCount: number | null
  modelAttempts: TraceAttemptViewItem[]
}

export function mapTraceSummary(value: unknown): TraceSummaryView {
  const raw = asRecord(value)
  const path = typeof raw.path === 'string' ? raw.path : 'rag'
  const completeness = typeof raw.completeness === 'string' ? raw.completeness : 'partial'
  const completenessLabels: Record<string, string> = {
    full: '诊断字段完整',
    partial: '部分历史字段未采集',
    minimal: '仅基础终态与引用，详细 trace 未记录',
  }
  const rawStages = Array.isArray(raw.stages) ? raw.stages : []
  const rawCandidates = Array.isArray(raw.candidates) ? raw.candidates : []
  const rawCitations = Array.isArray(raw.citations) ? raw.citations : []
  const rawAttempts = Array.isArray(raw.modelAttempts) ? raw.modelAttempts : []
  const retrieval = asRecord(raw.retrieval)
  const rerank = asRecord(raw.rerank)
  const verify = asRecord(raw.verify)
  const blockedRaw = asRecord(verify.blockedReasons)
  const blockedReasons: Record<string, number> = {}
  for (const [key, val] of Object.entries(blockedRaw)) {
    blockedReasons[key] = asCount(val)
  }

  return {
    messageId: typeof raw.messageId === 'string' ? raw.messageId : '',
    status: typeof raw.status === 'string' ? raw.status : '',
    outcome: asNullableText(raw.outcome),
    errorCode: asNullableText(raw.errorCode),
    sessionDeleted: raw.sessionDeleted === true,
    path,
    pathLabel: PATH_LABELS[path] ?? path,
    completeness,
    completenessLabel: completenessLabels[completeness] ?? completeness,
    faqId: raw.faqId == null ? null : String(raw.faqId),
    rewrittenQuery: asNullableText(raw.rewrittenQuery),
    configVersionNo: asNullableInt(raw.configVersionNo),
    clarifyRuleVersion: asNullableText(raw.clarifyRuleVersion),
    stages: rawStages.map((entry) => {
      const item = asRecord(entry)
      const stageKey = typeof item.stage === 'string' ? item.stage : ''
      const stageStatus = typeof item.status === 'string' ? item.status : 'unknown'
      const reason = asNullableText(item.reason)
      return {
        key: stageKey,
        label: STAGE_LABELS[stageKey] ?? stageKey,
        status: stageStatus,
        statusLabel: STAGE_STATUS_LABELS[stageStatus] ?? stageStatus,
        ms: asNullableInt(item.ms),
        degraded: item.degraded === true,
        reason,
        note: reason ? (STAGE_REASON_LABELS[reason] ?? reason) : '',
      }
    }),
    vectorCount: asNullableInt(retrieval.vectorCount),
    fulltextCount: asNullableInt(retrieval.fulltextCount),
    vectorDegraded: retrieval.vectorDegraded === true,
    fulltextDegraded: retrieval.fulltextDegraded === true,
    retrievalDegraded:
      retrieval.degraded === true || retrieval.vectorDegraded === true || retrieval.fulltextDegraded === true,
    vectorExpanded: retrieval.vectorExpanded === true,
    rerankModelId: asNullableText(rerank.rerankModelId),
    rrfTopCount: asNullableInt(retrieval.rrfTopCount),
    policyExcludedCount: asNullableInt(retrieval.policyExcludedCount),
    rerankSkippedByConfig: rerank.skippedByConfig === true,
    candidates: rawCandidates.map((entry) => {
      const item = asRecord(entry)
      const chunkId = item.chunkId == null ? '' : String(item.chunkId)
      const dropReason = asNullableText(item.dropReason)
      const kept = item.kept === true
      return {
        chunkId,
        documentId: item.documentId == null ? null : String(item.documentId),
        docTitle: asNullableText(item.docTitle) ?? `分块 #${chunkId || '—'}`,
        vecRank: asNullableInt(item.vecRank),
        vecScore: asNullableNumber(item.vecScore),
        textRank: asNullableInt(item.textRank),
        textScore: asNullableNumber(item.textScore),
        rrfScore: asNullableNumber(item.rrfScore),
        rrfRank: asNullableInt(item.rrfRank),
        rerankScore: asNullableNumber(item.rerankScore),
        rerankLogit: asNullableNumber(item.rerankLogit),
        rerankPassed: typeof item.rerankPassed === 'boolean' ? item.rerankPassed : null,
        kept,
        cited: item.cited === true,
        citationRanks: Array.isArray(item.citationRanks)
          ? item.citationRanks.map(asCount).filter((n) => n > 0)
          : [],
        dropReasonLabel: dropReason ? (DROP_REASON_LABELS[dropReason] ?? dropReason) : kept ? '已选入上下文' : '—',
      }
    }),
    citations: rawCitations.map((entry) => {
      const item = asRecord(entry)
      return {
        id: item.id == null ? '' : String(item.id),
        chunkId: item.chunkId == null ? null : String(item.chunkId),
        docTitle: asNullableText(item.docTitle) ?? '未命名来源',
        versionNo: asNullableInt(item.versionNo) ?? 0,
        rank: asNullableInt(item.rank) ?? 0,
        score: asNullableNumber(item.score),
      }
    }),
    unmatchedCitationCount: asCount(raw.unmatchedCitationCount),
    verifyPassed: asNullableInt(verify.passedCount),
    verifyBlocked: asNullableInt(verify.blockedCount),
    blockedReasons,
    model: asNullableText(raw.model),
    modelRouteName: asNullableText(raw.modelRouteName),
    latencyMs: asNullableInt(raw.latencyMs),
    firstTokenMs: asNullableInt(raw.firstTokenMs),
    tokenCount: asNullableInt(raw.tokenCount),
    modelAttempts: rawAttempts.map((entry) => {
      const item = asRecord(entry)
      return {
        routeName: asNullableText(item.routeName) ?? '—',
        model: asNullableText(item.model) ?? '—',
        ok: item.ok === true,
        status: asNullableInt(item.status),
        category: asNullableText(item.category) ?? '—',
        latencyMs: asNullableInt(item.latencyMs),
        totalTokens: asNullableInt(item.totalTokens),
        selected: item.selected === true,
      }
    }),
  }
}
