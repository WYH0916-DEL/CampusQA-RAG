<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, nextTick, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import GapEvidence from '@/components/GapEvidence.vue'
import GapAnswerPicker from '@/components/GapAnswerPicker.vue'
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
  owners?: { id: string; name: string }[]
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
const pageSize = 12
const createOpen = ref(false)
const saving = ref(false)
const updatingId = ref('')
const selectedGapId = ref('')
const detailPanel = ref<HTMLElement>()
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
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  if (status.value) params.set('status', status.value)
  if (filterTopicId.value.trim()) params.set('topicId', filterTopicId.value.trim())
  if (fromDate.value) params.set('from', fromDate.value)
  if (toDate.value) params.set('to', toDate.value)
  const payload = await apiGet<unknown>(`/admin/gaps?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(mapRealGap)
  const rawTotal = isRecord(payload) ? payload.total : undefined
  const total =
    typeof rawTotal === 'number' && Number.isFinite(rawTotal) ? rawTotal : items.length
  const owners = (payload as GapPage).owners ?? []
  return { items, total, owners }
})

const loadedGaps = computed(() => result.data.value?.items ?? [])
const gaps = loadedGaps
const owners = computed(() => result.data.value?.owners ?? [])
const total = computed(() => result.data.value?.total ?? 0)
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
  return item.ownerId ? owners.value.find(o => o.id === item.ownerId)?.name ?? '原负责人' : '未指派'
}

const actionLabels: Record<string, string> = {
  'gap.create': '登记缺口', 'gap.transition': '状态变更', 'gap.contribute': '补充问答',
  'gap.contribute_duplicate': '重复登记', 'gap.verify': '复测核验',
}

function adminName(id: unknown) {
  return owners.value.find(owner => owner.id === String(id))?.name ?? '管理员'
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
  if (detail.ownerId) {
    parts.push(`负责人 ${adminName(detail.ownerId)}`)
  }
  const before = isRecord(detail.before) ? detail.before : null
  if (before) {
    if (typeof before.status === 'string' && before.status) {
      parts.push(`变更前状态：${STATUS_LABELS[before.status] ?? before.status}`)
    }
    if (typeof before.resolution === 'string' && before.resolution) {
      parts.push(`变更前处置结论：${before.resolution}`)
    }
    if (isRecord(before.verification)) {
      parts.push(`上次复测：${verificationText(before.verification)}`)
    }
  }
  return parts.join(' · ')
}

function verificationText(verification: Record<string, unknown>): string {
  const parts: string[] = []
  if (verification.outcome === 'answered') parts.push('完整回答')
  if (verification.outcome === 'partial') parts.push('部分回答')
  if (typeof verification.citationCount === 'number') {
    parts.push(`引用 ${verification.citationCount}`)
  }
  if (typeof verification.note === 'string' && verification.note) {
    parts.push(`说明：${verification.note}`)
  }
  if (typeof verification.verifiedAt === 'string' && verification.verifiedAt) {
    parts.push(`时间 ${campusTime(verification.verifiedAt)}`)
  }
  return parts.join(' · ') || '—'
}

function search(): void {
  appliedKeyword.value = keyword.value.trim()
  page.value = 1
  void result.reload()
}

function changePage(next: number) {
  page.value = next
  void result.reload()
}

function onFilterChange(): void {
  appliedKeyword.value = keyword.value.trim()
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
  if (auth.isPreview || updatingId.value || selectedGapId.value === item.id) return
  if (actionNote.value.trim() && !window.confirm('切换缺口会放弃未提交的处置说明，继续吗？')) return
  selectedGapId.value = item.id
  selectedDetail.value = null
  detailError.value = ''
  actionNote.value = ''
  actionOwnerId.value = ''
  actionVerificationMessageId.value = ''
  void loadGapDetail(item.id)
  void nextTick(() => detailPanel.value?.scrollIntoView?.({ block: 'nearest' }))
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
  if (updatingId.value) return
  if (actionNote.value.trim() && !window.confirm('登记新缺口后会切换记录，继续吗？')) return
  form.messageId = ''
  form.title = ''
  form.topicId = auth.isPreview ? 'academic' : ''
  form.description = ''
  createOpen.value = true
}

async function createGap(): Promise<void> {
  if (saving.value || updatingId.value) return
  const title = form.title.trim()
  if (!title) {
    ElMessage.warning('请填写缺口标题')
    return
  }
  if (title.length > 200) {
    ElMessage.warning('缺口标题不能超过 200 字')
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
    ElMessage.warning('请选择来源回答')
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
    ElMessage.warning('请在缺口详情中进行处置')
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
    ElMessage.warning('请填写处置说明')
    return
  }
  if (note.length > 1000) {
    ElMessage.warning('处置说明不能超过 1000 字')
    return
  }
  const ownerId = actionOwnerId.value.trim()
  if (ownerId && !isPositiveId(ownerId)) {
    ElMessage.warning('请重新选择负责人')
    return
  }
  let verificationMessageId = ''
  if (target === 'verified') {
    verificationMessageId = actionVerificationMessageId.value.trim()
    if (!isPositiveId(verificationMessageId)) {
      ElMessage.warning('请选择复测回答')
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
  if (target === 'working' && ownerId) payload.ownerId = ownerId
  else if (target === 'working' && !gap.ownerId && auth.user?.id) payload.ownerId = auth.user.id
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
  } catch (error) {
    if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
      ElMessage.warning('其他人已更新这条缺口，请核对最新内容后重试')
      actionVerificationMessageId.value = ''
      actionOwnerId.value = ''
      await Promise.all([result.reload(), loadGapDetail(gap.id)])
    } else {
      notifyApiError(error, '更新缺口状态')
    }
  } finally {
    updatingId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      title="知识缺口"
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
          placeholder="搜索缺口标题"
          aria-label="搜索知识缺口"
          maxlength="200"
        />
        <button type="submit" class="btn btn-ghost btn-sm">搜索</button>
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
      <span class="ap-count">共 {{ total }} 条</span>
    </div>

    <section v-if="!auth.isPreview && selectedGap" ref="detailPanel" class="ap-panel gap-detail-panel" data-testid="gap-detail-panel">
      <header class="gap-detail-head">
        <div>
          <h2>{{ selectedGap.title }}</h2>
          <p class="ap-muted">
            {{ topicLabel(selectedGap.topicId) }}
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
        正在加载详情…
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
      <GapEvidence v-if="selectedGap.messageIds?.length" :key="selectedGap.messageIds.join(',')" :ids="selectedGap.messageIds" label="查看来源问答" />
      <GapEvidence v-if="selectedGap.verification?.messageId" :key="`verify-${selectedGap.verification.messageId}`" :ids="[String(selectedGap.verification.messageId)]" label="查看复测依据" />
      <p v-if="selectedGap.verification" class="gap-resolution">
        当前验证记录：{{ verificationText(selectedGap.verification) }}
      </p>
      <p v-if="selectedGap.verifiedBy" class="gap-resolution">
        验证人：{{ adminName(selectedGap.verifiedBy) }}
        <template v-if="selectedGap.verifiedAt"> · {{ campusTime(selectedGap.verifiedAt) }}</template>
      </p>
      <p v-if="selectedGap.closedAt" class="gap-resolution">
        关闭时间：{{ campusTime(selectedGap.closedAt) }}
      </p>

      <fieldset v-if="selectedDetail && !detailLoading" class="gap-action-form" :disabled="!!updatingId" style="border: 0; min-width: 0; padding: 0">
        <label class="field field--full">
          <span>处置说明（必填）</span>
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
          <label v-if="selectedGap.status === 'open' || selectedGap.status === 'verified'" class="field">
            <span>{{ selectedGap.status === 'verified' ? '复测不通过时转交给' : '负责人' }}</span>
            <select v-model="actionOwnerId" class="select" aria-label="负责人">
              <option value="">{{ selectedGap.ownerId ? '保留原负责人' : '由我领取' }}</option>
              <option v-for="owner in owners" :key="owner.id" :value="owner.id">{{ owner.name }}</option>
            </select>
          </label>
          <GapAnswerPicker v-if="selectedGap.status === 'working'" :key="selectedGap.id" v-model="actionVerificationMessageId" :verify-gap="selectedGap.id" />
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
      </fieldset>

      <section v-if="selectedGap.history?.length" class="gap-history" data-testid="gap-history">
        <h3>处置历史</h3>
        <ul>
          <li v-for="(entry, index) in selectedGap.history" :key="`${entry.createdAt}-${index}`">
            <strong>{{ actionLabels[entry.action] ?? '处理记录' }}</strong>
            <span>{{ campusTime(entry.createdAt) }} · {{ entry.actorId ? adminName(entry.actorId) : '系统' }}</span>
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
            </header>
            <h3>{{ item.title }}</h3>
            <p v-if="auth.isPreview">{{ item.description || '尚未补充说明' }}</p>
            <dl>
              <div><dt>出现次数</dt><dd>{{ item.count ?? '—' }}</dd></div>
              <div><dt>负责人</dt><dd>{{ ownerLabel(item) }}</dd></div>
              <div><dt>最近出现</dt><dd>{{ campusTime(item.lastSeenAt) }}</dd></div>
              <div v-if="auth.isPreview"><dt>更新时间</dt><dd>{{ campusTime(item.updatedAt) }}</dd></div>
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
      <nav v-if="!auth.isPreview && total > pageSize" class="gap-action-buttons" aria-label="知识缺口分页">
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page <= 1 || result.state.loading" @click="changePage(page - 1)">上一页</button>
        {{ page }} / {{ Math.ceil(total / pageSize) }}
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page * pageSize >= total || result.state.loading" @click="changePage(page + 1)">下一页</button>
      </nav>
    </section>

    <div v-if="createOpen" class="ap-layer" @click.self="!saving && (createOpen = false)">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="登记知识缺口">
        <header>
          <h2>登记知识缺口</h2>
          <button type="button" :disabled="saving" class="ap-icon-button" aria-label="关闭登记窗口" @click="createOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <GapAnswerPicker v-if="!auth.isPreview" v-model="form.messageId" @select="id => { if (id && findTopic(id)) form.topicId = id }" />
        <label class="field">
          <span>缺口标题 <em class="ap-required">*</em></span>
          <input v-model="form.title" class="input" type="text" maxlength="200" placeholder="概括反复出现但缺少依据的问题" />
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
          <button type="button" class="btn btn-ghost btn-sm" :disabled="saving" @click="createOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="createGap">{{ saving ? '提交中…' : '确认登记' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
:deep(.page-heading__action) { display: flex; gap: .5rem; }
.gap-detail-panel { scroll-margin-top: 5rem; overflow-wrap: anywhere; }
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
  grid-template-columns: minmax(0, 1fr);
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
