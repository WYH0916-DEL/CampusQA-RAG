<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_MODEL_ROUTES } from '@/data/adminFixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

type RouteHealthStatus = 'unknown' | 'healthy' | 'unhealthy'

interface RouteRow {
  id: string
  name: string
  provider: string
  model: string
  apiKeyRef: string
  baseUrl: string
  priority: number
  enabled: boolean
  healthStatus: RouteHealthStatus
  revision: string
}

interface RouteHealthDisplay {
  label: string
  tone: 'ok' | 'danger' | 'neutral'
  hint: string
}

const HEALTH_DISPLAY: Record<RouteHealthStatus, RouteHealthDisplay> = {
  healthy: { label: '健康', tone: 'ok', hint: '服务端最近一次探测通过' },
  unhealthy: { label: '探测未通过', tone: 'danger', hint: '服务端最近一次探测失败' },
  unknown: { label: '未探测', tone: 'neutral', hint: '尚无有效探测结果' },
}

interface RouteForm {
  name: string
  provider: string
  modelName: string
  baseUrl: string
  apiKeyRef: string
  priority: number
  enabled: boolean
}

const auth = useAuthStore()
const modalOpen = ref(false)
const modal = ref<HTMLElement | null>(null)
const editingId = ref('')
const editingRevision = ref('')
const saving = ref(false)
const busyId = ref('')
const testingId = ref('')
const form = reactive<RouteForm>(emptyForm())
let createAttempt: { key: string; signature: string } | undefined
const probeKeys = new Map<string, string>()
let modalTrigger: HTMLElement | null = null

watch(modalOpen, async (open) => {
  if (open) {
    modalTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    modal.value?.querySelector<HTMLInputElement>('input')?.focus()
  } else {
    await nextTick()
    if (!modalOpen.value) modalTrigger?.focus()
  }
})

function closeModal(): void {
  if (!saving.value) modalOpen.value = false
}

function keepModalFocus(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    closeModal()
  }
  if (event.key !== 'Tab') return
  const elements = modal.value?.querySelectorAll<HTMLElement>(
    'button:not([disabled]), input:not([disabled]), select:not([disabled])',
  )
  if (!elements?.length) return
  const first = elements[0]
  const last = elements[elements.length - 1]
  if (event.shiftKey ? document.activeElement === first : document.activeElement === last) {
    event.preventDefault()
    const target = event.shiftKey ? last : first
    target?.focus()
  }
}

function emptyForm(): RouteForm {
  return { name: '', provider: 'openai-compatible', modelName: '', baseUrl: '', apiKeyRef: '', priority: 10, enabled: false }
}

function normalizeHealthStatus(value: unknown): RouteHealthStatus {
  return value === 'healthy' || value === 'unhealthy' ? value : 'unknown'
}

function textOrDash(value: unknown): string {
  return typeof value === 'string' && value.trim() ? value : '—'
}

function normalize(item: Record<string, unknown>, index: number): RouteRow {
  const priority = Number(item.priority)
  const revision = item.revision
  return {
    id: String(item.id ?? `route-${index + 1}`),
    name: typeof item.name === 'string' && item.name.trim() ? item.name : '未命名路由',
    provider: textOrDash(item.provider),
    model: textOrDash(item.modelName),
    apiKeyRef: textOrDash(item.apiKeyRef),
    baseUrl: textOrDash(item.baseUrl),
    priority: Number.isFinite(priority) && priority > 0 ? priority : index + 1,
    enabled: item.enabled === true,
    healthStatus: normalizeHealthStatus(item.healthStatus),
    revision: revision === null || revision === undefined || revision === '' ? '' : String(revision),
  }
}

const result = useApiData<RouteRow[]>(async () => {
  if (auth.isPreview) {
    return PREVIEW_MODEL_ROUTES.map((item, index): RouteRow => ({
      id: item.id,
      name: item.name,
      provider: item.provider,
      model: item.model,
      apiKeyRef: item.apiKeyRef,
      baseUrl: item.baseUrl,
      priority: item.priority,
      enabled: item.enabled,
      healthStatus: item.healthy ? 'healthy' : 'unknown',
      revision: String(index + 1),
    }))
  }
  const payload = await apiGet<unknown>('/admin/model-routes')
  return extractItems<Record<string, unknown>>(payload).map(normalize)
})

const routes = computed(() => [...(result.data.value ?? [])].sort((a, b) => a.priority - b.priority))
const enabledCount = computed(() => routes.value.filter((item) => item.enabled).length)
const healthyCount = computed(() => routes.value.filter((item) => item.enabled && item.healthStatus === 'healthy').length)

function openCreate(): void {
  editingId.value = ''
  editingRevision.value = ''
  Object.assign(form, emptyForm(), { priority: Math.max(10, ...routes.value.map((item) => item.priority + 10)) })
  modalOpen.value = true
}

function openEdit(item: RouteRow): void {
  editingId.value = item.id
  editingRevision.value = item.revision
  Object.assign(form, {
    name: item.name,
    provider: 'openai-compatible',
    modelName: item.model,
    baseUrl: item.baseUrl === '—' ? '' : item.baseUrl,
    apiKeyRef: item.apiKeyRef === '—' ? '' : item.apiKeyRef,
    priority: item.priority,
    enabled: item.enabled,
  })
  modalOpen.value = true
}

function validate(): string | null {
  if (!form.name.trim() || !form.provider.trim() || !form.modelName.trim()) return '请填写路由名称、服务商与模型名称'
  if (!/^[A-Z_][A-Z0-9_]*$/.test(form.apiKeyRef.trim())) return '密钥引用必须是已登记的环境变量名'
  if (!form.baseUrl.trim()) return '请填写模型服务地址'
  if (!Number.isInteger(form.priority) || form.priority < 1 || form.priority > 2147483647) return '优先级必须是范围内的正整数'
  if (form.enabled && form.priority === 1) return '优先级 1 用于部署配置中的主路由'
  if (form.enabled && routes.value.some((item) => item.enabled && item.id !== editingId.value && item.priority === form.priority)) return '已启用路由的优先级不可重复'
  return null
}

function payloadFromForm(): Record<string, unknown> {
  return { ...form, name: form.name.trim(), provider: form.provider.trim(), modelName: form.modelName.trim(), baseUrl: form.baseUrl.trim(), apiKeyRef: form.apiKeyRef.trim() }
}

function headersFor(item: RouteRow): Record<string, string> {
  return item.revision ? { 'If-Match': item.revision } : {}
}

function isRevisionConflict(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    ['REVISION_CONFLICT', 'CONFLICT'].includes(error.code)
  )
}

function missingRevisionMessage(action: string): void {
  ElMessage.warning(`该路由尚未返回有效修订号，无法安全执行${action}，请先点击“刷新”获取最新版本号。`)
}

async function syncEditingRevisionFromServer(): Promise<void> {
  await result.reload()
  const current = (result.data.value ?? []).find((item) => item.id === editingId.value)
  if (current?.revision) editingRevision.value = current.revision
}

function operationMayHaveStarted(error: unknown): boolean {
  return error instanceof ApiError && (
    error.status === 0 || error.status >= 500 || error.code === 'IN_PROGRESS'
  )
}

async function save(): Promise<void> {
  if (saving.value) return
  const message = validate()
  if (message) {
    ElMessage.warning(message)
    return
  }
  const payload = payloadFromForm()
  if (editingId.value && !editingRevision.value && !auth.isPreview) {
    missingRevisionMessage('修改')
    return
  }
  if (auth.isPreview) {
    if (editingId.value) {
      result.data.value = (result.data.value ?? []).map((item) =>
        item.id === editingId.value
          ? { ...item, ...payload, name: String(payload.name), provider: String(payload.provider), model: String(payload.modelName), baseUrl: String(payload.baseUrl), apiKeyRef: String(payload.apiKeyRef), priority: Number(payload.priority), enabled: Boolean(payload.enabled), revision: String(Number(item.revision || 0) + 1) }
          : item,
      )
      ElMessage.success('本地预览：路由已更新')
    } else {
      const created: RouteRow = {
        id: `route-preview-${Date.now()}`,
        name: String(payload.name),
        provider: String(payload.provider),
        model: String(payload.modelName),
        apiKeyRef: String(payload.apiKeyRef),
        baseUrl: String(payload.baseUrl),
        priority: Number(payload.priority),
        enabled: Boolean(payload.enabled),
        healthStatus: 'unknown',
        revision: '1',
      }
      result.data.value = [...(result.data.value ?? []), created]
      ElMessage.success('本地预览：路由已登记，请手动测试连通性')
    }
    modalOpen.value = false
    return
  }
  saving.value = true
  try {
    if (editingId.value) {
      await apiPatch(`/admin/model-routes/${encodeURIComponent(editingId.value)}`, payload, {
        headers: { 'If-Match': editingRevision.value },
      })
    } else {
      const signature = JSON.stringify(payload)
      if (createAttempt?.signature !== signature) createAttempt = { signature, key: createUuid() }
      await apiPost('/admin/model-routes', payload, {
        headers: { 'Idempotency-Key': createAttempt.key },
      })
      createAttempt = undefined
    }
    modalOpen.value = false
    await result.reload()
    ElMessage.success(editingId.value ? '路由已更新' : '路由已登记')
  } catch (error) {
    if (!editingId.value && !operationMayHaveStarted(error)) createAttempt = undefined
    if (editingId.value && isRevisionConflict(error)) {
      // 冲突时保留当前弹窗与输入，只同步服务端最新 revision，不自动重发写请求。
      const savedForm = { ...form }
      await syncEditingRevisionFromServer()
      Object.assign(form, savedForm)
      ElMessage.warning('路由已被他人修改，已同步最新版本号但保留你的输入；请核对后再次点击保存。')
      return
    }
    notifyApiError(error, '保存模型路由')
  } finally {
    saving.value = false
  }
}

async function toggleRoute(item: RouteRow): Promise<void> {
  if (busyId.value) return
  if (!item.revision && !auth.isPreview) {
    missingRevisionMessage('启停切换')
    return
  }
  const next = !item.enabled
  if (auth.isPreview) {
    item.enabled = next
    if (!next) item.healthStatus = 'unknown'
    ElMessage.success(next ? '本地预览：路由已启用' : '本地预览：路由已停用')
    return
  }
  busyId.value = item.id
  try {
    await apiPatch(`/admin/model-routes/${encodeURIComponent(item.id)}`, { enabled: next }, { headers: headersFor(item) })
    await result.reload()
    ElMessage.success(next ? '路由已启用' : '路由已停用')
  } catch (error) {
    if (isRevisionConflict(error)) {
      await result.reload()
      ElMessage.warning('路由状态已变化，列表已刷新为最新状态，请确认后重试。')
      return
    }
    notifyApiError(error, '切换路由状态')
  } finally {
    busyId.value = ''
  }
}

async function testRoute(item: RouteRow): Promise<void> {
  if (testingId.value) return
  testingId.value = item.id
  try {
    if (auth.isPreview) {
      item.healthStatus = item.enabled ? 'healthy' : 'unknown'
      ElMessage.success(item.enabled ? '本地预览：连通性测试通过' : '本地预览：停用路由不发起探测')
      return
    }
    const key = probeKeys.get(item.id) ?? createUuid()
    probeKeys.set(item.id, key)
    const probe = await apiPost<{ healthy: boolean; latencyMs: number; checkedAt: string; errorCode?: string | null }>(
      `/admin/model-routes/${encodeURIComponent(item.id)}/test`,
      {},
      { headers: { 'Idempotency-Key': key } },
    )
    probeKeys.delete(item.id)
    await result.reload()
    ElMessage[probe.healthy ? 'success' : 'warning'](
      probe.healthy ? `路由连通正常（${probe.latencyMs} ms）` : '探测未通过，请查看服务端健康状态',
    )
  } catch (error) {
    if (!operationMayHaveStarted(error)) probeKeys.delete(item.id)
    notifyApiError(error, '连通性测试')
  } finally {
    testingId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Model Routing"
      title="模型路由"
      description="按 priority 升序优先使用健康路由。主备切换只发生在首个用户可见正文产生前；密钥只登记环境变量引用，不保存明文。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="openCreate">
          <AppIcon name="plus" :size="15" />
          登记路由
        </button>
      </template>
    </PageHeader>

    <div class="mr-summary">
      <div class="ap-panel mr-stat" data-testid="stat-total"><span>路由总数</span><strong>{{ routes.length }}</strong><small>按优先级升序排列</small></div>
      <div class="ap-panel mr-stat" data-testid="stat-enabled"><span>已启用</span><strong>{{ enabledCount }}</strong><small>参与主备选择</small></div>
      <div class="ap-panel mr-stat" data-testid="stat-healthy"><span>健康路由</span><strong>{{ healthyCount }}</strong><small>已启用且最近探测健康</small></div>
      <div class="ap-panel mr-stat" data-testid="primary-route"><span>主路由</span><strong class="mr-primary">环境变量配置</strong><small>主路由不在表内，由部署环境变量注入</small></div>
    </div>

    <section class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>路由列表</h2>
          <p>已启用路由的优先级不可重复。健康状态以服务端探测结果为准。</p>
        </div>
        <span class="ap-count">{{ routes.length }} 条</span>
      </div>

      <ApiState :state="result.state" :api-ids="['API-075', 'API-076', 'API-077', 'API-078']" hint="模型路由管理加载失败，请重试。" :rows="4" @retry="result.reload">
        <div v-if="routes.length" class="table-scroll">
          <table class="data-table mr-table">
            <thead>
              <tr><th>优先级</th><th>路由</th><th>服务商 / 模型</th><th>密钥引用与地址</th><th>启用</th><th>健康状态</th><th><span class="sr-only">操作</span></th></tr>
            </thead>
            <tbody>
              <tr v-for="item in routes" :key="item.id">
                <td><span class="mr-priority">{{ item.priority }}</span></td>
                <td>
                  <strong>{{ item.name }}</strong>
                  <small>修订号 {{ item.revision || '待返回' }}</small>
                </td>
                <td>
                  {{ item.provider }}
                  <small>{{ item.model }}</small>
                </td>
                <td class="mr-secrets">
                  <code>{{ item.apiKeyRef }}</code>
                  <small>{{ item.baseUrl }}</small>
                </td>
                <td><StatusChip :label="item.enabled ? '已启用' : '已停用'" :tone="item.enabled ? 'ok' : 'neutral'" /></td>
                <td>
                  <StatusChip :label="HEALTH_DISPLAY[item.healthStatus].label" :tone="HEALTH_DISPLAY[item.healthStatus].tone" />
                  <small>{{ HEALTH_DISPLAY[item.healthStatus].hint }}</small>
                </td>
                <td>
                  <div class="mr-actions">
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="testingId === item.id" @click="testRoute(item)">
                      <AppIcon name="activity" :size="14" />
                      {{ testingId === item.id ? '探测中…' : '测试连通' }}
                    </button>
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="!item.revision && !auth.isPreview" @click="openEdit(item)">
                      <AppIcon name="edit" :size="14" />
                      编辑
                    </button>
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.id || (!item.revision && !auth.isPreview)" @click="toggleRoute(item)">
                      {{ item.enabled ? '停用' : '启用' }}
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="route" :size="32" class="empty-block__icon" />
          <h3>尚未登记模型路由</h3>
          <p>登记已批准的备用路由，并设置启用时的优先顺序。</p>
        </div>
      </ApiState>
      <p class="ap-note">
        <AppIcon name="shield" :size="15" />
        页面只展示 apiKeyRef 与模型地址；供应商的原始错误文本、请求头与密钥不会回显。
      </p>
    </section>

    <div v-if="modalOpen" class="ap-layer" @click.self="closeModal">
      <section ref="modal" class="ap-modal" role="dialog" aria-modal="true" aria-label="模型路由编辑窗口" @keydown="keepModalFocus">
        <header>
          <h2>{{ editingId ? '编辑模型路由' : '登记模型路由' }}</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭窗口" :disabled="saving" @click="closeModal">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <div class="mr-form-grid">
          <label class="field">
            <span>路由名称 <em class="ap-required">*</em></span>
            <input v-model="form.name" class="input" type="text" maxlength="80" placeholder="例如：备用问答模型" />
          </label>
          <label class="field">
            <span>优先级 <em class="ap-required">*</em></span>
            <input v-model.number="form.priority" class="input" type="number" min="1" step="1" />
          </label>
          <label class="field">
            <span>服务商 <em class="ap-required">*</em></span>
            <select v-model="form.provider" class="input">
              <option value="openai-compatible">OpenAI 兼容网关</option>
            </select>
          </label>
          <label class="field">
            <span>模型名称 <em class="ap-required">*</em></span>
            <input v-model="form.modelName" class="input" type="text" maxlength="120" placeholder="例如：deepseek-chat" />
          </label>
        </div>
        <label class="field">
          <span>服务地址 <em class="ap-required">*</em></span>
          <input v-model="form.baseUrl" class="input" type="url" placeholder="由环境变量解析或填写脱敏后的网关地址" />
        </label>
        <label class="field">
          <span>密钥环境变量名 <em class="ap-required">*</em></span>
          <input v-model="form.apiKeyRef" class="input mr-mono" type="text" maxlength="128" placeholder="已登记的模型密钥引用名" />
          <small class="ap-muted">引用名及服务地址须由部署环境配对登记。</small>
        </label>
        <label class="mr-check">
          <input v-model="form.enabled" type="checkbox" />
          <span>登记后立即启用，参与主备路由选择</span>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" :disabled="saving" @click="closeModal">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存路由' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.mr-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.65rem;
  margin-bottom: 0.85rem;
}

.mr-stat {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  padding: 0.75rem 0.85rem;
}

.mr-stat > span {
  color: var(--muted);
  font-size: 0.66rem;
}

.mr-stat strong {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 1.25rem;
}

.mr-stat .mr-primary {
  overflow: hidden;
  font-size: 0.95rem;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mr-stat small {
  color: var(--muted);
  font-size: 0.6rem;
}

.mr-table {
  min-width: 62rem;
}

.mr-table strong {
  display: block;
  font-size: 0.74rem;
}

.mr-table small {
  display: block;
  margin-top: 2px;
  color: var(--muted);
  font-size: 0.62rem;
  line-height: 1.5;
}

.mr-priority {
  display: inline-grid;
  min-width: 2.1rem;
  padding: 0.22rem 0.35rem;
  place-items: center;
  border-radius: 7px;
  color: var(--forest);
  background: var(--surface-soft);
  font-family: var(--font-mono);
  font-size: 0.7rem;
}

.mr-secrets code {
  padding: 0.12rem 0.3rem;
  border-radius: 4px;
  background: #f3eee2;
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.61rem;
}

.mr-secrets small {
  max-width: 12rem;
  overflow-wrap: anywhere;
}

.mr-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.1rem;
  min-width: 11rem;
}

.mr-form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 0.7fr);
  gap: 0 0.7rem;
}

.mr-mono {
  font-family: var(--font-mono);
  font-size: 0.71rem;
}

.mr-check {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-top: 0.3rem;
  color: var(--ink-soft);
  font-size: 0.71rem;
  cursor: pointer;
}

@media (max-width: 900px) {
  .mr-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 560px) {
  .mr-form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
