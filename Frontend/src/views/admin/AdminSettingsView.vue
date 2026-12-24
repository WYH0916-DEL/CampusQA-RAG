<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { ApiError, apiGet, apiPut } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { RAG_CONFIG_ROWS, type RagConfigRow } from '@/data/adminFixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

type ConfigValue = number | boolean

const DEFAULT_CHANGE_REASON = '调整 RAG 运行参数'
const auth = useAuthStore()
const revision = ref('')
const changeReason = ref(DEFAULT_CHANGE_REASON)
const saving = ref(false)
const saved = reactive<Record<string, ConfigValue>>({})
const draft = reactive<Record<string, ConfigValue>>({})

function defaultValues(): Record<string, ConfigValue> {
  return Object.fromEntries(RAG_CONFIG_ROWS.map((row) => [row.key, row.defaultValue]))
}

function assignValues(target: Record<string, ConfigValue>, source: Record<string, ConfigValue>): void {
  for (const row of RAG_CONFIG_ROWS) {
    const value = source[row.key]
    target[row.key] = row.type === 'boolean'
      ? (typeof value === 'boolean' ? value : (row.defaultValue as boolean))
      : (typeof value === 'number' && Number.isFinite(value) ? value : (row.defaultValue as number))
  }
}

function readSnapshot(payload: unknown): Record<string, ConfigValue> {
  const result: Record<string, ConfigValue> = {}
  const raw = (typeof payload === 'object' && payload !== null ? payload : {}) as Record<string, unknown>
  const values = (raw.values ?? raw.config ?? raw.configSnapshot ?? raw) as Record<string, unknown>
  for (const row of RAG_CONFIG_ROWS) {
    const value = values[row.key]
    if (row.type === 'boolean' ? typeof value === 'boolean' : typeof value === 'number' && Number.isFinite(value)) {
      result[row.key] = value as ConfigValue
    } else {
      result[row.key] = row.defaultValue
    }
  }
  return result
}

const configResult = useApiData<Record<string, ConfigValue>>(async () => {
  if (auth.isPreview) {
    revision.value = 'preview-1'
    const values = defaultValues()
    assignValues(saved, values)
    assignValues(draft, values)
    return { ...values }
  }
  const payload = await apiGet<unknown>('/admin/rag-configs')
  const raw = (typeof payload === 'object' && payload !== null ? payload : {}) as Record<string, unknown>
  revision.value = String(raw.versionNo ?? raw.revision ?? raw.version ?? '')
  const values = readSnapshot(payload)
  assignValues(saved, values)
  assignValues(draft, values)
  return { ...values }
})

const dirty = computed(() => RAG_CONFIG_ROWS.some((row) => draft[row.key] !== saved[row.key]))
const activeRevision = computed(() => revision.value || '待返回')

function formatValue(row: RagConfigRow, value: ConfigValue | undefined): string {
  if (row.type === 'boolean') return value ? '开启' : '关闭'
  return `${value ?? '—'}${row.unit ? ` ${row.unit}` : ''}`
}

function rangeText(row: RagConfigRow): string {
  if (row.type === 'boolean') return '布尔开关'
  return `${row.min ?? '—'} ～ ${row.max ?? '—'}${row.unit ? ` ${row.unit}` : ''}`
}

function setNumber(key: string, event: Event): void {
  const raw = (event.target as HTMLInputElement).value
  draft[key] = raw === '' ? Number.NaN : Number(raw)
}

function validate(): string | null {
  for (const row of RAG_CONFIG_ROWS) {
    const value = draft[row.key]
    if (row.type === 'boolean') {
      if (typeof value !== 'boolean') return `${row.label} 必须为布尔值`
      continue
    }
    if (typeof value !== 'number' || !Number.isFinite(value)) return `${row.label} 必须为有效数字`
    if (row.type === 'integer' && !Number.isInteger(value)) return `${row.label} 必须为整数`
    if (typeof row.min === 'number' && value < row.min) return `${row.label} 不得小于 ${row.min}`
    if (typeof row.max === 'number' && value > row.max) return `${row.label} 不得大于 ${row.max}`
  }
  return null
}

function revert(): void {
  assignValues(draft, saved)
}

function restoreDefaults(): void {
  assignValues(draft, defaultValues())
  changeReason.value = '恢复默认参数'
  ElMessage.info('已填入默认值，确认无误后请保存为新快照（会写入审计）')
}

async function save(): Promise<void> {
  // 契约规定每次合法整组提交（含相同值或恢复默认）都生成新快照并留审计，故不按 dirty 拦截。
  if (saving.value) return
  const message = validate()
  if (message) {
    ElMessage.warning(message)
    return
  }
  const reason = changeReason.value.trim()
  if (!reason || reason.length > 300) {
    ElMessage.warning('请填写变更原因（去除首尾空白后 1～300 字）')
    return
  }
  const values = Object.fromEntries(RAG_CONFIG_ROWS.map((row) => [row.key, draft[row.key]]))
  if (auth.isPreview) {
    assignValues(saved, { ...draft })
    configResult.data.value = { ...saved }
    revision.value = `preview-${Number(revision.value.split('-').pop() ?? 0) + 1}`
    changeReason.value = DEFAULT_CHANGE_REASON
    ElMessage.success('本地预览：已保存为新的配置快照（不会写入真实服务）')
    return
  }
  saving.value = true
  try {
    await apiPut('/admin/rag-configs', { values, changeReason: reason }, { headers: { 'If-Match': revision.value } })
    changeReason.value = DEFAULT_CHANGE_REASON
    ElMessage.success('配置已整组保存并生成新快照')
    await configResult.reload()
  } catch (error) {
    if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
      ElMessage.warning('当前配置已被其他管理员更新，本地草稿已保留，请刷新对比后再提交')
    } else {
      notifyApiError(error, '保存 RAG 配置')
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Runtime RAG Config"
      title="RAG 参数配置"
      description="七个白名单键共享同一个配置快照版本，保存时整组校验、整组生效或整组失败；新问答使用新版本，生成中的轮次沿用启动值。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="configResult.state.loading" @click="configResult.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-ghost btn-sm" @click="restoreDefaults">
          <AppIcon name="sliders" :size="15" />
          填入默认值
        </button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="saving || configResult.state.loading" @click="save">
          <AppIcon name="check" :size="15" />
          {{ saving ? '保存中…' : '保存新快照' }}
        </button>
      </template>
    </PageHeader>

    <div class="cf-layout">
      <section class="ap-panel">
        <div class="ap-head">
          <div>
            <h2>运行时七键</h2>
            <p>只允许修改以下七项。向量模型、分块长度、各召回候选上限与 RRF 常数属于版本化内部常量，不在本页修改。</p>
          </div>
          <span class="ap-count">当前快照 {{ activeRevision }}</span>
        </div>

        <ApiState :state="configResult.state" :api-ids="['API-070', 'API-071']" hint="请确认管理端数据库已执行最新迁移且连接正常。" :rows="7" @retry="configResult.reload">
          <form class="cf-form" @submit.prevent="save">
            <div class="cf-rows">
              <div v-for="row in RAG_CONFIG_ROWS" :key="row.key" class="cf-row">
                <div class="cf-row__info">
                  <div class="cf-name">
                    <label :for="`cfg-${row.key}`">{{ row.label }}</label>
                    <code>{{ row.key }}</code>
                  </div>
                  <p>{{ row.description }}</p>
                </div>
                <div class="cf-row__control">
                  <label v-if="row.type === 'boolean'" class="cf-switch">
                    <input :id="`cfg-${row.key}`" v-model="draft[row.key]" type="checkbox" />
                    <span class="cf-switch__track" aria-hidden="true"></span>
                    <span>{{ draft[row.key] ? '已启用' : '已关闭' }}</span>
                  </label>
                  <div v-else class="cf-number">
                    <input
                      :id="`cfg-${row.key}`"
                      class="input"
                      type="number"
                      :min="row.min"
                      :max="row.max"
                      :step="row.step ?? (row.type === 'integer' ? 1 : 0.01)"
                      :value="draft[row.key]"
                      @input="setNumber(row.key, $event)"
                    />
                    <span v-if="row.unit">{{ row.unit }}</span>
                  </div>
                  <small>默认 {{ formatValue(row, row.defaultValue) }} · 范围 {{ rangeText(row) }}</small>
                </div>
              </div>
            </div>
            <div class="cf-reason">
              <label for="cfg-change-reason">变更原因</label>
              <input
                id="cfg-change-reason"
                v-model="changeReason"
                class="input"
                type="text"
                maxlength="300"
                placeholder="说明本次调整原因（必填，1～300 字）"
              />
              <small>恢复默认值或重复提交相同值也会作为一次整组快照提交并写入审计。</small>
            </div>
            <div class="cf-actions">
              <span class="cf-dirty">
                <AppIcon :name="dirty ? 'alert-circle' : 'check-circle'" :size="15" />
                {{ dirty ? '存在未保存的修改' : '当前草稿与生效快照一致' }}
              </span>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="!dirty || saving" @click="revert">撤销修改</button>
              <button type="submit" class="btn btn-primary btn-sm" :disabled="saving || configResult.state.loading">
                {{ saving ? '保存中…' : '保存整组配置' }}
              </button>
            </div>
          </form>
        </ApiState>
      </section>

      <aside class="cf-side">
        <section class="ap-panel">
          <h2>保存前请确认</h2>
          <ul class="cf-notes">
            <li>提交必须携带当前集合级 revision；版本冲突会拒绝保存，请刷新后重新比较。</li>
            <li>缺键、未知键、类型错误或数值越界会整组返回 422，不会部分生效。</li>
            <li>调整 <code>topK</code>、<code>similarityThreshold</code> 或 <code>rerankEnabled</code> 前，先确认对召回与引用覆盖的影响。</li>
            <li>保存成功会写入配置审计（含恢复默认）；回滚或切换仍需通过提交新版本完成。</li>
          </ul>
        </section>
        <section class="ap-panel">
          <h2>本页接口</h2>
          <div class="cf-api"><span>API-070</span><code>GET /admin/rag-configs</code><StatusChip label="已挂载 · 待签署" tone="warn" /></div>
          <div class="cf-api"><span>API-071</span><code>PUT /admin/rag-configs</code><StatusChip label="已挂载 · 待签署" tone="warn" /></div>
        </section>
      </aside>
    </div>

    <p class="ap-note">
      <AppIcon name="info" :size="15" />
      四个外部算法初值（向量 Top 50、全文 Top 50、RRF k=60、重排前 20）固定为版本化内部常量，不属于本页七键。
    </p>
  </div>
</template>

<style scoped>
.cf-reason {
  display: grid;
  gap: 0.4rem;
  padding-top: 0.85rem;
}

.cf-reason label {
  font-size: 0.8rem;
  font-weight: 600;
}

.cf-reason small {
  color: var(--muted, #667);
  font-size: 0.74rem;
}

.cf-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 18rem;
  align-items: start;
  gap: 0.85rem;
}

.cf-side {
  display: grid;
  gap: 0.85rem;
}

.cf-side h2 {
  margin-bottom: 0.55rem;
  font-size: 0.9rem;
}

.cf-rows {
  display: grid;
}

.cf-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 11rem;
  align-items: center;
  gap: 1rem;
  padding: 0.8rem 0;
  border-top: 1px solid var(--line);
}

.cf-name {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.cf-name label {
  font-size: 0.78rem;
  font-weight: 600;
}

.cf-name code {
  padding: 0.12rem 0.35rem;
  border-radius: 5px;
  color: var(--forest);
  background: var(--surface-soft);
  font-family: var(--font-mono);
  font-size: 0.62rem;
}

.cf-row__info p {
  max-width: 36rem;
  margin-top: 0.3rem;
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.65;
}

.cf-row__control {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 0.28rem;
}

.cf-row__control small {
  color: var(--muted);
  font-size: 0.62rem;
  text-align: right;
}

.cf-number {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  width: 100%;
}

.cf-number .input {
  text-align: right;
  font-family: var(--font-mono);
  font-size: 0.74rem;
}

.cf-number span {
  flex: none;
  min-width: 1.8rem;
  color: var(--muted);
  font-size: 0.66rem;
}

.cf-switch {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--ink-soft);
  font-size: 0.7rem;
  cursor: pointer;
}

.cf-switch input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}

.cf-switch__track {
  position: relative;
  width: 2rem;
  height: 1.1rem;
  border-radius: 99px;
  background: #d8d0bf;
  transition: background 0.16s ease;
}

.cf-switch__track::after {
  position: absolute;
  top: 0.15rem;
  left: 0.15rem;
  width: 0.8rem;
  height: 0.8rem;
  border-radius: 50%;
  background: #fffdf8;
  box-shadow: 0 1px 3px rgba(20, 35, 27, 0.25);
  content: '';
  transition: transform 0.16s ease;
}

.cf-switch input:checked + .cf-switch__track {
  background: var(--forest);
}

.cf-switch input:checked + .cf-switch__track::after {
  transform: translateX(0.9rem);
}

.cf-switch input:focus-visible + .cf-switch__track {
  outline: 2px solid var(--gold);
  outline-offset: 2px;
}

.cf-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
  padding-top: 0.85rem;
  border-top: 1px solid var(--line);
}

.cf-dirty {
  display: inline-flex;
  flex: 1 1 12rem;
  align-items: center;
  gap: 0.3rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.cf-notes {
  display: grid;
  gap: 0.55rem;
  padding-left: 1rem;
  color: var(--ink-soft);
  font-size: 0.67rem;
  line-height: 1.7;
}

.cf-notes code {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 0.62rem;
}

.cf-api {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.4rem;
  padding: 0.4rem 0;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.62rem;
}

.cf-api code {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.59rem;
  overflow-wrap: anywhere;
}

@media (max-width: 980px) {
  .cf-layout {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .cf-row {
    grid-template-columns: 1fr;
    gap: 0.5rem;
  }

  .cf-row__control {
    align-items: flex-start;
  }

  .cf-row__control small {
    text-align: left;
  }
}
</style>
