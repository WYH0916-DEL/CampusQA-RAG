<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiDelete, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_FAQS, PREVIEW_STANDARD_QUESTIONS, type FaqDraft, type StandardQuestion } from '@/data/adminFixtures'
import { TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

const auth = useAuthStore()
const activeTab = ref<'standard' | 'faq'>('standard')
const standardQuestion = reactive({ question: '', topicId: '' })
const standardAttemptKey = ref('')
interface TopicOption {
  id: string
  name: string
}
const topicOptions = ref<TopicOption[]>([])
const topicOptionNames = computed(
  () => new Map(topicOptions.value.map((item) => [item.id, item.name])),
)
function displayTopicName(topicId: string): string {
  return topicOptionNames.value.get(topicId) ?? topicName(topicId)
}
const standardOpen = ref(false)
const standardSaving = ref(false)
const faqOpen = ref(false)
const faqEditingId = ref('')
const faqEditRevision = ref(1)
const faqEditStatus = ref<FaqDraft['status']>('draft')
const faqAttemptKey = ref('')
const faqSaving = ref(false)
const faqForm = reactive({
  question: '',
  answer: '',
  topicId: 'academic',
  documentId: '',
  versionNo: 1,
  chunkIds: [] as string[],
})
interface SourceDocument {
  id: string
  title: string
  versionNo: number
  topicId: string
}
interface SourceChunk {
  id: string
  chunkIndex: number
  sectionTitle: string
  content: string
}
const sourceDocs = ref<SourceDocument[]>([])
const faqChunks = ref<SourceChunk[]>([])
const busyId = ref('')

const FAQ_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  review: '待复核',
  published: '已发布',
  disabled: '已停用',
}

const FAQ_STATUS_TONES: Record<string, 'neutral' | 'warn' | 'ok'> = {
  draft: 'neutral',
  review: 'warn',
  published: 'ok',
  disabled: 'neutral',
}

function normalizeStandard(item: Record<string, unknown>, index: number): StandardQuestion {
  return {
    id: String(item.id ?? `sq-${index + 1}`),
    question: String(item.question ?? ''),
    topicId: String(item.topicId ?? 'other'),
    enabled: Boolean(item.enabled),
    revision: item.revision === null || item.revision === undefined ? '' : String(item.revision),
    updatedAt: String(item.updatedAt ?? ''),
    owner: String(item.owner ?? '待指派'),
    note: String(item.note ?? ''),
  }
}

function normalizeFaq(item: Record<string, unknown>, index: number): FaqDraft {
  const rawChunkIds = Array.isArray(item.chunkIds) ? item.chunkIds.map(String) : []
  const rawStatus = String(item.status)
  const status = (['draft', 'review', 'published', 'disabled'].includes(rawStatus)
    ? rawStatus
    : 'draft') as FaqDraft['status']
  return {
    id: String(item.id ?? `faq-${index + 1}`),
    question: String(item.question ?? ''),
    answer: String(item.answer ?? ''),
    topicId: String(item.topicId ?? 'other'),
    documentId: String(item.documentId ?? ''),
    versionNo: Number(item.versionNo ?? 0) || 0,
    chunkIds: rawChunkIds,
    status,
    citations: Number(item.citationCount ?? item.citations ?? rawChunkIds.length),
    revision: Number(item.revision ?? 1) || 1,
    updatedAt: String(item.updatedAt ?? ''),
    owner: String(item.reviewedByName ?? item.createdByName ?? item.owner ?? '管理员'),
  }
}

const standardResult = useApiData<StandardQuestion[]>(async () => {
  if (auth.isPreview) return PREVIEW_STANDARD_QUESTIONS.map((item) => ({ ...item }))
  const payload = await apiGet<unknown>('/admin/standard-questions?page=1&pageSize=100')
  return extractItems<Record<string, unknown>>(payload).map(normalizeStandard)
})

const faqResult = useApiData<FaqDraft[]>(async () => {
  if (auth.isPreview) return PREVIEW_FAQS.map((item) => ({ ...item }))
  const payload = await apiGet<unknown>('/admin/faqs?page=1&pageSize=100')
  return extractItems<Record<string, unknown>>(payload).map(normalizeFaq)
})

const standardQuestions = computed(() => standardResult.data.value ?? [])
async function loadTopicOptions(): Promise<void> {
  if (auth.isPreview) {
    topicOptions.value = TOPICS.map((t) => ({ id: t.id, name: t.name }))
    return
  }
  try {
    const payload = await apiGet<unknown>('/kb/topics')
    const items = extractItems<Record<string, unknown>>(payload).map((raw, index) => ({
      id: String(raw.id ?? ''),
      name: typeof raw.name === 'string' && raw.name.trim() ? raw.name : `主题 ${index + 1}`,
    })).filter((item) => /^[1-9]\d*$/.test(item.id))
    topicOptions.value = items
  } catch {
    // 主题字典拉取失败时保留空选项并允许重试/刷新，绝不回退非数字硬编码 ID 提交后端。
  }
}
void loadTopicOptions()

const faqs = computed(() => faqResult.data.value ?? [])
const orderedChunkIds = computed(() =>
  faqChunks.value
    .filter((chunk) => faqForm.chunkIds.includes(chunk.id))
    .map((chunk) => chunk.id),
)

watch(
  () => [
    faqForm.question,
    faqForm.answer,
    faqForm.topicId,
    faqForm.documentId,
    faqForm.versionNo,
    faqForm.chunkIds.join(','),
  ],
  () => {
    if (!faqEditingId.value) faqAttemptKey.value = ''
  },
)

function normalizeSourceDocument(item: Record<string, unknown>): SourceDocument {
  return {
    id: String(item.id ?? ''),
    title: String(item.title ?? '未命名文档'),
    versionNo: Number(item.publishedVersionNo ?? item.versionNo ?? 1) || 1,
    topicId: String(item.topicId ?? ''),
  }
}

function previewSourceDocument(id: string, topicId: string, title: string): SourceDocument {
  return { id, title: `${title}（预览）`, versionNo: 1, topicId }
}

async function loadSourceDocuments(): Promise<void> {
  if (auth.isPreview) {
    sourceDocs.value = [
      previewSourceDocument('doc-preview-01', 'academic', '缓考申请办理办法'),
      previewSourceDocument('doc-preview-02', 'campus', '校园卡服务指南'),
      previewSourceDocument('doc-preview-03', 'scholarship', '国家励志奖学金评审办法'),
    ]
    return
  }
  try {
    const payload = await apiGet<unknown>('/admin/documents?publishStatus=published&page=1&pageSize=100')
    sourceDocs.value = extractItems<Record<string, unknown>>(payload)
      .map(normalizeSourceDocument)
      .filter((doc) => doc.id)
  } catch (error) {
    sourceDocs.value = []
    notifyApiError(error, '加载来源文档')
  }
}

function ensureSourceDocument(id: string, versionNo: number, topicId: string): void {
  if (!id || sourceDocs.value.some((doc) => doc.id === id)) return
  sourceDocs.value = [
    {
      id,
      title: `来源文档 #${id}（当前不可用，请重新绑定）`,
      versionNo: versionNo || 1,
      topicId,
    },
    ...sourceDocs.value,
  ]
}

async function loadFaqChunks(documentId: string, versionNo: number): Promise<void> {
  if (!documentId || !versionNo) {
    faqChunks.value = []
    return
  }
  if (auth.isPreview) {
    faqChunks.value = faqForm.chunkIds.map((id, index) => ({
      id,
      chunkIndex: index + 1,
      sectionTitle: `预览片段 ${index + 1}`,
      content: `示例来源片段 ${index + 1}，用于本地预览绑定引用角标。`,
    }))
    return
  }
  try {
    const items: Record<string, unknown>[] = []
    let page = 1
    for (;;) {
      const payload = await apiGet<unknown>(
        `/admin/documents/${encodeURIComponent(documentId)}/chunks?versionNo=${versionNo}&page=${page}&pageSize=100`,
      )
      const records = extractItems<Record<string, unknown>>(payload)
      items.push(...records)
      const total = Number((payload as Record<string, unknown> | null)?.total ?? records.length)
      if (records.length < 100 || items.length >= total || page >= 20) break
      page += 1
    }
    faqChunks.value = items
      .map((item, index) => ({
        id: String(item.id ?? ''),
        chunkIndex: Number(item.chunkIndex ?? index + 1) || index + 1,
        sectionTitle: String(item.sectionTitle ?? ''),
        content: String(item.content ?? ''),
      }))
      .filter((item) => item.id)
  } catch (error) {
    faqChunks.value = []
    notifyApiError(error, '加载来源知识块')
  }
}

async function onFaqDocumentChange(): Promise<void> {
  const selected = sourceDocs.value.find((doc) => doc.id === faqForm.documentId)
  faqForm.versionNo = selected?.versionNo ?? 1
  faqForm.chunkIds = []
  await loadFaqChunks(faqForm.documentId, faqForm.versionNo)
}

function citationIndex(chunkId: string): number {
  return orderedChunkIds.value.indexOf(chunkId) + 1
}

function insertCitation(chunkId: string): void {
  const index = citationIndex(chunkId)
  if (index <= 0) return
  faqForm.answer = faqForm.answer.trim()
    ? `${faqForm.answer.trimEnd()} [${index}]`
    : `[${index}]`
}

function openStandardCreate(): void {
  standardQuestion.question = ''
  standardQuestion.topicId = topicOptions.value[0]?.id ?? ''
  standardOpen.value = true
}

async function createStandard(): Promise<void> {
  if (standardSaving.value) return
  if (!standardQuestion.question.trim()) {
    ElMessage.warning('请填写标准问题')
    return
  }
  if (!standardQuestion.topicId) {
    ElMessage.warning('请选择有效的咨询主题')
    return
  }
  if (auth.isPreview) {
    const created: StandardQuestion = {
      id: `sq-preview-${Date.now()}`,
      question: standardQuestion.question.trim(),
      topicId: standardQuestion.topicId,
      enabled: false,
      note: '',
      updatedAt: '2026-12-22',
      owner: auth.user?.nickname || '预览管理员',
    }
    standardResult.data.value = [...(standardResult.data.value ?? []), created]
    standardOpen.value = false
    ElMessage.success('本地预览：已新增标准问题（默认未启用）')
    return
  }
  standardSaving.value = true
  standardAttemptKey.value = standardAttemptKey.value || createUuid()
  try {
    await apiPost(
      '/admin/standard-questions',
      { question: standardQuestion.question.trim(), topicId: standardQuestion.topicId, enabled: false },
      { headers: { 'Idempotency-Key': standardAttemptKey.value } },
    )
    standardAttemptKey.value = ''
    standardOpen.value = false
    await standardResult.reload()
    ElMessage.success('标准问题已创建')
  } catch (error) {
    if (error instanceof Error && 'status' in error) {
      const status = Number((error as { status?: unknown }).status)
      if (status >= 400 && status < 500) standardAttemptKey.value = ''
    }
    notifyApiError(error, '新增标准问题')
  } finally {
    standardSaving.value = false
  }
}

async function toggleStandard(item: StandardQuestion): Promise<void> {
  if (busyId.value) return
  if (!item.revision) {
    ElMessage.warning('该标准问缺少版本号，请刷新列表后再操作')
    await standardResult.reload()
    return
  }
  const next = !item.enabled
  if (auth.isPreview) {
    standardResult.data.value = (standardResult.data.value ?? []).map((row) => (row.id === item.id ? { ...row, enabled: next } : row))
    ElMessage.success(next ? '本地预览：已启用标准问' : '本地预览：已停用标准问')
    return
  }
  busyId.value = item.id
  try {
    await apiPatch(
      `/admin/standard-questions/${encodeURIComponent(item.id)}`,
      { enabled: next },
      { headers: { 'If-Match': item.revision } },
    )
    await standardResult.reload()
    ElMessage.success(next ? '标准问已启用' : '标准问已停用')
  } catch (error) {
    if (error instanceof Error && 'status' in error && Number((error as { status?: unknown }).status) === 409) {
      await standardResult.reload()
    }
    notifyApiError(error, '更新标准问题')
  } finally {
    busyId.value = ''
  }
}

function openFaqCreate(): void {
  faqEditingId.value = ''
  faqEditRevision.value = 1
  faqEditStatus.value = 'draft'
  faqAttemptKey.value = ''
  faqForm.question = ''
  faqForm.answer = ''
  faqForm.topicId = topicOptions.value[0]?.id ?? ''
  faqForm.documentId = ''
  faqForm.versionNo = 1
  faqForm.chunkIds = []
  faqChunks.value = []
  faqOpen.value = true
  void loadSourceDocuments()
}

function openFaqEdit(item: FaqDraft): void {
  if (item.status === 'disabled') return
  faqEditingId.value = item.id
  faqEditRevision.value = item.revision
  faqEditStatus.value = item.status
  faqForm.question = item.question
  faqForm.answer = item.answer
  faqForm.topicId = item.topicId
  faqForm.documentId = item.documentId
  faqForm.versionNo = item.versionNo
  faqForm.chunkIds = [...item.chunkIds]
  faqChunks.value = []
  faqOpen.value = true
  void (async () => {
    await loadSourceDocuments()
    ensureSourceDocument(item.documentId, item.versionNo, item.topicId)
    await loadFaqChunks(item.documentId, item.versionNo)
  })()
}

async function saveFaq(): Promise<void> {
  if (faqSaving.value) return
  if (!faqForm.question.trim() || !faqForm.answer.trim()) {
    ElMessage.warning('请填写问题与答案')
    return
  }
  if (!faqForm.documentId) {
    ElMessage.warning('请选择来源文档')
    return
  }
  const chunkIds = orderedChunkIds.value
  if (!chunkIds.length) {
    ElMessage.warning('请至少选择一个来源知识块，并用 [1]、[2] 与答案角标对应')
    return
  }
  const payload = {
    question: faqForm.question.trim(),
    answer: faqForm.answer.trim(),
    topicId: faqForm.topicId,
    documentId: faqForm.documentId,
    versionNo: faqForm.versionNo,
    chunkIds,
  }
  if (auth.isPreview) {
    if (faqEditingId.value) {
      faqResult.data.value = (faqResult.data.value ?? []).map((item) =>
        item.id === faqEditingId.value
          ? {
              ...item,
              ...payload,
              citations: chunkIds.length,
              revision: item.revision + 1,
              status: item.status === 'published' ? 'review' : item.status,
              updatedAt: '2026-12-26',
            }
          : item,
      )
      ElMessage.success('本地预览：已更新 FAQ')
    } else {
      const created: FaqDraft = {
        id: `faq-preview-${Date.now()}`,
        ...payload,
        citations: chunkIds.length,
        revision: 1,
        status: 'draft',
        updatedAt: '2026-12-26',
        owner: auth.user?.nickname || '预览管理员',
      }
      faqResult.data.value = [created, ...(faqResult.data.value ?? [])]
      ElMessage.success('本地预览：已新增 FAQ 草稿')
    }
    faqOpen.value = false
    return
  }
  faqSaving.value = true
  try {
    if (faqEditingId.value) {
      await apiPatch(`/admin/faqs/${encodeURIComponent(faqEditingId.value)}`, payload, {
        headers: { 'If-Match': String(faqEditRevision.value) },
      })
    } else {
      if (!faqAttemptKey.value) faqAttemptKey.value = createUuid()
      await apiPost('/admin/faqs', payload, {
        headers: { 'Idempotency-Key': faqAttemptKey.value },
      })
      faqAttemptKey.value = ''
    }
    faqOpen.value = false
    await faqResult.reload()
    ElMessage.success(faqEditingId.value ? 'FAQ 已更新' : 'FAQ 草稿已创建')
  } catch (error) {
    notifyApiError(error, '保存 FAQ')
  } finally {
    faqSaving.value = false
  }
}

function nextFaqAction(item: FaqDraft): { label: string; status: FaqDraft['status'] } | null {
  if (item.status === 'draft' || item.status === 'review') return { label: '发布', status: 'published' }
  if (item.status === 'published') return { label: '停用', status: 'disabled' }
  return null
}

async function transitionFaq(item: FaqDraft): Promise<void> {
  if (busyId.value) return
  const next = nextFaqAction(item)
  if (!next) return
  await apiTransition(item, next.status)
  busyId.value = ''
}

async function apiTransition(item: FaqDraft, next: FaqDraft['status']): Promise<void> {
  if (auth.isPreview) {
    faqResult.data.value = (faqResult.data.value ?? []).map((row) =>
      row.id === item.id ? { ...row, status: next, revision: row.revision + 1 } : row,
    )
    ElMessage.success(`本地预览：状态已切换为“${FAQ_STATUS_LABELS[next]}”`)
    return
  }
  busyId.value = item.id
  try {
    await apiPatch(
      `/admin/faqs/${encodeURIComponent(item.id)}`,
      { status: next },
      { headers: { 'If-Match': String(item.revision) } },
    )
    await faqResult.reload()
    ElMessage.success(`状态已更新为“${FAQ_STATUS_LABELS[next]}”`)
  } catch (error) {
    notifyApiError(error, '更新 FAQ 状态')
  }
}

async function removeFaq(item: FaqDraft): Promise<void> {
  if (busyId.value) return
  if (item.status === 'published') {
    ElMessage.warning('已发布 FAQ 请先停用，再删除')
    return
  }
  if (auth.isPreview) {
    faqResult.data.value = (faqResult.data.value ?? []).filter((row) => row.id !== item.id)
    ElMessage.success('本地预览：已删除 FAQ')
    return
  }
  try {
    await ElMessageBox.confirm('仅草稿、待复核或已停用记录允许删除；历史回答内容与引用快照不受影响。', '删除 FAQ', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = item.id
  try {
    await apiDelete(`/admin/faqs/${encodeURIComponent(item.id)}`, {
      headers: { 'If-Match': String(item.revision) },
    })
    await faqResult.reload()
    ElMessage.success('FAQ 已删除')
  } catch (error) {
    notifyApiError(error, '删除 FAQ')
  } finally {
    busyId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Canonical Q&A"
      title="标准问与 FAQ"
      description="标准问用于问题规范化与相似问匹配；FAQ 提供人工审核过的快捷回答，命中时仍须给出可追溯引用。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="activeTab === 'standard' ? standardResult.reload() : faqResult.reload()">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="activeTab === 'standard' ? openStandardCreate() : openFaqCreate()">
          <AppIcon name="plus" :size="15" />
          {{ activeTab === 'standard' ? '新增标准问' : '新增 FAQ 草稿' }}
        </button>
      </template>
    </PageHeader>

    <div class="ap-tabs">
      <button type="button" :class="{ 'is-active': activeTab === 'standard' }" @click="activeTab = 'standard'">
        <AppIcon name="book" :size="15" />
        标准问题
        <span class="tab-num">{{ standardQuestions.length }}</span>
      </button>
      <button type="button" :class="{ 'is-active': activeTab === 'faq' }" @click="activeTab = 'faq'">
        <AppIcon name="chat" :size="15" />
        FAQ 候选
        <span class="tab-num">{{ faqs.length }}</span>
      </button>
    </div>

    <section v-if="activeTab === 'standard'" class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>标准问题</h2>
          <p>标准问是经人工确认的代表问法。启用状态只影响后续匹配，不会改写历史提问，也不会绕过主 RAG 的引用要求。</p>
        </div>
      </div>
      <ApiState :state="standardResult.state" :api-ids="['API-062', 'API-063', 'API-064']" hint="标准问题接口尚未接入。" :rows="4" @retry="standardResult.reload">
        <div v-if="standardQuestions.length" class="table-scroll">
          <table class="data-table faq-table">
            <thead>
              <tr><th>标准问题</th><th>主题</th><th>修订号</th><th>状态</th><th><span class="sr-only">操作</span></th></tr>
            </thead>
            <tbody>
              <tr v-for="item in standardQuestions" :key="item.id">
                <td><strong>{{ item.question }}</strong><small class="cell-sub ap-mono">{{ item.id }}</small></td>
                <td><span class="chip">{{ displayTopicName(item.topicId) }}</span></td>
                <td class="ap-mono">{{ item.revision || '—' }}</td>
                <td><StatusChip :label="item.enabled ? '已启用' : '未启用'" :tone="item.enabled ? 'ok' : 'neutral'" /></td>
                <td>
                  <button type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.id" @click="toggleStandard(item)">
                    <AppIcon :name="item.enabled ? 'eye-off' : 'check'" :size="14" />
                    {{ item.enabled ? '停用' : '启用' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="book" :size="32" class="empty-block__icon" />
          <h3>暂无标准问题</h3>
          <p>从高频问题与知识缺口开始整理第一批代表问法。</p>
        </div>
      </ApiState>
    </section>

    <section v-else class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>FAQ 候选</h2>
          <p>只有经过审核并关联有效依据的 FAQ 才能发布。草稿、待审核、已停用记录均不参与用户问答命中。</p>
        </div>
      </div>
      <ApiState :state="faqResult.state" :api-ids="['API-065', 'API-066', 'API-067', 'API-068', 'API-069']" hint="FAQ 接口尚未接入。" :rows="3" @retry="faqResult.reload">
        <div v-if="faqs.length" class="faq-list">
          <article v-for="item in faqs" :key="item.id" class="faq-card">
            <header>
              <div class="faq-card__chips">
                <StatusChip :label="FAQ_STATUS_LABELS[item.status] || item.status" :tone="FAQ_STATUS_TONES[item.status] || 'neutral'" />
                <span class="chip">{{ displayTopicName(item.topicId) }}</span>
                <span class="ap-mono">{{ item.id }}</span>
              </div>
              <span class="ap-muted">{{ item.updatedAt }} · {{ item.owner }}</span>
            </header>
            <h3>{{ item.question }}</h3>
            <p>{{ item.answer }}</p>
            <footer>
              <span class="ap-muted">
                来源 #{{ item.documentId }} · v{{ item.versionNo }} · 引用 {{ item.citations }} 条
              </span>
              <div class="faq-actions">
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :disabled="busyId === item.id || item.status === 'disabled'"
                  @click="openFaqEdit(item)"
                >
                  <AppIcon name="edit" :size="14" />
                  编辑
                </button>
                <button v-if="nextFaqAction(item)" type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.id" @click="transitionFaq(item)">
                  {{ nextFaqAction(item)?.label }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm faq-delete"
                  :disabled="busyId === item.id || item.status === 'published'"
                  @click="removeFaq(item)"
                >
                  <AppIcon name="trash" :size="14" />
                  删除
                </button>
              </div>
            </footer>
          </article>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="chat" :size="32" class="empty-block__icon" />
          <h3>暂无 FAQ 记录</h3>
          <p>新增一条草稿，提交审核并通过后再面向用户展示。</p>
        </div>
      </ApiState>
    </section>

    <div v-if="standardOpen" class="ap-layer" @click.self="standardOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="新增标准问题">
        <header>
          <h2>新增标准问题</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭新增窗口" @click="standardOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label class="field">
          <span>标准问题 <em class="ap-required">*</em></span>
          <input v-model="standardQuestion.question" class="input" type="text" maxlength="300" placeholder="使用完整、独立、可检索的问法" />
        </label>
        <label class="field">
          <span>咨询主题</span>
          <select v-model="standardQuestion.topicId" class="select">
            <option v-if="!topicOptions.length" value="">请先刷新加载主题</option>
            <option v-for="topic in topicOptions" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="standardOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="standardSaving" @click="createStandard">{{ standardSaving ? '提交中…' : '新增' }}</button>
        </footer>
      </section>
    </div>

    <div v-if="faqOpen" class="ap-layer" @click.self="faqOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="编辑 FAQ">
        <header>
          <h2>{{ faqEditingId ? '编辑 FAQ' : '新增 FAQ 草稿' }}</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭 FAQ 窗口" @click="faqOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label class="field">
          <span>问题 <em class="ap-required">*</em></span>
          <input v-model="faqForm.question" class="input" type="text" maxlength="300" />
        </label>
        <label class="field">
          <span>主题</span>
          <select v-model="faqForm.topicId" class="select">
            <option v-if="!topicOptions.length" value="">请先刷新加载主题</option>
            <option v-for="topic in topicOptions" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>来源文档 <em class="ap-required">*</em></span>
          <select v-model="faqForm.documentId" class="select" @change="onFaqDocumentChange">
            <option value="">请选择已发布来源文档</option>
            <option v-for="doc in sourceDocs" :key="doc.id" :value="doc.id">
              {{ doc.title }}（v{{ doc.versionNo }}）
            </option>
          </select>
        </label>
        <div class="field">
          <span>来源知识块（勾选顺序即 [n] 序号）<em class="ap-required">*</em></span>
          <div v-if="faqChunks.length" class="faq-chunks">
            <label v-for="chunk in faqChunks" :key="chunk.id" class="faq-chunk">
              <input v-model="faqForm.chunkIds" type="checkbox" :value="chunk.id" />
              <span class="faq-chunk__index">
                {{ faqForm.chunkIds.includes(chunk.id) ? `[${citationIndex(chunk.id)}]` : '—' }}
              </span>
              <span class="faq-chunk__text">
                {{ chunk.sectionTitle || `知识块 #${chunk.chunkIndex}` }}：{{ chunk.content.slice(0, 80) }}
              </span>
              <button
                v-if="faqForm.chunkIds.includes(chunk.id)"
                type="button"
                class="btn btn-ghost btn-sm"
                @click.prevent.stop="insertCitation(chunk.id)"
              >
                插入 [{{ citationIndex(chunk.id) }}]
              </button>
            </label>
          </div>
          <p v-else class="ap-muted">请选择来源文档后加载已发布版本的知识块。</p>
        </div>
        <label class="field">
          <span>答案草稿 <em class="ap-required">*</em></span>
          <textarea
            v-model="faqForm.answer"
            class="textarea"
            rows="5"
            placeholder="答案须与已发布来源一致；使用 [1]、[2] 对应上方勾选的知识块。"
          ></textarea>
        </label>
        <p v-if="faqEditingId && faqEditStatus === 'published'" class="ap-muted">
          修改已发布 FAQ 的答案、问题或来源后，将自动转为待复核并停止直答。
        </p>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="faqOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="faqSaving" @click="saveFaq">{{ faqSaving ? '保存中…' : '保存' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.tab-num {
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

.faq-table {
  min-width: 52rem;
}

.faq-table strong {
  display: block;
  font-size: 0.74rem;
  line-height: 1.55;
}

.cell-sub {
  display: block;
  margin-top: 0.12rem;
  color: var(--muted);
}

.note-cell {
  max-width: 16rem;
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.6;
}

.faq-list {
  display: grid;
  gap: 0.65rem;
}

.faq-card {
  padding: 0.85rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffef9;
}

.faq-card header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.55rem;
}

.faq-card__chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  color: var(--muted);
}

.faq-card h3 {
  font-size: 0.85rem;
  line-height: 1.55;
}

.faq-card > p {
  margin-top: 0.35rem;
  color: var(--ink-soft);
  font-size: 0.73rem;
  line-height: 1.75;
}

.faq-card footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.65rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
}

.faq-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.2rem;
}

.faq-delete {
  color: var(--danger);
}

.faq-chunks {
  display: grid;
  gap: 0.35rem;
  max-height: 13rem;
  overflow: auto;
  padding: 0.4rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-soft);
}

.faq-chunk {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  padding: 0.35rem;
  color: var(--ink-soft);
  font-size: 0.7rem;
  line-height: 1.55;
  cursor: pointer;
}

.faq-chunk input {
  margin-top: 0.18rem;
}

.faq-chunk__index {
  flex: none;
  min-width: 1.8rem;
  color: var(--forest);
  font-family: var(--font-mono);
}

.faq-chunk__text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.faq-chunk .btn {
  flex: none;
}
</style>
