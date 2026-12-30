<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPatch, apiPost } from '@/api/http'
import {
  formatNullableMs,
  formatNullableNumber,
  mapTraceSummary,
  type TraceSummaryView,
} from '@/api/statsTrace'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import {
  PREVIEW_QA_RECORDS,
  PREVIEW_QUALITY_FLAGS,
  PREVIEW_TRACE_CANDIDATES,
  PREVIEW_TRACE_STAGES,
  type AdminAnswerRecord,
} from '@/data/adminFixtures'
import { useDocumentTopics } from '@/composables/useDocumentTopics'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

type MarkReason = 'inaccurate' | 'incomplete' | 'off_topic' | 'bad_citation'
type ChipTone = 'ok' | 'warn' | 'danger' | 'info' | 'neutral'

interface ReviewRecord {
  id: string
  questionId: string
  userId: string
  question: string
  answer: string
  topicId: string | null
  outcome: string | null
  status: string
  satisfaction: 'up' | 'down' | null
  sessionDeleted: boolean
  createdAt: string
  userLabel: string
  citationCount?: number
  latencyMs?: number
  flagged?: boolean
  stages?: Record<string, number>
}

interface ReviewFlag {
  id: string
  messageId: string
  adminId: string
  reason: string
  note: string | null
  status: string
  resolvedBy: string | null
  resolvedAt: string | null
  createdAt: string
  updatedAt: string
  revision: number | null
  question: string
}

interface ReviewCitation {
  id: string
  messageId: string
  chunkId: string | null
  documentId: string
  versionNo: number | null
  docTitle: string
  sectionTitle: string | null
  pageStart: number | null
  pageEnd: number | null
  excerpt: string
  rank: number | null
  score: number | null
  createdAt: string
}

interface ReviewCorrection {
  id: string
  messageId: string
  userId: string
  kind: string
  content: string
  status: string
  handledBy: string | null
  handledAt: string | null
  resolution: string | null
  createdAt: string
  updatedAt: string
  revision: number | null
}

interface ReviewDetail extends ReviewRecord {
  citations: ReviewCitation[]
  qualityMarks: ReviewFlag[]
  corrections: ReviewCorrection[]
}

type TraceView = TraceSummaryView

const auth = useAuthStore()
const { topics, topicLabel: findTopic, topicError, loadTopics } = useDocumentTopics(auth.isPreview)
const activeTab = ref<'records' | 'marks'>('records')
const keyword = ref('')
const appliedKeyword = ref('')
const outcome = ref('')
const satisfaction = ref('')
const topicId = ref('')
const page = ref(1)
const pageSize = 8
const selected = ref<ReviewRecord | null>(null)
const selectedTab = ref<'trace' | 'answer'>('trace')
const markDialogOpen = ref(false)
const marking = ref(false)
const markReason = ref<MarkReason>('inaccurate')
const markNote = ref('')
const resolvingId = ref('')
const selectedMarkId = ref('')
let markAttempt: { signature: string; key: string } | undefined

const OUTCOME_LABELS: Record<string, string> = {
  answered: '已回答',
  partial: '部分回答',
  clarify: '需澄清',
  refused: '拒答',
  unsupported: '证据不足',
}

const OUTCOME_TONES: Record<string, ChipTone> = {
  answered: 'ok',
  partial: 'warn',
  clarify: 'info',
  refused: 'neutral',
  unsupported: 'danger',
}

const MARK_REASON_OPTIONS: Array<{ value: MarkReason; label: string }> = [
  { value: 'inaccurate', label: '内容不准确' },
  { value: 'incomplete', label: '回答不完整' },
  { value: 'off_topic', label: '偏离主题' },
  { value: 'bad_citation', label: '引用不当' },
]

const REASON_LABELS: Record<string, string> = {
  inaccurate: '内容不准确',
  incomplete: '回答不完整',
  off_topic: '偏离主题',
  bad_citation: '引用不当',
  unsupported: '缺少依据',
  outdated: '信息已过期',
  other: '其他',
}

const SATISFACTION_LABELS: Record<string, string> = { up: '有帮助', down: '没帮助' }

function toRecord(payload: unknown): Record<string, unknown> {
  return payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function nullableInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : null
}

function nullableText(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function normalizeOutcome(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function mapRealRecord(item: Record<string, unknown>, index: number): ReviewRecord {
  const messageId = text(item.messageId) || String(item.id ?? `record-${index + 1}`)
  const userId = text(item.userId) || String(item.userId ?? '')
  const satisfaction = item.satisfaction === 'up' || item.satisfaction === 'down' ? item.satisfaction : null
  return {
    id: messageId,
    questionId: text(item.questionId),
    userId,
    question: text(item.question),
    answer: text(item.answer),
    topicId: nullableText(item.topicId),
    outcome: normalizeOutcome(item.outcome),
    status: text(item.status),
    satisfaction,
    sessionDeleted: item.sessionDeleted === true,
    createdAt: text(item.createdAt),
    userLabel: `用户 #${userId || '—'}`,
  }
}

function mapPreviewRecord(item: AdminAnswerRecord, index: number): ReviewRecord {
  const raw = item as unknown as Record<string, unknown>
  return {
    id: String(raw.id ?? `record-${index + 1}`),
    questionId: '',
    userId: '',
    question: text(raw.question),
    answer: text(raw.answer),
    topicId: nullableText(raw.topicId),
    outcome: normalizeOutcome(raw.outcome),
    status: 'done',
    satisfaction: raw.satisfaction === 'up' || raw.satisfaction === 'down' ? raw.satisfaction : null,
    sessionDeleted: false,
    createdAt: text(raw.createdAt),
    userLabel: text(raw.userLabel) || '预览用户',
    citationCount: Number(raw.citationCount ?? 0),
    latencyMs: Number(raw.latencyMs ?? 0),
    flagged: Boolean(raw.flagged),
    stages: toRecord(raw.stages) as Record<string, number>,
  }
}

function mapRealFlag(item: Record<string, unknown>, index: number): ReviewFlag {
  return {
    id: String(item.id ?? `mark-${index + 1}`),
    messageId: text(item.messageId),
    adminId: text(item.adminId),
    reason: text(item.reason),
    note: nullableText(item.note),
    status: text(item.status),
    resolvedBy: nullableText(item.resolvedBy),
    resolvedAt: nullableText(item.resolvedAt),
    createdAt: text(item.createdAt),
    updatedAt: text(item.updatedAt),
    revision: nullableInt(item.revision),
    question: '',
  }
}

function mapPreviewFlag(item: Record<string, unknown>, index: number): ReviewFlag {
  return {
    id: String(item.id ?? `mark-${index + 1}`),
    messageId: text(item.messageId),
    adminId: '',
    reason: text(item.reason),
    note: nullableText(item.note) ?? nullableText(item.description),
    status: item.status === 'resolved' ? 'resolved' : 'open',
    resolvedBy: null,
    resolvedAt: null,
    createdAt: text(item.createdAt),
    updatedAt: text(item.updatedAt),
    revision: null,
    question: text(item.question),
  }
}

function mapCitation(item: Record<string, unknown>, index: number): ReviewCitation {
  return {
    id: String(item.id ?? `citation-${index + 1}`),
    messageId: text(item.messageId),
    chunkId: nullableText(item.chunkId),
    documentId: text(item.documentId),
    versionNo: nullableInt(item.versionNo),
    docTitle: text(item.docTitle),
    sectionTitle: nullableText(item.sectionTitle),
    pageStart: nullableInt(item.pageStart),
    pageEnd: nullableInt(item.pageEnd),
    excerpt: text(item.excerpt),
    rank: nullableInt(item.rank),
    score: typeof item.score === 'number' && Number.isFinite(item.score) ? item.score : null,
    createdAt: text(item.createdAt),
  }
}

function mapCorrection(item: Record<string, unknown>, index: number): ReviewCorrection {
  return {
    id: String(item.id ?? `correction-${index + 1}`),
    messageId: text(item.messageId),
    userId: text(item.userId),
    kind: text(item.kind),
    content: text(item.content),
    status: text(item.status),
    handledBy: nullableText(item.handledBy),
    handledAt: nullableText(item.handledAt),
    resolution: nullableText(item.resolution),
    createdAt: text(item.createdAt),
    updatedAt: text(item.updatedAt),
    revision: nullableInt(item.revision),
  }
}

const recordsResult = useApiData<{ items: ReviewRecord[]; total: number }>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    let rows = PREVIEW_QA_RECORDS.map((record, index) => mapPreviewRecord(record, index))
    rows = rows.filter(
      (record) =>
        (!query || record.question.toLowerCase().includes(query) || record.userLabel.toLowerCase().includes(query) || record.id.includes(query)) &&
        (!outcome.value || record.outcome === outcome.value) &&
        (!satisfaction.value || (satisfaction.value === 'none' ? record.satisfaction === null : record.satisfaction === satisfaction.value)) &&
        (!topicId.value || record.topicId === topicId.value),
    )
    const start = (page.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }
  const params = new URLSearchParams({ page: String(page.value), pageSize: String(pageSize) })
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  if (outcome.value) params.set('outcome', outcome.value)
  if (satisfaction.value) params.set('satisfaction', satisfaction.value)
  if (topicId.value.trim()) params.set('topicId', topicId.value.trim())
  const payload = await apiGet<unknown>(`/admin/qa-records?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(mapRealRecord)
  const rawTotal = toRecord(payload).total
  const total = typeof rawTotal === 'number' && Number.isFinite(rawTotal) ? rawTotal : items.length
  return { items, total }
})

const records = computed(() => recordsResult.data.value?.items ?? [])
const total = computed(() => recordsResult.data.value?.total ?? 0)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

const flagPage = ref(1)
const flagsResult = useApiData<{items: ReviewFlag[]; total: number}>(async () => {
  if (auth.isPreview) {
    const items = PREVIEW_QUALITY_FLAGS.map((flag, index) =>
      mapPreviewFlag(flag as unknown as Record<string, unknown>, index),
    )
    return { items, total: items.length }
  }
  const payload = await apiGet<unknown>(`/admin/quality-marks?page=${flagPage.value}&pageSize=100`)
  const items = extractItems<Record<string, unknown>>(payload).map(mapRealFlag)
  const count = toRecord(payload).total
  return { items, total: typeof count === 'number' ? count : items.length }
})
const flags = computed(() => flagsResult.data.value?.items ?? [])
const flagPages = computed(() => Math.ceil((flagsResult.data.value?.total ?? 0) / 100))
const openFlagCount = computed(() => flags.value.filter((flag) => flag.status === 'open').length)

const detailResult = useApiData<ReviewDetail>(
  async () => {
    const record = selected.value
    if (!record) throw new Error('未选择问答记录')
    const payload = await apiGet<unknown>(`/admin/qa-records/${encodeURIComponent(record.id)}`)
    const raw = toRecord(payload)
    const base = mapRealRecord(raw, 0)
    const citations = Array.isArray(raw.citations)
      ? raw.citations.filter(isRecord).map(mapCitation)
      : []
    const qualityMarks = Array.isArray(raw.qualityMarks)
      ? raw.qualityMarks.filter(isRecord).map(mapRealFlag)
      : []
    const corrections = Array.isArray(raw.corrections)
      ? raw.corrections.filter(isRecord).map(mapCorrection)
      : []
    return { ...base, citations, qualityMarks, corrections }
  },
  { immediate: false },
)
const selectedDetail = computed(() => {
  const detail = detailResult.data.value
  return detail && selected.value && detail.id === selected.value.id ? detail : null
})
const displayedRecord = computed(() => selectedDetail.value ?? selected.value)
const selectedFlagged = computed(() =>
  auth.isPreview
    ? Boolean(selected.value?.flagged)
    : Boolean(selectedDetail.value?.qualityMarks.length),
)
const citationDisplay = computed(() => {
  if (auth.isPreview) return selected.value?.citationCount ?? '—'
  return selectedDetail.value ? selectedDetail.value.citations.length : '—'
})

const traceResult = useApiData<TraceView>(
  async () => {
    const record = selected.value
    if (!record) throw new Error('未选择问答记录')
    if (!auth.isPreview) {
      const payload = await apiGet<unknown>(`/admin/qa-records/${encodeURIComponent(record.id)}/trace`)
      return mapTraceSummary(payload)
    }
    return mapTraceSummary({
      messageId: record.id,
      status: record.status,
      outcome: record.outcome,
      path: 'rag',
      completeness: 'full',
      latencyMs: record.latencyMs ?? null,
      stages: PREVIEW_TRACE_STAGES.map((stage) => ({
        stage: stage.key,
        status: 'completed',
        ms: Math.round((record.stages?.[stage.key] ?? stage.ms) || 0),
        degraded: false,
        reason: null,
      })),
      candidates: PREVIEW_TRACE_CANDIDATES.map((candidate, index) => ({
        chunkId: `preview-${index + 1}`,
        docTitle: candidate.doc,
        vecRank: candidate.vectorRank,
        textRank: candidate.lexicalRank,
        rrfScore: candidate.rrf,
        rerankScore: candidate.rerank,
        rerankRank: candidate.rank,
        kept: candidate.kept,
        cited: candidate.kept,
        citationRanks: candidate.kept ? [candidate.rank] : [],
      })),
    })
  },
  { immediate: false },
)

const traceSummary = computed(() => traceResult.data.value)
const maxStageMs = computed(() => Math.max(1, ...(traceSummary.value?.stages ?? []).map((stage) => stage.ms ?? 0)))
const selectedStageTotal = computed(() =>
  (traceSummary.value?.stages ?? []).reduce((sum, stage) => sum + (stage.ms ?? 0), 0),
)
const verifyReasonEntries = computed(() => Object.entries(traceSummary.value?.blockedReasons ?? {}))

function outcomeLabel(value: string | null): string {
  return value ? OUTCOME_LABELS[value] ?? value : '未终态'
}

function outcomeTone(value: string | null): ChipTone {
  return value ? OUTCOME_TONES[value] ?? 'neutral' : 'neutral'
}

function topicLabel(value: string | null): string {
  if (!value) return '—'
  return findTopic(value) ?? '—'
}

function reasonLabel(value: string): string {
  return REASON_LABELS[value] ?? (value || '—')
}

function search(): void {
  appliedKeyword.value = keyword.value.trim()
  page.value = 1
  recordsResult.reload()
}

function reset(): void {
  keyword.value = ''
  appliedKeyword.value = ''
  outcome.value = ''
  satisfaction.value = ''
  topicId.value = ''
  page.value = 1
  recordsResult.reload()
}

function goPage(next: number): void {
  if (next === page.value || next < 1 || next > totalPages.value) return
  page.value = next
  recordsResult.reload()
}

function openRecord(record: ReviewRecord): void {
  selected.value = record
  selectedMarkId.value = ''
  traceResult.data.value = null
  if (auth.isPreview) {
    selectedTab.value = 'trace'
    void traceResult.reload()
  } else {
    // 真实模式默认展示回答详情；检索链路在管理员切到该页签时懒加载并留痕。
    selectedTab.value = 'answer'
    void detailResult.reload()
  }
}

function selectDrawerTab(tab: 'trace' | 'answer'): void {
  selectedTab.value = tab
  if (tab === 'trace' && !traceResult.state.loading) {
    void traceResult.reload()
  }
}

function closeRecord(): void {
  selected.value = null
  traceResult.data.value = null
}

function openMarkDialog(): void {
  markReason.value = 'inaccurate'
  markNote.value = ''
  markDialogOpen.value = true
}

async function submitMark(): Promise<void> {
  const record = selected.value
  if (!record || marking.value) return
  if (!MARK_REASON_OPTIONS.some((option) => option.value === markReason.value)) {
    ElMessage.warning('请选择有效的标记原因')
    return
  }
  const note = markNote.value.trim()
  if (note.length > 1000) {
    ElMessage.warning('说明不能超过 1000 个字符')
    return
  }
  const payload: { reason: MarkReason; note?: string } = { reason: markReason.value }
  if (note) payload.note = note
  if (auth.isPreview) {
    const next: ReviewFlag = {
      id: `mark-preview-${Date.now()}`,
      messageId: record.id,
      adminId: 'preview-admin',
      reason: markReason.value,
      note: note || '预览示例标记',
      status: 'open',
      resolvedBy: null,
      resolvedAt: null,
      createdAt: '2026-12-22 11:05',
      updatedAt: '2026-12-22 11:05',
      revision: 1,
      question: record.question,
    }
    flagsResult.data.value = { items: [next, ...flags.value], total: flags.value.length + 1 }
    const target = records.value.find((item) => item.id === record.id)
    if (target) target.flagged = true
    selected.value = { ...record, flagged: true }
    markDialogOpen.value = false
    ElMessage.success('本地预览：已模拟标记为低质量回答')
    return
  }
  const signature = JSON.stringify([record.id, payload.reason, payload.note ?? null])
  if (markAttempt?.signature !== signature) {
    markAttempt = { signature, key: createUuid() }
  }
  const idempotencyKey = markAttempt.key
  marking.value = true
  try {
    const created = await apiPost<Record<string, unknown>>(
      `/admin/qa-records/${encodeURIComponent(record.id)}/mark`,
      payload,
      { headers: { 'Idempotency-Key': idempotencyKey } },
    )
    markAttempt = undefined
    const createdId = created && created.id != null ? String(created.id) : ''
    markDialogOpen.value = false
    selectedMarkId.value = createdId
    flagPage.value = 1
    selected.value = null
    activeTab.value = 'marks'
    await Promise.all([recordsResult.reload(), flagsResult.reload()])
    ElMessage.success('已标记为低质量回答')
  } catch (error) {
    notifyApiError(error, '标记低质量回答')
  } finally {
    marking.value = false
  }
}

async function resolveFlag(flag: ReviewFlag): Promise<void> {
  if (resolvingId.value) return
  const status = flag.status === 'open' ? 'resolved' : 'open'
  const action = status === 'resolved' ? '标记已处理' : '重新打开'
  if (auth.isPreview) {
    flag.status = status
    return
  }
  if (!flag.revision || !/^[1-9]\d*$/.test(flag.id)) {
    ElMessage.warning('标记信息不完整，请刷新后重试')
    return
  }
  resolvingId.value = flag.id
  try {
    const { value } = await ElMessageBox.prompt('请填写处理依据（最多 1000 字）', action, {
      inputType: 'textarea', confirmButtonText: action, cancelButtonText: '取消',
      inputValidator: text => Boolean(text?.trim()) && text.trim().length <= 1000,
      inputErrorMessage: '请填写 1 到 1000 字的处理依据',
    })
    await apiPatch(`/admin/quality-marks/${flag.id}`, { status, note: value.trim() }, {
      headers: { 'If-Match': String(flag.revision) },
    })
    ElMessage.success(status === 'resolved' ? '已标记为已处理' : '已重新打开')
    await Promise.all([flagsResult.reload(), recordsResult.reload()])
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    if (error instanceof ApiError && error.status === 409) {
      await flagsResult.reload()
      ElMessage.warning('标记状态已变化，请核对最新记录后再操作')
    } else notifyApiError(error, action)
  } finally {
    resolvingId.value = ''
  }
}

function formatMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`
}

function formatScore(value: number | null): string {
  return formatNullableNumber(value, 3)
}

function formatRank(value: number | null): string {
  return value == null ? '—' : `#${value}`
}

function stageMsLabel(ms: number | null, status: string): string {
  if (ms !== null) return formatNullableMs(ms)
  if (status === 'skipped') return '跳过'
  return '未采集'
}

function stageBarWidth(ms: number | null): string {
  if (ms === null || ms <= 0) return '0%'
  return `${Math.max(4, Math.round((ms / maxStageMs.value) * 100))}%`
}

function stageTone(status: string, degraded: boolean): ChipTone {
  if (status === 'error' || degraded) return 'warn'
  if (status === 'skipped') return 'info'
  if (status === 'cancelled' || status === 'unknown') return 'neutral'
  return 'ok'
}

function formatTokenCount(value: number | null): string {
  return value == null ? '—' : String(value)
}
</script>

<template>
  <div class="review-page">
    <PageHeader
      eyebrow="Quality assurance"
      title="问答审计"
      description="以终态、引用与可读的链路片段回看每次回答。审计视图不提供改写原始问答的入口，低质量标记另行跟进。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="activeTab === 'records' ? recordsResult.reload() : flagsResult.reload()">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
      </template>
    </PageHeader>

    <div class="review-tabs">
      <button type="button" :class="{ 'is-active': activeTab === 'records' }" @click="activeTab = 'records'">
        <AppIcon name="activity" :size="15" />
        问答记录
      </button>
      <button type="button" :class="{ 'is-active': activeTab === 'marks' }" @click="activeTab = 'marks'; flagsResult.reload()">
        <AppIcon name="flag" :size="15" />
        低质量标记
        <span v-if="openFlagCount" class="tab-badge">{{ openFlagCount }}</span>
      </button>
    </div>

    <template v-if="activeTab === 'records'">
      <section class="panel review-filter-panel">
        <form class="review-filters" @submit.prevent="search">
          <div class="filter-search">
            <AppIcon name="search" :size="16" />
            <input v-model="keyword" type="search" placeholder="搜索问题、用户标识或消息 ID" aria-label="搜索问答记录" />
          </div>
          <select v-model="outcome" class="select" aria-label="回答终态" @change="search">
            <option value="">全部回答终态</option>
            <option v-for="(label, value) in OUTCOME_LABELS" :key="value" :value="value">{{ label }}</option>
          </select>
          <select v-model="satisfaction" class="select" aria-label="用户反馈" @change="search">
            <option value="">全部用户反馈</option>
            <option value="up">有帮助</option>
            <option value="down">没帮助</option>
            <option value="none">未评价</option>
          </select>
        <select v-model="topicId" class="select" aria-label="筛选主题" @change="search">
          <option value="">全部主题</option>
          <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
        </select>
        <button v-if="topicError" type="button" class="btn btn-ghost btn-sm" @click="loadTopics">重新加载主题</button>
          <button type="button" class="btn btn-ghost btn-sm" @click="reset">
            <AppIcon name="x" :size="14" />
            重置
          </button>
        </form>
      </section>

      <section class="panel review-table-panel">
        <div class="review-table-head">
          <div>
            <h2>回答记录</h2>
            <p>只展示完成处理后的问答结果；敏感凭据、原始文档全文与模型提示词不在审计列表中返回。</p>
          </div>
          <span class="result-count">{{ total }} 条记录</span>
        </div>
        <ApiState :state="recordsResult.state" :api-ids="['API-049', 'API-050', 'API-052']" :hint="'问答审计列表加载失败，请重试。'" :rows="6" @retry="recordsResult.reload">
          <div v-if="records.length" class="table-scroll">
            <table class="data-table review-table">
              <thead>
                <tr>
                  <th>问题与用户</th>
                  <th>回答终态</th>
                  <th>用户反馈</th>
                  <th>引用 / 耗时</th>
                  <th>时间</th>
                  <th v-if="auth.isPreview">标记</th>
                  <th><span class="sr-only">操作</span></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="record in records" :key="record.id" class="is-clickable" @click="openRecord(record)">
                  <td>
                    <div class="question-cell">
                      <strong>{{ record.question || '（问题内容未返回）' }}</strong>
                      <small>
                        {{ record.userLabel }} · {{ topicLabel(record.topicId) }} · {{ record.id }}
                        <template v-if="record.sessionDeleted"> · 会话已删除</template>
                      </small>
                    </div>
                  </td>
                  <td>
                    <StatusChip :label="outcomeLabel(record.outcome)" :tone="outcomeTone(record.outcome)" />
                    <small v-if="record.status" class="cell-sub">状态 {{ record.status }}</small>
                  </td>
                  <td>
                    <span v-if="record.satisfaction" class="satisfaction" :class="record.satisfaction === 'up' ? 'is-up' : 'is-down'">
                      <AppIcon :name="record.satisfaction === 'up' ? 'thumb-up' : 'thumb-down'" :size="14" />
                      {{ SATISFACTION_LABELS[record.satisfaction] }}
                    </span>
                    <span v-else class="cell-muted">未评价</span>
                  </td>
                  <td>
                    <template v-if="auth.isPreview">
                      <span class="cell-strong">{{ record.citationCount }} 条引用</span>
                      <small class="cell-sub">{{ formatMs(record.latencyMs ?? 0) }}</small>
                    </template>
                    <span v-else class="cell-muted">—</span>
                  </td>
                  <td class="cell-muted">{{ campusTime(record.createdAt) }}</td>
                  <td v-if="auth.isPreview">
                    <StatusChip v-if="record.flagged" label="已标记" tone="danger" />
                    <span v-else class="cell-muted">—</span>
                  </td>
                  <td>
                    <button type="button" class="row-link" @click.stop="openRecord(record)">
                      {{ auth.isPreview ? '查看链路' : '查看详情' }}
                      <AppIcon name="chevron-right" :size="14" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="empty-block review-empty">
            <AppIcon name="activity" :size="32" class="empty-block__icon" />
            <h3>没有符合条件的回答记录</h3>
            <p>调整关键词或筛选条件后重试。</p>
          </div>
        </ApiState>
        <div v-if="total > pageSize" class="review-pagination">
          <span>第 {{ page }} / {{ totalPages }} 页</span>
          <div>
            <button type="button" class="btn btn-ghost btn-sm" :disabled="page <= 1" @click="goPage(page - 1)">
              <AppIcon name="chevron-left" :size="14" />
              上一页
            </button>
            <button type="button" class="btn btn-ghost btn-sm" :disabled="page >= totalPages" @click="goPage(page + 1)">
              下一页
              <AppIcon name="chevron-right" :size="14" />
            </button>
          </div>
        </div>
      </section>
    </template>

    <section v-else class="panel marks-panel">
      <div class="review-table-head">
        <div>
          <h2>低质量标记</h2>
          <p>核对原回答后填写处理依据。标记状态不影响历史回答。</p>
        </div>
        <span class="result-count">本页 {{ openFlagCount }} 条待处理</span>
      </div>
      <ApiState :state="flagsResult.state" :api-ids="['API-053', 'API-054']" :hint="'低质量标记加载失败，请重试。'" :rows="3" @retry="flagsResult.reload">
        <div v-if="flags.length" class="flag-list">
          <article
            v-for="flag in flags"
            :key="flag.id"
            class="flag-card"
            :class="{ 'is-resolved': flag.status === 'resolved', 'is-selected': selectedMarkId === flag.id }"
          >
            <div class="flag-card__bar" :class="flag.status === 'open' ? 'is-open' : 'is-resolved'"></div>
            <div class="flag-card__body">
              <div class="flag-card__head">
                <div>
                  <StatusChip :label="reasonLabel(flag.reason)" :tone="flag.status === 'open' ? 'danger' : 'neutral'" />
                  <StatusChip :label="flag.status === 'open' ? '待处理' : '已处理'" :tone="flag.status === 'open' ? 'warn' : 'ok'" />
                  <StatusChip v-if="selectedMarkId === flag.id" label="本次选中" tone="ok" />
                </div>
                <span class="mono flag-id">{{ flag.id }}</span>
              </div>
              <h3>{{ flag.question || `消息 #${flag.messageId || '—'}` }}</h3>
              <p>{{ flag.note || '未填写补充说明' }}</p>
              <footer>
                <button v-if="!auth.isPreview && flag.messageId" type="button" class="btn btn-ghost btn-sm"
                  @click="openRecord(mapRealRecord({ messageId: flag.messageId }, 0))">查看原回答</button>
                <span v-if="!auth.isPreview">管理员 #{{ flag.adminId || '—' }}</span>
                <span>{{ campusTime(flag.createdAt) }}</span>
                <button
                  v-if="flag.status === 'open' || flag.status === 'resolved'"
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :disabled="Boolean(resolvingId)"
                  @click="resolveFlag(flag)"
                >
                  <AppIcon name="check" :size="14" />
                  {{ flag.status === 'open' ? '标记已处理' : '重新打开' }}
                </button>
              </footer>
            </div>
          </article>
        </div>
        <div v-else class="empty-block review-empty">
          <AppIcon name="flag" :size="32" class="empty-block__icon" />
          <h3>暂无低质量标记</h3>
          <p>在问答详情中可将有问题的回答标记到这里。</p>
        </div>
        <div v-if="flagPages > 1 || flagPage > 1" class="table-foot">
          <button class="btn btn-ghost btn-sm" :disabled="flagPage <= 1" @click="flagPage--; flagsResult.reload()">上一页</button>
          <span>第 {{ flagPage }} 页</span>
          <button class="btn btn-ghost btn-sm" :disabled="flagPage >= flagPages" @click="flagPage++; flagsResult.reload()">下一页</button>
        </div>
      </ApiState>
    </section>

    <Teleport to="body">
      <div v-if="displayedRecord" class="review-layer" @click.self="closeRecord">
        <aside class="review-drawer" role="dialog" aria-modal="true" aria-label="回答审计详情">
          <header class="drawer-head">
            <div>
              <span class="eyebrow">Answer review</span>
              <h2>回答审计详情</h2>
            </div>
            <button type="button" class="icon-button" aria-label="关闭详情" @click="closeRecord">
              <AppIcon name="x" :size="18" />
            </button>
          </header>

          <div class="drawer-scroll">
            <section class="drawer-summary">
              <div class="drawer-meta">
                <StatusChip :label="outcomeLabel(displayedRecord.outcome)" :tone="outcomeTone(displayedRecord.outcome)" />
                <span class="mono">{{ displayedRecord.id }}</span>
              </div>
              <h3>{{ displayedRecord.question || (detailResult.state.loading ? '正在加载…' : '暂无问题内容') }}</h3>
              <p>
                {{ displayedRecord.userLabel }} · {{ topicLabel(displayedRecord.topicId) }} · {{ campusTime(displayedRecord.createdAt) }}
                <template v-if="displayedRecord.sessionDeleted"> · 会话已删除</template>
              </p>
              <div class="drawer-stats">
                <span><b>{{ citationDisplay }}</b> 引用</span>
                <span v-if="auth.isPreview"><b>{{ formatMs(displayedRecord.latencyMs ?? 0) }}</b> 总耗时</span>
                <span v-else><b>{{ selectedDetail ? selectedDetail.qualityMarks.length : '—' }}</b> 质量标记</span>
                <span><b>{{ displayedRecord.satisfaction ? SATISFACTION_LABELS[displayedRecord.satisfaction] : '未评价' }}</b> 用户反馈</span>
              </div>
            </section>

            <nav class="drawer-tabs">
              <button type="button" data-testid="tab-trace" :class="{ 'is-active': selectedTab === 'trace' }" @click="selectDrawerTab('trace')">检索链路</button>
              <button type="button" data-testid="tab-answer" :class="{ 'is-active': selectedTab === 'answer' }" @click="selectDrawerTab('answer')">回答原文</button>
            </nav>

            <template v-if="selectedTab === 'trace'">
              <ApiState :state="traceResult.state" :api-ids="['API-052']" hint="检索链路加载失败，请重试。" :rows="3" @retry="traceResult.reload">
                <template v-if="traceSummary">
                  <p v-if="auth.isPreview" class="trace-disclaimer">本地预览示意链路，非真实请求记录。</p>
                  <div class="trace-block trace-facts" data-testid="trace-facts">
                    <div class="trace-facts__chips">
                      <StatusChip :label="traceSummary.pathLabel" tone="info" />
                      <StatusChip :label="outcomeLabel(traceSummary.outcome)" :tone="outcomeTone(traceSummary.outcome)" />
                      <StatusChip :label="traceSummary.completenessLabel" :tone="traceSummary.completeness === 'full' ? 'ok' : 'warn'" />
                      <StatusChip v-if="traceSummary.sessionDeleted" label="会话已删除" tone="neutral" />
                    </div>
                    <p v-if="traceSummary.status === 'streaming'" class="trace-banner trace-banner--warn" data-testid="trace-streaming-note">
                      该轮仍在生成中，当前展示已持久化的过程快照，终态字段以完成后为准。
                    </p>
                    <div class="trace-facts__grid">
                      <span>总耗时 <b class="mono">{{ formatNullableMs(traceSummary.latencyMs) }}</b></span>
                      <span>首个已校验句 <b class="mono">{{ formatNullableMs(traceSummary.firstTokenMs) }}</b></span>
                      <span>Token 用量 <b class="mono">{{ formatTokenCount(traceSummary.tokenCount) }}</b></span>
                      <span>实际模型 <b>{{ traceSummary.model || '未采集' }}</b></span>
                      <span>路由 <b>{{ traceSummary.modelRouteName || '—' }}</b></span>
                      <span>配置快照 <b class="mono">{{ traceSummary.configVersionNo != null ? `v${traceSummary.configVersionNo}` : '—' }}</b></span>
                    </div>
                    <p class="trace-facts__query">
                      实际检索词：{{ traceSummary.rewrittenQuery || '沿用原问题（或未记录改写文本）' }}
                      <template v-if="traceSummary.clarifyRuleVersion"> · 澄清规则 {{ traceSummary.clarifyRuleVersion }}</template>
                    </p>
                  </div>

                  <div class="trace-block" data-testid="trace-stages">
                    <div class="trace-heading">
                      <h3>阶段耗时</h3>
                      <span>已采集阶段合计 {{ formatNullableMs(selectedStageTotal) }}，跳过/未采集不填假耗时</span>
                    </div>
                    <div class="stage-list">
                      <div v-for="stage in traceSummary.stages" :key="stage.key" class="stage-row" data-testid="trace-stage-row">
                        <div class="stage-row__top">
                          <strong>{{ stage.label }}</strong>
                          <div class="stage-row__meta">
                            <StatusChip :label="stage.statusLabel" :tone="stageTone(stage.status, stage.degraded)" />
                            <span class="mono">{{ stageMsLabel(stage.ms, stage.status) }}</span>
                          </div>
                        </div>
                        <div class="stage-bar"><span :style="{ width: stageBarWidth(stage.ms) }"></span></div>
                        <p>{{ stage.note || '按历史快照正常执行，无额外降级说明' }}</p>
                      </div>
                    </div>
                    <p class="trace-disclosure mono" data-testid="trace-retrieval-summary">
                      双路召回：向量 {{ traceSummary.vectorCount ?? '—' }} 条{{ traceSummary.vectorDegraded ? '（降级）' : '' }} ·
                      全文 {{ traceSummary.fulltextCount ?? '—' }} 条{{ traceSummary.fulltextDegraded ? '（降级）' : '' }} ·
                      政策过滤后 RRF 候选 {{ traceSummary.rrfTopCount ?? '—' }} 条 · 政策排除 {{ traceSummary.policyExcludedCount ?? '—' }} 条
                    </p>
                  </div>

                  <p v-if="traceSummary.rerankSkippedByConfig" class="trace-banner" data-testid="rerank-skipped-banner">
                    当次配置已关闭重排（rerankEnabled=false）：重排阶段显示跳过，候选重排分留空且不参与阈值过滤。
                  </p>

                  <div v-if="traceSummary.candidates.length" class="trace-block candidates-block">
                    <div class="trace-heading">
                      <h3>候选排序与引用对齐</h3>
                      <span>候选不等于最终引用；共 {{ traceSummary.citations.length }} 条真实引用</span>
                    </div>
                    <div class="table-scroll">
                      <table class="data-table trace-table" data-testid="trace-candidates">
                        <thead>
                          <tr><th>融合名次</th><th>分块 / 文档</th><th>向量</th><th>全文</th><th>RRF 分</th><th>重排分</th><th>保留/淘汰原因</th><th>最终引用</th></tr>
                        </thead>
                        <tbody>
                          <tr v-for="(candidate, index) in traceSummary.candidates" :key="`${candidate.chunkId}-${index}`" data-testid="trace-candidate-row">
                            <td class="mono">{{ formatRank(candidate.rrfRank) }}</td>
                            <td><strong>{{ candidate.docTitle }}</strong><small class="cell-sub mono">块 #{{ candidate.chunkId || '—' }}</small></td>
                            <td class="mono">{{ formatRank(candidate.vecRank) }}</td>
                            <td class="mono">{{ formatRank(candidate.textRank) }}</td>
                            <td class="mono">{{ formatScore(candidate.rrfScore) }}</td>
                            <td class="mono">{{ formatScore(candidate.rerankScore) }}</td>
                            <td>
                              <StatusChip :label="candidate.kept ? '入上下文' : '未入模'" :tone="candidate.kept ? 'ok' : 'neutral'" />
                              <small class="cell-sub">{{ candidate.dropReasonLabel }}</small>
                            </td>
                            <td>
                              <StatusChip :label="candidate.cited ? `已引用 ${candidate.citationRanks.map((r) => '#' + r).join('/')}` : '未引用'" :tone="candidate.cited ? 'ok' : 'neutral'" />
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <div v-else class="empty-block review-empty" data-testid="trace-empty-candidates">
                    <AppIcon name="route" :size="28" class="empty-block__icon" />
                    <template v-if="traceSummary.path === 'faq_direct'">
                      <h3>FAQ 直答命中，无双路检索候选</h3>
                      <p>本次为 FAQ 直答路径，未执行常规双路召回与重排，不展示虚构候选或重排分数。</p>
                    </template>
                    <template v-else>
                      <h3>无候选记录</h3>
                      <p>可能为召回零结果、候选在过滤/阈值前为空，或历史记录未保存候选明细；未采集名次显示为 —。</p>
                    </template>
                  </div>

                  <section v-if="traceSummary.citations.length" class="trace-block detail-section" data-testid="trace-citations">
                    <h4>最终引用快照（{{ traceSummary.citations.length }} 条，按正文编号排序）</h4>
                    <ul>
                      <li v-for="citation in traceSummary.citations" :key="citation.id">
                        <strong>#{{ citation.rank }} · {{ citation.docTitle }}</strong>
                        <span class="cell-sub mono">引用 ID {{ citation.id }} · 块 {{ citation.chunkId || '已清理' }} · v{{ citation.versionNo }} · 快照分 {{ formatScore(citation.score) }}</span>
                      </li>
                    </ul>
                    <p v-if="traceSummary.unmatchedCitationCount > 0" class="trace-disclaimer">
                      其中 {{ traceSummary.unmatchedCitationCount }} 条引用未匹配到候选行（如原块已清理或历史未记录候选），已完整保留不丢弃。
                    </p>
                  </section>

                  <details class="trace-diagnostics">
                    <summary>查看句级校验与模型尝试</summary>
                    <p class="trace-disclosure">
                      句级校验通过 {{ traceSummary.verifyPassed ?? '—' }} 句 · 拦截 {{ traceSummary.verifyBlocked ?? '—' }} 句
                    </p>
                    <p v-if="verifyReasonEntries.length" class="trace-disclosure">
                      拦截类别：<span v-for="([reason, count]) in verifyReasonEntries" :key="reason" class="mono"> {{ reason }}={{ count }} </span>
                    </p>
                    <div v-if="traceSummary.modelAttempts.length" class="table-scroll">
                      <table class="data-table trace-table">
                        <thead><tr><th>路由</th><th>模型</th><th>结果</th><th>状态/类别</th><th>耗时</th><th>Token</th></tr></thead>
                        <tbody>
                          <tr v-for="(attempt, index) in traceSummary.modelAttempts" :key="`${attempt.routeName}-${index}`">
                            <td>{{ attempt.routeName }}<small v-if="attempt.selected" class="cell-sub">最终选用</small></td>
                            <td>{{ attempt.model }}</td>
                            <td>{{ attempt.ok ? '成功' : '失败' }}</td>
                            <td class="mono">{{ attempt.status ?? '—' }} / {{ attempt.category }}</td>
                            <td>{{ formatNullableMs(attempt.latencyMs) }}</td>
                            <td>{{ formatTokenCount(attempt.totalTokens) }}</td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </details>

                  <p class="trace-disclaimer">仅展示当次运行结构化事实与快照元数据，不展示模型隐藏思维链、完整系统提示词或任何密钥。</p>
                </template>
                <div v-else class="empty-block review-empty">
                  <AppIcon name="route" :size="28" class="empty-block__icon" />
                  <h3>暂无链路记录</h3>
                  <p>未获取到该消息的检索过程快照。</p>
                </div>
              </ApiState>
            </template>

            <section v-else class="answer-block">
              <div class="answer-block__label">
                <span>用户可见的最终回答</span>
                <StatusChip v-if="selectedFlagged" label="已有质量标记" tone="danger" />
              </div>
              <p class="answer-text">{{ displayedRecord.answer || (detailResult.state.loading ? '正在加载…' : '暂无回答正文。') }}</p>
              <p class="answer-note">此处只读。回答与引用应以当时快照为准，不在审计端直接改写历史消息。</p>
              <template v-if="!auth.isPreview">
                <div v-if="detailResult.state.error" class="detail-error" role="alert">
                  <p>问答详情加载失败：{{ detailResult.state.error }}</p>
                  <button type="button" class="btn btn-ghost btn-sm" @click="detailResult.reload">重试加载详情</button>
                </div>
                <p v-else-if="detailResult.state.loading" class="answer-note">正在加载引用、质量标记与纠错记录…</p>
                <template v-else-if="selectedDetail">
                  <section class="detail-section" data-testid="detail-citations">
                    <h4>引用（{{ selectedDetail.citations.length }}）</h4>
                    <ul v-if="selectedDetail.citations.length">
                      <li v-for="citation in selectedDetail.citations" :key="citation.id">
                        <strong>{{ citation.docTitle || `文档 #${citation.documentId}` }}</strong>
                        <span>
                          {{ citation.sectionTitle || '—' }}
                          <template v-if="citation.pageStart != null">
                            · 第 {{ citation.pageStart }} 页
                          </template>
                          <template v-if="citation.versionNo != null"> · v{{ citation.versionNo }}</template>
                        </span>
                        <p>{{ citation.excerpt }}</p>
                      </li>
                    </ul>
                    <p v-else class="answer-note">接口未返回引用记录。</p>
                  </section>
                  <section class="detail-section" data-testid="detail-marks">
                    <h4>质量标记（{{ selectedDetail.qualityMarks.length }}）</h4>
                    <ul v-if="selectedDetail.qualityMarks.length">
                      <li v-for="mark in selectedDetail.qualityMarks" :key="mark.id">
                        <strong>{{ reasonLabel(mark.reason) }}</strong>
                        <span>{{ mark.status === 'open' ? '待处理' : '已处理' }} · 管理员 #{{ mark.adminId || '—' }}</span>
                        <p>{{ mark.note || '未填写补充说明' }}</p>
                      </li>
                    </ul>
                    <p v-else class="answer-note">暂无质量标记。</p>
                  </section>
                  <section class="detail-section" data-testid="detail-corrections">
                    <h4>纠错记录（{{ selectedDetail.corrections.length }}）</h4>
                    <ul v-if="selectedDetail.corrections.length">
                      <li v-for="correction in selectedDetail.corrections" :key="correction.id">
                        <strong>{{ correction.kind || '纠错' }} · {{ correction.status }}</strong>
                        <p>{{ correction.content }}</p>
                        <span v-if="correction.resolution">处理结果：{{ correction.resolution }}</span>
                      </li>
                    </ul>
                    <p v-else class="answer-note">暂无纠错记录。</p>
                  </section>
                </template>
              </template>
            </section>
          </div>

          <footer class="drawer-foot">
            <button type="button" class="btn btn-ghost btn-sm" @click="closeRecord">关闭</button>
            <button type="button" class="btn btn-danger btn-sm" :disabled="auth.isPreview && selectedFlagged" @click="openMarkDialog">
              <AppIcon name="flag" :size="14" />
              {{ auth.isPreview && selectedFlagged ? '已标记为低质量' : '标记为低质量' }}
            </button>
          </footer>
        </aside>
      </div>

      <div v-if="markDialogOpen" class="review-layer review-layer--center" @click.self="markDialogOpen = false">
        <section class="mark-dialog" role="dialog" aria-modal="true" aria-label="标记低质量回答">
          <header>
            <h2>标记低质量回答</h2>
            <button type="button" class="icon-button" aria-label="关闭标记窗口" @click="markDialogOpen = false">
              <AppIcon name="x" :size="17" />
            </button>
          </header>
          <p class="mark-dialog__question">{{ selected?.question }}</p>
          <label class="field">
            <span>问题类型</span>
            <select v-model="markReason" class="select">
              <option v-for="option in MARK_REASON_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </label>
          <label class="field">
            <span>说明（选填，≤1000 字）</span>
            <textarea v-model="markNote" class="textarea" rows="4" maxlength="1000" placeholder="指出缺少的依据、错误点或需要人工复核的片段；不要粘贴敏感信息。"></textarea>
          </label>
          <footer>
            <button type="button" class="btn btn-ghost btn-sm" @click="markDialogOpen = false">取消</button>
            <button type="button" class="btn btn-danger btn-sm" :disabled="marking" @click="submitMark">{{ marking ? '提交中…' : '确认标记' }}</button>
          </footer>
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.review-tabs {
  display: flex;
  gap: 0.15rem;
  width: fit-content;
  margin-bottom: 0.85rem;
  padding: 0.2rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #f5f0e5;
}

.review-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 0.32rem;
  padding: 0.48rem 0.8rem;
  border: 0;
  border-radius: 8px;
  color: var(--ink-soft);
  background: transparent;
  font-size: 0.73rem;
  cursor: pointer;
}

.review-tabs button.is-active {
  color: var(--forest);
  background: #fffdf8;
  box-shadow: var(--shadow-sm);
  font-weight: 600;
}

.tab-badge {
  display: inline-grid;
  min-width: 1.2rem;
  height: 1.2rem;
  padding: 0 0.25rem;
  place-items: center;
  border-radius: 99px;
  color: #fff;
  background: var(--danger);
  font-family: var(--font-mono);
  font-size: 0.6rem;
}

.review-filter-panel {
  margin-bottom: 0.85rem;
  padding: 0.7rem;
}

.review-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.filter-search {
  display: flex;
  flex: 1 1 16rem;
  align-items: center;
  gap: 0.45rem;
  min-width: 13rem;
  padding: 0 0.7rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fffdf8;
  color: var(--muted);
}

.filter-search input {
  flex: 1;
  min-width: 0;
  padding: 0.56rem 0;
  border: 0;
  outline: 0;
  color: var(--ink);
  background: transparent;
  font-size: 0.74rem;
}

.review-filters .select {
  width: auto;
  min-width: 7.8rem;
  padding: 0.5rem 1.7rem 0.5rem 0.65rem;
  font-size: 0.68rem;
}

.review-filters .input {
  width: auto;
  min-width: 7.8rem;
  padding: 0.5rem 0.65rem;
  font-size: 0.68rem;
}

.review-table-panel,
.marks-panel {
  padding: 1rem;
}

.review-table-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.75rem;
}

.review-table-head h2 {
  margin-bottom: 0.2rem;
  font-size: 1.05rem;
}

.review-table-head p {
  max-width: 46rem;
  color: var(--muted);
  font-size: 0.69rem;
  line-height: 1.65;
}

.result-count {
  flex: none;
  padding: 0.3rem 0.55rem;
  border-radius: 99px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-family: var(--font-mono);
  font-size: 0.64rem;
}

.review-table {
  min-width: 56rem;
}

.review-table tbody tr.is-clickable {
  cursor: pointer;
}

.review-table tbody tr.is-clickable:hover {
  background: #fbf8ef;
}

.question-cell {
  max-width: 21rem;
}

.question-cell strong {
  display: block;
  color: var(--ink);
  font-size: 0.73rem;
  font-weight: 600;
  line-height: 1.55;
}

.question-cell small {
  display: block;
  margin-top: 0.2rem;
  color: var(--muted);
  font-size: 0.62rem;
  line-height: 1.5;
}

.satisfaction {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.68rem;
}

.satisfaction.is-up {
  color: var(--forest);
}

.satisfaction.is-down {
  color: var(--danger);
}

.cell-strong {
  display: block;
  color: var(--ink);
  font-size: 0.69rem;
}

.cell-sub {
  display: block;
  margin-top: 0.12rem;
  color: var(--muted);
  font-size: 0.62rem;
}

.cell-muted {
  color: var(--muted);
  font-size: 0.67rem;
  white-space: nowrap;
}

.row-link {
  display: inline-flex;
  align-items: center;
  gap: 0.15rem;
  border: 0;
  color: var(--forest);
  background: none;
  font-size: 0.68rem;
  cursor: pointer;
  white-space: nowrap;
}

.review-empty {
  min-height: 15rem;
}

.review-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  margin-top: 0.8rem;
  padding-top: 0.7rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.68rem;
}

.review-pagination > div {
  display: flex;
  gap: 0.35rem;
}

.flag-list {
  display: grid;
  gap: 0.65rem;
}

.flag-card {
  display: grid;
  grid-template-columns: 0.28rem minmax(0, 1fr);
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fffef9;
}

.flag-card.is-resolved {
  opacity: 0.8;
}

.flag-card.is-selected {
  border-color: var(--forest);
  box-shadow: 0 0 0 2px var(--forest-soft);
}

.flag-card__bar {
  background: var(--gold);
}

.flag-card__bar.is-resolved {
  background: #cdd7ce;
}

.flag-card__body {
  padding: 0.85rem 0.9rem;
}

.flag-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.7rem;
  margin-bottom: 0.5rem;
}

.flag-card__head > div {
  display: flex;
  gap: 0.35rem;
  flex-wrap: wrap;
}

.flag-id {
  color: var(--muted);
  font-size: 0.61rem;
}

.flag-card h3 {
  margin-bottom: 0.3rem;
  font-size: 0.83rem;
}

.flag-card p {
  color: var(--ink-soft);
  font-size: 0.7rem;
  line-height: 1.7;
}

.flag-card footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem;
  margin-top: 0.65rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.63rem;
}

.review-layer {
  position: fixed;
  z-index: 90;
  inset: 0;
  display: flex;
  justify-content: flex-end;
  background: rgba(22, 33, 29, 0.38);
}

.review-layer--center {
  z-index: 100;
  align-items: center;
  justify-content: center;
  padding: 1rem;
}

.review-drawer {
  display: flex;
  flex-direction: column;
  width: min(40rem, 100vw);
  height: 100%;
  background: #fbf8f0;
  box-shadow: -12px 0 35px rgba(17, 31, 23, 0.16);
}

.drawer-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.7rem;
  padding: 1.1rem 1.15rem 0.8rem;
  border-bottom: 1px solid var(--line);
  background: #fffdf8;
}

.drawer-head .eyebrow {
  margin-bottom: 0.18rem;
  font-size: 0.6rem;
}

.drawer-head h2 {
  font-size: 1.1rem;
}

.icon-button {
  display: inline-grid;
  place-items: center;
  width: 2rem;
  height: 2rem;
  flex: none;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--ink-soft);
  background: #fffdf8;
  cursor: pointer;
}

.drawer-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 1rem 1.15rem;
}

.drawer-summary h3 {
  margin-bottom: 0.35rem;
  font-size: 0.9rem;
  line-height: 1.6;
}

.drawer-summary p {
  color: var(--muted);
  font-size: 0.67rem;
}

.drawer-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.55rem;
  color: var(--muted);
  font-size: 0.62rem;
}

.drawer-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
  margin-top: 0.8rem;
}

.drawer-stats span {
  padding: 0.55rem 0.6rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--muted);
  background: #fffdf8;
  font-size: 0.63rem;
  line-height: 1.5;
}

.drawer-stats b {
  display: block;
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 0.9rem;
  font-weight: 600;
}

.drawer-tabs {
  display: flex;
  gap: 1.1rem;
  margin: 1rem 0 0.8rem;
  border-bottom: 1px solid var(--line);
}

.drawer-tabs button {
  padding: 0.4rem 0 0.5rem;
  border: 0;
  border-bottom: 2px solid transparent;
  color: var(--muted);
  background: none;
  font-size: 0.73rem;
  cursor: pointer;
}

.drawer-tabs button.is-active {
  color: var(--forest);
  border-bottom-color: var(--forest);
  font-weight: 600;
}

.trace-block {
  margin-bottom: 1.1rem;
}

.trace-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.65rem;
}

.trace-heading h3 {
  font-size: 0.86rem;
}

.trace-heading span {
  color: var(--muted);
  font-size: 0.63rem;
}

.stage-list {
  display: grid;
  gap: 0.65rem;
  padding: 0.8rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffdf8;
}

.stage-row__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.7rem;
  margin-bottom: 0.28rem;
}

.stage-row__top strong {
  font-size: 0.7rem;
}

.stage-row__top .mono {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.63rem;
}

.stage-bar {
  height: 0.25rem;
  overflow: hidden;
  border-radius: 99px;
  background: #ece5d8;
}

.stage-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--forest), #74a684);
}

.stage-row p {
  margin-top: 0.3rem;
  color: var(--muted);
  font-size: 0.64rem;
  line-height: 1.6;
}

.trace-table {
  min-width: 34rem;
}

.trace-table td {
  font-size: 0.66rem;
}

.trace-table strong {
  display: block;
  font-size: 0.69rem;
  line-height: 1.5;
}

.trace-disclaimer {
  margin-top: 0.55rem;
  color: var(--muted);
  font-size: 0.62rem;
  line-height: 1.65;
}

.trace-facts {
  padding: 0.8rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffdf8;
}

.trace-facts__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.6rem;
}

.trace-facts__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.35rem 0.8rem;
  font-size: 0.66rem;
  color: var(--muted);
}

.trace-facts__grid b {
  color: var(--ink);
  font-weight: 600;
}

.trace-facts__query {
  margin-top: 0.5rem;
  color: var(--ink-soft);
  font-size: 0.66rem;
  line-height: 1.6;
}

.stage-row__meta {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
}

.trace-banner {
  margin-bottom: 0.85rem;
  padding: 0.6rem 0.75rem;
  border: 1px solid #d7c69b;
  border-radius: 9px;
  background: #fbf5e6;
  color: var(--ink-soft);
  font-size: 0.67rem;
  line-height: 1.6;
}

.trace-banner--warn {
  border-color: #e0b98a;
  background: #fdf1e6;
}

.trace-disclosure {
  margin-top: 0.6rem;
  color: var(--ink-soft);
  font-size: 0.64rem;
  line-height: 1.65;
}

.trace-diagnostics {
  margin-bottom: 0.8rem;
  font-size: 0.68rem;
}

.trace-diagnostics summary {
  color: var(--forest);
  cursor: pointer;
}

.answer-block {
  padding: 0.9rem;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fffdf8;
}

.answer-block__label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.65rem;
  color: var(--muted);
  font-size: 0.65rem;
}

.answer-text {
  white-space: pre-wrap;
  color: var(--ink);
  font-size: 0.77rem;
  line-height: 1.9;
}

.answer-note {
  margin-top: 0.8rem;
  padding-top: 0.6rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.63rem;
  line-height: 1.65;
}

.detail-error {
  margin-top: 0.8rem;
  padding: 0.65rem 0.75rem;
  border: 1px solid #e2b6ab;
  border-radius: 9px;
  color: var(--danger);
  background: #fff7f4;
  font-size: 0.68rem;
  line-height: 1.6;
}

.detail-error .btn {
  margin-top: 0.4rem;
}

.detail-section {
  margin-top: 0.85rem;
  padding-top: 0.75rem;
  border-top: 1px solid var(--line);
}

.detail-section h4 {
  margin-bottom: 0.45rem;
  color: var(--ink);
  font-size: 0.75rem;
}

.detail-section ul {
  display: grid;
  gap: 0.45rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.detail-section li {
  padding: 0.5rem 0.6rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fffdf8;
  font-size: 0.66rem;
  line-height: 1.6;
}

.detail-section li strong {
  display: block;
  font-size: 0.68rem;
}

.detail-section li span {
  color: var(--muted);
  font-size: 0.62rem;
}

.detail-section li p {
  margin-top: 0.25rem;
  color: var(--ink-soft);
  overflow-wrap: anywhere;
}

.drawer-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.45rem;
  padding: 0.8rem 1.15rem;
  border-top: 1px solid var(--line);
  background: #fffdf8;
}

.mark-dialog {
  width: min(31rem, 100%);
  padding: 1.1rem;
  border-radius: 14px;
  background: #fffdf8;
  box-shadow: 0 24px 60px rgba(14, 25, 18, 0.22);
}

.mark-dialog header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.7rem;
  margin-bottom: 0.65rem;
}

.mark-dialog h2 {
  font-size: 1.05rem;
}

.mark-dialog__question {
  margin-bottom: 0.8rem;
  padding: 0.6rem 0.7rem;
  border-radius: 8px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.72rem;
  line-height: 1.6;
}

.mark-dialog .field {
  margin-bottom: 0.7rem;
}

.mark-dialog em {
  color: var(--danger);
  font-style: normal;
}

.mark-dialog footer {
  display: flex;
  justify-content: flex-end;
  gap: 0.45rem;
  margin-top: 0.9rem;
}

@media (max-width: 700px) {
  .review-table-head {
    flex-direction: column;
  }

  .review-filters .select {
    flex: 1 1 8rem;
  }

  .drawer-stats {
    grid-template-columns: 1fr;
  }

  .trace-heading {
    flex-direction: column;
    gap: 0.2rem;
  }
}
</style>
