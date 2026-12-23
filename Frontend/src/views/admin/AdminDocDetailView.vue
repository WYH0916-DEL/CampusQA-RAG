<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElDialog, ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiDelete, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { DEPARTMENTS, TOPICS, findDocument, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { KbDocument } from '@/types/domain'
import { notifyApiError } from '@/utils/feedback'
import { PARSE_LABELS, PARSE_TONES, PUBLISH_LABELS, PUBLISH_TONES } from '@/utils/labels'

interface AdminChunk {
  id: string
  chunkIndex: number
  section: string
  content: string
  revision: number
  charCount: number
  enabled: boolean
}

interface VersionRow {
  id: string
  versionNo: number
  label: string
  status: KbDocument['publishStatus']
  createdAt: string
  note: string
}

function mapRealDocument(record: Record<string, unknown>): KbDocument {
  const status = String(record.status ?? 'pending')
  const policy =
    record.policy && typeof record.policy === 'object'
      ? (record.policy as Record<string, unknown>)
      : {}
  const deptIndex = Number(record.deptId)
  return {
    id: String(record.id ?? ''),
    title: String(record.title ?? '未命名文档'),
    department: DEPARTMENTS[deptIndex - 1] ?? String(record.deptId ?? ''),
    topicId: String(record.topicId ?? ''),
    versionLabel: record.versionNo == null ? '待生成候选稿' : `第 ${String(record.versionNo)} 版候选稿`,
    issuedOn: String(record.issuedOn ?? ''),
    validFrom: typeof policy.validFrom === 'string' ? policy.validFrom : null,
    validTo: typeof policy.validTo === 'string' ? policy.validTo : null,
    updatedAt: String(record.updatedAt ?? ''),
    pages: 0,
    chunkCount: Number(record.chunkCount ?? 0),
    summary: '',
    source: String(record.sourceUrl ?? ''),
    owner: DEPARTMENTS[deptIndex - 1] ?? `部门 ${String(record.deptId ?? '—')}`,
    parseStatus: status as KbDocument['parseStatus'],
    publishStatus: String(record.publishStatus ?? 'draft') as KbDocument['publishStatus'],
    chapters: [],
    parseMessage: typeof record.errorMsg === 'string' ? record.errorMsg : undefined,
    processingProgress: status === 'processing' ? Number(record.progress ?? 50) : status === 'ready' ? 100 : 0,
    fileType: typeof record.fileType === 'string' ? record.fileType.toUpperCase() : undefined,
  }
}

const auth = useAuthStore()
const route = useRoute()
const documentId = computed(() => String(route.params.id ?? ''))
const activeTab = ref<'overview' | 'chunks' | 'versions'>('overview')
const actionBusy = ref<string | null>(null)
const parseProgress = ref<number | null>(null)
const chunkDialogOpen = ref(false)
const savingChunk = ref(false)
const editingChunkId = ref('')
const chunkEditContent = ref('')
const chunkEditReason = ref('')

const form = reactive({
  title: '',
  department: '',
  topicId: '',
  versionLabel: '',
  issuedOn: '',
  validFrom: '',
  validTo: '',
  summary: '',
  sourceUrl: '',
})

function buildPreviewChunks(document: KbDocument): AdminChunk[] {
  const chapters = document.chapters.length ? document.chapters : [{ title: '正文', page: 1 }]
  return chapters.slice(0, 5).map((chapter, index) => {
    const content = `【预览示例片段 ${index + 1}】${document.title} · ${chapter.title}。${index === 0 ? document.summary : '此处为候选分块正文的占位示例，真实内容须由解析与分块服务生成。'}`
    return {
      id: `chunk-preview-${document.id}-${String(index + 1).padStart(2, '0')}`,
      chunkIndex: index + 1,
      section: chapter.title,
      content,
      revision: 1,
      charCount: content.length,
      enabled: true,
    }
  })
}

function buildPreviewVersions(document: KbDocument): VersionRow[] {
  return [
    {
      id: 'ver-preview-02',
      versionNo: 2,
      label: document.versionLabel || '当前候选稿',
      status: document.publishStatus,
      createdAt: document.updatedAt,
      note: '示例：当前候选稿 / 线上版本',
    },
    {
      id: 'ver-preview-01',
      versionNo: 1,
      label: '上一版本（示例）',
      status: 'disabled',
      createdAt: document.issuedOn || '2026-08-20',
      note: '示例：历史版本保留用于回答引用与追溯。',
    },
  ]
}

const documentResult = useApiData<KbDocument>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    if (!found) throw new Error('未找到该文档，请返回工作台确认编号。')
    return JSON.parse(JSON.stringify(found)) as KbDocument
  }
  const payload = await apiGet<unknown>(`/admin/documents/${documentId.value}`)
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  const nested = record.document && typeof record.document === 'object' ? record.document : record
  return mapRealDocument(nested as Record<string, unknown>)
})
const document = computed(() => documentResult.data.value)

const chunksResult = useApiData<AdminChunk[]>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    return found ? buildPreviewChunks(found) : []
  }
  const payload = await apiGet<unknown>(`/admin/documents/${documentId.value}/chunks?page=1&pageSize=100`)
  return extractItems<Record<string, unknown>>(payload).map((item, index) => ({
    id: String(item.id ?? ''),
    chunkIndex: Number(item.chunkIndex ?? index + 1),
    section: String(item.sectionTitle ?? item.section ?? '未命名章节'),
    content: String(item.content ?? ''),
    revision: Number(item.revision ?? 1),
    charCount: Number(item.charEnd ?? 0) - Number(item.charStart ?? 0) || String(item.content ?? '').length,
    enabled: item.enabled !== false,
  }))
})

const versionsResult = useApiData<VersionRow[]>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    return found ? buildPreviewVersions(found) : []
  }
  const payload = await apiGet<unknown>(`/admin/documents/${documentId.value}/versions?page=1&pageSize=20`)
  return extractItems<Record<string, unknown>>(payload).map((item, index) => ({
    id: String(item.id ?? ''),
    versionNo: Number(item.versionNo ?? index + 1),
    label: item.publishedAt ? '已发布记录' : String(item.changeType ?? `第 ${index + 1} 版`),
    status: (item.publishedAt ? 'published' : 'draft') as KbDocument['publishStatus'],
    createdAt: String(item.createdAt ?? item.updatedAt ?? ''),
    note: String(item.summary ?? ''),
  }))
})

watch(
  document,
  (value) => {
    if (!value) return
    form.title = value.title
    form.department = value.department
    form.topicId = value.topicId
    form.versionLabel = value.versionLabel
    form.issuedOn = value.issuedOn ?? ''
    form.validFrom = value.validFrom ?? ''
    form.validTo = value.validTo ?? ''
    form.summary = value.summary
    form.sourceUrl = value.source || ''
    parseProgress.value = value.processingProgress ?? null
  },
  { immediate: true },
)

watch(
  () => route.params.id,
  () => {
    activeTab.value = 'overview'
    documentResult.reload()
    chunksResult.reload()
    versionsResult.reload()
  },
)

function checkRequired(): string | null {
  if (!form.title.trim()) return '请填写文档标题'
  if (!form.department) return '请选择责任部门'
  if (!form.topicId) return '请选择咨询主题'
  if (!form.versionLabel.trim()) return '请填写版本标识'
  if (!auth.isPreview) {
    if (!form.issuedOn) return '请填写发布日期'
    if (!form.sourceUrl.trim()) return '请填写原文来源地址'
  }
  if (form.validFrom && form.validTo && form.validTo < form.validFrom) return '有效期结束日不能早于开始日'
  if (!auth.isPreview && !/^https?:\/\//i.test(form.sourceUrl.trim())) return '原文来源须为 http(s) 地址'
  return null
}

async function saveMetadata(): Promise<void> {
  if (!document.value || actionBusy.value) return
  const problem = checkRequired()
  if (problem) {
    ElMessage.warning(problem)
    return
  }
  const payload = {
    title: form.title.trim(),
    deptId: String(DEPARTMENTS.indexOf(form.department) + 1) || form.department,
    topicId: form.topicId,
    issuedOn: form.issuedOn || null,
    sourceUrl: form.sourceUrl.trim() || null,
    policy: {
      validFrom: form.validFrom || null,
      validTo: form.validTo || null,
      audiences: [],
      grades: [],
      campuses: [],
    },
  }
  if (auth.isPreview) {
    documentResult.data.value = { ...document.value, title: form.title.trim(), department: form.department, topicId: form.topicId, versionLabel: form.versionLabel.trim(), issuedOn: form.issuedOn, validFrom: form.validFrom || null, validTo: form.validTo || null, summary: form.summary.trim() }
    ElMessage.success('已保存到本地预览（不会修改真实文档）')
    return
  }
  actionBusy.value = 'save'
  try {
    await apiPatch(`/admin/documents/${documentId.value}`, payload)
    await documentResult.reload()
    ElMessage.success('文档元数据已保存')
  } catch (error) {
    notifyApiError(error, '保存文档元数据')
  } finally {
    actionBusy.value = null
  }
}

async function publishDocument(): Promise<void> {
  const current = document.value
  if (!current || actionBusy.value) return
  if (current.parseStatus !== 'ready') {
    ElMessage.warning('解析未完成或失败，不能发布当前候选稿')
    return
  }
  if (current.publishStatus === 'published') {
    ElMessage.info('当前版本已经是发布状态')
    return
  }
  if (auth.isPreview) {
    if (current.parseStatus === 'ready') {
      documentResult.data.value = { ...current, publishStatus: 'published', updatedAt: '2026-12-22' }
      ElMessage.success('本地预览：已模拟发布当前候选稿')
    }
    return
  }
  try {
    await ElMessageBox.confirm('发布后将立即进入用户知识库与检索范围，确认发布？', '发布文档', { type: 'warning' })
  } catch {
    return
  }
  actionBusy.value = 'publish'
  try {
    await apiPost(`/admin/documents/${documentId.value}/publish`, { versionNo: versionsResult.data.value?.[0]?.versionNo ?? 1 })
    await documentResult.reload()
    ElMessage.success('发布成功')
  } catch (error) {
    notifyApiError(error, '发布文档')
  } finally {
    actionBusy.value = null
  }
}

async function disableDocument(): Promise<void> {
  const current = document.value
  if (!current || actionBusy.value) return
  if (current.publishStatus !== 'published') {
    ElMessage.info('只有已发布文档可以停用')
    return
  }
  if (auth.isPreview) {
    documentResult.data.value = { ...current, publishStatus: 'disabled', updatedAt: '2026-12-22' }
    ElMessage.success('本地预览：已模拟停用文档')
    return
  }
  let reason = ''
  try {
    const result = await ElMessageBox.prompt('停用后文档立即退出检索与浏览，请填写原因。', '停用文档', {
      inputType: 'textarea',
      inputPlaceholder: '例如：政策已失效，等待新版发布',
      inputValidator: (value) => (value && value.trim().length > 0 ? true : '请填写停用原因'),
      type: 'warning',
    })
    reason = String(result.value).trim()
  } catch {
    return
  }
  actionBusy.value = 'disable'
  try {
    await apiPost(`/admin/documents/${documentId.value}/disable`, { reason })
    await documentResult.reload()
    ElMessage.success('文档已停用')
  } catch (error) {
    notifyApiError(error, '停用文档')
  } finally {
    actionBusy.value = null
  }
}

async function reprocessDocument(): Promise<void> {
  const current = document.value
  if (!current || actionBusy.value) return
  if (current.parseStatus === 'processing') {
    ElMessage.info('该文档正在解析中，请等待当前任务完成')
    return
  }
  if (auth.isPreview) {
    ElMessage.info('预览模式：已校验重新处理入口，真实解析任务未创建')
    return
  }
  try {
    await ElMessageBox.confirm('将新建候选稿并重新解析、分块与向量化，线上版本保持不变。', '重新处理文档', { type: 'warning' })
  } catch {
    return
  }
  actionBusy.value = 'reprocess'
  try {
    await apiPost(`/admin/documents/${documentId.value}/reprocess`, {})
    await documentResult.reload()
    ElMessage.success('已提交重新处理任务')
  } catch (error) {
    notifyApiError(error, '重新处理文档')
  } finally {
    actionBusy.value = null
  }
}

function openChunkEdit(chunk: AdminChunk): void {
  editingChunkId.value = chunk.id
  chunkEditContent.value = chunk.content
  chunkEditReason.value = ''
  chunkDialogOpen.value = true
}

async function saveChunkEdit(): Promise<void> {
  if (savingChunk.value) return
  if (!chunkEditContent.value.trim()) {
    ElMessage.warning('分块正文不能为空')
    return
  }
  if (!chunkEditReason.value.trim()) {
    ElMessage.warning('编辑候选分块必须填写原因')
    return
  }
  if (auth.isPreview) {
    chunksResult.data.value = (chunksResult.data.value ?? []).map((chunk) =>
      chunk.id === editingChunkId.value
        ? { ...chunk, content: chunkEditContent.value.trim(), revision: chunk.revision + 1, charCount: chunkEditContent.value.trim().length }
        : chunk,
    )
    chunkDialogOpen.value = false
    ElMessage.success('已保存到本地预览的分块候选稿')
    return
  }
  savingChunk.value = true
  try {
    await apiPatch(`/admin/chunks/${editingChunkId.value}`, {
      content: chunkEditContent.value.trim(),
      reason: chunkEditReason.value.trim(),
    })
    chunkDialogOpen.value = false
    await chunksResult.reload()
    ElMessage.success('候选分块已保存')
  } catch (error) {
    notifyApiError(error, '保存分块')
  } finally {
    savingChunk.value = false
  }
}

async function removeChunk(chunk: AdminChunk): Promise<void> {
  if (auth.isPreview) {
    chunksResult.data.value = (chunksResult.data.value ?? []).filter((item) => item.id !== chunk.id)
    ElMessage.success('已在本地预览中移除该候选分块')
    return
  }
  try {
    await ElMessageBox.confirm('移除候选分块不会影响已发布版本或历史引用，确认继续？', '移除分块', { type: 'warning' })
  } catch {
    return
  }
  try {
    await apiDelete(`/admin/chunks/${chunk.id}`)
    await chunksResult.reload()
    ElMessage.success('候选分块已移除')
  } catch (error) {
    notifyApiError(error, '移除分块')
  }
}
</script>

<template>
  <div class="doc-detail-page">
    <PageHeader
      back-to="/admin/docs"
      back-label="返回文档工作台"
      eyebrow="Document review"
      :title="document?.title || '文档详情'"
      :description="document ? `${document.department} · ${topicName(document.topicId)} · ${document.versionLabel}` : '查看处理稿状态、分块候选与版本记录。'"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="actionBusy === 'reprocess'" @click="reprocessDocument">
          <AppIcon name="refresh" :size="15" />
          {{ actionBusy === 'reprocess' ? '处理中…' : '重新处理' }}
        </button>
        <button type="button" class="btn btn-danger btn-sm" :disabled="actionBusy === 'disable'" @click="disableDocument">
          停用
        </button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="actionBusy === 'publish'" @click="publishDocument">
          <AppIcon name="check-circle" :size="15" />
          {{ actionBusy === 'publish' ? '发布中…' : '发布当前稿' }}
        </button>
      </template>
    </PageHeader>

    <ApiState :state="documentResult.state" :api-ids="['API-034']" :hint="'文档详情接口尚未接入。'" @retry="documentResult.reload">
      <template v-if="document">
        <section class="doc-status-strip panel">
          <div class="doc-status-strip__main">
            <StatusChip :label="PARSE_LABELS[document.parseStatus] || document.parseStatus" :tone="PARSE_TONES[document.parseStatus] || 'neutral'" />
            <StatusChip :label="PUBLISH_LABELS[document.publishStatus] || document.publishStatus" :tone="PUBLISH_TONES[document.publishStatus] || 'neutral'" />
            <span class="doc-status-strip__meta">{{ document.fileType || '文件类型未返回' }} · {{ document.pages }} 页 · {{ document.chunkCount }} 个分块</span>
          </div>
          <div v-if="document.parseMessage || parseProgress != null" class="doc-status-strip__message">
            <span>{{ document.parseMessage || `解析进度 ${parseProgress ?? 0}%` }}</span>
            <div v-if="parseProgress != null" class="progress-track"><span :style="{ width: `${parseProgress}%` }"></span></div>
          </div>
        </section>

        <nav class="detail-tabs" aria-label="文档详情分区">
          <button type="button" :class="{ 'is-active': activeTab === 'overview' }" @click="activeTab = 'overview'">
            <AppIcon name="file" :size="16" />
            基本信息
          </button>
          <button type="button" :class="{ 'is-active': activeTab === 'chunks' }" @click="activeTab = 'chunks'; chunksResult.reload()">
            <AppIcon name="layers" :size="16" />
            分块审核
            <span class="tab-count">{{ chunksResult.data.value?.length ?? 0 }}</span>
          </button>
          <button type="button" :class="{ 'is-active': activeTab === 'versions' }" @click="activeTab = 'versions'; versionsResult.reload()">
            <AppIcon name="clock" :size="16" />
            版本历史
            <span class="tab-count">{{ versionsResult.data.value?.length ?? 0 }}</span>
          </button>
        </nav>

        <template v-if="activeTab === 'overview'">
          <div class="overview-grid">
            <form class="panel panel-pad" @submit.prevent="saveMetadata">
              <div class="panel-heading">
                <div>
                  <span class="eyebrow">Metadata & policy</span>
                  <h2>元数据与适用范围</h2>
                  <p>这里的修改只作用于当前候选稿，不会直接覆盖已发布版本。</p>
                </div>
                <span v-if="auth.isPreview" class="chip chip--gold">本地示意</span>
              </div>
              <label class="field field--full">
                <span>文档标题</span>
                <input v-model="form.title" class="input" type="text" maxlength="200" />
              </label>
              <div class="form-grid form-grid--pair">
                <label class="field">
                  <span>责任部门</span>
                  <select v-model="form.department" class="select">
                    <option v-for="item in DEPARTMENTS" :key="item" :value="item">{{ item }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>咨询主题</span>
                  <select v-model="form.topicId" class="select">
                    <option v-for="item in TOPICS" :key="item.id" :value="item.id">{{ item.name }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>版本标识</span>
                  <input v-model="form.versionLabel" class="input" type="text" placeholder="例如：2026 修订 · 第 2 版" />
                </label>
                <label class="field">
                  <span>发布日期</span>
                  <input v-model="form.issuedOn" class="input" type="date" />
                </label>
                <label class="field">
                  <span>原文来源地址</span>
                  <input
                    v-model="form.sourceUrl"
                    class="input"
                    type="text"
                    inputmode="url"
                    placeholder="https://www.dgut.edu.cn/…"
                    :required="!auth.isPreview"
                  />
                </label>
                <label class="field">
                  <span>生效开始日</span>
                  <input v-model="form.validFrom" class="input" type="date" />
                </label>
                <label class="field">
                  <span>生效结束日</span>
                  <input v-model="form.validTo" class="input" type="date" />
                  <small>留空表示长期有效；是否适用仍以政策原文与咨询日期为准。</small>
                </label>
              </div>
              <label class="field field--full">
                <span>内容摘要</span>
                <textarea v-model="form.summary" class="textarea" rows="3" maxlength="500"></textarea>
              </label>
              <div class="form-actions">
                <RouterLink :to="`/kb/${document.id}`" class="btn btn-ghost btn-sm" target="_blank">
                  <AppIcon name="external" :size="15" />
                  查看用户端阅读页
                </RouterLink>
                <button type="submit" class="btn btn-primary btn-sm" :disabled="actionBusy === 'save'">
                  <AppIcon name="check" :size="15" />
                  {{ actionBusy === 'save' ? '保存中…' : '保存修改' }}
                </button>
              </div>
            </form>

            <aside class="detail-side">
              <section class="panel panel-pad">
                <span class="eyebrow">Publish checklist</span>
                <h2>发布前检查</h2>
                <ul class="check-list">
                  <li :class="{ 'is-done': document.parseStatus === 'ready' }">
                    <span><AppIcon :name="document.parseStatus === 'ready' ? 'check' : 'clock'" :size="14" /></span>
                    <div><strong>解析与分块完成</strong><small>当前：{{ PARSE_LABELS[document.parseStatus] || document.parseStatus }}</small></div>
                  </li>
                  <li :class="{ 'is-done': (document.chunkCount ?? 0) > 0 }">
                    <span><AppIcon name="layers" :size="14" /></span>
                    <div><strong>候选分块已人工复核</strong><small>共 {{ document.chunkCount ?? 0 }} 个预期分块，另见分块审核页</small></div>
                  </li>
                  <li :class="{ 'is-done': document.publishStatus === 'published' }">
                    <span><AppIcon name="check-circle" :size="14" /></span>
                    <div><strong>原子发布</strong><small>当前：{{ PUBLISH_LABELS[document.publishStatus] || document.publishStatus }}</small></div>
                  </li>
                </ul>
                <p class="side-note">真实发布接口还会校验版本号、索引完备性与证据；仅前端状态就绪不代表服务端允许发布。</p>
              </section>
              <section class="panel panel-pad source-panel">
                <span class="eyebrow">Source & ownership</span>
                <dl class="source-list">
                  <div><dt>来源</dt><dd>{{ document.source || '待确认' }}</dd></div>
                  <div><dt>文档负责人</dt><dd>{{ document.owner || '待确认' }}</dd></div>
                  <div><dt>最近更新</dt><dd>{{ document.updatedAt || '—' }}</dd></div>
                  <div><dt>文档编号</dt><dd class="mono">{{ document.id }}</dd></div>
                </dl>
              </section>
            </aside>
          </div>
        </template>

        <section v-else-if="activeTab === 'chunks'" class="panel chunks-panel">
          <div class="chunks-head">
            <div>
              <span class="eyebrow">Candidate chunks</span>
              <h2>候选分块审核</h2>
              <p>编辑只作用于草稿块并保留原始片段与修改原因。需要严格按原文核实后再发布。</p>
            </div>
            <StatusChip :label="`${chunksResult.data.value?.length ?? 0} 个候选块`" tone="neutral" />
          </div>
          <ApiState :state="chunksResult.state" :api-ids="['API-040']" :hint="'文档分块接口尚未接入。'" @retry="chunksResult.reload">
            <div v-if="chunksResult.data.value?.length" class="chunk-list">
              <article v-for="chunk in chunksResult.data.value" :key="chunk.id" class="chunk-item">
                <div class="chunk-item__index">{{ String(chunk.chunkIndex).padStart(2, '0') }}</div>
                <div class="chunk-item__body">
                  <div class="chunk-item__head">
                    <strong>{{ chunk.section }}</strong>
                    <span class="mono">{{ chunk.id }}</span>
                    <StatusChip :label="`修订 r${chunk.revision} · ${chunk.charCount} 字`" tone="neutral" :dot="false" />
                  </div>
                  <p>{{ chunk.content }}</p>
                </div>
                <div class="chunk-item__actions">
                  <button type="button" class="btn btn-ghost btn-sm" @click="openChunkEdit(chunk)">
                    <AppIcon name="edit" :size="14" />
                    编辑
                  </button>
                  <button type="button" class="btn btn-ghost btn-sm chunk-remove" @click="removeChunk(chunk)">
                    <AppIcon name="trash" :size="14" />
                    移除
                  </button>
                </div>
              </article>
            </div>
            <div v-else class="empty-block">
              <AppIcon name="layers" :size="30" class="empty-block__icon" />
              <h3>暂无可查看的候选分块</h3>
              <p>文档完成解析后，分块候选会按 chunkIndex 升序出现在这里。</p>
            </div>
          </ApiState>
          <p class="chunks-note">
            <AppIcon name="info" :size="15" />
            新增原文块（API-041）、合并（API-044）、拆分（API-045）等精细操作沿用同一分块接口组，页面骨架暂以只读列表 + 编辑/移除为例；未接入前真实模式下由 API-040 的统一 TODO 状态提示。
          </p>
        </section>

        <section v-else class="panel versions-panel">
          <div class="chunks-head">
            <div>
              <span class="eyebrow">Version ledger</span>
              <h2>版本历史</h2>
              <p>替代原件、回滚或差异对比都只创建新候选稿，不覆盖线上版本；历史引用保留其当时的版本。</p>
            </div>
            <StatusChip label="历史版本只读" tone="neutral" />
          </div>
          <ApiState :state="versionsResult.state" :api-ids="['API-046']" :hint="'文档版本列表接口尚未接入。'" @retry="versionsResult.reload">
            <div class="table-scroll">
              <table v-if="versionsResult.data.value?.length" class="data-table">
                <thead>
                  <tr><th>版本</th><th>状态</th><th>时间</th><th>说明</th><th>版本号</th></tr>
                </thead>
                <tbody>
                  <tr v-for="version in versionsResult.data.value" :key="version.id">
                    <td><strong>{{ version.label }}</strong></td>
                    <td><StatusChip :label="PUBLISH_LABELS[version.status] || version.status" :tone="PUBLISH_TONES[version.status] || 'neutral'" /></td>
                    <td class="cell-muted">{{ version.createdAt }}</td>
                    <td>{{ version.note || '—' }}</td>
                    <td class="mono">v{{ version.versionNo }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="empty-block">
                <AppIcon name="clock" :size="30" class="empty-block__icon" />
                <h3>暂无历史版本</h3>
              </div>
            </div>
          </ApiState>
          <p class="chunks-note">
            <AppIcon name="info" :size="15" />
            版本回滚（API-048）与差异比较（API-079）属于 G4 扩展能力，接口契约已定义，前端入口待实现后接入。
          </p>
        </section>
      </template>
    </ApiState>

    <ElDialog v-model="chunkDialogOpen" title="编辑候选分块" width="min(680px, 94vw)" :close-on-click-modal="false">
      <div class="chunk-dialog">
        <p class="chunk-dialog__hint">编辑仅影响候选稿。保存时必须填写原因，原片段会保留用于审计。</p>
        <label class="field">
          <span>分块正文</span>
          <textarea v-model="chunkEditContent" class="textarea" rows="9"></textarea>
        </label>
        <label class="field">
          <span>修改原因</span>
          <input v-model="chunkEditReason" class="input" type="text" placeholder="例如：修正 OCR 识别错字，核对原文第 3 页" />
        </label>
      </div>
      <template #footer>
        <button type="button" class="btn btn-ghost btn-sm" @click="chunkDialogOpen = false">取消</button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="savingChunk" @click="saveChunkEdit">{{ savingChunk ? '保存中…' : '保存候选分块' }}</button>
      </template>
    </ElDialog>
  </div>
</template>

<style scoped>
.doc-status-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-bottom: 0.9rem;
  padding: 0.75rem 0.9rem;
}

.doc-status-strip__main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.doc-status-strip__meta {
  margin-left: 0.15rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.doc-status-strip__message {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.progress-track {
  width: 5rem;
  height: 0.25rem;
  overflow: hidden;
  border-radius: 99px;
  background: #e8e1d5;
}

.progress-track span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--gold);
}

.detail-tabs {
  display: flex;
  gap: 0.15rem;
  margin-bottom: 0.85rem;
  padding: 0.2rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #f5f0e5;
  width: fit-content;
}

.detail-tabs button {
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

.detail-tabs button.is-active {
  color: var(--forest);
  background: #fffdf8;
  box-shadow: var(--shadow-sm);
  font-weight: 600;
}

.tab-count {
  display: inline-grid;
  min-width: 1.2rem;
  height: 1.2rem;
  padding: 0 0.25rem;
  place-items: center;
  border-radius: 99px;
  color: var(--muted);
  background: #ebe4d5;
  font-family: var(--font-mono);
  font-size: 0.6rem;
}

.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(15rem, 0.7fr);
  gap: 1rem;
  align-items: start;
}

.panel-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 1rem;
}

.panel-heading .eyebrow {
  display: block;
  margin-bottom: 0.2rem;
  font-size: 0.61rem;
}

.panel-heading h2 {
  margin-bottom: 0.25rem;
  font-size: 1.05rem;
}

.panel-heading p {
  color: var(--muted);
  font-size: 0.69rem;
}

.field--full {
  margin-bottom: 0.8rem;
}

.form-grid--pair {
  grid-template-columns: 1fr 1fr;
}

.form-grid--pair .field small {
  color: var(--muted);
  font-size: 0.63rem;
  line-height: 1.5;
}

.form-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.5rem;
  margin-top: 0.8rem;
  padding-top: 0.8rem;
  border-top: 1px solid var(--line);
}

.detail-side {
  display: grid;
  gap: 0.8rem;
}

.detail-side h2 {
  margin: 0.1rem 0 0.7rem;
  font-size: 1.03rem;
}

.check-list {
  display: grid;
  gap: 0.6rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.check-list li {
  display: flex;
  gap: 0.5rem;
  align-items: flex-start;
}

.check-list li > span {
  display: grid;
  flex: none;
  place-items: center;
  width: 1.5rem;
  height: 1.5rem;
  border-radius: 7px;
  color: var(--muted);
  background: var(--surface-soft);
}

.check-list li.is-done > span {
  color: var(--forest);
  background: var(--forest-soft);
}

.check-list strong {
  display: block;
  color: var(--ink);
  font-size: 0.72rem;
  font-weight: 600;
}

.check-list small {
  display: block;
  margin-top: 0.08rem;
  color: var(--muted);
  font-size: 0.63rem;
  line-height: 1.55;
}

.side-note {
  margin-top: 0.75rem;
  padding-top: 0.65rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.64rem;
  line-height: 1.65;
}

.source-panel {
  background: #f7f4e9;
}

.source-list {
  display: grid;
  gap: 0.5rem;
  margin: 0;
}

.source-list div {
  display: flex;
  justify-content: space-between;
  gap: 0.8rem;
  font-size: 0.68rem;
}

.source-list dt {
  color: var(--muted);
}

.source-list dd {
  margin: 0;
  max-width: 70%;
  color: var(--ink-soft);
  overflow-wrap: anywhere;
  text-align: right;
}

.chunks-panel,
.versions-panel {
  padding: 1rem;
}

.chunks-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.8rem;
}

.chunks-head .eyebrow {
  display: block;
  margin-bottom: 0.18rem;
  font-size: 0.61rem;
}

.chunks-head h2 {
  margin-bottom: 0.25rem;
  font-size: 1.05rem;
}

.chunks-head p {
  max-width: 42rem;
  color: var(--muted);
  font-size: 0.69rem;
  line-height: 1.65;
}

.chunk-list {
  display: grid;
  gap: 0.6rem;
}

.chunk-item {
  display: grid;
  grid-template-columns: 2.2rem minmax(0, 1fr) auto;
  gap: 0.7rem;
  align-items: start;
  padding: 0.8rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffef9;
}

.chunk-item__index {
  display: grid;
  place-items: center;
  width: 2rem;
  height: 2rem;
  border-radius: 8px;
  color: var(--forest);
  background: var(--surface-sage);
  font-family: var(--font-display);
  font-size: 0.76rem;
  font-weight: 700;
}

.chunk-item__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.chunk-item__head strong {
  font-size: 0.75rem;
}

.chunk-item__head .mono {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.61rem;
  overflow-wrap: anywhere;
}

.chunk-item__body p {
  margin: 0.45rem 0 0;
  color: var(--ink-soft);
  font-size: 0.73rem;
  line-height: 1.75;
}

.chunk-item__actions {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}

.chunk-remove {
  color: var(--danger);
}

.chunks-note {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin-top: 0.8rem;
  color: var(--muted);
  font-size: 0.66rem;
  line-height: 1.65;
}

.chunks-note :deep(svg) {
  flex: none;
  margin-top: 0.2rem;
}

.table-scroll {
  overflow-x: auto;
}

.data-table {
  min-width: 35rem;
}

.cell-muted {
  color: var(--muted);
  white-space: nowrap;
}

.chunk-dialog {
  display: grid;
  gap: 0.8rem;
}

.chunk-dialog__hint {
  margin: 0;
  padding: 0.6rem 0.7rem;
  border-radius: 8px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.72rem;
  line-height: 1.65;
}

@media (max-width: 1000px) {
  .overview-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 740px) {
  .form-grid--pair {
    grid-template-columns: 1fr;
  }

  .chunk-item {
    grid-template-columns: 2.2rem minmax(0, 1fr);
  }

  .chunk-item__actions {
    flex-direction: row;
    grid-column: 2;
  }
}
</style>
