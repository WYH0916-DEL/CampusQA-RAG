<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import {
  EXPERIMENT_BATCH_STATUS_LABELS,
  EXPERIMENT_GROUP_LABELS,
  EXPERIMENT_KIND_LABELS,
  ONLINE_EXPERIMENT_GROUP_CODES,
  isExperimentKind,
  safeExperimentStatusLabel,
  type ExperimentBatchStatus,
  type ExperimentKind,
} from '@/api/contractEnums'
import { apiGet, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_EXPERIMENTS, type Experiment, type ExperimentGroup } from '@/data/adminFixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

type ExperimentRow = Omit<Experiment, 'status'> & {
  // 保留接口原始 status 文案，展示时统一经安全映射，不把未知状态强转为 draft。
  status: string
  revision?: string
}

interface ExperimentItem {
  itemId: string
  question: string
  groupId: string
  groupLabel: string
  answer: string
  evidenceCount: number
  latencyMs: number
  verdict: string
  reason: string
  rated: boolean
}

interface ExperimentDetail {
  conditions: Record<string, unknown>
  groups: ExperimentGroup[]
  items: ExperimentItem[]
  note: string
}

const GROUP_OPTIONS = ONLINE_EXPERIMENT_GROUP_CODES.map((code) => ({
  id: code,
  label: `${code} 组 · ${EXPERIMENT_GROUP_LABELS[code]}`,
}))

type StatusTone = 'neutral' | 'info' | 'ok' | 'warn' | 'danger'

const CONTRACT_STATUS_TONES: Record<ExperimentBatchStatus, StatusTone> = {
  queued: 'neutral',
  running: 'info',
  succeeded: 'ok',
  partial_failed: 'warn',
  failed: 'danger',
  cancelled: 'warn',
}

// draft/completed 仅作为旧预览兼容项保留，契约正式状态以 EXPERIMENT_BATCH_STATUS_LABELS 为准。
const LEGACY_STATUS_LABELS: Record<string, string> = {
  draft: '草稿（旧预览）',
  completed: '已完成（旧预览）',
}

const LEGACY_STATUS_TONES: Record<string, StatusTone> = {
  draft: 'neutral',
  completed: 'ok',
}

const STATUS_LABELS: Record<string, string> = {
  ...LEGACY_STATUS_LABELS,
  ...EXPERIMENT_BATCH_STATUS_LABELS,
}

const STATUS_TONES: Record<string, StatusTone> = {
  ...LEGACY_STATUS_TONES,
  ...CONTRACT_STATUS_TONES,
}

const MODE_LABELS: Record<ExperimentKind, string> = EXPERIMENT_KIND_LABELS

function lookupOwn(table: Record<string, string>, key: string): string | undefined {
  return Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined
}

function statusLabel(status: string): string {
  const formal = lookupOwn(EXPERIMENT_BATCH_STATUS_LABELS, status)
  if (formal !== undefined) return formal
  return lookupOwn(LEGACY_STATUS_LABELS, status) ?? safeExperimentStatusLabel(status)
}

function statusTone(status: string): StatusTone {
  if (!Object.prototype.hasOwnProperty.call(STATUS_TONES, status)) return 'neutral'
  return STATUS_TONES[status] ?? 'neutral'
}

function isSucceededStatus(status: string): boolean {
  return status === 'succeeded' || status === 'completed'
}

const VERDICT_LABELS: Record<string, string> = {
  correct: '正确',
  partial: '部分正确',
  incorrect: '错误',
  ungrounded: '无依据',
}

const auth = useAuthStore()
const statusFilter = ref('')
const modeFilter = ref('')
const modalOpen = ref(false)
const saving = ref(false)
const busyId = ref('')
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const activeExperiment = ref<ExperimentRow | null>(null)
const detail = ref<ExperimentDetail | null>(null)
const createForm = reactive({ question: '', asOf: todayString(), snapshotId: '', groups: [] as string[] })

function todayString(): string {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function unwrap(value: unknown): Record<string, unknown> {
  const raw = record(value)
  return raw.data && !Array.isArray(raw.data) ? record(raw.data) : raw
}

function arrayOf(value: unknown, keys: string[]): Record<string, unknown>[] {
  if (Array.isArray(value)) return value.map(record)
  const raw = record(value)
  for (const key of [...keys, 'items', 'data', 'records', 'list']) {
    if (Array.isArray(raw[key])) return (raw[key] as unknown[]).map(record)
  }
  return []
}

function normalizeGroup(item: unknown): ExperimentGroup {
  const raw = record(item)
  const label = String(raw.label ?? raw.groupLabel ?? raw.shortName ?? '')
  const fallbackId = label.match(/[A-F]/)?.[0] ?? ''
  return {
    id: String(raw.id ?? raw.groupId ?? raw.arm ?? fallbackId),
    label: label || `${{ B: 'B 组', C: 'C 组', D: 'D 组', E: 'E 组', F: 'F 组' }[fallbackId] ?? fallbackId} 组`,
    summary: String(raw.summary ?? raw.description ?? raw.configSummary ?? raw.note ?? ''),
  }
}

function normalizeExperiment(item: Record<string, unknown>, index: number): ExperimentRow {
  const rawGroups = Array.isArray(item.groups) ? item.groups.map(normalizeGroup) : []
  const rawStatus = item.status == null ? '' : String(item.status)
  const rawMode = String(item.mode ?? 'sandbox')
  return {
    id: String(item.id ?? item.runId ?? `exp-${index + 1}`),
    name: String(item.name ?? item.question ?? '未命名实验批次'),
    status: rawStatus,
    mode: isExperimentKind(rawMode) ? rawMode : 'sandbox',
    creator: String(item.creator ?? item.createdBy ?? '待确认'),
    createdAt: String(item.createdAt ?? ''),
    finishedAt: item.finishedAt ? String(item.finishedAt) : undefined,
    progress: item.progress == null ? undefined : Number(item.progress),
    groups: rawGroups,
    note: String(item.note ?? item.question ?? ''),
    blind: Boolean(item.blind),
    revision: item.revision == null ? undefined : String(item.revision),
  }
}

const result = useApiData<ExperimentRow[]>(async () => {
  if (auth.isPreview) {
    return PREVIEW_EXPERIMENTS.filter((item) => (!statusFilter.value || item.status === statusFilter.value) && (!modeFilter.value || item.mode === modeFilter.value)).map(
      (item) => ({ ...item, groups: item.groups.map((group) => ({ ...group })) }),
    )
  }
  const params = new URLSearchParams({ page: '1', pageSize: '100' })
  // `kind` 与 `status` 契约名以 A13 详细设计为准；这里不改 API 路径与 mode 请求参数行为。
  if (statusFilter.value) params.set('status', statusFilter.value)
  if (modeFilter.value) params.set('mode', modeFilter.value)
  return extractItems<Record<string, unknown>>(await apiGet<unknown>(`/admin/experiments?${params.toString()}`)).map(normalizeExperiment)
})

const experiments = computed(() => result.data.value ?? [])
const runningCount = computed(() => experiments.value.filter((item) => item.status === 'running').length)
const completedCount = computed(() => experiments.value.filter((item) => isSucceededStatus(item.status)).length)
const previewMode = computed(() => auth.isPreview)

function openCreate(): void {
  createForm.question = ''
  createForm.asOf = todayString()
  createForm.snapshotId = ''
  createForm.groups = []
  modalOpen.value = true
}

function validateCreate(): string | null {
  if (!createForm.question.trim()) return '请填写实验题面'
  if (!createForm.snapshotId.trim()) return '请填写已冻结的快照标识'
  if (!createForm.asOf) return '请填写固定的业务日期 asOf'
  if (createForm.groups.length < 2) return '至少选择 B～F 中两个对照分组'
  if (new Set(createForm.groups).size !== createForm.groups.length) return '对照分组不可重复'
  return null
}

async function createExperiment(): Promise<void> {
  if (saving.value) return
  const message = validateCreate()
  if (message) {
    ElMessage.warning(message)
    return
  }
  const payload = { question: createForm.question.trim(), groups: [...createForm.groups], asOf: createForm.asOf, snapshotId: createForm.snapshotId.trim() }
  if (auth.isPreview) {
    const groups = createForm.groups.map((id) => ({ id, label: `${id} 组 · 待运行`, summary: '本地预览分组：运行后按冻结条件分别评测，不写入正式问答与统计。' }))
    const created: ExperimentRow = {
      id: `exp-preview-${Date.now()}`,
      name: payload.question,
      status: 'running',
      mode: 'sandbox',
      creator: auth.user?.nickname || '预览管理员',
      createdAt: new Date().toLocaleString('zh-CN', { hour12: false }),
      progress: 0,
      groups,
      note: '本地预览：已模拟提交固定条件，未调用真实实验执行器。',
      blind: true,
    }
    result.data.value = [created, ...(result.data.value ?? [])]
    modalOpen.value = false
    ElMessage.success('本地预览：已受理实验批次（仅界面演示）')
    return
  }
  saving.value = true
  try {
    await apiPost('/admin/experiments', payload)
    modalOpen.value = false
    await result.reload()
    ElMessage.success('实验批次已提交，转入后台执行')
  } catch (error) {
    notifyApiError(error, '提交实验批次')
  } finally {
    saving.value = false
  }
}

async function cancelExperiment(item: ExperimentRow): Promise<void> {
  if (busyId.value) return
  if (!['queued', 'running', 'draft'].includes(item.status)) return
  try {
    await ElMessageBox.confirm('取消只停止未完成项，已完成结果保留；已结束的重复操作不会改写状态。', '取消实验批次', { type: 'warning', confirmButtonText: '确认取消', cancelButtonText: '继续保留' })
  } catch {
    return
  }
  if (auth.isPreview) {
    item.status = 'cancelled'
    item.finishedAt = new Date().toLocaleString('zh-CN', { hour12: false })
    ElMessage.success('本地预览：批次已取消')
    return
  }
  busyId.value = item.id
  try {
    await apiPost(`/admin/experiments/${encodeURIComponent(item.id)}/cancel`)
    await result.reload()
    ElMessage.success('批次状态已更新')
  } catch (error) {
    notifyApiError(error, '取消实验批次')
  } finally {
    busyId.value = ''
  }
}

function previewDetail(item: ExperimentRow): ExperimentDetail {
  const items: ExperimentItem[] = ['completed', 'running'].includes(item.status)
    ? item.groups.map((group, index) => ({
        itemId: `${item.id}-${group.id}`,
        question: item.name,
        groupId: group.id,
        groupLabel: group.label,
        answer: group.summary || '该分组尚未产生示例输出。',
        evidenceCount: index + 2,
        latencyMs: 780 + index * 120,
        verdict: '',
        reason: '',
        rated: false,
      }))
    : []
  return {
    conditions: { asOf: '2026-12-22', snapshotId: 'snap-preview-01', corpus: '示例语料快照', prompt: '受控模板 v1', modelRoute: '预览主路由' },
    groups: item.groups,
    items,
    note: item.note,
  }
}

function normalizeDetail(payload: unknown, item: ExperimentRow): ExperimentDetail {
  const raw = unwrap(payload)
  const groups = arrayOf(raw.groups ?? [], ['groups']).map(normalizeGroup)
  const conditions = record(raw.conditions ?? raw.fixedConditions ?? raw.frozenConditions ?? raw.snapshot ?? {})
  const rawItems = arrayOf(raw.items ?? raw.outputs ?? raw.results ?? {}, ['items', 'outputs', 'results'])
  const items = rawItems.map((entry, index) => {
    const groupId = String(entry.groupId ?? entry.arm ?? entry.group ?? '')
    return {
      itemId: String(entry.itemId ?? entry.id ?? `${item.id}-${index + 1}`),
      question: String(entry.question ?? entry.query ?? item.name),
      groupId,
      groupLabel: String(entry.groupLabel ?? entry.groupName ?? groups.find((group) => group.id === groupId)?.label ?? groupId ?? '未分组'),
      answer: String(entry.answer ?? entry.output ?? entry.text ?? ''),
      evidenceCount: Number(entry.evidenceCount ?? entry.citations ?? 0),
      latencyMs: Number(entry.latencyMs ?? entry.durationMs ?? 0),
      verdict: String(entry.verdict ?? entry.rating ?? ''),
      reason: String(entry.reason ?? entry.ratingReason ?? ''),
      rated: Boolean(String(entry.verdict ?? entry.rating ?? '').trim() && String(entry.reason ?? entry.ratingReason ?? '').trim()),
    }
  })
  return {
    conditions,
    groups: groups.length ? groups : item.groups,
    items,
    note: String(raw.note ?? raw.warning ?? ''),
  }
}

async function loadDetail(item: ExperimentRow): Promise<void> {
  detailError.value = ''
  detail.value = null
  if (auth.isPreview) {
    detail.value = previewDetail(item)
    return
  }
  detailLoading.value = true
  try {
    const payload = await apiGet<unknown>(`/admin/experiments/${encodeURIComponent(item.id)}`)
    detail.value = normalizeDetail(payload, item)
  } catch (error) {
    notifyApiError(error, '加载实验详情')
    detailError.value = '实验详情加载失败，请重试或检查接口状态。'
  } finally {
    detailLoading.value = false
  }
}

function openDetail(item: ExperimentRow): void {
  activeExperiment.value = item
  detailOpen.value = true
  void loadDetail(item)
}

function closeDetail(): void {
  detailOpen.value = false
  activeExperiment.value = null
  detail.value = null
  detailError.value = ''
}

function conditionLabel(key: string): string {
  const labels: Record<string, string> = {
    asOf: '业务日期 asOf',
    snapshotId: '冻结快照',
    corpus: '语料版本',
    prompt: '提示词版本',
    modelRoute: '模型路由',
    config: '检索与生成配置',
  }
  return labels[key] ?? key
}

function conditionValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

async function submitRating(item: ExperimentItem): Promise<void> {
  if (!activeExperiment.value) return
  if (!item.verdict.trim() || !item.reason.trim()) {
    ElMessage.warning('请填写人工判定 verdict 与理由 reason')
    return
  }
  item.verdict = item.verdict.trim()
  item.reason = item.reason.trim()
  if (auth.isPreview) {
    item.rated = true
    ElMessage.success('本地预览：已记录人工评分（仅保存在当前页面）')
    return
  }
  busyId.value = item.itemId
  try {
    await apiPost(`/admin/experiments/${encodeURIComponent(activeExperiment.value.id)}/ratings`, { itemId: item.itemId, verdict: item.verdict.trim(), reason: item.reason.trim() })
    item.rated = true
    ElMessage.success('人工评分已保存')
  } catch (error) {
    notifyApiError(error, '保存人工评分')
  } finally {
    busyId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Evaluation Bench"
      title="对比实验台"
      description="每个批次冻结题集、语料、模型与参数事实，按 B～F 分组对照；实验与正式问答、推荐、缺口及线上统计隔离，失败结果同样保留。"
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

    <div class="ex-summary">
      <div class="ap-panel ex-stat"><span>实验批次</span><strong>{{ experiments.length }}</strong><small>当前筛选结果</small></div>
      <div class="ap-panel ex-stat"><span>运行中</span><strong>{{ runningCount }}</strong><small>可取消未完成项</small></div>
      <div class="ap-panel ex-stat"><span>已完成</span><strong>{{ completedCount }}</strong><small>保留成功与失败明细</small></div>
      <div class="ap-panel ex-stat ex-stat--wide"><span>隔离原则</span><strong>A 组仅离线</strong><small>在线只接受 B～F 且至少两组；不写入正式业务数据</small></div>
    </div>

    <div class="ap-toolbar">
      <AppIcon name="filter" :size="16" />
      <select v-model="statusFilter" class="select" aria-label="按状态筛选" @change="result.reload">
        <option value="">全部状态</option>
        <option v-for="(label, key) in STATUS_LABELS" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model="modeFilter" class="select" aria-label="按模式筛选" @change="result.reload">
        <option value="">全部模式</option>
        <option value="sandbox">沙盒隔离</option>
        <option value="offline">离线对照</option>
      </select>
      <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">应用筛选</button>
      <span class="ap-muted ex-filter-hint">盲测未解封前，详情不返回金标与组名对照结论；本地预览不包含真实金标。</span>
    </div>

    <section class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>批次列表</h2>
          <p>按创建时间倒序查看冻结条件与执行状态；已取消批次保留历史，不覆盖既有评测集。</p>
        </div>
        <span class="ap-count">{{ experiments.length }} 个批次</span>
      </div>
      <ApiState :state="result.state" :api-ids="['API-081', 'API-082', 'API-083', 'API-084', 'API-085']" hint="对比实验服务与界面接口尚未实现。" :rows="5" @retry="result.reload">
        <div v-if="experiments.length" class="table-scroll">
          <table class="data-table ex-table">
            <thead>
              <tr><th>实验批次</th><th>状态</th><th>模式 / 盲测</th><th>创建人</th><th>创建 / 完成时间</th><th>进度</th><th><span class="sr-only">操作</span></th></tr>
            </thead>
            <tbody>
              <tr v-for="item in experiments" :key="item.id">
                <td>
                  <strong>{{ item.name }}</strong>
                  <small class="ap-mono">{{ item.id }}</small>
                </td>
                <td><StatusChip :label="statusLabel(item.status)" :tone="statusTone(item.status)" /></td>
                <td>
                  <StatusChip :label="MODE_LABELS[item.mode] || item.mode" :tone="item.mode === 'sandbox' ? 'info' : 'gold'" />
                  <small>{{ item.blind ? '盲测封存' : '非盲测' }}</small>
                </td>
                <td>{{ item.creator }}</td>
                <td>
                  {{ item.createdAt || '—' }}
                  <small>完成：{{ item.finishedAt || (isSucceededStatus(item.status) ? '待返回' : '—') }}</small>
                </td>
                <td>
                  <div class="ex-progress" :aria-label="`进度 ${item.progress ?? 0}%`"><i :style="{ width: `${Math.min(100, Math.max(0, item.progress ?? (isSucceededStatus(item.status) ? 100 : 0)))}%` }"></i></div>
                  <small>{{ item.progress ?? (isSucceededStatus(item.status) ? 100 : 0) }}% · {{ item.groups.length }} 组</small>
                </td>
                <td>
                  <div class="ex-actions">
                    <button type="button" class="btn btn-ghost btn-sm" @click="openDetail(item)">
                      <AppIcon name="eye" :size="14" />
                      查看详情
                    </button>
                    <button v-if="['queued', 'running', 'draft'].includes(item.status)" type="button" class="btn btn-ghost btn-sm ex-cancel" :disabled="busyId === item.id" @click="cancelExperiment(item)">取消批次</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="flask" :size="32" class="empty-block__icon" />
          <h3>暂无实验批次</h3>
          <p>先冻结语料、配置、模型与题集，再创建至少两个 B～F 对照分组。</p>
        </div>
      </ApiState>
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
        <label class="field">
          <span>固定题面 <em class="ap-required">*</em></span>
          <textarea v-model="createForm.question" class="textarea" rows="3" maxlength="1000" placeholder="输入脱敏后的固定问题与上下文，不在题目中夹带正确答案。"></textarea>
        </label>
        <div class="ex-form-grid">
          <label class="field">
            <span>固定业务日期 asOf <em class="ap-required">*</em></span>
            <input v-model="createForm.asOf" class="input" type="date" />
          </label>
          <label class="field">
            <span>冻结快照 snapshotId <em class="ap-required">*</em></span>
            <input v-model="createForm.snapshotId" class="input ex-mono" type="text" placeholder="例如：snap-2026-12-22-v1" />
          </label>
        </div>
        <fieldset class="ex-groups">
          <legend>对照分组（B～F 至少选两组，A 组仅允许离线查看）</legend>
          <label v-for="option in GROUP_OPTIONS" :key="option.id" class="ex-group-check">
            <input v-model="createForm.groups" type="checkbox" :value="option.id" />
            <span>{{ option.label }}</span>
          </label>
        </fieldset>
        <p class="ap-muted">每组共享语料、模型、提示词、检索配置与上下文规则；任何一项变化都必须新建批次并指向父批次。</p>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="modalOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="createExperiment">{{ saving ? '提交中…' : '提交实验批次' }}</button>
        </footer>
      </section>
    </div>

    <div v-if="detailOpen && activeExperiment" class="ap-layer" @click.self="closeDetail">
      <section class="ap-modal ex-detail-modal" role="dialog" aria-modal="true" aria-label="实验批次详情">
        <header>
          <div>
            <h2>{{ activeExperiment.name }}</h2>
            <span class="ap-mono">{{ activeExperiment.id }} · {{ statusLabel(activeExperiment.status) }}</span>
          </div>
          <button type="button" class="ap-icon-button" aria-label="关闭详情窗口" @click="closeDetail"><AppIcon name="x" :size="17" /></button>
        </header>

        <div v-if="detailLoading" class="ex-detail-loading"><AppIcon name="refresh" :size="20" /><span>正在读取固定条件、分组输出与人工评分…</span></div>
        <div v-else-if="detailError" class="ex-detail-error">
          <p>{{ detailError }}</p>
          <button type="button" class="btn btn-ghost btn-sm" @click="loadDetail(activeExperiment)">重新加载</button>
        </div>
        <template v-else-if="detail">
          <p class="ap-note ex-detail-note">
            <AppIcon name="info" :size="15" />
            <span><template v-if="previewMode">本地预览：以下为示意分组与条件，不包含真实金标或实测结论。</template><template v-else>仅展示接口返回的脱敏内容；盲测未解封前不展示金标与分组对照结论。</template></span>
          </p>
          <p v-if="detail.note" class="ap-muted">{{ detail.note }}</p>

          <h3 class="ex-section-title">冻结条件</h3>
          <div v-if="Object.keys(detail.conditions).length" class="ex-conditions">
            <div v-for="(value, key) in detail.conditions" :key="key"><span>{{ conditionLabel(String(key)) }}</span><code>{{ conditionValue(value) }}</code></div>
          </div>
          <p v-else class="ap-muted">接口未返回可展示的固定条件字段。</p>

          <h3 class="ex-section-title">对照分组</h3>
          <div v-if="detail.groups.length" class="ex-group-grid">
            <article v-for="group in detail.groups" :key="group.id">
              <div><span class="ex-group-id">{{ group.id }}</span><strong>{{ group.label }}</strong></div>
              <p>{{ group.summary || '该分组暂无说明。' }}</p>
            </article>
          </div>
          <p v-else class="ap-muted">接口未返回分组摘要。</p>

          <h3 class="ex-section-title">分组输出与人工评分</h3>
          <div v-if="detail.items.length" class="ex-items">
            <article v-for="item in detail.items" :key="item.itemId" class="ex-item">
              <header>
                <StatusChip :label="item.groupLabel || item.groupId" tone="gold" :dot="false" />
                <span class="ap-muted">{{ item.evidenceCount }} 条证据 · {{ item.latencyMs }} ms</span>
              </header>
              <p class="ex-item__question">{{ item.question || '（题面未返回）' }}</p>
              <p class="ex-item__answer">{{ item.answer || '（该分组暂无输出或运行失败，失败记录同样保留）' }}</p>
              <div v-if="item.rated" class="ex-rated">
                <StatusChip :label="VERDICT_LABELS[item.verdict] || item.verdict" :tone="item.verdict === 'correct' ? 'ok' : 'warn'" />
                <span class="ap-muted">评分理由：{{ item.reason || '—' }}</span>
              </div>
              <div v-else class="ex-rate-form">
                <input v-model="item.verdict" class="input" type="text" placeholder="verdict，枚举待确认" aria-label="人工判定 verdict" />
                <input v-model="item.reason" class="input" type="text" placeholder="评分理由 reason（必填）" aria-label="评分理由" />
                <button type="button" class="btn btn-primary btn-sm" :disabled="busyId === item.itemId" @click="submitRating(item)">{{ busyId === item.itemId ? '保存中…' : '保存评分' }}</button>
              </div>
            </article>
          </div>
          <div v-else class="ex-no-items">
            <AppIcon name="flask" :size="24" />
            <p>接口已返回详情，但没有可展示的逐题输出。若批次仍在运行，请稍后刷新；人工评分表将在输出可用后显示。</p>
          </div>
          <p class="ap-muted">评分的 verdict 枚举与原始字段映射以 G4 冻结的接口字段字典为准（当前标记为待确认）。</p>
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
  align-items: center;
  gap: 0.45rem;
  color: var(--ink-soft);
  font-size: 0.7rem;
  cursor: pointer;
}

.ex-detail-modal {
  width: min(58rem, 100%);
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

.ex-detail-note {
  margin-top: 0;
  margin-bottom: 0.5rem;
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

.ex-conditions code {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.64rem;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.ex-group-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.5rem;
}

.ex-group-grid article {
  padding: 0.65rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fffef9;
}

.ex-group-grid article > div {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.ex-group-id {
  display: inline-grid;
  width: 1.25rem;
  height: 1.25rem;
  place-items: center;
  border-radius: 6px;
  color: var(--forest);
  background: var(--surface-soft);
  font-family: var(--font-mono);
  font-size: 0.65rem;
  font-weight: 700;
}

.ex-group-grid strong {
  font-size: 0.7rem;
}

.ex-group-grid p {
  margin-top: 0.3rem;
  color: var(--muted);
  font-size: 0.64rem;
  line-height: 1.6;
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

.ex-item header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.45rem;
}

.ex-item__question {
  color: var(--ink);
  font-size: 0.74rem;
  font-weight: 600;
  line-height: 1.6;
}

.ex-item__answer {
  margin-top: 0.3rem;
  color: var(--ink-soft);
  font-size: 0.7rem;
  line-height: 1.7;
}

.ex-rate-form {
  display: grid;
  grid-template-columns: 0.75fr 1.4fr auto;
  gap: 0.35rem;
  margin-top: 0.6rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
}

.ex-rate-form .input {
  padding: 0.42rem 0.5rem;
  font-size: 0.67rem;
}

.ex-rated {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.55rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--line);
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
  .ex-group-grid,
  .ex-rate-form {
    grid-template-columns: 1fr;
  }
}
</style>
