<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiGet, apiPatch, apiPost } from '@/api/http'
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
  type QualityFlag,
} from '@/data/adminFixtures'
import { TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

interface TraceStage {
  key: string
  label: string
  ms: number
  note: string
}

interface TraceCandidate {
  rank: number
  doc: string
  chunk: string
  vectorRank: number | null
  lexicalRank: number | null
  rrf: number | null
  rerank: number | null
  kept: boolean
}

interface TraceView {
  stages: TraceStage[]
  candidates: TraceCandidate[]
}

const auth = useAuthStore()
const activeTab = ref<'records' | 'marks'>('records')
const keyword = ref('')
const appliedKeyword = ref('')
const outcome = ref('')
const satisfaction = ref('')
const topicId = ref('')
const page = ref(1)
const pageSize = 8
const selected = ref<AdminAnswerRecord | null>(null)
const selectedTab = ref<'trace' | 'answer'>('trace')
const markDialogOpen = ref(false)
const marking = ref(false)
const markReason = ref<QualityFlag['reason']>('unsupported')
const markNote = ref('')
const resolvingId = ref('')

const OUTCOME_LABELS: Record<string, string> = {
  answered: '已回答',
  partial: '部分回答',
  clarify: '需澄清',
  refused: '拒答',
  unsupported: '证据不足',
}

const OUTCOME_TONES: Record<string, 'ok' | 'warn' | 'danger' | 'info' | 'neutral'> = {
  answered: 'ok',
  partial: 'warn',
  clarify: 'info',
  refused: 'neutral',
  unsupported: 'danger',
}

const REASON_LABELS: Record<QualityFlag['reason'], string> = {
  unsupported: '缺少依据',
  inaccurate: '内容不准确',
  outdated: '信息已过期',
  incomplete: '回答不完整',
  other: '其他',
}

const SATISFACTION_LABELS: Record<string, string> = { up: '有帮助', down: '没帮助' }

function toRecord(payload: unknown): Record<string, unknown> {
  return payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
}

function normalizeOutcome(value: unknown): AdminAnswerRecord['outcome'] {
  const candidate = String(value ?? '')
  return ['answered', 'partial', 'clarify', 'refused', 'unsupported'].includes(candidate)
    ? (candidate as AdminAnswerRecord['outcome'])
    : 'partial'
}

function normalizeRecord(item: Record<string, unknown>, index: number): AdminAnswerRecord {
  const rawStages = toRecord(item.stages)
  return {
    id: String(item.id ?? item.messageId ?? `record-${index + 1}`),
    question: String(item.question ?? ''),
    answer: String(item.answer ?? ''),
    userLabel: String(item.userLabel ?? item.username ?? '匿名用户'),
    topicId: String(item.topicId ?? 'other'),
    outcome: normalizeOutcome(item.outcome),
    satisfaction: item.satisfaction === 'up' || item.satisfaction === 'down' ? item.satisfaction : null,
    citationCount: Number(item.citationCount ?? 0),
    latencyMs: Number(item.latencyMs ?? 0),
    createdAt: String(item.createdAt ?? ''),
    flagged: Boolean(item.flagged),
    stages: {
      rewrite: Number(rawStages.rewrite ?? 0),
      retrieve: Number(rawStages.retrieve ?? 0),
      rerank: Number(rawStages.rerank ?? 0),
      generate: Number(rawStages.generate ?? 0),
      verify: Number(rawStages.verify ?? 0),
    },
  }
}

function normalizeFlag(item: Record<string, unknown>, index: number): QualityFlag {
  const rawReason = String(item.reason ?? 'other')
  const reasons: QualityFlag['reason'][] = ['unsupported', 'inaccurate', 'outdated', 'incomplete', 'other']
  return {
    id: String(item.id ?? `mark-${index + 1}`),
    messageId: String(item.messageId ?? item.qaRecordId ?? ''),
    question: String(item.question ?? ''),
    reason: reasons.includes(rawReason as QualityFlag['reason']) ? (rawReason as QualityFlag['reason']) : 'other',
    note: String(item.note ?? item.description ?? ''),
    status: item.status === 'resolved' ? 'resolved' : 'open',
    createdAt: String(item.createdAt ?? ''),
  }
}

const recordsResult = useApiData<{ items: AdminAnswerRecord[]; total: number }>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    let rows = PREVIEW_QA_RECORDS.map((record, index) => normalizeRecord(record as unknown as Record<string, unknown>, index))
    rows = rows.filter(
      (record) =>
        (!query || record.question.toLowerCase().includes(query) || record.userLabel.toLowerCase().includes(query) || record.id.includes(query)) &&
        (!outcome.value || record.outcome === outcome.value) &&
        (!satisfaction.value || record.satisfaction === satisfaction.value) &&
        (!topicId.value || record.topicId === topicId.value),
    )
    const start = (page.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }
  const params = new URLSearchParams({ page: String(page.value), pageSize: String(pageSize) })
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  if (outcome.value) params.set('outcome', outcome.value)
  if (satisfaction.value) params.set('satisfaction', satisfaction.value)
  if (topicId.value) params.set('topicId', topicId.value)
  const payload = await apiGet<unknown>(`/admin/qa-records?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(normalizeRecord)
  const total = Number(toRecord(payload).total ?? items.length)
  return { items, total: Number.isFinite(total) ? total : items.length }
})

const records = computed(() => recordsResult.data.value?.items ?? [])
const total = computed(() => recordsResult.data.value?.total ?? 0)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

const flagsResult = useApiData<QualityFlag[]>(async () => {
  if (auth.isPreview) return PREVIEW_QUALITY_FLAGS.map((flag, index) => normalizeFlag(flag as unknown as Record<string, unknown>, index))
  const payload = await apiGet<unknown>('/admin/quality-marks?page=1&pageSize=100')
  return extractItems<Record<string, unknown>>(payload).map(normalizeFlag)
})
const flags = computed(() => flagsResult.data.value ?? [])
const openFlagCount = computed(() => flags.value.filter((flag) => flag.status === 'open').length)

const traceResult = useApiData<TraceView>(
  async () => {
    const record = selected.value
    if (!record) return { stages: [], candidates: [] }
    if (auth.isPreview) {
      return {
        stages: PREVIEW_TRACE_STAGES.map((stage) => ({ ...stage, ms: Math.round((record.stages[stage.key as keyof AdminAnswerRecord['stages']] ?? stage.ms) || 0), note: stage.note })),
        candidates: PREVIEW_TRACE_CANDIDATES.map((candidate) => ({ ...candidate })),
      }
    }
    const payload = await apiGet<unknown>(`/admin/qa-records/${encodeURIComponent(record.id)}/trace`)
    const body = toRecord(payload)
    const stagesRaw =
      (Array.isArray(body.stages) && body.stages) ||
      (Array.isArray(body.timings) && body.timings) ||
      (Array.isArray(toRecord(body.trace).stages) && (toRecord(body.trace).stages as unknown[])) ||
      []
    const candidatesRaw =
      (Array.isArray(body.candidates) && body.candidates) ||
      (Array.isArray(body.retrieval) && body.retrieval) ||
      (Array.isArray(toRecord(body.trace).candidates) && (toRecord(body.trace).candidates as unknown[])) ||
      []
    const stages = (stagesRaw as Record<string, unknown>[]).map((stage, index) => ({
      key: String(stage.key ?? stage.name ?? index),
      label: String(stage.label ?? stage.name ?? stage.key ?? '处理阶段'),
      ms: Number(stage.ms ?? stage.durationMs ?? stage.elapsedMs ?? 0),
      note: String(stage.note ?? stage.detail ?? stage.summary ?? ''),
    }))
    const candidates = (candidatesRaw as Record<string, unknown>[]).map((candidate, index) => ({
      rank: Number(candidate.rank ?? candidate.finalRank ?? index + 1),
      doc: String(candidate.doc ?? candidate.documentTitle ?? candidate.title ?? '未命名文档'),
      chunk: String(candidate.chunk ?? candidate.chunkId ?? ''),
      vectorRank: candidate.vectorRank == null ? null : Number(candidate.vectorRank),
      lexicalRank: candidate.lexicalRank == null ? null : Number(candidate.lexicalRank ?? candidate.fulltextRank),
      rrf: candidate.rrf == null ? null : Number(candidate.rrf ?? candidate.rrfScore),
      rerank: candidate.rerank == null ? null : Number(candidate.rerank ?? candidate.rerankScore),
      kept: candidate.kept === undefined ? (candidate.dropped ? false : true) : Boolean(candidate.kept),
    }))
    return { stages, candidates }
  },
  { immediate: false },
)

const maxStageMs = computed(() => Math.max(1, ...traceResult.data.value!.stages.map((stage) => stage.ms)))
const selectedStageTotal = computed(() => traceResult.data.value?.stages.reduce((sum, stage) => sum + stage.ms, 0) ?? 0)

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

function openRecord(record: AdminAnswerRecord): void {
  selected.value = record
  selectedTab.value = 'trace'
  void traceResult.reload()
}

function closeRecord(): void {
  selected.value = null
}

function openMarkDialog(): void {
  markReason.value = 'unsupported'
  markNote.value = ''
  markDialogOpen.value = true
}

async function submitMark(): Promise<void> {
  const record = selected.value
  if (!record || marking.value) return
  if (markReason.value !== 'other' && !markNote.value.trim()) {
    ElMessage.warning('请填写具体说明，便于后续处理人复核')
    return
  }
  if (markReason.value === 'other' && !markNote.value.trim()) {
    ElMessage.warning('选择“其他”时必须填写说明')
    return
  }
  if (auth.isPreview) {
    const next: QualityFlag = {
      id: `mark-preview-${Date.now()}`,
      messageId: record.id,
      question: record.question,
      reason: markReason.value,
      note: markNote.value.trim() || '预览示例标记',
      status: 'open',
      createdAt: '2026-12-22 11:05',
    }
    flagsResult.data.value = [next, ...(flagsResult.data.value ?? [])]
    const target = records.value.find((item) => item.id === record.id)
    if (target) target.flagged = true
    selected.value = { ...record, flagged: true }
    markDialogOpen.value = false
    ElMessage.success('本地预览：已模拟标记为低质量回答')
    return
  }
  marking.value = true
  try {
    await apiPost(`/admin/qa-records/${encodeURIComponent(record.id)}/mark`, {
      reason: markReason.value,
      note: markNote.value.trim(),
    })
    markDialogOpen.value = false
    selected.value = { ...record, flagged: true }
    await recordsResult.reload()
    ElMessage.success('已标记为低质量回答')
  } catch (error) {
    notifyApiError(error, '标记低质量回答')
  } finally {
    marking.value = false
  }
}

async function resolveFlag(flag: QualityFlag): Promise<void> {
  if (resolvingId.value) return
  if (auth.isPreview) {
    flagsResult.data.value = (flagsResult.data.value ?? []).map((item) => (item.id === flag.id ? { ...item, status: 'resolved' } : item))
    ElMessage.success('本地预览：已将该标记移入已处理')
    return
  }
  resolvingId.value = flag.id
  try {
    await apiPatch(`/admin/quality-marks/${encodeURIComponent(flag.id)}`, { status: 'resolved' })
    await flagsResult.reload()
    ElMessage.success('标记已处理')
  } catch (error) {
    notifyApiError(error, '更新低质量标记')
  } finally {
    resolvingId.value = ''
  }
}

function formatMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`
}

function formatScore(value: number | null): string {
  return value == null ? '—' : value.toFixed(3)
}

function formatRank(value: number | null): string {
  return value == null || value <= 0 ? '未命中' : `#${value}`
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
          </select>
          <select v-model="topicId" class="select" aria-label="咨询主题" @change="search">
            <option value="">全部主题</option>
            <option v-for="topic in TOPICS" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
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
        <ApiState :state="recordsResult.state" :api-ids="['API-049', 'API-050', 'API-052']" :hint="'问答审计列表接口尚未接入。'" :rows="6" @retry="recordsResult.reload">
          <div v-if="records.length" class="table-scroll">
            <table class="data-table review-table">
              <thead>
                <tr>
                  <th>问题与用户</th>
                  <th>回答终态</th>
                  <th>用户反馈</th>
                  <th>引用 / 耗时</th>
                  <th>时间</th>
                  <th>标记</th>
                  <th><span class="sr-only">操作</span></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="record in records" :key="record.id" class="is-clickable" @click="openRecord(record)">
                  <td>
                    <div class="question-cell">
                      <strong>{{ record.question || '（问题内容未返回）' }}</strong>
                      <small>{{ record.userLabel }} · {{ topicName(record.topicId) }} · {{ record.id }}</small>
                    </div>
                  </td>
                  <td><StatusChip :label="OUTCOME_LABELS[record.outcome] || record.outcome" :tone="OUTCOME_TONES[record.outcome] || 'neutral'" /></td>
                  <td>
                    <span v-if="record.satisfaction" class="satisfaction" :class="record.satisfaction === 'up' ? 'is-up' : 'is-down'">
                      <AppIcon :name="record.satisfaction === 'up' ? 'thumb-up' : 'thumb-down'" :size="14" />
                      {{ SATISFACTION_LABELS[record.satisfaction] }}
                    </span>
                    <span v-else class="cell-muted">未评价</span>
                  </td>
                  <td>
                    <span class="cell-strong">{{ record.citationCount }} 条引用</span>
                    <small class="cell-sub">{{ formatMs(record.latencyMs) }}</small>
                  </td>
                  <td class="cell-muted">{{ record.createdAt }}</td>
                  <td>
                    <StatusChip v-if="record.flagged" label="已标记" tone="danger" />
                    <span v-else class="cell-muted">—</span>
                  </td>
                  <td>
                    <button type="button" class="row-link" @click.stop="openRecord(record)">
                      查看链路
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
          <p>标记用于定向复盘与修正，不等同于用户反馈，也不直接改变回答历史；是否回到候选池需按 G4 开关与基线另行确认。</p>
        </div>
        <span class="result-count">{{ openFlagCount }} 条待处理</span>
      </div>
      <ApiState :state="flagsResult.state" :api-ids="['API-053', 'API-054']" :hint="'低质量标记接口尚未接入。'" :rows="3" @retry="flagsResult.reload">
        <div v-if="flags.length" class="flag-list">
          <article v-for="flag in flags" :key="flag.id" class="flag-card" :class="{ 'is-resolved': flag.status === 'resolved' }">
            <div class="flag-card__bar" :class="flag.status === 'open' ? 'is-open' : 'is-resolved'"></div>
            <div class="flag-card__body">
              <div class="flag-card__head">
                <div>
                  <StatusChip :label="REASON_LABELS[flag.reason] || flag.reason" :tone="flag.status === 'open' ? 'danger' : 'neutral'" />
                  <StatusChip :label="flag.status === 'open' ? '待处理' : '已处理'" :tone="flag.status === 'open' ? 'warn' : 'ok'" />
                </div>
                <span class="mono flag-id">{{ flag.id }}</span>
              </div>
              <h3>{{ flag.question || '（原问题未返回）' }}</h3>
              <p>{{ flag.note || '未填写补充说明' }}</p>
              <footer>
                <span>消息 <span class="mono">{{ flag.messageId || '—' }}</span></span>
                <span>{{ flag.createdAt }}</span>
                <button v-if="flag.status === 'open'" type="button" class="btn btn-ghost btn-sm" :disabled="resolvingId === flag.id" @click="resolveFlag(flag)">
                  <AppIcon name="check" :size="14" />
                  标记已处理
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
      </ApiState>
    </section>

    <Teleport to="body">
      <div v-if="selected" class="review-layer" @click.self="closeRecord">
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
                <StatusChip :label="OUTCOME_LABELS[selected.outcome] || selected.outcome" :tone="OUTCOME_TONES[selected.outcome] || 'neutral'" />
                <span class="mono">{{ selected.id }}</span>
              </div>
              <h3>{{ selected.question || '（问题内容未返回）' }}</h3>
              <p>{{ selected.userLabel }} · {{ topicName(selected.topicId) }} · {{ selected.createdAt }}</p>
              <div class="drawer-stats">
                <span><b>{{ selected.citationCount }}</b> 引用</span>
                <span><b>{{ formatMs(selected.latencyMs) }}</b> 总耗时</span>
                <span><b>{{ selected.satisfaction ? SATISFACTION_LABELS[selected.satisfaction] : '未评价' }}</b> 用户反馈</span>
              </div>
            </section>

            <nav class="drawer-tabs">
              <button type="button" :class="{ 'is-active': selectedTab === 'trace' }" @click="selectedTab = 'trace'">检索链路</button>
              <button type="button" :class="{ 'is-active': selectedTab === 'answer' }" @click="selectedTab = 'answer'">回答原文</button>
            </nav>

            <template v-if="selectedTab === 'trace'">
              <ApiState :state="traceResult.state" :api-ids="['API-052']" :hint="'检索链路接口尚未接入。'" :rows="3" @retry="traceResult.reload">
                <div v-if="traceResult.data.value?.stages.length" class="trace-block">
                  <div class="trace-heading">
                    <h3>阶段耗时</h3>
                    <span>本页顺序按实际返回展示，合计 {{ formatMs(selectedStageTotal) }}</span>
                  </div>
                  <div class="stage-list">
                    <div v-for="stage in traceResult.data.value.stages" :key="stage.key" class="stage-row">
                      <div class="stage-row__top">
                        <strong>{{ stage.label }}</strong>
                        <span class="mono">{{ formatMs(stage.ms) }}</span>
                      </div>
                      <div class="stage-bar"><span :style="{ width: `${Math.max(4, Math.round((stage.ms / maxStageMs) * 100))}%` }"></span></div>
                      <p>{{ stage.note || '接口未返回阶段说明' }}</p>
                    </div>
                  </div>
                </div>
                <div v-else-if="!traceResult.state.loading" class="empty-block review-empty">
                  <AppIcon name="route" :size="28" class="empty-block__icon" />
                  <h3>暂无链路记录</h3>
                  <p>仅部分回答会保留可读链路片段；这里不会展示完整提示词。</p>
                </div>
                <div v-if="traceResult.data.value?.candidates.length" class="trace-block candidates-block">
                  <div class="trace-heading">
                    <h3>融合候选与重排</h3>
                    <span>用于复盘，不改变当次回答</span>
                  </div>
                  <div class="table-scroll">
                    <table class="data-table trace-table">
                      <thead>
                        <tr><th>重排名次</th><th>文档 / 分块</th><th>向量</th><th>全文</th><th>RRF</th><th>重排分</th><th>入上下文</th></tr>
                      </thead>
                      <tbody>
                        <tr v-for="candidate in traceResult.data.value.candidates" :key="`${candidate.rank}-${candidate.chunk}`">
                          <td class="mono">#{{ candidate.rank }}</td>
                          <td><strong>{{ candidate.doc }}</strong><small class="cell-sub mono">{{ candidate.chunk }}</small></td>
                          <td>{{ formatRank(candidate.vectorRank) }}</td>
                          <td>{{ formatRank(candidate.lexicalRank) }}</td>
                          <td class="mono">{{ formatScore(candidate.rrf) }}</td>
                          <td class="mono">{{ formatScore(candidate.rerank) }}</td>
                          <td><StatusChip :label="candidate.kept ? '已选入' : '未选入'" :tone="candidate.kept ? 'ok' : 'neutral'" /></td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <p class="trace-disclaimer">这是节选的可读链路，不是完整模型推理记录。禁止将模型“思考过程”、系统提示词或未审查的原文块写入审计展示。</p>
                </div>
              </ApiState>
            </template>

            <section v-else class="answer-block">
              <div class="answer-block__label">
                <span>用户可见的最终回答</span>
                <StatusChip v-if="selected.flagged" label="已标记低质量" tone="danger" />
              </div>
              <p class="answer-text">{{ selected.answer || '接口未返回回答正文。' }}</p>
              <p class="answer-note">此处只读。回答与引用应以当时快照为准，不在审计端直接改写历史消息。</p>
            </section>
          </div>

          <footer class="drawer-foot">
            <button type="button" class="btn btn-ghost btn-sm" @click="closeRecord">关闭</button>
            <button type="button" class="btn btn-danger btn-sm" :disabled="selected.flagged" @click="openMarkDialog">
              <AppIcon name="flag" :size="14" />
              {{ selected.flagged ? '已标记为低质量' : '标记为低质量' }}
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
              <option v-for="(label, value) in REASON_LABELS" :key="value" :value="value">{{ label }}</option>
            </select>
          </label>
          <label class="field">
            <span>说明 <em>*</em></span>
            <textarea v-model="markNote" class="textarea" rows="4" placeholder="指出缺少的依据、错误点或需要人工复核的片段；不要粘贴敏感信息。"></textarea>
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
