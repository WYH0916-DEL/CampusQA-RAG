/** FR-A13 对照实验台前端类型、严格白名单解析器与预算预估纯函数。 */

export type RunKind = 'sandbox' | 'offline'
export type RunStatus = 'queued' | 'running' | 'succeeded' | 'partial_failed' | 'failed' | 'cancelled'
export type ItemStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
export type Verdict = 'correct' | 'partial' | 'incorrect' | 'ungrounded'
export type OutcomeCode = 'answered' | 'partial' | 'clarify' | 'refused' | 'unsupported'
export type RankKind = 'fusion_rrf' | 'single_fulltext' | 'single_vector' | 'not_applicable'
export type RunMode = 'legacy' | 'custom'
export type CustomRerankEngine = 'disabled' | 'bge_reranker_v2_m3' | 'bm25_rrf'

export interface CustomArmScheme {
  retrieval: 'rrf'
  rerankEngine: CustomRerankEngine
  topK: number
  bm25Alpha?: number | null
}

export interface CustomArmRequest {
  armKey: string
  label: string
  scheme: CustomArmScheme
}

export interface CustomArm extends CustomArmRequest {
  enabled?: boolean
  unavailableReason?: string | null
}

export interface OfflineReference {
  armKey: string
  label: string
  source: string
  online: boolean
  metricBasis: string
  note: string
}

export const UNIT_CALLS: Record<'B' | 'C' | 'D' | 'E' | 'F', number> = {
  B: 1,
  C: 2,
  D: 2,
  E: 3,
  F: 3,
}

export const CUSTOM_ARM_UNIT_CALLS: Record<CustomRerankEngine, number> = {
  disabled: 2,
  bm25_rrf: 2,
  bge_reranker_v2_m3: 3,
}

export const CUSTOM_ARM_ENGINE_OPTIONS: { id: CustomRerankEngine; label: string }[] = [
  { id: 'disabled', label: 'disabled · 不执行重排' },
  { id: 'bm25_rrf', label: 'bm25_rrf · 本地 BM25/RRF 重排' },
  { id: 'bge_reranker_v2_m3', label: 'bge_reranker_v2_m3 · BGE 重排模型' },
]

export const ARM_OPTIONS = [
  { id: 'B', label: 'B 组 · 仅全文检索', summary: '仅启用全文检索单路召回，不执行向量与重排。' },
  { id: 'C', label: 'C 组 · 仅向量检索', summary: '仅启用向量检索单路召回，不执行全文与重排。' },
  { id: 'D', label: 'D 组 · 混合检索不重排', summary: '向量与全文双路召回经 RRF 融合，关闭重排。' },
  { id: 'E', label: 'E 组 · 混合检索加重排', summary: '双路 RRF 融合后执行重排模型打分，不做句级校验。' },
  { id: 'F', label: 'F 组 · 完整主链方案', summary: '双路融合、重排与句级证据校验完整主链方案。' },
] as const

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: '排队中',
  running: '运行中',
  succeeded: '全部成功',
  partial_failed: '部分失败',
  failed: '执行失败',
  cancelled: '已取消',
}

export const RUN_STATUS_TONES: Record<RunStatus, 'neutral' | 'info' | 'ok' | 'warn'> = {
  queued: 'neutral',
  running: 'info',
  succeeded: 'ok',
  partial_failed: 'warn',
  failed: 'warn',
  cancelled: 'neutral',
}

export const ITEM_STATUS_LABELS: Record<ItemStatus, string> = {
  queued: '排队中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export const KIND_LABELS: Record<RunKind, string> = {
  sandbox: '沙盒隔离',
  offline: '离线对照（归档）',
}

export const VERDICT_OPTIONS: { value: Verdict; label: string }[] = [
  { value: 'correct', label: '正确' },
  { value: 'partial', label: '部分正确' },
  { value: 'incorrect', label: '错误' },
  { value: 'ungrounded', label: '无依据（引用不支撑）' },
]

export const VERDICT_LABELS: Record<Verdict, string> = {
  correct: '正确',
  partial: '部分正确',
  incorrect: '错误',
  ungrounded: '无依据（引用不支撑）',
}

export const OUTCOME_LABELS: Record<OutcomeCode, string> = {
  answered: '已回答',
  partial: '部分回答',
  clarify: '追问澄清',
  refused: '依据不足拒答',
  unsupported: '超范围拒答',
}

export const RANK_KIND_LABELS: Record<RankKind, string> = {
  fusion_rrf: '融合 RRF 名次',
  single_fulltext: '全文单路名次（未融合）',
  single_vector: '向量单路名次（未融合）',
  not_applicable: '不适用',
}

export const DROP_REASON_LABELS: Record<string, string> = {
  rerank_threshold_cutoff: '重排阈值过滤',
  topk_cutoff: 'TopK 截断',
  policy_filter: '政策范围过滤',
}

export const STAGE_LABELS: Record<string, string> = {
  scope: '范围判定',
  rewrite: '帧解析与改写',
  retrieve: '检索召回',
  rerank: '重排',
  generate: '答案生成',
  verify: '句级证据校验',
}

export const STAGE_STATUS_LABELS: Record<string, string> = {
  completed: '已完成',
  skipped: '已跳过',
  not_applicable: '不适用',
  error: '失败',
  cancelled: '已取消',
  unknown: '未采集',
}

export interface CurrentSnapshot {
  snapshotId: string
  asOf: string
  documentCount: number
  chunkCount: number
  ready: boolean
}

export interface RuntimeDefaults {
  modelId: string | null
  modelConfigured: boolean
  maxTokens: number
  inputTokenBudgetPerCall: number
  configVersionNo: number | null
  configSnapshot: Record<string, number | boolean> | null
  inputPricePerMillionTokens: number | null
  outputPricePerMillionTokens: number | null
  priceDate: string | null
  currency: string
  pricesConfigured: boolean
}

export interface ExperimentSummary {
  runId: string
  question: string
  kind: RunKind
  status: RunStatus
  mode?: RunMode
  customArms?: CustomArm[] | null
  offlineReferences?: OfflineReference[] | null
  groups: string[]
  groupCount: number
  blind: boolean
  groupMasked: boolean
  unlockedAt: string | null
  parentRunId: string | null
  estimatedCalls: number
  revision: number
  itemCount: number
  succeededItemCount: number
  failedItemCount: number
  cancelledItemCount: number
  progress: number
  createdBy: string
  createdByName: string
  createdAt: string
  startedAt: string | null
  finishedAt: string | null
  updatedAt: string
  note: string
}

export interface ExperimentListResult {
  items: ExperimentSummary[]
  page: number
  pageSize: number
  total: number
  currentSnapshot: CurrentSnapshot
  runtimeDefaults: RuntimeDefaults
}

export interface ExperimentAccepted {
  runId: string
  status: RunStatus
  kind: RunKind
  mode?: RunMode
  customArms?: CustomArm[] | null
  groups: string[]
  targetGroups: string[]
  estimatedCalls: number
  configVersionNo: number
  snapshotId: string
  parentRunId: string | null
  replayed: boolean
  createdAt: string
}

export interface ExperimentCancelResult {
  runId: string
  status: RunStatus
  previousStatus: RunStatus
  cancelledCount: number
  totalCancelledCount: number
  succeededCount: number
  failedCount: number
  changed: boolean
  revision: number
  finishedAt: string | null
  updatedAt: string
}

export interface RatingScores {
  requiredPointsTotal: number | null
  requiredPointsHit: number | null
  citationPairsTotal: number | null
  citationPairsCorrect: number | null
}

export interface Rating {
  id: string
  itemId: string
  reviewerId: string
  verdict: Verdict
  reason: string
  scores: RatingScores | null
  revision: number
  createdAt: string
  updatedAt: string
}

export interface CandidateEvidence {
  chunkId: string
  documentId: string
  versionNo: number
  docTitle: string
  sectionTitle: string | null
  pageNo: number | null
  pageEnd: number | null
  content: string
  excerpt: string
  rank: number
  rankKind: RankKind
  vecRank: number | null
  vecScore: number | null
  textRank: number | null
  textScore: number | null
  rrfScore: number | null
  rerankScore: number | null
  policyExcluded: boolean
  kept: boolean
  inputRank: number | null
  dropReason: string | null
}

export interface CitationRef {
  rank: number
  chunkId: string
  documentId: string
  versionNo: number
  score: number | null
  verified: boolean
}

export interface CitationsSnapshot {
  chainMode: string
  outcomeBasis: string | null
  sentenceVerification: string
  citationSemantics: string
  evidenceApplicable: boolean
  rankKind: RankKind
  candidates: CandidateEvidence[]
  citations: CitationRef[]
}

export interface StageTiming {
  stage: string
  status: string
  ms: number | null
  reason: string | null
}

export interface StageMetrics {
  stages: StageTiming[]
  retrieval: {
    vectorExecuted: boolean
    fulltextExecuted: boolean
    vectorCount: number | null
    fulltextCount: number | null
    rrfTopCount: number | null
    policyExcludedCount: number | null
    embeddingModelId: string | null
    embeddingSpaceMatched: boolean | null
  }
  rerank: {
    executed: boolean
    threshold: number | null
    beforeCount: number | null
    keptCount: number | null
    modelId: string | null
  }
  verify: {
    executed: boolean
    passedCount: number | null
    blockedCount: number | null
    blockedReasons: Record<string, number>
  }
  latencyMs: number | null
  firstTokenMs: number | null
  firstSentenceMs: number | null
  firstRawTokenMs: number | null
  usage: {
    promptTokens: number | null
    completionTokens: number | null
    totalTokens: number | null
  }
  cost: {
    currency: string
    amount: number | null
    inputUnitPrice: number | null
    outputUnitPrice: number | null
    priceDate: string | null
  }
  modelRequested: string | null
  modelActual: string | null
  modelRouteName: string | null
  modelAttempts: {
    routeName: string | null
    model: string | null
    ok: boolean
    category: string | null
    status: number | null
    latencyMs: number | null
    promptTokens: number | null
    completionTokens: number | null
    totalTokens: number | null
    selected: boolean
  }[]
  frameEffective: {
    topicId: string | null
    audience: string | null
    grade: number | null
    campus: string | null
    matter: string | null
    asOf: string | null
  }
  clarifyRuleVersion: string | null
  corpusDrifted: boolean | null
  corpusDriftSnapshotId: string | null
  errorMessage: string | null
}

export interface ExperimentItem {
  itemId: string
  runId: string
  groupCode: string | null
  armAlias: string
  groupLabel: string
  status: ItemStatus
  outcome: OutcomeCode | null
  visibleAnswer: string
  citationsSnapshot: CitationsSnapshot
  stageMetrics: StageMetrics
  errorCode: string | null
  finalVerdict: Verdict | null
  myRating: Rating | null
  ratings: Rating[]
  ratingCount: number
  needsArbitration: boolean
  revision: number
  startedAt: string | null
  finishedAt: string | null
  createdAt: string
  updatedAt: string
}

export interface FrozenSpecPublic {
  schemaVersion: number
  mode?: RunMode
  customSchemaVersion?: string | null
  customArms?: CustomArm[]
  blind: boolean
  asOf: string
  snapshotId: string
  configVersionNo: number
  configSnapshot: Record<string, number | boolean>
  configSource: string
  clarifyRuleVersion: string
  promptVersion: string
  corpus: {
    snapshotId: string
    indexVersion: string
    embeddingModelId: string | null
    embeddingDimension: number
    embeddingModels: string[]
    embeddingSpaceMatched: boolean | null
    documentCount: number
    chunkCount: number
  }
  models: {
    provider: string
    modelId: string | null
    modelConfigured: boolean
    maxTokens: number
    allowFailover: boolean
  }
  context: {
    identityMode: string
    topicId: string | null
    contextTurns: number
    fixedTurns: { userSeq: number; question: string; answer: string; outcome: string | null }[]
    baseFrame: {
      audience: string | null
      grade: number | null
      campus: string | null
      matter: string | null
    }
  }
  budget: {
    estimatedCalls: number
    maxLlmCalls: number
    maxBatchCalls: number
    inputTokenBudgetPerCall: number
    maxTokensPerCall: number
    inputPricePerMillionTokens: number | null
    outputPricePerMillionTokens: number | null
    currency: string
    priceDate: string | null
    pricesConfigured: boolean
    maxEstimatedCost: number | null
  }
  arms: { groupCode: string | null; groupLabel: string; params: Record<string, unknown> }[]
}

export interface ExperimentDetail extends ExperimentSummary {
  frozenSpec: FrozenSpecPublic
  rerunInfo: { parentRunId: string; targetGroups: string[] } | null
  corpusDrifted: boolean | null
  items: ExperimentItem[]
  notice: string
  blindNotice: string | null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function reqRecord(value: unknown, label: string): Record<string, unknown> {
  if (!isRecord(value)) throw new Error(`实验响应字段 ${label} 不是对象`)
  return value
}

function reqStr(value: unknown, label: string): string {
  if (typeof value !== 'string') throw new Error(`实验响应字段 ${label} 不是字符串`)
  return value
}

function optStr(value: unknown, label: string): string | null {
  if (value === null || value === undefined) return null
  if (typeof value !== 'string') throw new Error(`实验响应字段 ${label} 不是可空字符串`)
  return value
}

function reqNum(value: unknown, label: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`实验响应字段 ${label} 不是有限数值`)
  }
  return value
}

function optNum(value: unknown, label: string): number | null {
  if (value === null || value === undefined) return null
  return reqNum(value, label)
}

function reqInt(value: unknown, label: string): number {
  const n = reqNum(value, label)
  if (!Number.isInteger(n)) throw new Error(`实验响应字段 ${label} 不是整数`)
  return n
}

function optInt(value: unknown, label: string): number | null {
  if (value === null || value === undefined) return null
  return reqInt(value, label)
}

function reqBool(value: unknown, label: string): boolean {
  if (typeof value !== 'boolean') throw new Error(`实验响应字段 ${label} 不是布尔值`)
  return value
}

function reqStrArray(value: unknown, label: string): string[] {
  if (!Array.isArray(value)) throw new Error(`实验响应字段 ${label} 不是数组`)
  return value.map((entry) => reqStr(entry, label))
}

function hasControlChars(value: string): boolean {
  for (const char of value) {
    const code = char.codePointAt(0)
    if (code !== undefined && (code < 32 || code === 127)) return true
  }
  return false
}

const RUN_STATUSES = new Set<string>(['queued', 'running', 'succeeded', 'partial_failed', 'failed', 'cancelled'])
const ITEM_STATUSES = new Set<string>(['queued', 'running', 'succeeded', 'failed', 'cancelled'])
const VERDICTS = new Set<string>(['correct', 'partial', 'incorrect', 'ungrounded'])
const OUTCOMES = new Set<string>(['answered', 'partial', 'clarify', 'refused', 'unsupported'])
const RANK_KINDS = new Set<string>(['fusion_rrf', 'single_fulltext', 'single_vector', 'not_applicable'])
const CUSTOM_RERANK_ENGINES = new Set<string>(['disabled', 'bge_reranker_v2_m3', 'bm25_rrf'])
const CUSTOM_ARM_KEY_RE = /^[a-z][a-z0-9_-]{1,31}$/

function parseRunKind(value: unknown): RunKind {
  if (value !== 'sandbox' && value !== 'offline') throw new Error('实验 kind 枚举非法')
  return value
}

function parseRunStatus(value: unknown): RunStatus {
  if (typeof value !== 'string' || !RUN_STATUSES.has(value)) throw new Error('实验 status 枚举非法')
  return value as RunStatus
}

function parseItemStatus(value: unknown): ItemStatus {
  if (typeof value !== 'string' || !ITEM_STATUSES.has(value)) throw new Error('实验明细 status 枚举非法')
  return value as ItemStatus
}

function parseVerdict(value: unknown): Verdict {
  if (typeof value !== 'string' || !VERDICTS.has(value)) throw new Error('评分 verdict 枚举非法')
  return value as Verdict
}

function parseOutcome(value: unknown): OutcomeCode | null {
  if (value === null || value === undefined) return null
  if (typeof value !== 'string' || !OUTCOMES.has(value)) throw new Error('实验 outcome 枚举非法')
  return value as OutcomeCode
}

function parseRankKind(value: unknown): RankKind {
  return typeof value === 'string' && RANK_KINDS.has(value) ? (value as RankKind) : 'not_applicable'
}

function parseRunMode(value: unknown, label: string): RunMode {
  if (value === null || value === undefined) return 'legacy'
  if (value !== 'legacy' && value !== 'custom') {
    throw new Error(`实验响应字段 ${label} 枚举非法`)
  }
  return value
}

function parseCustomRerankEngine(value: unknown, label: string): CustomRerankEngine {
  if (typeof value !== 'string' || !CUSTOM_RERANK_ENGINES.has(value)) {
    throw new Error(`实验响应字段 ${label} 枚举非法`)
  }
  return value as CustomRerankEngine
}

function parseCustomArmScheme(value: unknown, label: string): CustomArmScheme {
  const raw = reqRecord(value, label)
  if (raw.retrieval !== 'rrf') {
    throw new Error(`实验响应字段 ${label}.retrieval 仅支持 rrf`)
  }
  const rerankEngine = parseCustomRerankEngine(raw.rerankEngine, `${label}.rerankEngine`)
  const topK = reqInt(raw.topK, `${label}.topK`)
  if (topK < 1 || topK > 20) throw new Error(`实验响应字段 ${label}.topK 超出 1～20`)
  let bm25Alpha: number | null = null
  if (raw.bm25Alpha !== null && raw.bm25Alpha !== undefined) {
    bm25Alpha = reqNum(raw.bm25Alpha, `${label}.bm25Alpha`)
    if (bm25Alpha < 0 || bm25Alpha > 1) {
      throw new Error(`实验响应字段 ${label}.bm25Alpha 超出 0～1`)
    }
  }
  if (rerankEngine !== 'bm25_rrf' && bm25Alpha !== null) {
    throw new Error(`实验响应字段 ${label}.bm25Alpha 仅适用于 bm25_rrf`)
  }
  return { retrieval: 'rrf', rerankEngine, topK, bm25Alpha }
}

function parseCustomArm(value: unknown, label: string): CustomArm {
  const raw = reqRecord(value, label)
  const armKey = reqStr(raw.armKey, `${label}.armKey`)
  if (!CUSTOM_ARM_KEY_RE.test(armKey)) throw new Error(`实验响应字段 ${label}.armKey 格式非法`)
  const armLabel = reqStr(raw.label, `${label}.label`)
  if (armLabel.trim().length < 1 || armLabel.trim().length > 80 || hasControlChars(armLabel)) {
    throw new Error(`实验响应字段 ${label}.label 长度或字符非法`)
  }
  const enabled = raw.enabled === null || raw.enabled === undefined ? true : reqBool(raw.enabled, `${label}.enabled`)
  return {
    armKey,
    label: armLabel,
    scheme: parseCustomArmScheme(raw.scheme, `${label}.scheme`),
    enabled,
    unavailableReason: optStr(raw.unavailableReason, `${label}.unavailableReason`),
  }
}

function parseOptionalCustomArms(value: unknown, label: string): CustomArm[] | null {
  if (value === null || value === undefined) return null
  if (!Array.isArray(value)) throw new Error(`实验响应字段 ${label} 不是数组`)
  const parsed = value.map((entry, index) => parseCustomArm(entry, `${label}[${index}]`))
  const keys = new Set<string>()
  for (const arm of parsed) {
    if (keys.has(arm.armKey)) throw new Error(`实验响应字段 ${label} 含重复 armKey`)
    keys.add(arm.armKey)
  }
  return parsed
}

function parseOfflineReference(value: unknown, label: string): OfflineReference {
  const raw = reqRecord(value, label)
  return {
    armKey: reqStr(raw.armKey, `${label}.armKey`),
    label: reqStr(raw.label, `${label}.label`),
    source: reqStr(raw.source, `${label}.source`),
    online: reqBool(raw.online, `${label}.online`),
    metricBasis: reqStr(raw.metricBasis, `${label}.metricBasis`),
    note: reqStr(raw.note, `${label}.note`),
  }
}

function parseOptionalOfflineReferences(value: unknown, label: string): OfflineReference[] | null {
  if (value === null || value === undefined) return null
  if (!Array.isArray(value)) throw new Error(`实验响应字段 ${label} 不是数组`)
  return value.map((entry, index) => parseOfflineReference(entry, `${label}[${index}]`))
}

function parseNumBoolMap(value: unknown): Record<string, number | boolean> {
  if (!isRecord(value)) return {}
  const out: Record<string, number | boolean> = {}
  for (const [k, v] of Object.entries(value)) {
    if (typeof v === 'number' && Number.isFinite(v)) out[k] = v
    else if (typeof v === 'boolean') out[k] = v
  }
  return out
}

function parseCurrentSnapshot(value: unknown): CurrentSnapshot {
  const raw = reqRecord(value, 'currentSnapshot')
  return {
    snapshotId: reqStr(raw.snapshotId, 'currentSnapshot.snapshotId'),
    asOf: reqStr(raw.asOf, 'currentSnapshot.asOf'),
    documentCount: reqInt(raw.documentCount, 'currentSnapshot.documentCount'),
    chunkCount: reqInt(raw.chunkCount, 'currentSnapshot.chunkCount'),
    ready: reqBool(raw.ready, 'currentSnapshot.ready'),
  }
}

function parseRuntimeDefaults(value: unknown): RuntimeDefaults {
  const raw = reqRecord(value, 'runtimeDefaults')
  return {
    modelId: optStr(raw.modelId, 'runtimeDefaults.modelId'),
    modelConfigured: reqBool(raw.modelConfigured, 'runtimeDefaults.modelConfigured'),
    maxTokens: reqInt(raw.maxTokens, 'runtimeDefaults.maxTokens'),
    inputTokenBudgetPerCall: reqInt(raw.inputTokenBudgetPerCall, 'runtimeDefaults.inputTokenBudgetPerCall'),
    configVersionNo: optInt(raw.configVersionNo, 'runtimeDefaults.configVersionNo'),
    configSnapshot: raw.configSnapshot === null || raw.configSnapshot === undefined ? null : parseNumBoolMap(raw.configSnapshot),
    inputPricePerMillionTokens: optNum(raw.inputPricePerMillionTokens, 'runtimeDefaults.inputPricePerMillionTokens'),
    outputPricePerMillionTokens: optNum(raw.outputPricePerMillionTokens, 'runtimeDefaults.outputPricePerMillionTokens'),
    priceDate: optStr(raw.priceDate, 'runtimeDefaults.priceDate'),
    currency: reqStr(raw.currency, 'runtimeDefaults.currency'),
    pricesConfigured: reqBool(raw.pricesConfigured, 'runtimeDefaults.pricesConfigured'),
  }
}

function parseSummaryFields(raw: Record<string, unknown>): ExperimentSummary {
  return {
    runId: reqStr(raw.runId, 'runId'),
    question: reqStr(raw.question, 'question'),
    kind: parseRunKind(raw.kind),
    status: parseRunStatus(raw.status),
    mode: parseRunMode(raw.mode, 'mode'),
    customArms: parseOptionalCustomArms(raw.customArms, 'customArms'),
    offlineReferences: parseOptionalOfflineReferences(raw.offlineReferences, 'offlineReferences'),
    groups: reqStrArray(raw.groups, 'groups'),
    groupCount: reqInt(raw.groupCount, 'groupCount'),
    blind: reqBool(raw.blind, 'blind'),
    groupMasked: reqBool(raw.groupMasked, 'groupMasked'),
    unlockedAt: optStr(raw.unlockedAt, 'unlockedAt'),
    parentRunId: optStr(raw.parentRunId, 'parentRunId'),
    estimatedCalls: reqInt(raw.estimatedCalls, 'estimatedCalls'),
    revision: reqInt(raw.revision, 'revision'),
    itemCount: reqInt(raw.itemCount, 'itemCount'),
    succeededItemCount: reqInt(raw.succeededItemCount, 'succeededItemCount'),
    failedItemCount: reqInt(raw.failedItemCount, 'failedItemCount'),
    cancelledItemCount: reqInt(raw.cancelledItemCount, 'cancelledItemCount'),
    progress: reqInt(raw.progress, 'progress'),
    createdBy: reqStr(raw.createdBy, 'createdBy'),
    createdByName: reqStr(raw.createdByName, 'createdByName'),
    createdAt: reqStr(raw.createdAt, 'createdAt'),
    startedAt: optStr(raw.startedAt, 'startedAt'),
    finishedAt: optStr(raw.finishedAt, 'finishedAt'),
    updatedAt: reqStr(raw.updatedAt, 'updatedAt'),
    note: reqStr(raw.note, 'note'),
  }
}

export function parseExperimentList(value: unknown): ExperimentListResult {
  const raw = reqRecord(value, 'ExperimentList')
  if (!Array.isArray(raw.items)) throw new Error('实验列表 items 不是数组')
  return {
    items: raw.items.map((entry) => parseSummaryFields(reqRecord(entry, 'items[]'))),
    page: reqInt(raw.page, 'page'),
    pageSize: reqInt(raw.pageSize, 'pageSize'),
    total: reqInt(raw.total, 'total'),
    currentSnapshot: parseCurrentSnapshot(raw.currentSnapshot),
    runtimeDefaults: parseRuntimeDefaults(raw.runtimeDefaults),
  }
}

export function parseExperimentAccepted(value: unknown): ExperimentAccepted {
  const raw = reqRecord(value, 'ExperimentAccepted')
  return {
    runId: reqStr(raw.runId, 'runId'),
    status: parseRunStatus(raw.status),
    kind: parseRunKind(raw.kind),
    mode: parseRunMode(raw.mode, 'mode'),
    customArms: parseOptionalCustomArms(raw.customArms, 'customArms'),
    groups: reqStrArray(raw.groups, 'groups'),
    targetGroups: reqStrArray(raw.targetGroups, 'targetGroups'),
    estimatedCalls: reqInt(raw.estimatedCalls, 'estimatedCalls'),
    configVersionNo: reqInt(raw.configVersionNo, 'configVersionNo'),
    snapshotId: reqStr(raw.snapshotId, 'snapshotId'),
    parentRunId: optStr(raw.parentRunId, 'parentRunId'),
    replayed: reqBool(raw.replayed, 'replayed'),
    createdAt: reqStr(raw.createdAt, 'createdAt'),
  }
}

export function parseExperimentCancel(value: unknown): ExperimentCancelResult {
  const raw = reqRecord(value, 'ExperimentCancel')
  return {
    runId: reqStr(raw.runId, 'runId'),
    status: parseRunStatus(raw.status),
    previousStatus: parseRunStatus(raw.previousStatus),
    cancelledCount: reqInt(raw.cancelledCount, 'cancelledCount'),
    totalCancelledCount: reqInt(raw.totalCancelledCount, 'totalCancelledCount'),
    succeededCount: reqInt(raw.succeededCount, 'succeededCount'),
    failedCount: reqInt(raw.failedCount, 'failedCount'),
    changed: reqBool(raw.changed, 'changed'),
    revision: reqInt(raw.revision, 'revision'),
    finishedAt: optStr(raw.finishedAt, 'finishedAt'),
    updatedAt: reqStr(raw.updatedAt, 'updatedAt'),
  }
}

export function parseRating(value: unknown): Rating {
  const raw = reqRecord(value, 'Rating')
  const scoresRaw = raw.scores === null || raw.scores === undefined ? null : reqRecord(raw.scores, 'scores')
  return {
    id: reqStr(raw.id, 'rating.id'),
    itemId: reqStr(raw.itemId, 'rating.itemId'),
    reviewerId: reqStr(raw.reviewerId, 'rating.reviewerId'),
    verdict: parseVerdict(raw.verdict),
    reason: reqStr(raw.reason, 'rating.reason'),
    scores: scoresRaw
      ? {
          requiredPointsTotal: optInt(scoresRaw.requiredPointsTotal, 'scores.requiredPointsTotal'),
          requiredPointsHit: optInt(scoresRaw.requiredPointsHit, 'scores.requiredPointsHit'),
          citationPairsTotal: optInt(scoresRaw.citationPairsTotal, 'scores.citationPairsTotal'),
          citationPairsCorrect: optInt(scoresRaw.citationPairsCorrect, 'scores.citationPairsCorrect'),
        }
      : null,
    revision: reqInt(raw.revision, 'rating.revision'),
    createdAt: reqStr(raw.createdAt, 'rating.createdAt'),
    updatedAt: reqStr(raw.updatedAt, 'rating.updatedAt'),
  }
}

function parseCandidate(value: unknown): CandidateEvidence {
  const raw = reqRecord(value, 'candidate')
  return {
    chunkId: reqStr(raw.chunkId, 'candidate.chunkId'),
    documentId: reqStr(raw.documentId, 'candidate.documentId'),
    versionNo: reqInt(raw.versionNo, 'candidate.versionNo'),
    docTitle: typeof raw.docTitle === 'string' ? raw.docTitle : '',
    sectionTitle: optStr(raw.sectionTitle, 'candidate.sectionTitle'),
    pageNo: optInt(raw.pageNo, 'candidate.pageNo'),
    pageEnd: optInt(raw.pageEnd, 'candidate.pageEnd'),
    content: typeof raw.content === 'string' ? raw.content : '',
    excerpt: typeof raw.excerpt === 'string' ? raw.excerpt : '',
    rank: reqInt(raw.rank, 'candidate.rank'),
    rankKind: parseRankKind(raw.rankKind),
    vecRank: optInt(raw.vecRank, 'candidate.vecRank'),
    vecScore: optNum(raw.vecScore, 'candidate.vecScore'),
    textRank: optInt(raw.textRank, 'candidate.textRank'),
    textScore: optNum(raw.textScore, 'candidate.textScore'),
    rrfScore: optNum(raw.rrfScore, 'candidate.rrfScore'),
    rerankScore: optNum(raw.rerankScore, 'candidate.rerankScore'),
    policyExcluded: raw.policyExcluded === true,
    kept: raw.kept === true,
    inputRank: optInt(raw.inputRank, 'candidate.inputRank'),
    dropReason: optStr(raw.dropReason, 'candidate.dropReason'),
  }
}

function parseCitationsSnapshot(value: unknown): CitationsSnapshot {
  const raw = reqRecord(value, 'citationsSnapshot')
  const rawCands = Array.isArray(raw.candidates) ? raw.candidates : []
  const rawCits = Array.isArray(raw.citations) ? raw.citations : []
  return {
    chainMode: typeof raw.chainMode === 'string' ? raw.chainMode : 'not_run',
    outcomeBasis: optStr(raw.outcomeBasis, 'outcomeBasis'),
    sentenceVerification: typeof raw.sentenceVerification === 'string' ? raw.sentenceVerification : 'unknown',
    citationSemantics: typeof raw.citationSemantics === 'string' ? raw.citationSemantics : 'none',
    evidenceApplicable: raw.evidenceApplicable === true,
    rankKind: parseRankKind(raw.rankKind),
    candidates: rawCands.map(parseCandidate),
    citations: rawCits.map((entry) => {
      const c = reqRecord(entry, 'citation')
      return {
        rank: reqInt(c.rank, 'citation.rank'),
        chunkId: reqStr(c.chunkId, 'citation.chunkId'),
        documentId: reqStr(c.documentId, 'citation.documentId'),
        versionNo: reqInt(c.versionNo, 'citation.versionNo'),
        score: optNum(c.score, 'citation.score'),
        verified: c.verified === true,
      }
    }),
  }
}

function parseStageMetrics(value: unknown): StageMetrics {
  const raw = reqRecord(value, 'stageMetrics')
  const ret = isRecord(raw.retrieval) ? raw.retrieval : {}
  const rrk = isRecord(raw.rerank) ? raw.rerank : {}
  const ver = isRecord(raw.verify) ? raw.verify : {}
  const usage = isRecord(raw.usage) ? raw.usage : {}
  const cost = isRecord(raw.cost) ? raw.cost : {}
  const frame = isRecord(raw.frameEffective) ? raw.frameEffective : {}
  const blockedReasons: Record<string, number> = {}
  if (isRecord(ver.blockedReasons)) {
    for (const [k, v] of Object.entries(ver.blockedReasons)) {
      if (typeof v === 'number' && Number.isFinite(v)) blockedReasons[k] = v
    }
  }
  const rawStages = Array.isArray(raw.stages) ? raw.stages : []
  return {
    stages: rawStages.map((entry) => {
      const st = reqRecord(entry, 'stage')
      return {
        stage: reqStr(st.stage, 'stage.stage'),
        status: typeof st.status === 'string' ? st.status : 'unknown',
        ms: optInt(st.ms, 'stage.ms'),
        reason: optStr(st.reason, 'stage.reason'),
      }
    }),
    retrieval: {
      vectorExecuted: ret.vectorExecuted === true,
      fulltextExecuted: ret.fulltextExecuted === true,
      vectorCount: optInt(ret.vectorCount, 'vectorCount'),
      fulltextCount: optInt(ret.fulltextCount, 'fulltextCount'),
      rrfTopCount: optInt(ret.rrfTopCount, 'rrfTopCount'),
      policyExcludedCount: optInt(ret.policyExcludedCount, 'policyExcludedCount'),
      embeddingModelId: optStr(ret.embeddingModelId, 'embeddingModelId'),
      embeddingSpaceMatched: typeof ret.embeddingSpaceMatched === 'boolean' ? ret.embeddingSpaceMatched : null,
    },
    rerank: {
      executed: rrk.executed === true,
      threshold: optNum(rrk.threshold, 'rerank.threshold'),
      beforeCount: optInt(rrk.beforeCount, 'rerank.beforeCount'),
      keptCount: optInt(rrk.keptCount, 'rerank.keptCount'),
      modelId: optStr(rrk.modelId, 'rerank.modelId'),
    },
    verify: {
      executed: ver.executed === true,
      passedCount: optInt(ver.passedCount, 'verify.passedCount'),
      blockedCount: optInt(ver.blockedCount, 'verify.blockedCount'),
      blockedReasons,
    },
    latencyMs: optInt(raw.latencyMs, 'latencyMs'),
    firstTokenMs: optInt(raw.firstTokenMs, 'firstTokenMs'),
    firstSentenceMs: optInt(raw.firstSentenceMs, 'firstSentenceMs'),
    firstRawTokenMs: optInt(raw.firstRawTokenMs, 'firstRawTokenMs'),
    usage: {
      promptTokens: optInt(usage.promptTokens, 'promptTokens'),
      completionTokens: optInt(usage.completionTokens, 'completionTokens'),
      totalTokens: optInt(usage.totalTokens, 'totalTokens'),
    },
    cost: {
      currency: typeof cost.currency === 'string' ? cost.currency : 'CNY',
      amount: optNum(cost.amount, 'cost.amount'),
      inputUnitPrice: optNum(cost.inputUnitPrice, 'cost.inputUnitPrice'),
      outputUnitPrice: optNum(cost.outputUnitPrice, 'cost.outputUnitPrice'),
      priceDate: optStr(cost.priceDate, 'cost.priceDate'),
    },
    modelRequested: optStr(raw.modelRequested, 'modelRequested'),
    modelActual: optStr(raw.modelActual, 'modelActual'),
    modelRouteName: optStr(raw.modelRouteName, 'modelRouteName'),
    modelAttempts: (Array.isArray(raw.modelAttempts) ? raw.modelAttempts : []).map((entry) => {
      const m = reqRecord(entry, 'modelAttempt')
      return {
        routeName: optStr(m.routeName, 'attempt.routeName'),
        model: optStr(m.model, 'attempt.model'),
        ok: m.ok === true,
        category: optStr(m.category, 'attempt.category'),
        status: optInt(m.status, 'attempt.status'),
        latencyMs: optInt(m.latencyMs, 'attempt.latencyMs'),
        promptTokens: optInt(m.promptTokens, 'attempt.promptTokens'),
        completionTokens: optInt(m.completionTokens, 'attempt.completionTokens'),
        totalTokens: optInt(m.totalTokens, 'attempt.totalTokens'),
        selected: m.selected === true,
      }
    }),
    frameEffective: {
      topicId: optStr(frame.topicId, 'frame.topicId'),
      audience: optStr(frame.audience, 'frame.audience'),
      grade: optInt(frame.grade, 'frame.grade'),
      campus: optStr(frame.campus, 'frame.campus'),
      matter: optStr(frame.matter, 'frame.matter'),
      asOf: optStr(frame.asOf, 'frame.asOf'),
    },
    clarifyRuleVersion: optStr(raw.clarifyRuleVersion, 'clarifyRuleVersion'),
    corpusDrifted: typeof raw.corpusDrifted === 'boolean' ? raw.corpusDrifted : null,
    corpusDriftSnapshotId: optStr(raw.corpusDriftSnapshotId, 'corpusDriftSnapshotId'),
    errorMessage: optStr(raw.errorMessage, 'errorMessage'),
  }
}

function parseItem(value: unknown): ExperimentItem {
  const raw = reqRecord(value, 'item')
  return {
    itemId: reqStr(raw.itemId, 'item.itemId'),
    runId: reqStr(raw.runId, 'item.runId'),
    groupCode: optStr(raw.groupCode, 'item.groupCode'),
    armAlias: reqStr(raw.armAlias, 'item.armAlias'),
    groupLabel: reqStr(raw.groupLabel, 'item.groupLabel'),
    status: parseItemStatus(raw.status),
    outcome: parseOutcome(raw.outcome),
    visibleAnswer: reqStr(raw.visibleAnswer, 'item.visibleAnswer'),
    citationsSnapshot: parseCitationsSnapshot(raw.citationsSnapshot),
    stageMetrics: parseStageMetrics(raw.stageMetrics),
    errorCode: optStr(raw.errorCode, 'item.errorCode'),
    finalVerdict: raw.finalVerdict === null || raw.finalVerdict === undefined ? null : parseVerdict(raw.finalVerdict),
    myRating: raw.myRating === null || raw.myRating === undefined ? null : parseRating(raw.myRating),
    ratings: (Array.isArray(raw.ratings) ? raw.ratings : []).map(parseRating),
    ratingCount: reqInt(raw.ratingCount, 'item.ratingCount'),
    needsArbitration: reqBool(raw.needsArbitration, 'item.needsArbitration'),
    revision: reqInt(raw.revision, 'item.revision'),
    startedAt: optStr(raw.startedAt, 'item.startedAt'),
    finishedAt: optStr(raw.finishedAt, 'item.finishedAt'),
    createdAt: reqStr(raw.createdAt, 'item.createdAt'),
    updatedAt: reqStr(raw.updatedAt, 'item.updatedAt'),
  }
}

function parseFrozenSpec(value: unknown): FrozenSpecPublic {
  const raw = reqRecord(value, 'frozenSpec')
  const corpusRaw = reqRecord(raw.corpus, 'frozenSpec.corpus')
  const modelsRaw = reqRecord(raw.models, 'frozenSpec.models')
  const contextRaw = reqRecord(raw.context, 'frozenSpec.context')
  const baseFrameRaw = isRecord(contextRaw.baseFrame) ? contextRaw.baseFrame : {}
  const budgetRaw = reqRecord(raw.budget, 'frozenSpec.budget')
  const fixedTurns = Array.isArray(contextRaw.fixedTurns) ? contextRaw.fixedTurns : []
  const arms = Array.isArray(raw.arms) ? raw.arms : []
  return {
    schemaVersion: reqInt(raw.schemaVersion, 'schemaVersion'),
    mode: parseRunMode(raw.mode, 'frozenSpec.mode'),
    customSchemaVersion: optStr(raw.customSchemaVersion, 'frozenSpec.customSchemaVersion'),
    customArms: parseOptionalCustomArms(raw.customArms, 'frozenSpec.customArms') ?? [],
    blind: reqBool(raw.blind, 'blind'),
    asOf: reqStr(raw.asOf, 'asOf'),
    snapshotId: reqStr(raw.snapshotId, 'frozenSpec.snapshotId'),
    configVersionNo: reqInt(raw.configVersionNo, 'configVersionNo'),
    configSnapshot: parseNumBoolMap(raw.configSnapshot),
    configSource: typeof raw.configSource === 'string' ? raw.configSource : '',
    clarifyRuleVersion: typeof raw.clarifyRuleVersion === 'string' ? raw.clarifyRuleVersion : '',
    promptVersion: typeof raw.promptVersion === 'string' ? raw.promptVersion : '',
    corpus: {
      snapshotId: reqStr(corpusRaw.snapshotId, 'corpus.snapshotId'),
      indexVersion: typeof corpusRaw.indexVersion === 'string' ? corpusRaw.indexVersion : '',
      embeddingModelId: optStr(corpusRaw.embeddingModelId, 'embeddingModelId'),
      embeddingDimension: reqInt(corpusRaw.embeddingDimension, 'embeddingDimension'),
      embeddingModels: Array.isArray(corpusRaw.embeddingModels) ? reqStrArray(corpusRaw.embeddingModels, 'embeddingModels') : [],
      embeddingSpaceMatched: typeof corpusRaw.embeddingSpaceMatched === 'boolean' ? corpusRaw.embeddingSpaceMatched : null,
      documentCount: reqInt(corpusRaw.documentCount, 'documentCount'),
      chunkCount: reqInt(corpusRaw.chunkCount, 'chunkCount'),
    },
    models: {
      provider: typeof modelsRaw.provider === 'string' ? modelsRaw.provider : '',
      modelId: optStr(modelsRaw.modelId, 'models.modelId'),
      modelConfigured: modelsRaw.modelConfigured === true,
      maxTokens: reqInt(modelsRaw.maxTokens, 'models.maxTokens'),
      allowFailover: modelsRaw.allowFailover === true,
    },
    context: {
      identityMode: typeof contextRaw.identityMode === 'string' ? contextRaw.identityMode : '',
      topicId: optStr(contextRaw.topicId, 'context.topicId'),
      contextTurns: typeof contextRaw.contextTurns === 'number' ? contextRaw.contextTurns : 0,
      fixedTurns: fixedTurns.map((entry) => {
        const t = reqRecord(entry, 'fixedTurn')
        return {
          userSeq: reqInt(t.userSeq, 'fixedTurn.userSeq'),
          question: reqStr(t.question, 'fixedTurn.question'),
          answer: reqStr(t.answer, 'fixedTurn.answer'),
          outcome: optStr(t.outcome, 'fixedTurn.outcome'),
        }
      }),
      baseFrame: {
        audience: optStr(baseFrameRaw.audience, 'baseFrame.audience'),
        grade: optInt(baseFrameRaw.grade, 'baseFrame.grade'),
        campus: optStr(baseFrameRaw.campus, 'baseFrame.campus'),
        matter: optStr(baseFrameRaw.matter, 'baseFrame.matter'),
      },
    },
    budget: {
      estimatedCalls: reqInt(budgetRaw.estimatedCalls, 'budget.estimatedCalls'),
      maxLlmCalls: reqInt(budgetRaw.maxLlmCalls, 'budget.maxLlmCalls'),
      maxBatchCalls: reqInt(budgetRaw.maxBatchCalls, 'budget.maxBatchCalls'),
      inputTokenBudgetPerCall: reqInt(budgetRaw.inputTokenBudgetPerCall, 'budget.inputTokenBudgetPerCall'),
      maxTokensPerCall: reqInt(budgetRaw.maxTokensPerCall, 'budget.maxTokensPerCall'),
      inputPricePerMillionTokens: optNum(budgetRaw.inputPricePerMillionTokens, 'inputPrice'),
      outputPricePerMillionTokens: optNum(budgetRaw.outputPricePerMillionTokens, 'outputPrice'),
      currency: typeof budgetRaw.currency === 'string' ? budgetRaw.currency : 'CNY',
      priceDate: optStr(budgetRaw.priceDate, 'budget.priceDate'),
      pricesConfigured: budgetRaw.pricesConfigured === true,
      maxEstimatedCost: optNum(budgetRaw.maxEstimatedCost, 'budget.maxEstimatedCost'),
    },
    arms: arms.map((entry) => {
      const a = reqRecord(entry, 'arm')
      return {
        groupCode: optStr(a.groupCode, 'arm.groupCode'),
        groupLabel: reqStr(a.groupLabel, 'arm.groupLabel'),
        params: isRecord(a.params) ? a.params : {},
      }
    }),
  }
}

export function parseExperimentDetail(value: unknown): ExperimentDetail {
  const raw = reqRecord(value, 'ExperimentDetail')
  const summary = parseSummaryFields(raw)
  const rerunRaw = raw.rerunInfo === null || raw.rerunInfo === undefined ? null : reqRecord(raw.rerunInfo, 'rerunInfo')
  if (!Array.isArray(raw.items)) throw new Error('详情 items 不是数组')
  return {
    ...summary,
    frozenSpec: parseFrozenSpec(raw.frozenSpec),
    rerunInfo: rerunRaw
      ? { parentRunId: reqStr(rerunRaw.parentRunId, 'rerunInfo.parentRunId'), targetGroups: reqStrArray(rerunRaw.targetGroups, 'rerunInfo.targetGroups') }
      : null,
    corpusDrifted: typeof raw.corpusDrifted === 'boolean' ? raw.corpusDrifted : null,
    items: raw.items.map(parseItem),
    notice: reqStr(raw.notice, 'notice'),
    blindNotice: optStr(raw.blindNotice, 'blindNotice'),
  }
}

export function estimateCallsPreview(groups: readonly string[]): number {
  let sum = 0
  for (const g of groups) {
    if (g !== 'B' && g !== 'C' && g !== 'D' && g !== 'E' && g !== 'F') continue
    sum += UNIT_CALLS[g]
  }
  return sum
}

export function estimateCustomArmCallsPreview(engines: readonly CustomRerankEngine[]): number {
  let sum = 0
  for (const engine of engines) sum += CUSTOM_ARM_UNIT_CALLS[engine]
  return sum
}

export function previewMaxLlmCalls(groupsCount: number): number {
  return groupsCount > 0 ? Math.floor(groupsCount) : 0
}

export function previewMaxCost(input: {
  groupsCount: number
  inputPricePerMillion: number | null
  outputPricePerMillion: number | null
  inputTokenBudgetPerCall: number
  maxTokens: number
}): number | null {
  const { groupsCount, inputPricePerMillion, outputPricePerMillion, inputTokenBudgetPerCall, maxTokens } = input
  if (inputPricePerMillion === null || outputPricePerMillion === null) return null
  if (!Number.isFinite(inputPricePerMillion) || !Number.isFinite(outputPricePerMillion)) return null
  if (inputPricePerMillion < 0 || outputPricePerMillion < 0) return null
  if (groupsCount <= 0) return 0
  const perCall = (inputTokenBudgetPerCall * inputPricePerMillion + maxTokens * outputPricePerMillion) / 1_000_000
  return Math.round(perCall * groupsCount * 1_000_000) / 1_000_000
}

export function formatNullableMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${value} ms`
}

export function formatNullableNum(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toFixed(digits)
}

export function formatNullableCost(value: number | null | undefined, currency = 'CNY'): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `¥${value.toFixed(6)}（${currency}）`
}

export function formatStageMs(status: string, ms: number | null): string {
  if (status === 'not_applicable') return '不适用'
  if (status === 'skipped') return '已跳过'
  if (status === 'unknown') return '未采集'
  return formatNullableMs(ms)
}

export function isTerminalRunStatus(status: RunStatus | null | undefined): boolean {
  return status === 'succeeded' || status === 'partial_failed' || status === 'failed' || status === 'cancelled'
}

export function extractFieldErrors(errorDetails: unknown): { field: string; message: string }[] {
  if (!isRecord(errorDetails) && !Array.isArray(errorDetails)) return []
  const list = Array.isArray(errorDetails) ? errorDetails : [errorDetails]
  const out: { field: string; message: string }[] = []
  for (const entry of list) {
    if (!isRecord(entry)) continue
    let field = ''
    if (typeof entry.field === 'string') field = entry.field
    else if (Array.isArray(entry.loc)) {
      const last = entry.loc[entry.loc.length - 1]
      if (typeof last === 'string') field = last
    }
    const message = typeof entry.message === 'string' ? entry.message : typeof entry.msg === 'string' ? entry.msg : ''
    out.push({ field, message })
  }
  return out
}
