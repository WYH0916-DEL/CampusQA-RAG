<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { apiGet, apiPost, ApiError } from '@/api/http'
import {
  ARM_OPTIONS,
  DROP_REASON_LABELS,
  estimateCallsPreview,
  extractFieldErrors,
  formatNullableCost,
  formatNullableMs,
  formatNullableNum,
  formatStageMs,
  ITEM_STATUS_LABELS,
  isTerminalRunStatus,
  KIND_LABELS,
  OUTCOME_LABELS,
  parseExperimentAccepted,
  parseExperimentCancel,
  parseExperimentDetail,
  parseExperimentList,
  parseRating,
  previewMaxCost,
  previewMaxLlmCalls,
  RANK_KIND_LABELS,
  RUN_STATUS_LABELS,
  RUN_STATUS_TONES,
  STAGE_LABELS,
  STAGE_STATUS_LABELS,
  VERDICT_LABELS,
  VERDICT_OPTIONS,
  type CurrentSnapshot,
  type ExperimentDetail,
  type ExperimentItem,
  type ExperimentListResult,
  type ExperimentSummary,
  type Rating,
  type RunKind,
  type RunStatus,
  type RuntimeDefaults,
  type Verdict,
} from '@/api/experiments'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_EXPERIMENTS } from '@/data/adminFixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

const DETAIL_POLL_INTERVAL_MS = 2000
const DETAIL_MAX_POLL_MS = 10 * 60 * 1000
const ONLINE_GROUP_CODES = new Set(['B', 'C', 'D', 'E', 'F'])
const VERDICT_VALUES = new Set<string>(['correct', 'partial', 'incorrect', 'ungrounded'])
const PREVIEW_ARM_LABELS: Record<string, string> = {
  A: 'A 组 · 仅模型直答（离线归档）',
  B: 'B 组 · 仅全文检索',
  C: 'C 组 · 仅向量检索',
  D: 'D 组 · 混合检索不重排',
  E: 'E 组 · 混合检索加重排',
  F: 'F 组 · 完整主链方案',
}
const PREVIEW_ALIASES = ['方案甲', '方案乙', '方案丙', '方案丁', '方案戊']
const PREVIEW_SNAPSHOT_ID = `csnap_${'a'.repeat(64)}`

interface RatingDraft {
  verdict: '' | Verdict
  reason: string
  requiredPointsTotal: string
  requiredPointsHit: string
  citationPairsTotal: string
  citationPairsCorrect: string
  baseRevision: number
  dirty: boolean
  saving: boolean
}

const auth = useAuthStore()
const statusFilter = ref<'' | RunStatus>('')
const kindFilter = ref<'' | RunKind>('')
const page = ref(1)
const pageSize = ref(100)
const busyId = ref('')
const pageNotice = ref('')

const modalOpen = ref(false)
const saving = ref(false)
const createForm = reactive({ question: '', asOf: todayString(), snapshotId: '', groups: [] as string[] })
const createAttempt = reactive({ key: createUuid(), fingerprint: '' })
const rerunAttempt = reactive({ key: createUuid(), fingerprint: '' })
const createErrors = ref<Record<string, string>>({})
const createWarning = ref('')
const lastSnapshotHint = ref<string | null>(null)

const detail = ref<ExperimentDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const pollWarning = ref('')
const detailOpen = ref(false)
const activeRunId = ref<string | null>(null)
let detailSeq = 0
let pollTimer: ReturnType<typeof setTimeout> | null = null
let pollAbort: AbortController | null = null
let pollStartedAt = 0

const draftMap = reactive<Record<string, RatingDraft>>({})
const ratingErrors = reactive<Record<string, string>>({})
const expandedItems = reactive<Record<string, boolean>>({})
const chunkChecks = reactive<Record<string, { loading: boolean; text: string; mismatch: boolean }>>({})

const previewList = ref<ExperimentSummary[]>(plainCopy(PREVIEW_EXPERIMENTS))
const previewDetails = new Map<string, ExperimentDetail>()
const previewCurrentSnapshot: CurrentSnapshot = {
  snapshotId: PREVIEW_SNAPSHOT_ID,
  asOf: todayString(),
  documentCount: 12,
  chunkCount: 1280,
  ready: true,
}
const previewRuntimeDefaults: RuntimeDefaults = {
  modelId: 'preview-llm-32b（本地示意）',
  modelConfigured: true,
  maxTokens: 2048,
  inputTokenBudgetPerCall: 6000,
  configVersionNo: 1,
  configSnapshot: null,
  inputPricePerMillionTokens: null,
  outputPricePerMillionTokens: null,
  priceDate: null,
  currency: 'CNY',
  pricesConfigured: false,
}

function plainCopy<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function todayString(): string {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

const result = useApiData<ExperimentListResult>(async () => {
  if (auth.isPreview) {
    const filtered = previewList.value.filter(
      (item) =>
        (!statusFilter.value || item.status === statusFilter.value) &&
        (!kindFilter.value || item.kind === kindFilter.value),
    )
    return {
      items: plainCopy(filtered),
      page: 1,
      pageSize: pageSize.value,
      total: filtered.length,
      currentSnapshot: plainCopy(previewCurrentSnapshot),
      runtimeDefaults: plainCopy(previewRuntimeDefaults),
    }
  }
  const params = new URLSearchParams({ page: String(page.value), pageSize: String(pageSize.value) })
  if (statusFilter.value) params.set('status', statusFilter.value)
  if (kindFilter.value) params.set('kind', kindFilter.value)
  const raw = await apiGet<unknown>(`/admin/experiments?${params.toString()}`)
  return parseExperimentList(raw)
})

const experiments = computed(() => result.data.value?.items ?? [])
const totalCount = computed(() => result.data.value?.total ?? experiments.value.length)
const runningCount = computed(
  () => experiments.value.filter((item) => item.status === 'running' || item.status === 'queued').length,
)
const succeededCount = computed(() => experiments.value.filter((item) => item.status === 'succeeded').length)
const previewMode = computed(() => auth.isPreview)
const latestSnapshot = computed(() => result.data.value?.currentSnapshot ?? null)
const runtimeDefaults = computed(() => result.data.value?.runtimeDefaults ?? null)

const previewEstimatedCalls = computed(() => estimateCallsPreview(createForm.groups))
const previewLlmLimit = computed(() => previewMaxLlmCalls(createForm.groups.length))
const previewCostValue = computed(() => {
  const rt = runtimeDefaults.value
  if (!rt || !rt.pricesConfigured) return null
  return previewMaxCost({
    groupsCount: createForm.groups.length,
    inputPricePerMillion: rt.inputPricePerMillionTokens,
    outputPricePerMillion: rt.outputPricePerMillionTokens,
    inputTokenBudgetPerCall: rt.inputTokenBudgetPerCall,
    maxTokens: rt.maxTokens,
  })
})
const previewPricesConfigured = computed(() => Boolean(runtimeDefaults.value?.pricesConfigured && previewCostValue.value !== null))

function sortedGroups(groups: readonly string[]): string[] {
  const order = ['B', 'C', 'D', 'E', 'F']
  return [...groups].sort((a, b) => order.indexOf(a) - order.indexOf(b))
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

function buildPreviewDetail(summary: ExperimentSummary): ExperimentDetail {
  const cached = previewDetails.get(summary.runId)
  if (cached) return plainCopy(cached)
  const codes = summary.groupMasked ? ['B', 'C', 'D', 'E', 'F'].slice(0, summary.groupCount) : summary.groups
  const items: ExperimentItem[] = codes.map((code, idx) => {
    const isA = code === 'A'
    const failedSample = summary.status === 'partial_failed' && idx === 1
    const itemStatus = failedSample ? 'failed' : summary.status === 'cancelled' ? 'cancelled' : 'succeeded'
    const outcome = itemStatus === 'succeeded' ? 'answered' : null
    return {
      itemId: `${summary.runId}${idx + 1}`.padStart(6, '9'),
      runId: summary.runId,
      groupCode: summary.groupMasked ? null : code,
      armAlias: summary.groupMasked ? (PREVIEW_ALIASES[idx] ?? `方案${idx + 1}`) : PREVIEW_ARM_LABELS[code] ?? code,
      groupLabel: summary.groupMasked ? (PREVIEW_ALIASES[idx] ?? `方案${idx + 1}`) : PREVIEW_ARM_LABELS[code] ?? code,
      status: itemStatus,
      outcome,
      visibleAnswer: itemStatus === 'succeeded' ? `本地预览示意回答（非实测结果，方案 ${idx + 1}）。` : '',
      citationsSnapshot: {
        chainMode: 'baseline_unverified',
        outcomeBasis: itemStatus === 'succeeded' ? 'model_completion_unverified' : null,
        sentenceVerification: 'not_applied',
        citationSemantics: itemStatus === 'succeeded' ? 'model_labels_unverified' : 'none',
        evidenceApplicable: !isA,
        rankKind: isA ? 'not_applicable' : 'fusion_rrf',
        candidates: [],
        citations: [],
      },
      stageMetrics: {
        stages: [],
        retrieval: {
          vectorExecuted: !isA,
          fulltextExecuted: !isA,
          vectorCount: null,
          fulltextCount: null,
          rrfTopCount: null,
          policyExcludedCount: null,
          embeddingModelId: null,
          embeddingSpaceMatched: null,
        },
        rerank: { executed: false, threshold: null, beforeCount: null, keptCount: null, modelId: null },
        verify: { executed: false, passedCount: null, blockedCount: null, blockedReasons: {} },
        latencyMs: itemStatus === 'succeeded' ? 800 : null,
        firstTokenMs: null,
        firstSentenceMs: null,
        firstRawTokenMs: null,
        usage: { promptTokens: null, completionTokens: null, totalTokens: null },
        cost: { currency: 'CNY', amount: null, inputUnitPrice: null, outputUnitPrice: null, priceDate: null },
        modelRequested: previewRuntimeDefaults.modelId,
        modelActual: null,
        modelRouteName: null,
        modelAttempts: [],
        frameEffective: { topicId: null, audience: null, grade: null, campus: null, matter: null, asOf: summary.createdAt.slice(0, 10) },
        clarifyRuleVersion: null,
        corpusDrifted: null,
        corpusDriftSnapshotId: null,
        errorMessage: failedSample ? '本地预览示意失败：重排服务不可用' : null,
      },
      errorCode: failedSample ? 'RERANK_UNAVAILABLE' : null,
      finalVerdict: null,
      myRating: null,
      ratings: [],
      ratingCount: 0,
      needsArbitration: false,
      revision: 1,
      startedAt: summary.startedAt,
      finishedAt: itemStatus === 'succeeded' ? summary.finishedAt : null,
      createdAt: summary.createdAt,
      updatedAt: summary.updatedAt,
    }
  })
  const built: ExperimentDetail = {
    ...plainCopy(summary),
    items,
    frozenSpec: {
      schemaVersion: 1,
      blind: summary.blind,
      asOf: summary.createdAt.slice(0, 10),
      snapshotId: PREVIEW_SNAPSHOT_ID,
      configVersionNo: 1,
      configSnapshot: {},
      configSource: 'preview_local',
      clarifyRuleVersion: 'preview-v1',
      promptVersion: 'preview-prompt-v1',
      corpus: {
        snapshotId: PREVIEW_SNAPSHOT_ID,
        indexVersion: 'preview-index-v1',
        embeddingModelId: 'preview-embedding-model',
        embeddingDimension: 1024,
        embeddingModels: [],
        embeddingSpaceMatched: true,
        documentCount: 12,
        chunkCount: 1280,
      },
      models: {
        provider: 'preview',
        modelId: previewRuntimeDefaults.modelId,
        modelConfigured: true,
        maxTokens: 2048,
        allowFailover: false,
      },
      context: {
        identityMode: 'question_only',
        topicId: null,
        contextTurns: 0,
        fixedTurns: [],
        baseFrame: { audience: null, grade: null, campus: null, matter: null },
      },
      budget: {
        estimatedCalls: summary.estimatedCalls,
        maxLlmCalls: codes.length,
        maxBatchCalls: summary.estimatedCalls,
        inputTokenBudgetPerCall: 6000,
        maxTokensPerCall: 2048,
        inputPricePerMillionTokens: null,
        outputPricePerMillionTokens: null,
        currency: 'CNY',
        priceDate: null,
        pricesConfigured: false,
        maxEstimatedCost: null,
      },
      arms: [],
    },
    rerunInfo: summary.parentRunId ? { parentRunId: summary.parentRunId, targetGroups: codes } : null,
    corpusDrifted: null,
    notice: '实验结果仅用于算法对照与评测复盘，不作办事依据。（本地预览示意数据）',
    blindNotice: summary.groupMasked ? '盲测封存中：组别已匿名打乱，解封前不展示真实组名与他人评分。' : null,
  }
  previewDetails.set(summary.runId, plainCopy(built))
  return built
}

function openCreate(): void {
  createForm.question = ''
  createForm.asOf = todayString()
  createForm.snapshotId = latestSnapshot.value?.snapshotId ?? ''
  createForm.groups = []
  createAttempt.key = createUuid()
  createAttempt.fingerprint = ''
  createErrors.value = {}
  createWarning.value = ''
  lastSnapshotHint.value = null
  modalOpen.value = true
}

function syncSnapshotNow(): void {
  const latest = lastSnapshotHint.value ?? latestSnapshot.value?.snapshotId
  if (latest) {
    createForm.snapshotId = latest
    createErrors.value = { ...createErrors.value, snapshotId: '' }
    createWarning.value = ''
  } else {
    ElMessage.warning('当前尚未获取到服务端快照标识，请先刷新列表')
  }
}

async function createExperiment(): Promise<void> {
  if (saving.value) return
  const question = createForm.question.trim()
  const snapshotId = createForm.snapshotId.trim()
  if (!question) {
    createErrors.value = { question: '请填写实验题面' }
    return
  }
  if (!snapshotId) {
    createErrors.value = { snapshotId: '请填写已冻结的快照标识' }
    return
  }
  if (!createForm.asOf) {
    createErrors.value = { asOf: '请填写固定的业务日期 asOf' }
    return
  }
  if (createForm.groups.length < 2) {
    createErrors.value = { groups: '至少选择 B～F 中两个对照分组' }
    return
  }
  const payload = {
    question,
    groups: sortedGroups(createForm.groups),
    asOf: createForm.asOf,
    snapshotId,
  }
  const fingerprint = JSON.stringify(payload)
  if (fingerprint !== createAttempt.fingerprint) {
    createAttempt.fingerprint = fingerprint
    createAttempt.key = createUuid()
  }
  createErrors.value = {}
  createWarning.value = ''

  if (auth.isPreview) {
    const nextNum = previewList.value.length + 900001
    const nowIso = new Date().toISOString()
    const created: ExperimentSummary = {
      runId: String(nextNum),
      question: payload.question,
      kind: 'sandbox',
      status: 'queued',
      groups: payload.groups,
      groupCount: payload.groups.length,
      blind: false,
      groupMasked: false,
      unlockedAt: null,
      parentRunId: null,
      estimatedCalls: estimateCallsPreview(payload.groups),
      revision: 1,
      itemCount: payload.groups.length,
      succeededItemCount: 0,
      failedItemCount: 0,
      cancelledItemCount: 0,
      progress: 0,
      createdBy: auth.user?.id ?? '0',
      createdByName: auth.user?.nickname || '预览管理员',
      createdAt: nowIso,
      startedAt: null,
      finishedAt: null,
      updatedAt: nowIso,
      note: '本地预览批次：仅界面演示，未调用真实实验接口。',
    }
    previewList.value = [created, ...previewList.value]
    previewDetails.delete(created.runId)
    modalOpen.value = false
    await result.reload()
    ElMessage.success('本地预览：已模拟受理实验批次（仅界面演示，未调用真实接口）')
    openDetailById(created.runId)
    return
  }

  saving.value = true
  try {
    const raw = await apiPost<unknown>('/admin/experiments', payload, {
      headers: { 'Idempotency-Key': createAttempt.key },
    })
    const accepted = parseExperimentAccepted(raw)
    modalOpen.value = false
    createAttempt.fingerprint = ''
    await result.reload()
    if (accepted.replayed) {
      ElMessage.success(`该实验已提交，已打开批次 #${accepted.runId}`)
    } else {
      ElMessage.success(`已受理批次 #${accepted.runId}（202），转入后台执行`)
    }
    openDetailById(accepted.runId)
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.status === 409 && error.code === 'VERSION_CHANGED') {
        if (typeof error.details === 'object' && error.details !== null && !Array.isArray(error.details)) {
          const cur = (error.details as Record<string, unknown>).currentSnapshotId
          if (typeof cur === 'string' && cur) lastSnapshotHint.value = cur
        }
        await result.reload()
        createWarning.value = '语料快照已更新为最新版本，请核对快照标识并点击“同步最新快照”后再次手动提交（系统不会自动重发）。'
        return
      }
      if (error.status === 422) {
        const fieldMap: Record<string, string> = {}
        for (const item of extractFieldErrors(error.details)) {
          const key = item.field || 'body'
          fieldMap[key] = item.message || error.message
        }
        createErrors.value = fieldMap
        createWarning.value = error.message || '请求参数校验失败，请按字段提示修改。'
        return
      }
      if (error.status === 429) {
        const retryText = error.retryAfterSeconds ? `，请约 ${error.retryAfterSeconds} 秒后重试` : '，请稍后再试'
        createWarning.value = `${error.message || '当日实验预算已达上限'}（429）${retryText}`
        return
      }
    }
    notifyApiError(error, '提交实验批次')
  } finally {
    saving.value = false
  }
}

function canCancel(item: Pick<ExperimentSummary, 'kind' | 'status'>): boolean {
  return item.kind === 'sandbox' && (item.status === 'queued' || item.status === 'running')
}

async function cancelExperiment(item: ExperimentSummary): Promise<void> {
  if (busyId.value || !canCancel(item)) return
  try {
    await ElMessageBox.confirm('取消只停止未完成项，已完成结果保留；已结束的重复操作不会改写状态。', '取消实验批次', {
      type: 'warning',
      confirmButtonText: '确认取消',
      cancelButtonText: '继续保留',
    })
  } catch {
    return
  }
  if (auth.isPreview) {
    const target = previewList.value.find((entry) => entry.runId === item.runId)
    if (target) {
      target.status = 'cancelled'
      target.finishedAt = new Date().toISOString()
      target.updatedAt = target.finishedAt
    }
    const pd = previewDetails.get(item.runId)
    if (pd) {
      for (const entry of pd.items) {
        if (entry.status === 'queued' || entry.status === 'running') entry.status = 'cancelled'
      }
    }
    await result.reload()
    if (detailOpen.value && activeRunId.value === item.runId) {
      stopDetailPolling()
      const pdLocal = previewDetails.get(item.runId)
      detail.value = pdLocal ? plainCopy(pdLocal) : detail.value
    }
    ElMessage.success('本地预览：批次已取消（仅界面演示，未调用真实接口）')
    return
  }
  busyId.value = item.runId
  try {
    const raw = await apiPost<unknown>(`/admin/experiments/${encodeURIComponent(item.runId)}/cancel`, {})
    const res = parseExperimentCancel(raw)
    await result.reload()
    if (detailOpen.value && activeRunId.value === item.runId) {
      if (isTerminalRunStatus(res.status)) stopDetailPolling()
      await fetchDetailOnce(item.runId, { initial: false })
    }
    ElMessage.success(res.changed ? `批次已取消，本次取消 ${res.cancelledCount} 个未完成列` : '批次已处于终态，重复取消未改写状态')
  } catch (error) {
    notifyApiError(error, '取消实验批次')
  } finally {
    busyId.value = ''
  }
}

function clearDrafts(): void {
  for (const key of Object.keys(draftMap)) delete draftMap[key]
  for (const key of Object.keys(ratingErrors)) delete ratingErrors[key]
}

function draftFromServer(item: ExperimentItem, existing?: RatingDraft): RatingDraft {
  const rating = item.myRating
  const scores = rating?.scores ?? null
  if (existing && existing.dirty) {
    return {
      ...existing,
      baseRevision: existing.baseRevision,
    }
  }
  return {
    verdict: rating ? rating.verdict : '',
    reason: rating ? rating.reason : '',
    requiredPointsTotal: scores?.requiredPointsTotal != null ? String(scores.requiredPointsTotal) : '',
    requiredPointsHit: scores?.requiredPointsHit != null ? String(scores.requiredPointsHit) : '',
    citationPairsTotal: scores?.citationPairsTotal != null ? String(scores.citationPairsTotal) : '',
    citationPairsCorrect: scores?.citationPairsCorrect != null ? String(scores.citationPairsCorrect) : '',
    baseRevision: rating ? rating.revision : 1,
    dirty: existing ? existing.dirty : false,
    saving: existing ? existing.saving : false,
  }
}

function syncDraftsFromDetail(detailValue: ExperimentDetail, options: { forceBaseRevision?: boolean } = {}): void {
  const liveIds = new Set(detailValue.items.map((entry) => entry.itemId))
  for (const key of Object.keys(draftMap)) {
    if (!liveIds.has(key)) delete draftMap[key]
  }
  for (const item of detailValue.items) {
    const existing = draftMap[item.itemId]
    if (!existing || !existing.dirty) {
      draftMap[item.itemId] = draftFromServer(item, existing)
    } else if (options.forceBaseRevision) {
      existing.baseRevision = item.myRating ? item.myRating.revision : 1
    }
  }
}

function draftOf(item: ExperimentItem): RatingDraft {
  const existing = draftMap[item.itemId]
  if (existing) return existing
  const created = draftFromServer(item)
  draftMap[item.itemId] = created
  return created
}

function markDraftDirty(draft: RatingDraft): void {
  draft.dirty = true
}

function stopDetailPolling(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  if (pollAbort !== null) {
    pollAbort.abort()
    pollAbort = null
  }
  detailSeq += 1
}

async function fetchDetailOnce(
  runId: string,
  options: { initial: boolean; signal?: AbortSignal; preserveDrafts?: boolean },
): Promise<ExperimentDetail | null> {
  const seq = ++detailSeq
  if (options.initial) {
    detailLoading.value = true
    detailError.value = ''
    detail.value = null
  }
  try {
    const raw = await apiGet<unknown>(`/admin/experiments/${encodeURIComponent(runId)}`, {
      signal: options.signal,
    })
    const parsed = parseExperimentDetail(raw)
    if (seq !== detailSeq || activeRunId.value !== runId || !detailOpen.value) return null
    syncDraftsFromDetail(parsed)
    detail.value = parsed
    detailError.value = ''
    pollWarning.value = ''
    return parsed
  } catch (error) {
    if (isAbortError(error)) return null
    if (seq !== detailSeq || activeRunId.value !== runId || !detailOpen.value) return null
    if (error instanceof ApiError && error.status === 404) {
      closeDetail()
      pageNotice.value = '实验批次不存在或无权访问（404）。'
      void result.reload()
      return null
    }
    if (options.initial || detail.value === null) {
      detailError.value = '实验详情加载失败，请点击重试（接口未返回时不填充示例或零数据）。'
    } else {
      pollWarning.value = '自动刷新暂时失败，当前展示最近一次成功快照；系统将稍后重试。'
    }
    return null
  } finally {
    if (seq === detailSeq && options.initial) detailLoading.value = false
  }
}

function scheduleNextPoll(runId: string): void {
  if (pollTimer !== null) clearTimeout(pollTimer)
  pollTimer = setTimeout(() => {
    pollTimer = null
    void runPollTick(runId)
  }, DETAIL_POLL_INTERVAL_MS)
}

async function runPollTick(runId: string): Promise<void> {
  if (!detailOpen.value || activeRunId.value !== runId) return
  if (document.hidden) return
  if (Date.now() - pollStartedAt >= DETAIL_MAX_POLL_MS) {
    pollWarning.value = '批次仍在后台执行，已达自动刷新时限；可点击“刷新详情”继续获取最新状态。'
    return
  }
  pollAbort?.abort()
  const controller = new AbortController()
  pollAbort = controller
  const latest = await fetchDetailOnce(runId, { initial: false, signal: controller.signal })
  if (!detailOpen.value || activeRunId.value !== runId) return
  const status = latest?.status ?? detail.value?.status
  if (status === 'queued' || status === 'running' || status === undefined) {
    scheduleNextPoll(runId)
  } else {
    stopDetailPolling()
    void result.reload()
  }
}

function startDetailPolling(runId: string, options: { initial: boolean }): void {
  stopDetailPolling()
  pollStartedAt = Date.now()
  void (async () => {
    if (auth.isPreview) {
      const found = previewList.value.find((entry) => entry.runId === runId) ?? null
      const localDetail = found ? buildPreviewDetail(found) : null
      if (localDetail && activeRunId.value === runId && detailOpen.value) {
        detailLoading.value = false
        detailError.value = ''
        syncDraftsFromDetail(localDetail)
        detail.value = localDetail
      } else if (activeRunId.value === runId && detailOpen.value) {
        detailLoading.value = false
        detailError.value = '本地预览未找到该批次。'
      }
      return
    }
    const latest = await fetchDetailOnce(runId, { initial: options.initial })
    if (!detailOpen.value || activeRunId.value !== runId) return
    const status = latest?.status ?? detail.value?.status ?? null
    if (status === 'queued' || status === 'running') scheduleNextPoll(runId)
  })()
}

function onVisibilityChange(): void {
  if (document.hidden) {
    stopDetailPolling()
    return
  }
  if (detailOpen.value && activeRunId.value !== null) {
    const st = detail.value?.status
    if (st === null || st === undefined || st === 'queued' || st === 'running') {
      startDetailPolling(activeRunId.value, { initial: detail.value === null })
    }
  }
}

function openDetail(item: Pick<ExperimentSummary, 'runId' | 'question'>): void {
  openDetailById(item.runId)
}

function openDetailById(runId: string): void {
  stopDetailPolling()
  clearDrafts()
  for (const key of Object.keys(expandedItems)) delete expandedItems[key]
  pageNotice.value = ''
  activeRunId.value = runId
  detailOpen.value = true
  startDetailPolling(runId, { initial: true })
}

function closeDetail(): void {
  stopDetailPolling()
  detailOpen.value = false
  activeRunId.value = null
  detail.value = null
  detailError.value = ''
  pollWarning.value = ''
  detailLoading.value = false
}

function manualRefreshDetail(): void {
  if (activeRunId.value) startDetailPolling(activeRunId.value, { initial: detail.value === null })
}

function canRerunItem(item: ExperimentItem): boolean {
  const kind = detail.value?.kind
  return (
    kind === 'sandbox' &&
    (item.status === 'failed' || item.status === 'cancelled') &&
    item.groupCode !== null &&
    ONLINE_GROUP_CODES.has(item.groupCode)
  )
}

async function rerunSingleItem(item: ExperimentItem): Promise<void> {
  if (!detail.value || !canRerunItem(item) || item.groupCode === null || busyId.value) return
  const parent = detail.value
  try {
    await ElMessageBox.confirm(
      `将基于父批次 #${parent.runId} 冻结参数与快照重跑 ${item.groupCode} 组，创建独立子批次，不修改父批次原结果。`,
      '单列重跑确认',
      { type: 'info', confirmButtonText: '创建重跑批次', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  if (busyId.value) return
  const body = {
    question: parent.question,
    groups: [...parent.groups],
    asOf: parent.frozenSpec.asOf,
    snapshotId: parent.frozenSpec.snapshotId,
    parentRunId: parent.runId,
    rerunGroups: [item.groupCode],
  }
  if (auth.isPreview) {
    const childId = String(Number(parent.runId) + 1000)
    const nowIso = new Date().toISOString()
    const childSummary: ExperimentSummary = {
      ...plainCopy(parent),
      runId: childId,
      status: 'queued',
      itemCount: 1,
      succeededItemCount: 0,
      failedItemCount: 0,
      cancelledItemCount: 0,
      progress: 0,
      parentRunId: parent.runId,
      createdAt: nowIso,
      updatedAt: nowIso,
      startedAt: null,
      finishedAt: null,
      estimatedCalls: 3,
    }
    previewList.value = [childSummary, ...previewList.value]
    previewDetails.delete(childId)
    await result.reload()
    ElMessage.success(`本地预览：已创建重跑子批次 #${childId}（仅界面演示）`)
    openDetailById(childId)
    return
  }
  const fingerprint = JSON.stringify(body)
  if (fingerprint !== rerunAttempt.fingerprint) {
    rerunAttempt.fingerprint = fingerprint
    rerunAttempt.key = createUuid()
  }
  busyId.value = item.itemId
  try {
    const raw = await apiPost<unknown>('/admin/experiments', body, {
      headers: { 'Idempotency-Key': rerunAttempt.key },
    })
    const accepted = parseExperimentAccepted(raw)
    rerunAttempt.fingerprint = ''
    await result.reload()
    ElMessage.success(`已创建重跑子批次 #${accepted.runId}（父批次 #${parent.runId}）`)
    openDetailById(accepted.runId)
  } catch (error) {
    notifyApiError(error, '单列重跑')
  } finally {
    busyId.value = ''
  }
}

function toggleEvidence(itemId: string): void {
  expandedItems[itemId] = !expandedItems[itemId]
}

function retrieveStageText(item: ExperimentItem): string {
  const stage = item.stageMetrics.stages.find((entry) => entry.stage === 'retrieve')
  if (!stage) return item.citationsSnapshot.evidenceApplicable ? formatNullableMs(item.stageMetrics.latencyMs) : '不适用'
  if (stage.status === 'not_applicable') return '不适用'
  return formatStageMs(stage.status, stage.ms)
}

function firstCheckedSentenceText(item: ExperimentItem): string {
  const ms = item.stageMetrics.firstTokenMs
  if (ms !== null) return `首个已校验句 ${ms} ms`
  return item.groupCode === 'F' ? '句级校验未执行' : '—（未启用句级校验）'
}

async function checkOnlineChunk(cand: { chunkId: string; versionNo: number }): Promise<void> {
  if (auth.isPreview) {
    chunkChecks[cand.chunkId] = { loading: false, text: '本地预览：未调用线上原文接口。', mismatch: false }
    return
  }
  chunkChecks[cand.chunkId] = { loading: true, text: '', mismatch: false }
  try {
    const raw = await apiGet<unknown>(`/kb/chunks/${encodeURIComponent(cand.chunkId)}`)
    const rec = typeof raw === 'object' && raw !== null && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {}
    const onlineVer = typeof rec.versionNo === 'number' ? rec.versionNo : Number(rec.versionNo)
    const mismatch = Number.isFinite(onlineVer) && onlineVer !== cand.versionNo
    chunkChecks[cand.chunkId] = {
      loading: false,
      text: mismatch
        ? `线上该文档已切换发布版本（线上 v${onlineVer} / 实验快照 v${cand.versionNo}），当前原文可能不同于实验快照。`
        : `线上原文版本一致（v${Number.isFinite(onlineVer) ? onlineVer : cand.versionNo}）。`,
      mismatch,
    }
  } catch (error) {
    const msg = error instanceof Error ? error.message : '线上原文核对失败'
    chunkChecks[cand.chunkId] = { loading: false, text: `线上原文核对失败（不影响上方实验快照）：${msg}`, mismatch: false }
  }
}

function parseScoreField(raw: string): number | null {
  const t = raw.trim()
  if (!t) return null
  if (!/^\d+$/.test(t)) return Number.NaN
  const n = Number(t)
  return Number.isSafeInteger(n) && n >= 0 && n <= 10000 ? n : Number.NaN
}

function buildScoresPayload(draft: RatingDraft): Record<string, number> | null | undefined {
  const values = {
    requiredPointsTotal: parseScoreField(draft.requiredPointsTotal),
    requiredPointsHit: parseScoreField(draft.requiredPointsHit),
    citationPairsTotal: parseScoreField(draft.citationPairsTotal),
    citationPairsCorrect: parseScoreField(draft.citationPairsCorrect),
  }
  const list = Object.values(values)
  if (list.some((v) => v !== null && Number.isNaN(v))) return undefined
  const nonNull = list.filter((v): v is number => v !== null)
  if (nonNull.length === 0) return null
  if (
    values.requiredPointsHit !== null &&
    (values.requiredPointsTotal === null || values.requiredPointsHit > values.requiredPointsTotal)
  ) {
    return undefined
  }
  if (
    values.citationPairsCorrect !== null &&
    (values.citationPairsTotal === null || values.citationPairsCorrect > values.citationPairsTotal)
  ) {
    return undefined
  }
  const scores: Record<string, number> = {}
  for (const [k, v] of Object.entries(values)) {
    if (v !== null) scores[k] = v
  }
  return scores
}

function applyRatingToDetail(item: ExperimentItem, rating: Rating): void {
  item.myRating = rating
  const idx = item.ratings.findIndex((entry) => entry.id === rating.id)
  if (idx >= 0) item.ratings.splice(idx, 1, rating)
  else item.ratings.push(rating)
}

async function submitRating(item: ExperimentItem): Promise<void> {
  if (!detail.value || item.status !== 'succeeded') return
  const runId = detail.value.runId
  const draft = draftOf(item)
  if (draft.saving) return
  ratingErrors[item.itemId] = ''
  if (!draft.verdict || !VERDICT_VALUES.has(draft.verdict)) {
    ratingErrors[item.itemId] = '请选择人工判定结论（correct/partial/incorrect/ungrounded 四选一）。'
    return
  }
  const reason = draft.reason.trim()
  if (!reason || reason.length > 1000) {
    ratingErrors[item.itemId] = '评分理由必填且去空白后长度须为 1～1000 字。'
    return
  }
  const scores = buildScoresPayload(draft)
  if (scores === undefined) {
    ratingErrors[item.itemId] = '分项计数须为非负整数，且分子须不大于对应分母。'
    return
  }
  const body: Record<string, unknown> = { itemId: item.itemId, verdict: draft.verdict, reason }
  if (scores !== null) body.scores = scores

  if (auth.isPreview) {
    const nowIso = new Date().toISOString()
    const nextRev = item.myRating ? item.myRating.revision + 1 : 1
    const localRating: Rating = {
      id: ratingIdPreview(item.itemId, draft.verdict),
      itemId: item.itemId,
      reviewerId: auth.user?.id ?? '0',
      verdict: draft.verdict,
      reason,
      scores: scores ? { requiredPointsTotal: null, requiredPointsHit: null, citationPairsTotal: null, citationPairsCorrect: null, ...scores } : null,
      revision: nextRev,
      createdAt: item.myRating?.createdAt ?? nowIso,
      updatedAt: nowIso,
    }
    applyRatingToDetail(item, localRating)
    draft.baseRevision = nextRev
    draft.dirty = false
    ElMessage.success(`本地预览：已记录人工评分 revision=${nextRev}（仅保存在当前页面，未调用接口）`)
    return
  }

  draft.saving = true
  const submittedBaseRevision = draft.baseRevision
  try {
    const raw = await apiPost<unknown>(
      `/admin/experiments/${encodeURIComponent(runId)}/ratings`,
      body,
      { headers: { 'If-Match': String(submittedBaseRevision) } },
    )
    const resultRating = parseRating(raw)
    if (detail.value) {
      const target = detail.value.items.find((entry) => entry.itemId === item.itemId)
      if (target) applyRatingToDetail(target, resultRating)
    }
    draft.baseRevision = resultRating.revision
    draft.dirty = false
    if (resultRating.revision === submittedBaseRevision) {
      ElMessage.success('相同评分已保存，未重复新增')
    } else if (submittedBaseRevision === 1 && resultRating.revision === 1) {
      ElMessage.success('评分已创建（revision=1）')
    } else {
      ElMessage.success(`评分已更新（revision=${resultRating.revision}）`)
    }
    if (activeRunId.value === runId && detailOpen.value) {
      void fetchDetailOnce(runId, { initial: false }).catch(() => undefined)
    }
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.status === 409 && error.code === 'REVISION_CONFLICT') {
        try {
          const freshRaw = await apiGet<unknown>(`/admin/experiments/${encodeURIComponent(runId)}`)
          const fresh = parseExperimentDetail(freshRaw)
          if (activeRunId.value === runId && detailOpen.value) {
            const freshItem = fresh.items.find((entry) => entry.itemId === item.itemId)
            if (detail.value) {
              const idx = detail.value.items.findIndex((entry) => entry.itemId === item.itemId)
              if (idx >= 0 && freshItem) detail.value.items.splice(idx, 1, freshItem)
            }
            const latestRev = freshItem?.myRating ? freshItem.myRating.revision : 1
            draft.baseRevision = latestRev
            ratingErrors[item.itemId] = `版本冲突（409）：该评分已被更新至 revision=${latestRev}，已刷新版本号并保留你的草稿，请核对后再保存。`
          }
        } catch {
          ratingErrors[item.itemId] = '版本冲突（409）：刷新最新版本失败，请稍后手动重试，草稿已保留。'
        }
        return
      }
      if (error.status === 400) {
        ratingErrors[item.itemId] = '版本标识无效或缺失（400），正在重新同步版本号（草稿保留）。'
        try {
          const freshRaw = await apiGet<unknown>(`/admin/experiments/${encodeURIComponent(runId)}`)
          const fresh = parseExperimentDetail(freshRaw)
          const freshItem = fresh.items.find((entry) => entry.itemId === item.itemId)
          draft.baseRevision = freshItem?.myRating ? freshItem.myRating.revision : 1
        } catch {
          ratingErrors[item.itemId] = '版本标识无效或缺失（400），同步版本失败，草稿已保留。'
        }
        return
      }
      if (error.status === 409 && error.code === 'INVALID_TRANSITION') {
        ratingErrors[item.itemId] = '该明细当前状态不可评分（仅已完成明细可评），正在静默刷新状态。'
        void fetchDetailOnce(runId, { initial: false }).catch(() => undefined)
        return
      }
      if (error.status === 404) {
        closeDetail()
        pageNotice.value = '批次或明细不存在或无权访问（404），评分未提交。'
        void result.reload()
        return
      }
      if (error.status === 422) {
        const msgs = extractFieldErrors(error.details)
          .map((entry) => entry.message)
          .filter(Boolean)
        ratingErrors[item.itemId] = `评分参数校验失败：${msgs.join('；') || error.message}`
        return
      }
      if (error.status === 503 || error.status === 0) {
        const reqSuffix = error.requestId ? `（requestId: ${error.requestId}）` : ''
        ratingErrors[item.itemId] = `评分保存失败（${error.status || '网络错误'}）：${error.message}${reqSuffix}，草稿已保留。`
        return
      }
    }
    notifyApiError(error, '保存人工评分')
  } finally {
    draft.saving = false
  }
}

function ratingIdPreview(itemId: string, verdict: string): string {
  let sum = 0
  for (const ch of `${itemId}-${verdict}`) sum = (sum * 31 + ch.charCodeAt(0)) % 100000
  return String(700000 + sum)
}

function formatScoresText(scores: Rating['scores']): string {
  if (!scores) return '未填写分项计数'
  const parts: string[] = []
  if (scores.requiredPointsTotal !== null) parts.push(`必要要点 ${scores.requiredPointsHit ?? '—'}/${scores.requiredPointsTotal}`)
  if (scores.citationPairsTotal !== null) parts.push(`引用准确 ${scores.citationPairsCorrect ?? '—'}/${scores.citationPairsTotal}`)
  return parts.length ? parts.join('；') : '未填写分项计数'
}

function cleanRouteQuery(): void {
  try {
    const url = new URL(window.location.href)
    let changed = false
    for (const key of ['userId', 'sessionId', 'messageId', 'history']) {
      if (url.searchParams.has(key)) {
        url.searchParams.delete(key)
        changed = true
      }
    }
    if (changed) window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  } catch {
    // 非浏览器环境忽略地址栏清理失败。
  }
}

onMounted(() => {
  cleanRouteQuery()
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onUnmounted(() => {
  stopDetailPolling()
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Evaluation Bench"
      title="对比实验台"
      description="每个批次冻结题面、语料、模型与参数事实，按 B～F 分组对照；实验与正式问答、推荐、缺口及线上统计隔离，失败结果同样保留。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="openCreate">
          <AppIcon name="plus" :size="15" />
          新建实验批次
        </button>
      </template>
    </PageHeader>

    <div v-if="pageNotice" class="ex-page-notice" role="status">{{ pageNotice }}</div>

    <div class="ex-summary">
      <div class="ap-panel ex-stat"><span>批次总数</span><strong>{{ totalCount }}</strong><small>当前获授权可见批次</small></div>
      <div class="ap-panel ex-stat"><span>排队 / 运行中</span><strong>{{ runningCount }}</strong><small>沙盒未完成批次可取消</small></div>
      <div class="ap-panel ex-stat"><span>全部成功</span><strong>{{ succeededCount }}</strong><small>部分失败与失败批次不混入</small></div>
      <div class="ap-panel ex-stat ex-stat--wide"><span>隔离原则</span><strong>A 组仅离线</strong><small>在线只接受 B～F 且至少两组；不写入正式业务数据</small></div>
    </div>

    <div class="ap-toolbar">
      <AppIcon name="filter" :size="16" />
      <select v-model="statusFilter" class="select" aria-label="按状态筛选" @change="result.reload">
        <option value="">全部状态</option>
        <option v-for="(label, key) in RUN_STATUS_LABELS" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model="kindFilter" class="select" aria-label="按类型筛选" @change="result.reload">
        <option value="">全部类型</option>
        <option value="sandbox">沙盒隔离</option>
        <option value="offline">离线对照</option>
      </select>
      <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">应用筛选</button>
      <span class="ap-muted ex-filter-hint">切到“离线对照”可只读查看已归档含 A 组结果（若有）；盲测未解封前不显示真实组名与他人评分。</span>
    </div>

    <section class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>批次列表</h2>
          <p>按创建时间倒序查看冻结条件与执行状态；已取消批次保留历史，不覆盖既有评测集。</p>
        </div>
        <span class="ap-count">{{ totalCount }} 个批次</span>
      </div>
      <ApiState :state="result.state" :api-ids="['API-081', 'API-082', 'API-083', 'API-084', 'API-085']" hint="实验批次加载失败，请重试。" :rows="5" @retry="result.reload">
        <div v-if="experiments.length" class="table-scroll">
          <table class="data-table ex-table">
            <thead>
              <tr><th>实验批次</th><th>状态</th><th>类型 / 盲测</th><th>创建人</th><th>创建 / 完成时间</th><th>进度与调用</th><th><span class="sr-only">操作</span></th></tr>
            </thead>
            <tbody>
              <tr v-for="item in experiments" :key="item.runId">
                <td>
                  <strong>{{ item.question }}</strong>
                  <small class="ap-mono">#{{ item.runId }} · 预计调用 {{ item.estimatedCalls }} 次</small>
                </td>
                <td><StatusChip :label="RUN_STATUS_LABELS[item.status]" :tone="RUN_STATUS_TONES[item.status]" /></td>
                <td>
                  <StatusChip :label="KIND_LABELS[item.kind]" :tone="item.kind === 'sandbox' ? 'info' : 'gold'" />
                  <small>{{ item.groupMasked ? '盲测封存中' : item.blind ? '盲测已解封' : '非盲测' }}</small>
                </td>
                <td>{{ item.createdByName }}</td>
                <td>
                  {{ campusTime(item.createdAt) }}
                  <small>完成：{{ campusTime(item.finishedAt) }}</small>
                </td>
                <td>
                  <div class="ex-progress" :aria-label="`进度 ${item.progress}%`"><i :style="{ width: `${item.progress}%` }"></i></div>
                  <small>已完成/已结束 {{ item.succeededItemCount + item.failedItemCount + item.cancelledItemCount }}/{{ item.itemCount }} 列</small>
                </td>
                <td>
                  <div class="ex-actions">
                    <button type="button" class="btn btn-ghost btn-sm" @click="openDetail(item)">
                      <AppIcon name="eye" :size="14" />
                      查看详情
                    </button>
                    <button v-if="canCancel(item)" type="button" class="btn btn-ghost btn-sm ex-cancel" :disabled="busyId === item.runId" @click="cancelExperiment(item)">取消批次</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="flask" :size="32" class="empty-block__icon" />
          <h3>{{ kindFilter === 'offline' ? '暂无已归档离线批次' : '暂无可见实验批次' }}</h3>
          <p>可调整筛选条件，或先冻结语料与配置创建 B～F 至少两组对照批次。</p>
        </div>
      </ApiState>
      <div v-if="result.data.value && result.data.value.total > pageSize" class="ex-pager">
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page <= 1" @click="page -= 1; result.reload()">上一页</button>
        <span class="ap-muted">第 {{ page }} 页 / 共 {{ totalCount }} 条</span>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page * pageSize >= totalCount" @click="page += 1; result.reload()">下一页</button>
      </div>
      <p class="ap-note">
        <AppIcon name="shield" :size="15" />
        本页不读取线上热点、反馈或正确答案来动态补料；人工评分进入隔离的 experiment_ratings，不进入用户问答与线上统计。
      </p>
    </section>

    <div v-if="modalOpen" class="ap-layer" @click.self="modalOpen = false">
      <section class="ap-modal ex-create-modal" role="dialog" aria-modal="true" aria-label="新建实验批次">
        <header>
          <h2>新建实验批次</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭新建窗口" @click="modalOpen = false"><AppIcon name="x" :size="17" /></button>
        </header>
        <p class="ap-muted">请仅输入脱敏题面，勿夹带手机号、身份证号、学号、令牌或未脱敏个人信息；本页忽略路由上的账号/会话/历史参数。</p>
        <label class="field">
          <span>固定题面 <em class="ap-required">*</em></span>
          <textarea v-model="createForm.question" class="textarea" rows="3" maxlength="1000" placeholder="输入脱敏后的固定问题，不夹带标准答案。"></textarea>
          <small v-if="createErrors.question" class="ex-field-error">{{ createErrors.question }}</small>
        </label>
        <div class="ex-form-grid">
          <label class="field">
            <span>固定业务日期 asOf <em class="ap-required">*</em></span>
            <input v-model="createForm.asOf" class="input" type="date" />
            <small v-if="createErrors.asOf" class="ex-field-error">{{ createErrors.asOf }}</small>
          </label>
          <label class="field">
            <span>冻结语料快照 snapshotId <em class="ap-required">*</em></span>
            <input v-model="createForm.snapshotId" class="input ex-mono" type="text" placeholder="csnap_ 开头的快照标识" />
            <small v-if="createErrors.snapshotId" class="ex-field-error">{{ createErrors.snapshotId }}</small>
          </label>
        </div>
        <div class="ex-snapshot-bar">
          <button type="button" class="btn btn-ghost btn-sm" @click="syncSnapshotNow">同步最新快照</button>
          <span class="ap-muted">当前服务端最新快照：{{ latestSnapshot ? latestSnapshot.snapshotId : '—（请先刷新列表获取）' }}</span>
        </div>
        <fieldset class="ex-groups">
          <legend>对照分组（B～F 至少选两组，A 组仅允许离线归档只读查看）</legend>
          <label v-for="option in ARM_OPTIONS" :key="option.id" class="ex-group-check">
            <input v-model="createForm.groups" type="checkbox" :value="option.id" />
            <span>{{ option.label }}<small class="ex-arm-summary">{{ option.summary }}</small></span>
          </label>
          <small v-if="createErrors.groups" class="ex-field-error">{{ createErrors.groups }}</small>
        </fieldset>

        <section class="ex-run-preview" aria-label="运行前预览">
          <h3>运行前预览（预估口径）</h3>
          <div class="ex-conditions">
            <div><span>预计调用次数</span><strong>{{ previewEstimatedCalls }} 次</strong></div>
            <div><span>最大外部 LLM 调用次数上限</span><strong>{{ previewLlmLimit }} 次</strong></div>
            <div><span>计划模型推理调用总数上限</span><strong>{{ previewEstimatedCalls }} 次</strong></div>
            <div><span>生成模型标识</span><code>{{ runtimeDefaults?.modelId || '未配置模型标识' }}</code></div>
            <div><span>A07 参数版本</span><code>{{ runtimeDefaults?.configVersionNo != null ? `v${runtimeDefaults.configVersionNo}` : '—' }}</code></div>
            <div>
              <span>费用上限</span>
              <strong v-if="previewPricesConfigured">{{ formatNullableCost(previewCostValue) }}</strong>
              <code v-else>单价未配置，费用上限不可折算</code>
            </div>
          </div>
          <p class="ap-muted">向量空间须与当前发布语料嵌入模型一致，否则在线执行会按空间不匹配安全失败；提交后详情页展示服务端冻结权威预算。</p>
        </section>

        <p v-if="createWarning" class="ex-field-error ex-warning-block" role="alert">{{ createWarning }}</p>
        <p class="ap-muted">每组共享语料、模型、提示词与上下文规则；任何一项变化都必须新建批次。网络重试未改表单时复用同一 Idempotency-Key。</p>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="modalOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="createExperiment">{{ saving ? '提交中…' : '提交实验批次' }}</button>
        </footer>
      </section>
    </div>

    <div v-if="detailOpen" class="ap-layer" @click.self="closeDetail">
      <section class="ap-modal ex-detail-modal" role="dialog" aria-modal="true" aria-label="实验批次详情">
        <header>
          <div>
            <h2>{{ detail ? detail.question : '实验批次详情' }}</h2>
            <span class="ap-mono">#{{ activeRunId || '—' }}<template v-if="detail"> · {{ RUN_STATUS_LABELS[detail.status] }}</template></span>
          </div>
          <button type="button" class="ap-icon-button" aria-label="关闭详情窗口" @click="closeDetail"><AppIcon name="x" :size="17" /></button>
        </header>

        <div class="ex-notice-banner"><AppIcon name="shield" :size="15" /><span>{{ detail ? detail.notice : '实验结果仅用于算法对照与评测复盘，不作办事依据。' }}</span></div>
        <p v-if="previewMode" class="ap-muted">本地预览：以下展示本地示意数据，不调用真实接口、不包含真实金标。</p>
        <p v-if="detail?.blindNotice" class="ex-blind-banner">{{ detail.blindNotice }}</p>
        <p v-if="detail?.corpusDrifted === true" class="ex-blind-banner">本批次执行时线上已发布语料已偏离创建时快照，检索命中以实际快照 ID 为准。</p>
        <p v-if="pollWarning" class="ex-blind-banner" role="status">{{ pollWarning }}</p>

        <div v-if="detailLoading" class="ex-detail-loading"><AppIcon name="refresh" :size="20" /><span>正在读取固定条件、分组输出与人工评分…</span></div>
        <div v-else-if="detailError" class="ex-detail-error">
          <p>{{ detailError }}</p>
          <button type="button" class="btn btn-ghost btn-sm" @click="manualRefreshDetail">重新加载</button>
        </div>
        <template v-else-if="detail">
          <div class="ex-detail-toolbar">
            <StatusChip :label="RUN_STATUS_LABELS[detail.status]" :tone="RUN_STATUS_TONES[detail.status]" />
            <button type="button" class="btn btn-ghost btn-sm" @click="manualRefreshDetail">刷新详情</button>
            <button v-if="canCancel(detail)" type="button" class="btn btn-ghost btn-sm ex-cancel" :disabled="busyId === detail.runId" @click="cancelExperiment(detail)">取消批次</button>
          </div>

          <div v-if="detail.rerunInfo" class="ex-rerun-bar">
            <span>派生重跑批次 · 父批次 #{{ detail.rerunInfo.parentRunId }} · 实际重跑组：{{ detail.rerunInfo.targetGroups.join('、') }}</span>
            <button type="button" class="btn btn-ghost btn-sm" @click="openDetailById(detail.rerunInfo.parentRunId)">查看父批次</button>
          </div>

          <h3 class="ex-section-title">冻结条件</h3>
          <div class="ex-conditions">
            <div><span>固定业务日期 asOf</span><code>{{ detail.frozenSpec.asOf }}</code></div>
            <div><span>语料快照 ID</span><code>{{ detail.frozenSpec.snapshotId }}</code></div>
            <div><span>A07 参数版本</span><code>v{{ detail.frozenSpec.configVersionNo }}</code></div>
            <div><span>冻结参数摘要</span><code>{{ JSON.stringify(detail.frozenSpec.configSnapshot) }}</code></div>
            <div><span>提示词 / 澄清规则版本</span><code>{{ detail.frozenSpec.promptVersion }} / {{ detail.frozenSpec.clarifyRuleVersion }}</code></div>
            <div><span>生成模型标识（冻结请求）</span><code>{{ detail.frozenSpec.models.modelId || '未配置' }}</code></div>
            <div><span>向量嵌入模型空间</span><code>{{ detail.frozenSpec.corpus.embeddingModelId || '—' }}<template v-if="detail.frozenSpec.corpus.embeddingModelId === 'local-hash-v1'">（本地哈希替身）</template></code></div>
            <div><span>语料规模</span><code>{{ detail.frozenSpec.corpus.documentCount }} 篇文档 / {{ detail.frozenSpec.corpus.chunkCount }} 块</code></div>
            <div><span>对象身份</span><code>{{ detail.items[0]?.stageMetrics.frameEffective.audience || detail.frozenSpec.context.baseFrame.audience || '未限定' }}</code></div>
            <div><span>冻结组别 / 匿名方案</span><code>{{ detail.groupMasked ? detail.items.map((entry) => entry.armAlias).join('、') : (detail.groups.join('、') || '—') }}</code></div>
            <div><span>冻结预计调用数（权威值）</span><code>{{ detail.frozenSpec.budget.estimatedCalls }} 次</code></div>
            <div><span>冻结费用上限（权威值）</span><code>{{ detail.frozenSpec.budget.pricesConfigured ? formatNullableCost(detail.frozenSpec.budget.maxEstimatedCost, detail.frozenSpec.budget.currency) : '单价未配置，不可折算' }}</code></div>
          </div>
          <div class="ex-fixed-turns">
            <strong>固定上文</strong>
            <p v-if="!detail.frozenSpec.context.fixedTurns.length" class="ap-muted">无固定上文（单轮独立问题）</p>
            <p v-for="turn in detail.frozenSpec.context.fixedTurns" :key="turn.userSeq" class="ap-muted">#{{ turn.userSeq }} 问：{{ turn.question }} / 答：{{ turn.answer }}</p>
          </div>

          <h3 class="ex-section-title">方案列执行结果与评分（{{ detail.items.length }} 列）</h3>
          <div v-if="detail.items.length" class="ex-items">
            <article v-for="item in detail.items" :key="item.itemId" class="ex-item" :data-item-id="item.itemId">
              <header>
                <div class="ex-item-tags">
                  <StatusChip :label="item.groupLabel || item.armAlias" tone="gold" :dot="false" />
                  <span v-if="!detail.groupMasked && item.groupCode" class="ex-group-code">{{ item.groupCode }} 组</span>
                  <StatusChip :label="ITEM_STATUS_LABELS[item.status]" :tone="item.status === 'succeeded' ? 'ok' : item.status === 'failed' ? 'warn' : 'neutral'" />
                  <span v-if="item.outcome" class="ap-muted">终态：{{ OUTCOME_LABELS[item.outcome] }}</span>
                </div>
              </header>

              <p v-if="item.status === 'failed'" class="ex-error-line">
                失败原因码：<code>{{ item.errorCode || 'UNAVAILABLE' }}</code> — {{ item.stageMetrics.errorMessage || '该列执行失败' }}
              </p>
              <p class="ex-item__answer">{{ item.visibleAnswer || (item.status === 'succeeded' ? '—' : '（该列尚未产生最终回答）') }}</p>

              <div class="ex-metrics-strip">
                <span>检索耗时：{{ retrieveStageText(item) }}</span>
                <span>{{ firstCheckedSentenceText(item) }}</span>
                <span>总耗时：{{ item.status === 'succeeded' || isTerminalRunStatus(detail.status) ? formatNullableMs(item.stageMetrics.latencyMs) : '—' }}</span>
                <span>Token：{{ formatNullableNum(item.stageMetrics.usage.promptTokens, 0) }} / {{ formatNullableNum(item.stageMetrics.usage.completionTokens, 0) }} / {{ formatNullableNum(item.stageMetrics.usage.totalTokens, 0) }}</span>
                <span>费用：{{ formatNullableCost(item.stageMetrics.cost.amount, item.stageMetrics.cost.currency) }}</span>
                <span>引用数：{{ item.citationsSnapshot.citations.length }}</span>
              </div>

              <div class="ex-item-ops">
                <button type="button" class="btn btn-ghost btn-sm" :aria-expanded="expandedItems[item.itemId] === true" @click="toggleEvidence(item.itemId)">
                  证据与阶段详情
                </button>
                <button v-if="canRerunItem(item)" type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.itemId" @click="rerunSingleItem(item)">重跑此列</button>
              </div>

              <div v-if="expandedItems[item.itemId]" class="ex-drawer">
                <p v-if="item.citationsSnapshot.sentenceVerification === 'applied'" class="ex-verify-ok">已经句级证据校验的正文引用（仅保存在实验快照，非线上正式引用）。</p>
                <p v-else-if="item.citationsSnapshot.sentenceVerification === 'not_applied' || item.citationsSnapshot.citationSemantics === 'model_labels_unverified'" class="ex-verify-warn">模型输出角标未经过句级校验（未经句级证据校验，仅供对照诊断，不等同线上正式引用）。</p>

                <h4>候选快照（{{ item.citationsSnapshot.candidates.length }} 条）</h4>
                <p v-if="!item.citationsSnapshot.evidenceApplicable || item.groupCode === 'A'" class="ap-muted">本组无检索基线，检索指标不适用。</p>
                <p v-else-if="!item.citationsSnapshot.candidates.length" class="ap-muted">未产生候选快照。</p>
                <ul v-else class="ex-cand-list">
                  <li v-for="cand in item.citationsSnapshot.candidates" :key="cand.chunkId" class="ex-cand-item">
                    <div>
                      <strong>#{{ cand.rank }} · {{ RANK_KIND_LABELS[cand.rankKind] }}</strong>
                      <span class="ap-muted">（{{ cand.kept ? `入模编号 [${cand.inputRank ?? '—'}]` : (DROP_REASON_LABELS[cand.dropReason || ''] || cand.dropReason || '未入模') }}）</span>
                    </div>
                    <p class="ex-cand-scores">
                      vecRank={{ cand.vecRank ?? '—' }} / vecScore={{ formatNullableNum(cand.vecScore) }} ·
                      textRank={{ cand.textRank ?? '—' }} / textScore={{ formatNullableNum(cand.textScore) }} ·
                      rrfScore={{ formatNullableNum(cand.rrfScore) }} · rerankScore={{ formatNullableNum(cand.rerankScore) }}
                    </p>
                    <p class="ap-muted">{{ cand.docTitle }} · v{{ cand.versionNo }}<template v-if="cand.sectionTitle"> · {{ cand.sectionTitle }}</template> · 页码 {{ cand.pageNo ?? '—' }}<template v-if="cand.pageEnd">～{{ cand.pageEnd }}</template></p>
                    <p class="ex-cand-content">{{ cand.content }}</p>
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="chunkChecks[cand.chunkId]?.loading" @click="checkOnlineChunk(cand)">核对线上原文</button>
                    <p v-if="chunkChecks[cand.chunkId]?.text" :class="chunkChecks[cand.chunkId]?.mismatch ? 'ex-verify-warn' : 'ap-muted'">{{ chunkChecks[cand.chunkId]?.text }}</p>
                  </li>
                </ul>

                <h4>六阶段耗时</h4>
                <table class="data-table ex-stage-table">
                  <thead><tr><th>阶段</th><th>状态</th><th>耗时</th><th>说明</th></tr></thead>
                  <tbody>
                    <tr v-for="st in item.stageMetrics.stages" :key="st.stage">
                      <td>{{ STAGE_LABELS[st.stage] || st.stage }}</td>
                      <td>{{ STAGE_STATUS_LABELS[st.status] || st.status }}</td>
                      <td>{{ formatStageMs(st.status, st.ms) }}</td>
                      <td>{{ st.reason || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <section class="ex-rating-box" :aria-label="`评分区 ${item.itemId}`">
                <h4>人工评分与复核</h4>
                <p v-if="item.finalVerdict && !detail.groupMasked" class="ex-final-verdict">第三人仲裁结论：{{ VERDICT_LABELS[item.finalVerdict] }}</p>
                <p v-if="detail.groupMasked && item.needsArbitration" class="ex-verify-warn">当前存在分歧提示，待第三人仲裁（盲测期间不展示他人结论值）。</p>
                <p v-if="item.ratings.length" class="ex-rating-list">
                  <span v-for="r in item.ratings" :key="r.id" class="ex-rating-row">
                    {{ VERDICT_LABELS[r.verdict] }}（复核人 {{ r.reviewerId }} · {{ formatScoresText(r.scores) }} · {{ campusTime(r.createdAt) }} · rev {{ r.revision }}）：{{ r.reason }}
                  </span>
                </p>

                <template v-if="item.status === 'succeeded'">
                  <div class="ex-rate-form">
                    <label class="field">
                      <span>判定结论</span>
                      <select v-model="draftOf(item).verdict" class="select" aria-label="人工判定 verdict" @change="markDraftDirty(draftOf(item))">
                        <option value="" disabled>请选择判定结论</option>
                        <option v-for="opt in VERDICT_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                      </select>
                    </label>
                    <label class="field">
                      <span>评分理由 / 判错理由（必填）</span>
                      <textarea v-model="draftOf(item).reason" class="textarea" rows="2" maxlength="1000" aria-label="评分理由" placeholder="填写判错理由、要点核对或仲裁说明" @input="markDraftDirty(draftOf(item))"></textarea>
                    </label>
                    <div class="ex-score-grid">
                      <label class="field"><span>必要要点总数</span><input v-model="draftOf(item).requiredPointsTotal" class="input" inputmode="numeric" aria-label="必要要点总数" @input="markDraftDirty(draftOf(item))" /></label>
                      <label class="field"><span>必要要点命中</span><input v-model="draftOf(item).requiredPointsHit" class="input" inputmode="numeric" aria-label="必要要点命中" @input="markDraftDirty(draftOf(item))" /></label>
                      <label class="field"><span>引用对总数</span><input v-model="draftOf(item).citationPairsTotal" class="input" inputmode="numeric" aria-label="引用对总数" @input="markDraftDirty(draftOf(item))" /></label>
                      <label class="field"><span>引用正确对数</span><input v-model="draftOf(item).citationPairsCorrect" class="input" inputmode="numeric" aria-label="引用正确对数" @input="markDraftDirty(draftOf(item))" /></label>
                    </div>
                    <div class="ex-rate-actions">
                      <button type="button" class="btn btn-primary btn-sm" :disabled="draftOf(item).saving" @click="submitRating(item)">{{ draftOf(item).saving ? '保存中…' : '保存评分' }}</button>
                      <span v-if="draftOf(item).baseRevision > 1 || item.myRating" class="ap-muted">当前提交基准评分 revision：{{ draftOf(item).baseRevision }}</span>
                    </div>
                    <p v-if="ratingErrors[item.itemId]" class="ex-field-error" role="alert">{{ ratingErrors[item.itemId] }}</p>
                  </div>
                </template>
                <p v-else class="ap-muted">仅已完成（succeeded）明细可提交人工评分；失败与取消列保留原状态。</p>
              </section>
            </article>
          </div>
          <div v-else class="ex-no-items">
            <AppIcon name="flask" :size="24" />
            <p>接口已返回详情，但没有可展示的明细行；请检查筛选或稍后刷新。</p>
          </div>
        </template>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="closeDetail">关闭</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.ex-summary {
  display: grid;
  grid-template-columns: 0.7fr 0.7fr 0.7fr 1.5fr;
  gap: 0.65rem;
  margin-bottom: 0.85rem;
}

.ex-stat {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  padding: 0.72rem 0.85rem;
}

.ex-stat span {
  color: var(--muted);
  font-size: 0.65rem;
}

.ex-stat strong {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 1.15rem;
}

.ex-stat--wide strong {
  font-family: var(--font-sans, inherit);
  font-size: 0.88rem;
}

.ex-stat small {
  color: var(--muted);
  font-size: 0.6rem;
  line-height: 1.5;
}

.ex-filter-hint {
  margin-left: auto;
  max-width: 27rem;
}

.ex-page-notice {
  margin-bottom: 0.7rem;
  padding: 0.55rem 0.75rem;
  border-radius: 8px;
  background: var(--surface-soft);
  color: var(--ink);
  font-size: 0.72rem;
}

.ex-table {
  min-width: 60rem;
}

.ex-table strong {
  display: block;
  max-width: 22rem;
  color: var(--ink);
  font-size: 0.73rem;
  line-height: 1.55;
}

.ex-table small {
  display: block;
  margin-top: 2px;
  color: var(--muted);
  font-size: 0.62rem;
  line-height: 1.5;
}

.ex-progress {
  width: 6.2rem;
  height: 0.4rem;
  overflow: hidden;
  border-radius: 99px;
  background: #ebe4d6;
}

.ex-progress i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--forest);
}

.ex-pager {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  padding: 0.6rem 0 0.2rem;
}

.ex-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.12rem;
}

.ex-cancel {
  color: var(--danger);
}

.ex-form-grid {
  display: grid;
  grid-template-columns: 0.75fr 1.25fr;
  gap: 0 0.7rem;
}

.ex-mono {
  font-family: var(--font-mono);
  font-size: 0.7rem;
}

.ex-snapshot-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin: 0 0 0.6rem;
}

.ex-snapshot-bar .ap-muted {
  font-size: 0.64rem;
  overflow-wrap: anywhere;
}

.ex-groups {
  display: grid;
  gap: 0.4rem;
  margin: 0 0 0.55rem;
  padding: 0.65rem;
  border: 1px solid var(--line);
  border-radius: 9px;
}

.ex-groups legend {
  padding: 0 0.3rem;
  color: var(--ink-soft);
  font-size: 0.68rem;
}

.ex-group-check {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  color: var(--ink-soft);
  font-size: 0.7rem;
  cursor: pointer;
}

.ex-arm-summary {
  display: block;
  color: var(--muted);
  font-size: 0.62rem;
}

.ex-run-preview {
  margin: 0.5rem 0;
  padding: 0.6rem;
  border: 1px dashed var(--line);
  border-radius: 9px;
  background: var(--surface-soft);
}

.ex-run-preview h3 {
  margin: 0 0 0.4rem;
  font-size: 0.76rem;
}

.ex-field-error {
  display: block;
  color: var(--danger);
  font-size: 0.66rem;
  line-height: 1.5;
}

.ex-warning-block {
  padding: 0.45rem 0.6rem;
  border-radius: 7px;
  background: #fff5f2;
}

.ex-detail-modal {
  width: min(64rem, 100%);
}

.ex-detail-modal > header > div {
  display: grid;
  gap: 0.2rem;
}

.ex-detail-modal > header h2 {
  line-height: 1.45;
}

.ex-detail-modal > footer {
  margin-top: 1rem;
  padding-top: 0.75rem;
  border-top: 1px solid var(--line);
}

.ex-notice-banner {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin-bottom: 0.5rem;
  padding: 0.55rem 0.7rem;
  border-radius: 8px;
  background: #eef5ee;
  color: var(--forest);
  font-size: 0.72rem;
  font-weight: 600;
}

.ex-blind-banner {
  margin: 0.35rem 0;
  padding: 0.5rem 0.65rem;
  border-radius: 8px;
  background: #fbf4e4;
  color: #7a5a16;
  font-size: 0.68rem;
}

.ex-detail-toolbar {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0.4rem 0 0.6rem;
}

.ex-rerun-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
  padding: 0.5rem 0.65rem;
  border-radius: 8px;
  background: var(--surface-soft);
  font-size: 0.68rem;
}

.ex-detail-loading,
.ex-detail-error {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  padding: 1rem;
  border-radius: 10px;
  background: var(--surface-soft);
  color: var(--ink-soft);
  font-size: 0.72rem;
}

.ex-detail-loading svg {
  animation: ex-spin 1.1s linear infinite;
}

@keyframes ex-spin {
  to {
    transform: rotate(360deg);
  }
}

.ex-section-title {
  margin: 1.05rem 0 0.45rem;
  color: var(--ink);
  font-size: 0.82rem;
}

.ex-conditions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.4rem;
}

.ex-conditions div {
  display: grid;
  gap: 0.2rem;
  padding: 0.5rem 0.6rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fffef9;
}

.ex-conditions span {
  color: var(--muted);
  font-size: 0.6rem;
}

.ex-conditions code,
.ex-conditions strong {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.64rem;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.ex-fixed-turns {
  margin-top: 0.45rem;
  font-size: 0.68rem;
}

.ex-items {
  display: grid;
  gap: 0.55rem;
}

.ex-item {
  padding: 0.7rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fffef9;
}

.ex-item > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.45rem;
}

.ex-item-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.ex-group-code {
  font-family: var(--font-mono);
  font-size: 0.66rem;
  color: var(--ink-soft);
}

.ex-error-line {
  margin: 0.3rem 0;
  padding: 0.4rem 0.5rem;
  border-radius: 6px;
  background: #fff2ee;
  color: var(--danger);
  font-size: 0.68rem;
}

.ex-item__answer {
  margin-top: 0.3rem;
  color: var(--ink-soft);
  font-size: 0.72rem;
  line-height: 1.7;
  white-space: pre-wrap;
}

.ex-metrics-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem 0.8rem;
  margin-top: 0.45rem;
  color: var(--muted);
  font-size: 0.62rem;
}

.ex-item-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.45rem;
}

.ex-drawer {
  margin-top: 0.5rem;
  padding: 0.6rem;
  border-radius: 8px;
  background: var(--surface-soft);
}

.ex-drawer h4 {
  margin: 0.5rem 0 0.3rem;
  font-size: 0.72rem;
}

.ex-verify-ok {
  color: var(--forest);
  font-size: 0.66rem;
}

.ex-verify-warn {
  color: #7a5a16;
  font-size: 0.66rem;
}

.ex-cand-list {
  display: grid;
  gap: 0.4rem;
  margin: 0.3rem 0;
  padding: 0;
  list-style: none;
}

.ex-cand-item {
  padding: 0.5rem;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #fff;
  font-size: 0.66rem;
}

.ex-cand-scores,
.ex-cand-content {
  margin: 0.25rem 0;
  overflow-wrap: anywhere;
}

.ex-cand-content {
  color: var(--ink-soft);
  line-height: 1.6;
  white-space: pre-wrap;
}

.ex-stage-table {
  font-size: 0.64rem;
}

.ex-rating-box {
  margin-top: 0.6rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
}

.ex-rating-box h4 {
  margin: 0 0 0.35rem;
  font-size: 0.73rem;
}

.ex-final-verdict {
  color: var(--forest);
  font-size: 0.68rem;
  font-weight: 600;
}

.ex-rating-list {
  display: grid;
  gap: 0.25rem;
  margin: 0.3rem 0;
}

.ex-rating-row {
  display: block;
  color: var(--ink-soft);
  font-size: 0.65rem;
  line-height: 1.5;
}

.ex-rate-form {
  display: grid;
  gap: 0.4rem;
  margin-top: 0.5rem;
}

.ex-rate-form .input,
.ex-rate-form .select {
  padding: 0.42rem 0.5rem;
  font-size: 0.67rem;
}

.ex-score-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.4rem;
}

.ex-score-grid .field span {
  font-size: 0.6rem;
}

.ex-rate-actions {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}

.ex-no-items {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.75rem;
  border-radius: 9px;
  background: var(--surface-soft);
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.65;
}

@media (max-width: 900px) {
  .ex-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ex-filter-hint {
    margin-left: 0;
    flex-basis: 100%;
    max-width: none;
  }
}

@media (max-width: 600px) {
  .ex-form-grid,
  .ex-conditions,
  .ex-score-grid {
    grid-template-columns: 1fr;
  }
}
</style>
