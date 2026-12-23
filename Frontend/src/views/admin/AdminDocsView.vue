<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiGet, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { DEPARTMENTS, PREVIEW_DOCUMENTS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { KbDocument } from '@/types/domain'
import { notifyApiError } from '@/utils/feedback'
import { PARSE_LABELS, PARSE_TONES, PUBLISH_LABELS, PUBLISH_TONES } from '@/utils/labels'

interface DocumentPage {
  items: KbDocument[]
  total: number
}

function mapRealDocument(item: Record<string, unknown>, index: number): KbDocument {
  const deptIndex = Number(item.deptId)
  const status = String(item.status ?? 'pending')
  return {
    id: String(item.id ?? `document-${index + 1}`),
    title: String(item.title ?? '未命名文档'),
    department: DEPARTMENTS[deptIndex - 1] ?? `部门 ${String(item.deptId ?? '—')}`,
    topicId: String(item.topicId ?? ''),
    versionLabel: item.versionNo == null ? '待生成候选稿' : `第 ${String(item.versionNo)} 版候选稿`,
    issuedOn: String(item.issuedOn ?? ''),
    updatedAt: String(item.updatedAt ?? ''),
    pages: 0,
    chunkCount: Number(item.chunkCount ?? 0),
    summary: '',
    source: String(item.sourceUrl ?? ''),
    owner: DEPARTMENTS[deptIndex - 1] ?? '',
    parseStatus: status as KbDocument['parseStatus'],
    publishStatus: String(item.publishStatus ?? 'draft') as KbDocument['publishStatus'],
    chapters: [],
    parseMessage: typeof item.errorMsg === 'string' ? item.errorMsg : undefined,
    processingProgress: status === 'processing' ? 50 : status === 'ready' ? 100 : 0,
    fileType: typeof item.fileType === 'string' ? item.fileType.toUpperCase() : undefined,
  }
}

const auth = useAuthStore()
const router = useRouter()
const uploadInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const keyword = ref('')
const appliedKeyword = ref('')
const parseStatus = ref('')
const publishStatus = ref('')
const department = ref('')
const page = ref(1)
const pageSize = 8

const { state, data, reload } = useApiData<DocumentPage>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    const rows = PREVIEW_DOCUMENTS.filter(
      (document) =>
        (!query || document.title.toLowerCase().includes(query) || document.id.toLowerCase().includes(query)) &&
        (!parseStatus.value || document.parseStatus === parseStatus.value) &&
        (!publishStatus.value || document.publishStatus === publishStatus.value) &&
        (!department.value || document.department === department.value),
    )
    const start = (page.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }
  const params = new URLSearchParams()
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  if (parseStatus.value) params.set('status', parseStatus.value)
  if (publishStatus.value) params.set('publishStatus', publishStatus.value)
  if (department.value) {
    const deptId = DEPARTMENTS.indexOf(department.value) + 1
    if (deptId > 0) params.set('deptId', String(deptId))
  }
  params.set('page', String(page.value))
  params.set('pageSize', String(pageSize))
  const payload = await apiGet<unknown>(`/admin/documents?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(mapRealDocument)
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  return { items, total: typeof record.total === 'number' ? record.total : items.length }
})

const documents = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const readyCount = computed(() => documents.value.filter((item) => item.parseStatus === 'ready').length)
const processingCount = computed(() => documents.value.filter((item) => ['pending', 'processing'].includes(item.parseStatus)).length)
const publishedCount = computed(() => documents.value.filter((item) => item.publishStatus === 'published').length)

function search(): void {
  appliedKeyword.value = keyword.value.trim()
  page.value = 1
  reload()
}

function reset(): void {
  keyword.value = ''
  appliedKeyword.value = ''
  parseStatus.value = ''
  publishStatus.value = ''
  department.value = ''
  page.value = 1
  reload()
}

function goPage(next: number): void {
  if (next === page.value || next < 1 || next > totalPages.value) return
  page.value = next
  reload()
}

function chooseFiles(): void {
  uploadInput.value?.click()
}

async function uploadFiles(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!files.length) return
  if (files.length > 10) {
    ElMessage.warning('一次最多上传 10 份文档')
    return
  }
  const tooLarge = files.find((file) => file.size > 50 * 1024 * 1024)
  if (tooLarge) {
    ElMessage.warning(`${tooLarge.name} 超过 50 MB，请压缩或拆分后再上传`)
    return
  }
  if (auth.isPreview) {
    ElMessage.success(`已校验 ${files.length} 个文件。预览模式不会上传或创建解析任务。`)
    return
  }
  uploading.value = true
  try {
    const body = new FormData()
    for (const file of files) body.append('files', file)
    await apiPost('/admin/documents/upload', body)
    ElMessage.success('文件已提交，系统将逐件校验并生成候选稿')
    page.value = 1
    await reload()
  } catch (error) {
    notifyApiError(error, '上传文档')
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <div class="admin-docs">
    <PageHeader
      eyebrow="Document operations"
      title="文档工作台"
      description="上传、解析并审核校园公开文档。只有完成解析、索引与人工校验的版本才能发布，发布前不会进入用户检索。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="uploading" @click="chooseFiles">
          <AppIcon name="upload" :size="15" />
          {{ uploading ? '上传中…' : '上传文档' }}
        </button>
        <input
          ref="uploadInput"
          class="sr-only"
          type="file"
          multiple
          accept=".pdf,.docx,.md,.markdown,.txt"
          @change="uploadFiles"
        />
      </template>
    </PageHeader>

    <div class="admin-docs__summary">
      <div class="summary-card panel">
        <span class="summary-card__icon"><AppIcon name="file" :size="19" /></span>
        <div><small>当前结果</small><strong>{{ total }}</strong><span>份文档</span></div>
      </div>
      <div class="summary-card panel">
        <span class="summary-card__icon summary-card__icon--gold"><AppIcon name="layers" :size="19" /></span>
        <div><small>解析就绪</small><strong>{{ readyCount }}</strong><span>本页</span></div>
      </div>
      <div class="summary-card panel">
        <span class="summary-card__icon summary-card__icon--blue"><AppIcon name="clock" :size="19" /></span>
        <div><small>解析中 / 待处理</small><strong>{{ processingCount }}</strong><span>本页</span></div>
      </div>
      <div class="summary-card panel">
        <span class="summary-card__icon summary-card__icon--sage"><AppIcon name="check-circle" :size="19" /></span>
        <div><small>已发布</small><strong>{{ publishedCount }}</strong><span>本页</span></div>
      </div>
    </div>

    <section class="panel docs-panel">
      <div class="docs-toolbar">
        <form class="docs-toolbar__query" @submit.prevent="search">
          <AppIcon name="search" :size="16" />
          <input v-model="keyword" type="search" placeholder="搜索文档标题或编号" aria-label="搜索文档" />
        </form>
        <select v-model="parseStatus" class="select" aria-label="解析状态" @change="search">
          <option value="">全部解析状态</option>
          <option value="pending">等待解析</option>
          <option value="processing">解析中</option>
          <option value="ready">解析就绪</option>
          <option value="failed">解析失败</option>
        </select>
        <select v-model="publishStatus" class="select" aria-label="发布状态" @change="search">
          <option value="">全部发布状态</option>
          <option value="draft">草稿</option>
          <option value="published">已发布</option>
          <option value="disabled">已停用</option>
          <option value="deleted">已删除</option>
        </select>
        <select v-model="department" class="select" aria-label="责任部门" @change="search">
          <option value="">全部部门</option>
          <option v-for="item in DEPARTMENTS" :key="item" :value="item">{{ item }}</option>
        </select>
        <button type="button" class="btn btn-ghost btn-sm" @click="reset">
          <AppIcon name="x" :size="14" />
          重置
        </button>
      </div>

      <div class="table-scroll">
        <ApiState :state="state" :api-ids="['API-033']" :hint="'文档工作台列表接口尚未接入。'" :rows="7" @retry="reload">
          <table v-if="documents.length" class="data-table docs-table">
            <thead>
              <tr>
                <th>文档</th>
                <th>责任部门</th>
                <th>解析状态</th>
                <th>发布状态</th>
                <th>版本信息</th>
                <th>更新时间</th>
                <th><span class="sr-only">操作</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="document in documents" :key="document.id" @click="router.push(`/admin/docs/${document.id}`)">
                <td>
                  <div class="doc-title-cell">
                    <span class="doc-icon"><AppIcon name="file" :size="17" /></span>
                    <div>
                      <strong>{{ document.title }}</strong>
                      <small>{{ topicName(document.topicId) }} · {{ document.pages }} 页 · {{ document.chunkCount }} 段</small>
                    </div>
                  </div>
                </td>
                <td>{{ document.department }}</td>
                <td>
                  <StatusChip :label="PARSE_LABELS[document.parseStatus] || document.parseStatus" :tone="PARSE_TONES[document.parseStatus] || 'neutral'" />
                  <div v-if="document.processingProgress != null" class="progress-track" :title="`解析进度 ${document.processingProgress}%`">
                    <span :style="{ width: `${document.processingProgress}%` }"></span>
                  </div>
                </td>
                <td><StatusChip :label="PUBLISH_LABELS[document.publishStatus] || document.publishStatus" :tone="PUBLISH_TONES[document.publishStatus] || 'neutral'" /></td>
                <td>
                  <span class="cell-strong">{{ document.versionLabel || '待确认' }}</span>
                  <small class="cell-sub">{{ document.issuedOn || '发布日期待确认' }}</small>
                </td>
                <td class="cell-muted">{{ document.updatedAt }}</td>
                <td>
                  <RouterLink :to="`/admin/docs/${document.id}`" class="row-link" @click.stop>
                    查看
                    <AppIcon name="chevron-right" :size="14" />
                  </RouterLink>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-block docs-empty">
            <AppIcon name="file" :size="32" class="empty-block__icon" />
            <h3>没有符合条件的文档</h3>
            <p>调整筛选条件，或上传新的校园公开文档。</p>
            <button type="button" class="btn btn-primary btn-sm" @click="chooseFiles">
              <AppIcon name="upload" :size="15" />
              上传文档
            </button>
          </div>
        </ApiState>
      </div>

      <div v-if="!state.loading && !state.error && !state.notImplemented && documents.length" class="table-foot">
        <span>共 {{ total }} 份文档 · 仅显示符合筛选条件的记录</span>
        <div class="table-pager">
          <button type="button" class="btn btn-ghost btn-sm" :disabled="page === 1" @click="goPage(page - 1)">
            <AppIcon name="chevron-left" :size="14" /> 上一页
          </button>
          <span>第 {{ page }} / {{ totalPages }} 页</span>
          <button type="button" class="btn btn-ghost btn-sm" :disabled="page === totalPages" @click="goPage(page + 1)">
            下一页 <AppIcon name="chevron-right" :size="14" />
          </button>
        </div>
      </div>
    </section>

    <p class="admin-docs__note">
      <AppIcon name="info" :size="15" />
      上传约束：单次 1–10 份、单份不超过 50 MB，支持 PDF、DOCX、Markdown 与纯文本。单件校验失败不影响同一批次其他文件，处理结果以服务端逐件回执为准。
    </p>
  </div>
</template>

<style scoped>
.admin-docs__summary {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 0.8rem;
  margin-bottom: 1rem;
}

.summary-card {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  padding: 0.85rem 1rem;
}

.summary-card__icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 2.4rem;
  height: 2.4rem;
  border-radius: 11px;
  color: #fbf4e5;
  background: var(--forest);
}

.summary-card__icon--gold {
  background: #b08a4a;
}

.summary-card__icon--blue {
  background: #466e7e;
}

.summary-card__icon--sage {
  color: var(--forest);
  background: var(--forest-soft);
}

.summary-card div {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  column-gap: 0.32rem;
}

.summary-card small {
  flex-basis: 100%;
  color: var(--muted);
  font-size: 0.66rem;
}

.summary-card strong {
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 1.45rem;
  line-height: 1.25;
}

.summary-card div span {
  color: var(--muted);
  font-size: 0.66rem;
}

.docs-panel {
  overflow: hidden;
}

.docs-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.55rem;
  padding: 0.9rem 1rem;
  border-bottom: 1px solid var(--line);
  background: #fbf7ef;
}

.docs-toolbar__query {
  display: flex;
  flex: 1 1 15rem;
  align-items: center;
  gap: 0.4rem;
  height: 2.15rem;
  padding: 0 0.65rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--muted);
  background: #fffdf8;
}

.docs-toolbar__query:focus-within {
  border-color: #7ba48b;
  box-shadow: 0 0 0 3px rgb(23 79 62 / 8%);
}

.docs-toolbar__query input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: 0;
  color: var(--ink);
  background: transparent;
  font-size: 0.76rem;
}

.docs-toolbar .select {
  width: auto;
  min-width: 7.1rem;
  height: 2.15rem;
  font-size: 0.72rem;
}

.table-scroll {
  overflow-x: auto;
}

.docs-table {
  min-width: 880px;
}

.docs-table tbody tr {
  cursor: pointer;
}

.doc-title-cell {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  min-width: 16rem;
}

.doc-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 2rem;
  height: 2rem;
  border-radius: 8px;
  color: var(--forest);
  background: var(--surface-sage);
}

.doc-title-cell strong,
.cell-strong {
  display: block;
  color: var(--ink);
  font-size: 0.76rem;
  font-weight: 600;
  line-height: 1.5;
}

.doc-title-cell small,
.cell-sub {
  display: block;
  margin-top: 0.12rem;
  color: var(--muted);
  font-size: 0.64rem;
}

.cell-muted {
  color: var(--muted);
  white-space: nowrap;
}

.progress-track {
  width: 4.3rem;
  height: 0.22rem;
  margin-top: 0.3rem;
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

.row-link {
  display: inline-flex;
  align-items: center;
  gap: 0.1rem;
  color: var(--forest);
  font-size: 0.7rem;
  font-weight: 600;
  white-space: nowrap;
}

.docs-empty {
  padding: 3rem 1rem;
}

.docs-empty h3 {
  margin: 0.2rem 0;
}

.docs-empty p {
  color: var(--muted);
  font-size: 0.76rem;
}

.docs-empty .btn {
  margin-top: 0.5rem;
}

.table-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  padding: 0.7rem 1rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 0.67rem;
}

.table-pager {
  display: flex;
  align-items: center;
  gap: 0.45rem;
}

.admin-docs__note {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin-top: 0.8rem;
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.65;
}

.admin-docs__note :deep(svg) {
  flex: none;
  margin-top: 0.18rem;
}

@media (max-width: 900px) {
  .admin-docs__summary {
    grid-template-columns: repeat(2, 1fr);
  }

  .table-foot {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
