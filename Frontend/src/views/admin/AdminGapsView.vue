<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_GAPS, type AdminGap } from '@/data/adminFixtures'
import { useDocumentTopics } from '@/composables/useDocumentTopics'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

type GapStatus = 'open' | 'working' | 'verified' | 'closed'
type ChipTone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'gold'

interface GapHistory {
  action: string
  actorId: string | null
  detail: Record<string, unknown>
  createdAt: string
}

interface GapRow {
  id: string
  title: string
  topicId: string
  count: number | null
  status: string
  ownerId: string | null
  revision: number | null
  lastSeenAt: string
  createdAt: string
  updatedAt: string
  frequency?: number
  owner?: string
  description?: string
  relatedMessageId?: string
  messageIds?: string[]
  resolution?: string | null
  verification?: Record<string, unknown> | null
  verifiedBy?: string | null
  verifiedAt?: string | null
  closedAt?: string | null
  history?: GapHistory[]
}

interface GapDetail extends GapRow {
  messageIds: string[]
  resolution: string | null
  verification: Record<string, unknown> | null
  verifiedBy: string | null
  verifiedAt: string | null
  closedAt: string | null
  history: GapHistory[]
}

interface GapPage {
  items: GapRow[]
  total: number
}

const auth = useAuthStore()
const { topics, topicLabel: findTopic, topicError, loadTopics } = useDocumentTopics(auth.isPreview)
const keyword = ref('')
const appliedKeyword = ref('')
const status = ref('')
const filterTopicId = ref('')
const fromDate = ref('')
const toDate = ref('')
const page = ref(1)
const pageSize = 100
const createOpen = ref(false)
const saving = ref(false)
const updatingId = ref('')
const selectedGapId = ref('')
const selectedDetail = ref<GapDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
let detailRequestSeq = 0
const actionNote = ref('')
const actionOwnerId = ref('')
const actionVerificationMessageId = ref('')
let createAttempt: { signature: string; key: string } | undefined

const form = reactive({ messageId: '', title: '', topicId: '', description: '' })

const STATUS_LABELS: Record<string, string> = {
  open: '待处理',
  working: '处理中',
  verified: '已验证',
  closed: '已关闭',
  new: '新发现',
  investigating: '研判中',
  resolved: '已解决',
}

const STATUS_TONES: Record<string, ChipTone> = {
  open: 'warn',
  working: 'info',
  verified: 'info',
  closed: 'neutral',
  new: 'warn',
  investigating: 'info',
  resolved: 'ok',
}

const REAL_STATUS_OPTIONS: GapStatus[] = ['open', 'working', 'verified', 'closed']
const PREVIEW_STATUS_OPTIONS = ['new', 'investigating', 'resolved', 'closed']
const statusOptions = computed(() =>
  auth.isPreview ? PREVIEW_STATUS_OPTIONS : REAL_STATUS_OPTIONS,
)
const TRANSITIONS: Record<string, GapStatus[]> = {
  open: ['working'],
  working: ['verified'],
  verified: ['closed', 'working'],
  closed: ['open'],
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function nullableText(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

function nullableInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : null
}

function isPositiveId(value: string): boolean {
  return (
    /^[1-9][0-9]{0,18}$/.test(value) &&
    (value.length < 19 || value <= '9223372036854775807')
  )
}

function mapPreviewGap(item: AdminGap, index: number): GapRow {
  return {
    id: item.id || `gap-preview-${index + 1}`,
    title: item.title,
    topicId: item.topicId,
    count: item.frequency,
    status: item.status,
    ownerId: null,
    revision: null,
    lastSeenAt: item.lastSeenAt,
    createdAt: item.createdAt,
    updatedAt: item.lastSeenAt,
    frequency: item.frequency,
    owner: item.owner,
    description: item.description,
    relatedMessageId: item.relatedMessageId,
  }
}

function mapRealGap(item: Record<string, unknown>, index: number): GapRow {
  return {
    id: text(item.id) || `gap-${index + 1}`,
    title: text(item.title),
    topicId: text(item.topicId),
    count: nullableInt(item.count),
    status: text(item.status),
    ownerId: nullableText(item.ownerId),
    revision: nullableInt(item.revision),
    lastSeenAt: text(item.lastSeenAt),
    createdAt: text(item.createdAt),
    updatedAt: text(item.updatedAt),
  }
}

function mapHistory(item: Record<string, unknown>, index: number): GapHistory {
  return {
    action: text(item.action) || `history-${index + 1}`,
    actorId: nullableText(item.actorId),
    detail: isRecord(item.detail) ? item.detail : {},
    createdAt: text(item.createdAt),
  }
}

function mapRealDetail(raw: Record<string, unknown>): GapDetail {
  const base = mapRealGap(raw, 0)
  return {
    ...base,
    messageIds: Array.isArray(raw.messageIds)
      ? raw.messageIds.filter((value): value is string => typeof value === 'string')
      : [],
    resolution: nullableText(raw.resolution),
    verification: isRecord(raw.verification) ? raw.verification : null,
    verifiedBy: nullableText(raw.verifiedBy),
    verifiedAt: nullableText(raw.verifiedAt),
    closedAt: nullableText(raw.closedAt),
    history: Array.isArray(raw.history)
      ? raw.history.filter(isRecord).map(mapHistory)
      : [],
  }
}

const result = useApiData<GapPage>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    const rows = PREVIEW_GAPS.filter(
      (item) =>
        (!status.value || item.status === status.value) &&
        (!query ||
          item.title.toLowerCase().includes(query) ||
          item.description.toLowerCase().includes(query) ||
          item.id.includes(query)),
    ).map(mapPreviewGap)
    return { items: rows, total: rows.length }
  }
  const params = new URLSearchParams({
    page: String(page.value),
    pageSize: String(pageSize),
  })
  if (status.value) params.set('status', status.value)
  if (filterTopicId.value.trim()) params.set('topicId', filterTopicId.value.trim())
  if (fromDate.value) params.set('from', fromDate.value)
  if (toDate.value) params.set('to', toDate.value)
  const payload = await apiGet<unknown>(`/admin/gaps?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(mapRealGap)
  const rawTotal = isRecord(payload) ? payload.total : undefined
  const total =
    typeof rawTotal === 'number' && Number.isFinite(rawTotal) ? rawTotal : items.length
  return { items, total }
})

const loadedGaps = computed(() => result.data.value?.items ?? [])
const gaps = computed(() => {
  const rows = loadedGaps.value
  if (auth.isPreview) return rows
  const query = appliedKeyword.value.trim().toLowerCase()
  if (!query) return rows
  return rows.filter((item) => item.title.toLowerCase().includes(query))
})
const total = computed(() => result.data.value?.total ?? 0)
const openCount = computed(
  () => gaps.value.filter((item) => ['open', 'working', 'new', 'investigating'].includes(item.status)).length,
)
const selectedGap = computed<GapRow | GapDetail | null>(() => {
  if (!selectedGapId.value) return null
  if (selectedDetail.value?.id === selectedGapId.value) return selectedDetail.value
  return loadedGaps.value.find((item) => item.id === selectedGapId.value) ?? null
})

function topicLabel(value: string): string {
  if (!value) return '—'
  return findTopic(value) ?? '—'
}

function ownerLabel(item: GapRow): string {
  if (auth.isPreview) return item.owner || '待指派'
  return item.ownerId ? `管理员 #${item.ownerId}` : '未指派'
}

function historySummary(entry: GapHistory): string {
  const detail = entry.detail
  const parts: string[] = []
  if (typeof detail.from === 'string' && typeof detail.to === 'string') {
    parts.push(
      `${STATUS_LABELS[detail.from] ?? detail.from} → ${STATUS_LABELS[detail.to] ?? detail.to}`,
    )
  }
  if (typeof detail.note === 'string' && detail.note) parts.push(`处置说明：${detail.note}`)
  if (typeof detail.ownerId === 'string' && detail.ownerId) {
    parts.push(`负责人 #${detail.ownerId}`)
  }
  const before = isRecord(detail.before) ? detail.before : null
  if (before) {
    if (typeof before.status === 'string' && before.status) {
      parts.push(`变更前状态：${STATUS_LABELS[before.status] ?? before.status}`)
    }
    if (typeof before.resolution === 'string' && before.resolution) {
      parts.push(`变更前处置结论：${before.resolution}`)
    } else {
      parts.push('变更前处置结论：无')
    }
    const verification = isRecord(before.verification) ? before.verification : null
    if (verification) {
      const evidence: string[] = []
      if (verification.messageId != null && verification.messageId !== '') {
        evidence.push(`复测消息 #${String(verification.messageId)}`)
      }
      if (typeof verification.outcome === 'string' && verification.outcome) {
        evidence.push(`结论 ${verification.outcome}`)
      }
      if (typeof verification.note === 'string' && verification.note) {
        evidence.push(`验证说明：${verification.note}`)
      }
      if (typeof verification.verifiedAt === 'string' && verification.verifiedAt) {
        evidence.push(`验证时间 ${verification.verifiedAt}`)
      }
      parts.push(`变更前验证结论/复测消息出处：${evidence.join('，') || '无'}`)
    } else {
      parts.push('变更前验证结论/复测消息出处：无')
    }
  }
  if (typeof detail.verificationMessageId === 'string' && detail.verificationMessageId) {
    parts.push(`本次复测消息 #${detail.verificationMessageId}`)
  }
  return parts.join(' · ') || entry.action
}

function verificationText(verification: Record<string, unknown> | null | undefined): string {
  if (!verification) return '—'
  const parts: string[] = []
  if (verification.messageId != null && verification.messageId !== '') {
    parts.push(`复测消息 #${String(verification.messageId)}`)
  }
  if (typeof verification.outcome === 'string' && verification.outcome) {
    parts.push(`结论 ${verification.outcome}`)
  }
  if (typeof verification.citationCount === 'number') {
    parts.push(`引用 ${verification.citationCount}`)
  }
  if (typeof verification.note === 'string' && verification.note) {
    parts.push(`说明：${verification.note}`)
  }
  if (typeof verification.verifiedAt === 'string' && verification.verifiedAt) {
    parts.push(`时间 ${verification.verifiedAt}`)
  }
  return parts.join(' · ') || '—'
}

function search(): void {
  appliedKeyword.value = keyword.value.trim()
  page.value = 1
  if (auth.isPreview) void result.reload()
}

function applyLocalKeyword(): void {
  if (!auth.isPreview) appliedKeyword.value = keyword.value.trim()
}

function onFilterChange(): void {
  if (auth.isPreview) appliedKeyword.value = keyword.value.trim()
  page.value = 1
  void result.reload()
}

function reset(): void {
  keyword.value = ''
  appliedKeyword.value = ''
  status.value = ''
  filterTopicId.value = ''
  fromDate.value = ''
  toDate.value = ''
  page.value = 1
  void result.reload()
}

function selectGap(item: GapRow): void {
  if (auth.isPreview) return
  selectedGapId.value = item.id
  selectedDetail.value = null
  detailError.value = ''
  actionNote.value = ''
  actionOwnerId.value = ''
  actionVerificationMessageId.value = ''
  void loadGapDetail(item.id)
}

async function loadGapDetail(gapId: string): Promise<void> {
  if (!gapId) return
  const sequence = ++detailRequestSeq
  detailLoading.value = true
  detailError.value = ''
  try {
    const payload = await apiGet<unknown>(`/admin/gaps/${encodeURIComponent(gapId)}`)
    if (sequence !== detailRequestSeq) return
    const detail = mapRealDetail(isRecord(payload) ? payload : {})
    if (!detail.id) throw new Error('缺口详情格式异常')
    selectedGapId.value = detail.id
    selectedDetail.value = detail
  } catch (error) {
    if (sequence !== detailRequestSeq) return
    selectedDetail.value = null
    detailError.value =
      error instanceof ApiError
        ? `${error.message}${error.code ? `（${error.code}）` : ''}`
        : error instanceof Error
          ? error.message
          : '缺口详情加载失败'
  } finally {
    if (sequence === detailRequestSeq) detailLoading.value = false
  }
}

function retryLoadDetail(): void {
  if (selectedGapId.value) void loadGapDetail(selectedGapId.value)
}

function openCreate(): void {
  form.messageId = ''
  form.title = ''
  form.topicId = auth.isPreview ? 'academic' : ''
  form.description = ''
  createOpen.value = true
}

async function createGap(): Promise<void> {
  if (saving.value) return
  const title = form.title.trim()
  if (!title) {
    ElMessage.warning('请填写缺口标题')
    return
  }
  if (title.length > 500) {
    ElMessage.warning('缺口标题不能超过 500 字')
    return
  }
  if (auth.isPreview) {
    if (!form.description.trim()) {
      ElMessage.warning('请说明缺少依据的问题或冲突点')
      return
    }
    const created: AdminGap = {
      id: `gap-preview-${Date.now()}`,
      title,
      topicId: form.topicId,
      frequency: 1,
      status: 'new',
      owner: '待指派',
      createdAt: '2026-12-22 11:20',
      lastSeenAt: '2026-12-22 11:20',
      description: form.description.trim(),
    }
    const rows = [mapPreviewGap(created, 0), ...(result.data.value?.items ?? [])]
    result.data.value = { items: rows, total: rows.length }
    createOpen.value = false
    ElMessage.success('本地预览：已登记知识缺口')
    return
  }
  const messageId = form.messageId.trim()
  const topicId = form.topicId.trim()
  if (!isPositiveId(messageId)) {
    ElMessage.warning('来源回答消息 ID 必须为正整数字符串')
    return
  }
  if (!findTopic(topicId)) {
    ElMessage.warning('请选择咨询主题')
    return
  }
  const payload = { messageId, title, topicId }
  const signature = JSON.stringify(payload)
  if (createAttempt?.signature !== signature) {
    createAttempt = { signature, key: createUuid() }
  }
  const idempotencyKey = createAttempt.key
  saving.value = true
  try {
    const response = await apiPost<unknown>('/admin/gaps', payload, {
      headers: { 'Idempotency-Key': idempotencyKey },
    })
    createAttempt = undefined
    const detail = mapRealDetail(isRecord(response) ? response : {})
    selectedGapId.value = detail.id
    selectedDetail.value = null
    actionNote.value = ''
    actionOwnerId.value = ''
    actionVerificationMessageId.value = ''
    createOpen.value = false
    await Promise.all([
      result.reload(),
      detail.id ? loadGapDetail(detail.id) : Promise.resolve(),
    ])
    ElMessage.success('知识缺口已登记或合并到已有缺口')
  } catch (error) {
    notifyApiError(error, '登记知识缺口')
  } finally {
    saving.value = false
  }
}

function changeStatus(item: GapRow, event: Event): void {
  const next = (event.target as HTMLSelectElement).value
  if (next === item.status) return
  if (!auth.isPreview) {
    ElMessage.warning('真实模式请使用合法状态机的处置按钮')
    return
  }
  const rows = (result.data.value?.items ?? []).map((gap) =>
    gap.id === item.id ? { ...gap, status: next } : gap,
  )
  result.data.value = { items: rows, total: result.data.value?.total ?? rows.length }
  ElMessage.success('本地预览：已更新缺口状态')
}

async function transitionGap(gap: GapRow | GapDetail, target: GapStatus): Promise<void> {
  if (updatingId.value) return
  if (!(TRANSITIONS[gap.status] ?? []).includes(target)) {
    ElMessage.warning(`当前状态 ${gap.status || '未知'} 不允许变更为 ${target}`)
    return
  }
  const note = actionNote.value.trim()
  if (!note) {
    ElMessage.warning('请填写处置说明（note 必填）')
    return
  }
  if (note.length > 1000) {
    ElMessage.warning('处置说明不能超过 1000 字')
    return
  }
  const ownerId = actionOwnerId.value.trim()
  if (ownerId && !isPositiveId(ownerId)) {
    ElMessage.warning('负责人 ID 必须为正整数字符串')
    return
  }
  let verificationMessageId = ''
  if (target === 'verified') {
    verificationMessageId = actionVerificationMessageId.value.trim()
    if (!isPositiveId(verificationMessageId)) {
      ElMessage.warning('提交验证必须填写复测回答的消息 ID（正整数字符串）')
      return
    }
  }
  if (gap.revision == null) {
    ElMessage.warning('缺口修订号未返回，请刷新后重试')
    return
  }
  const payload: {
    status: GapStatus
    note: string
    ownerId?: string
    verificationMessageId?: string
  } = { status: target, note }
  if (ownerId) payload.ownerId = ownerId
  if (target === 'verified') payload.verificationMessageId = verificationMessageId
  updatingId.value = gap.id
  try {
    const response = await apiPatch<unknown>(
      `/admin/gaps/${encodeURIComponent(gap.id)}`,
      payload,
      { headers: { 'If-Match': String(gap.revision) } },
    )
    const detail = mapRealDetail(isRecord(response) ? response : {})
    const detailId = detail.id || gap.id
    selectedGapId.value = detailId
    selectedDetail.value = null
    actionNote.value = ''
    actionOwnerId.value = ''
    actionVerificationMessageId.value = ''
    await Promise.all([result.reload(), loadGapDetail(detailId)])
    ElMessage.success('缺口状态已更新')
  } catch (error) {
    if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
      ElMessage.warning('缺口版本已变化（REVISION_CONFLICT），已刷新列表与选中记录，请重新确认后重试')
    } else {
      notifyApiError(error, '更新缺口状态')
    }
    const previousHistory = selectedDetail.value?.history ?? []
    const previousId = selectedGapId.value
    selectedDetail.value = null
    await result.reload()
    const refreshed = loadedGaps.value.find((item) => item.id === previousId)
    if (refreshed && previousHistory.length) {
      selectedDetail.value = {
        ...refreshed,
        messageIds: [],
        resolution: null,
        verification: null,
        verifiedBy: null,
        verifiedAt: null,
        closedAt: null,
        history: previousHistory,
      }
    }
  } finally {
    updatingId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Knowledge gaps"
      title="知识缺口"
      description="汇总证据不足、口径冲突或反复被问到的问题，再交由责任部门补充文档或标准问；知识缺口本身不是回答依据。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="openCreate">
          <AppIcon name="plus" :size="15" />
          登记缺口
        </button>
      </template>
    </PageHeader>

    <div class="ap-toolbar">
      <form class="ap-search" @submit.prevent="search">
        <AppIcon name="search" :size="16" />
        <input
          v-model="keyword"
          type="search"
          :placeholder="auth.isPreview ? '搜索缺口标题、说明或编号' : '筛选当前页标题（本地）'"
          :aria-label="auth.isPreview ? '搜索知识缺口' : '筛选当前页标题（本地）'"
          @input="applyLocalKeyword"
        />
      </form>
      <template v-if="!auth.isPreview">
        <select v-model="filterTopicId" class="select" aria-label="筛选主题" @change="onFilterChange">
          <option value="">全部主题</option>
          <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
        </select>
        <button v-if="topicError" type="button" class="btn btn-ghost btn-sm" @click="loadTopics">重新加载主题</button>
        <input
          v-model="fromDate"
          class="input gap-filter-date"
          type="date"
          aria-label="起始日期"
          @change="onFilterChange"
        />
        <input
          v-model="toDate"
          class="input gap-filter-date"
          type="date"
          aria-label="结束日期"
          @change="onFilterChange"
        />
      </template>
      <select v-model="status" class="select" aria-label="缺口状态" @change="onFilterChange">
        <option value="">全部状态</option>
        <option v-for="value in statusOptions" :key="value" :value="value">
          {{ STATUS_LABELS[value] || value }}
        </option>
      </select>
      <button type="button" class="btn btn-ghost btn-sm" @click="reset">
        <AppIcon name="x" :size="14" />
        重置
      </button>
      <span class="ap-count">{{ openCount }} 条待跟进 / {{ total }} 条</span>
    </div>

    <section v-if="!auth.isPreview && selectedGap" class="ap-panel gap-detail-panel" data-testid="gap-detail-panel">
      <header class="gap-detail-head">
        <div>
          <span class="eyebrow">Gap workflow</span>
          <h2>{{ selectedGap.title }}</h2>
          <p class="ap-muted">
            {{ topicLabel(selectedGap.topicId) }} · 缺口 #{{ selectedGap.id }}
          </p>
        </div>
        <StatusChip
          :label="STATUS_LABELS[selectedGap.status] || selectedGap.status"
          :tone="STATUS_TONES[selectedGap.status] || 'neutral'"
        />
      </header>
      <div
        v-if="detailLoading"
        class="gap-detail-status"
        role="status"
        data-testid="gap-detail-loading"
      >
        正在加载缺口详情（含关联消息、历史处置与复测出处）…
      </div>
      <div
        v-else-if="detailError"
        class="gap-detail-error"
        role="alert"
        data-testid="gap-detail-error"
      >
        <span>缺口详情加载失败：{{ detailError }}</span>
        <button type="button" class="btn btn-ghost btn-sm" @click="retryLoadDetail">
          重试加载详情
        </button>
      </div>
      <dl class="gap-detail-meta">
        <div><dt>出现次数</dt><dd>{{ selectedGap.count ?? '—' }}</dd></div>
        <div><dt>负责人</dt><dd>{{ ownerLabel(selectedGap) }}</dd></div>
        <div><dt>最近出现</dt><dd>{{ campusTime(selectedGap.lastSeenAt) }}</dd></div>
        <div><dt>创建 / 更新</dt><dd>{{ campusTime(selectedGap.createdAt) }} / {{ campusTime(selectedGap.updatedAt) }}</dd></div>
      </dl>
      <p v-if="selectedGap.resolution" class="gap-resolution">当前处置结论：{{ selectedGap.resolution }}</p>
      <p v-if="selectedGap.messageIds?.length" class="gap-resolution">
        关联消息：<span class="ap-mono">{{ selectedGap.messageIds.join('、') }}</span>
      </p>
      <p v-if="selectedGap.verification" class="gap-resolution">
        当前验证记录：{{ verificationText(selectedGap.verification) }}
      </p>
      <p v-if="selectedGap.verifiedBy" class="gap-resolution">
        验证人：管理员 #{{ selectedGap.verifiedBy }}
        <template v-if="selectedGap.verifiedAt"> · {{ campusTime(selectedGap.verifiedAt) }}</template>
      </p>
      <p v-if="selectedGap.closedAt" class="gap-resolution">
        关闭时间：{{ campusTime(selectedGap.closedAt) }}
      </p>

      <div class="gap-action-form">
        <label class="field field--full">
          <span>处置说明（note，必填，≤1000 字）</span>
          <textarea
            v-model="actionNote"
            class="textarea"
            rows="3"
            maxlength="1000"
            aria-label="处置说明"
            placeholder="填写领取、验证、关闭或重开的原因与处理说明"
          ></textarea>
        </label>
        <div class="form-grid form-grid--pair">
          <label class="field">
            <span>负责人 ID（可选，管理员账号数字 ID）</span>
            <input
              v-model="actionOwnerId"
              class="input"
              type="text"
              inputmode="numeric"
              maxlength="19"
              aria-label="负责人 ID"
              placeholder="可选：仅填写管理员 ID"
            />
          </label>
          <label v-if="selectedGap.status === 'working'" class="field">
            <span>复测回答消息 ID（提交验证必填）</span>
            <input
              v-model="actionVerificationMessageId"
              class="input"
              type="text"
              inputmode="numeric"
              maxlength="19"
              aria-label="复测回答消息 ID"
              placeholder="有引用的 answered/partial 回答 messageId"
            />
          </label>
        </div>
        <div class="gap-action-buttons">
          <button
            v-if="selectedGap.status === 'open'"
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="updatingId === selectedGap.id"
            @click="transitionGap(selectedGap, 'working')"
          >
            领取
          </button>
          <button
            v-else-if="selectedGap.status === 'working'"
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="updatingId === selectedGap.id"
            @click="transitionGap(selectedGap, 'verified')"
          >
            提交验证
          </button>
          <template v-else-if="selectedGap.status === 'verified'">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="updatingId === selectedGap.id"
              @click="transitionGap(selectedGap, 'closed')"
            >
              确认关闭
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="updatingId === selectedGap.id"
              @click="transitionGap(selectedGap, 'working')"
            >
              复测不通过
            </button>
          </template>
          <button
            v-else-if="selectedGap.status === 'closed'"
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="updatingId === selectedGap.id"
            @click="transitionGap(selectedGap, 'open')"
          >
            重开
          </button>
          <span v-else class="ap-muted">当前状态不支持处置操作。</span>
        </div>
      </div>

      <section v-if="selectedGap.history?.length" class="gap-history" data-testid="gap-history">
        <h3>处置历史（旧处置记录）</h3>
        <ul>
          <li v-for="(entry, index) in selectedGap.history" :key="`${entry.createdAt}-${index}`">
            <strong>{{ entry.action }}</strong>
            <span>{{ campusTime(entry.createdAt) }} · {{ entry.actorId ? `管理员 #${entry.actorId}` : '系统' }}</span>
            <p>{{ historySummary(entry) }}</p>
          </li>
        </ul>
      </section>
      <p v-else class="ap-muted">暂无历史处置记录。</p>
    </section>

    <section class="ap-panel">
      <ApiState :state="result.state" :api-ids="['API-058', 'API-059', 'API-060', 'API-061']" hint="知识缺口加载失败，请重试。" :rows="4" @retry="result.reload">
        <div v-if="gaps.length" class="gap-grid">
          <article
            v-for="item in gaps"
            :key="item.id"
            class="gap-card"
            :class="{
              'is-closed': item.status === 'closed' || item.status === 'resolved',
              'is-selected': !auth.isPreview && selectedGapId === item.id,
              'is-clickable': !auth.isPreview,
            }"
            @click="!auth.isPreview && selectGap(item)"
          >
            <header>
              <StatusChip :label="STATUS_LABELS[item.status] || item.status" :tone="STATUS_TONES[item.status] || 'neutral'" />
              <span class="chip">{{ topicLabel(item.topicId) }}</span>
              <span class="ap-mono">{{ item.id }}</span>
            </header>
            <h3>{{ item.title }}</h3>
            <p v-if="auth.isPreview">{{ item.description || '尚未补充说明' }}</p>
            <dl>
              <div><dt>出现次数</dt><dd>{{ item.count ?? '—' }}</dd></div>
              <div><dt>负责人</dt><dd>{{ ownerLabel(item) }}</dd></div>
              <div><dt>最近出现</dt><dd>{{ campusTime(item.lastSeenAt) }}</dd></div>
              <div v-if="auth.isPreview"><dt>更新时间</dt><dd>{{ campusTime(item.updatedAt) }}</dd></div>
              <div v-else><dt>修订号</dt><dd>r{{ item.revision ?? '—' }}</dd></div>
            </dl>
            <footer>
              <span v-if="auth.isPreview" class="ap-muted">关联消息 <span class="ap-mono">{{ item.relatedMessageId || '—' }}</span></span>
              <span v-else class="ap-muted">创建 {{ campusTime(item.createdAt) }}</span>
              <label v-if="auth.isPreview" class="gap-status">
                <span class="sr-only">更新缺口状态</span>
                <select class="select" :value="item.status" :disabled="updatingId === item.id" @change="changeStatus(item, $event)">
                  <option v-for="value in statusOptions" :key="value" :value="value">
                    {{ STATUS_LABELS[value] || value }}
                  </option>
                </select>
              </label>
              <button
                v-else
                type="button"
                class="btn btn-ghost btn-sm"
                @click.stop="selectGap(item)"
              >
                查看处置
              </button>
            </footer>
          </article>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="compass" :size="32" class="empty-block__icon" />
          <h3>没有符合条件的知识缺口</h3>
          <p>可登记新的缺口，或调整状态筛选查看已解决记录。</p>
        </div>
      </ApiState>
      <p class="ap-note">
        <AppIcon name="info" :size="15" />
        缺口状态变化不会触发模型自动学习。补充依据需通过文档发布或 FAQ 审核流程完成，并在上线后复查。
      </p>
    </section>

    <div v-if="createOpen" class="ap-layer" @click.self="createOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="登记知识缺口">
        <header>
          <h2>登记知识缺口</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭登记窗口" @click="createOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label v-if="!auth.isPreview" class="field">
          <span>来源回答消息 ID <em class="ap-required">*</em></span>
          <input
            v-model="form.messageId"
            class="input"
            type="text"
            inputmode="numeric"
            maxlength="19"
            aria-label="来源回答消息 ID"
            placeholder="已完成回答的助手消息数字 ID"
          />
        </label>
        <label class="field">
          <span>缺口标题 <em class="ap-required">*</em></span>
          <input v-model="form.title" class="input" type="text" maxlength="500" placeholder="概括反复出现但缺少依据的问题" />
        </label>
        <label class="field">
          <span>咨询主题 <em class="ap-required">*</em></span>
          <select v-model="form.topicId" class="select" aria-label="咨询主题">
            <option disabled value="">请选择主题</option>
            <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
          <small v-if="topicError" role="alert">{{ topicError }} <button type="button" @click="loadTopics">重试</button></small>
        </label>
        <label v-if="auth.isPreview" class="field">
          <span>问题说明 <em class="ap-required">*</em></span>
          <textarea v-model="form.description" class="textarea" rows="4" placeholder="描述缺少的依据、冲突口径或需要补充的文档；不要填写个人敏感信息。"></textarea>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="createOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="createGap">{{ saving ? '提交中…' : '确认登记' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.gap-filter-input {
  width: 9rem;
}

.gap-filter-date {
  width: 9.5rem;
}

.gap-detail-panel {
  margin-bottom: 0.85rem;
  padding: 1rem;
}

.gap-detail-status {
  margin-bottom: 0.65rem;
  padding: 0.55rem 0.65rem;
  border-radius: 8px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.68rem;
}

.gap-detail-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.65rem;
  padding: 0.55rem 0.65rem;
  border: 1px solid #e2b6ab;
  border-radius: 8px;
  color: var(--danger);
  background: #fff7f4;
  font-size: 0.68rem;
  line-height: 1.6;
}

.gap-detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.7rem;
}

.gap-detail-head h2 {
  margin: 0.1rem 0 0.2rem;
  font-size: 1.05rem;
}

.gap-detail-meta {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.6rem;
  margin: 0 0 0.8rem;
  padding: 0.6rem 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.gap-detail-meta dt {
  color: var(--muted);
  font-size: 0.61rem;
}

.gap-detail-meta dd {
  margin: 0.16rem 0 0;
  color: var(--ink-soft);
  font-size: 0.68rem;
  overflow-wrap: anywhere;
}

.gap-resolution {
  margin-bottom: 0.7rem;
  color: var(--ink-soft);
  font-size: 0.72rem;
}

.gap-action-form {
  margin-bottom: 0.8rem;
}

.gap-action-form .field--full {
  margin-bottom: 0.65rem;
}

.form-grid--pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.65rem;
}

.gap-action-buttons {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-top: 0.65rem;
}

.gap-history {
  padding-top: 0.7rem;
  border-top: 1px solid var(--line);
}

.gap-history h3 {
  margin-bottom: 0.45rem;
  font-size: 0.82rem;
}

.gap-history ul {
  display: grid;
  gap: 0.45rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.gap-history li {
  padding: 0.5rem 0.6rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fffdf8;
  font-size: 0.67rem;
}

.gap-history li strong {
  margin-right: 0.4rem;
}

.gap-history li span {
  color: var(--muted);
  font-size: 0.62rem;
}

.gap-history li p {
  margin: 0.28rem 0 0;
  color: var(--ink-soft);
  line-height: 1.6;
}

.gap-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}

.gap-card {
  display: flex;
  flex-direction: column;
  padding: 0.9rem;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fffef9;
}

.gap-card.is-clickable {
  cursor: pointer;
}

.gap-card.is-selected {
  border-color: var(--forest);
  box-shadow: 0 0 0 2px var(--forest-soft);
}

.gap-card.is-closed {
  opacity: 0.78;
}

.gap-card header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.65rem;
  color: var(--muted);
}

.gap-card h3 {
  margin-bottom: 0.35rem;
  font-size: 0.86rem;
  line-height: 1.55;
}

.gap-card > p {
  flex: 1;
  color: var(--ink-soft);
  font-size: 0.72rem;
  line-height: 1.75;
}

.gap-card dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
  margin: 0.75rem 0;
  padding: 0.6rem 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.gap-card dt {
  color: var(--muted);
  font-size: 0.6rem;
}

.gap-card dd {
  margin: 0.16rem 0 0;
  color: var(--ink-soft);
  font-size: 0.66rem;
  overflow-wrap: anywhere;
}

.gap-card footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.gap-status .select {
  width: auto;
  min-height: 2rem;
  padding: 0.32rem 1.6rem 0.32rem 0.55rem;
  font-size: 0.66rem;
}

@media (max-width: 900px) {
  .gap-grid,
  .gap-detail-meta,
  .form-grid--pair {
    grid-template-columns: 1fr;
  }
}
</style>
