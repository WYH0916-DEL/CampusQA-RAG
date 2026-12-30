<script setup lang="ts">
import { useDocumentTopics } from '@/composables/useDocumentTopics'
import { campusTime } from '@/utils/campusTime'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_DOCUMENTS } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { DocKind, ParseStatus, PublishStatus } from '@/types/domain'
import { normalizeApiError } from '@/utils/errors'
import { notifyApiError } from '@/utils/feedback'
import {
  DOC_KIND_LABELS,
  DOC_KIND_OPTIONS,
  DOC_KIND_TONES,
  PARSE_LABELS,
  PARSE_TONES,
  PUBLISH_LABELS,
  PUBLISH_TONES,
  parseDocKind,
} from '@/utils/labels'
import { createUuid } from '@/utils/uuid'

type DepartmentState = 'idle' | 'loading' | 'ready' | 'error'
type ChipTone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'gold'

interface DepartmentOption {
  id: string
  name: string
}

interface DocumentListItem {
  id: string
  title: string
  deptId: string
  topicId: string
  status: ParseStatus | ''
  publishStatus: PublishStatus | ''
  issuer: string | null
  docKind: DocKind
  versionNo: number | null
  publishedVersionNo: number | null
  revision: number | null
  createdAt: string
  updatedAt: string
}

interface DocumentPage {
  items: DocumentListItem[]
  total: number
}

type UploadOutcomeKind = 'success' | 'duplicate' | 'failed'

interface UploadOutcome {
  index: number
  fileName: string
  kind: UploadOutcomeKind
  message: string
  targetId?: string
}

const DECIMAL_ID = /^[1-9][0-9]{0,18}$/
const MAX_BIGINT_TEXT = '9223372036854775807'
const PREVIEW_DEPARTMENTS: DepartmentOption[] = Array.from(
  new Set(PREVIEW_DOCUMENTS.map((item) => item.department.trim()).filter(Boolean)),
).map((name) => ({ id: name, name }))

function isPositiveId(value: string): boolean {
  return DECIMAL_ID.test(value) && (value.length < 19 || value <= MAX_BIGINT_TEXT)
}

function parseDepartments(payload: unknown): DepartmentOption[] {
  const options: DepartmentOption[] = []
  const seen = new Set<string>()
  for (const raw of extractItems<Record<string, unknown>>(payload)) {
    const id = typeof raw.id === 'string' ? raw.id.trim() : ''
    const name = typeof raw.name === 'string' ? raw.name.trim() : ''
    if (!isPositiveId(id) || !name || seen.has(id)) continue
    seen.add(id)
    options.push({ id, name })
  }
  return options
}

function textValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function nullableInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function parseStatusOf(value: unknown): ParseStatus | '' {
  return value === 'pending' || value === 'processing' || value === 'ready' || value === 'failed'
    ? value
    : ''
}

function publishStatusOf(value: unknown): PublishStatus | '' {
  return value === 'draft' || value === 'published' || value === 'disabled' || value === 'deleted'
    ? value
    : ''
}

function mapRealDocument(item: Record<string, unknown>): DocumentListItem {
  return {
    id: String(item.id ?? ''),
    title: textValue(item.title) || '未命名文档',
    deptId: String(item.deptId ?? ''),
    topicId: String(item.topicId ?? ''),
    status: parseStatusOf(item.status),
    publishStatus: publishStatusOf(item.publishStatus),
    issuer: typeof item.issuer === 'string' ? item.issuer : null,
    docKind: parseDocKind(item.docKind),
    versionNo: nullableInt(item.versionNo),
    publishedVersionNo: nullableInt(item.publishedVersionNo),
    revision: nullableInt(item.revision),
    createdAt: textValue(item.createdAt),
    updatedAt: textValue(item.updatedAt),
  }
}

function mapPreviewDocument(
  item: (typeof PREVIEW_DOCUMENTS)[number],
  index: number,
): DocumentListItem {
  const matchedVersion = /第\s*(\d+)\s*版/.exec(item.versionLabel)
  const versionNo = matchedVersion ? Number(matchedVersion[1]) : null
  return {
    id: item.id,
    title: item.title,
    deptId: item.department,
    topicId: item.topicId,
    status: item.parseStatus,
    publishStatus: item.publishStatus,
    issuer: item.issuer ?? null,
    docKind: parseDocKind(item.docKind),
    versionNo,
    publishedVersionNo: item.publishStatus === 'published' ? versionNo : null,
    revision: index + 1,
    createdAt: item.updatedAt,
    updatedAt: item.updatedAt,
  }
}

const auth = useAuthStore()
const router = useRouter()
const uploadInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const uploadOpen = ref(false)
const uploadDeptId = ref('')
const uploadTopicId = ref('')
const uploadDocKind = ref<DocKind>('policy')
const uploadIssuer = ref('')
const uploadFieldErrors = ref<Record<string, string>>({})
const uploadResults = ref<UploadOutcome[]>([])
const { topics, topicLabel, topicLoading, topicError, loadTopics } = useDocumentTopics(auth.isPreview)
const departments = ref<DepartmentOption[]>([])
const departmentState = ref<DepartmentState>('idle')
const departmentError = ref('')
let uploadAttempt: { signature: string; key: string } | undefined
const keyword = ref('')
const appliedKeyword = ref('')
const parseStatus = ref('')
const publishStatus = ref('')
const docKindFilter = ref<'' | DocKind>('')
const departmentId = ref('')
const page = ref(1)
const pageSize = 8

const departmentById = computed(
  () => new Map(departments.value.map((item) => [item.id, item.name])),
)

async function loadDepartments(): Promise<void> {
  if (auth.isPreview) {
    departments.value = PREVIEW_DEPARTMENTS
    departmentState.value = 'ready'
    departmentError.value = ''
    return
  }
  departmentState.value = 'loading'
  departmentError.value = ''
  try {
    const payload = await apiGet<unknown>('/kb/departments')
    const options = parseDepartments(payload)
    if (!options.length) throw new Error('部门为空或格式异常')
    departments.value = options
    departmentState.value = 'ready'
    if (departmentId.value && !options.some((item) => item.id === departmentId.value)) {
      departmentId.value = ''
    }
    if (uploadDeptId.value && !options.some((item) => item.id === uploadDeptId.value)) {
      uploadDeptId.value = ''
    }
  } catch {
    departments.value = []
    departmentState.value = 'error'
    departmentError.value = '加载部门失败，请重试。'
  }
}

onMounted(() => {
  void loadDepartments()
})

function departmentLabel(deptId: string): string {
  const name = departmentById.value.get(deptId)
  if (name) return name
  if (!deptId) return '—'
  if (departmentState.value === 'error') return '部门暂不可用'
  if (departmentState.value === 'loading' || departmentState.value === 'idle') {
    return '正在加载…'
  }
  return `部门 #${deptId}`
}

function parseLabel(status: ParseStatus | ''): string {
  return status ? PARSE_LABELS[status] : '状态未返回'
}

function parseTone(status: ParseStatus | ''): ChipTone {
  return status ? PARSE_TONES[status] : 'neutral'
}

function publishLabel(status: PublishStatus | ''): string {
  return status ? PUBLISH_LABELS[status] : '状态未返回'
}

function publishTone(status: PublishStatus | ''): ChipTone {
  return status ? PUBLISH_TONES[status] : 'neutral'
}

function candidateVersionLabel(document: DocumentListItem): string {
  return document.versionNo == null ? '候选版本待生成' : `候选版本 v${document.versionNo}`
}

const { state, data, reload } = useApiData<DocumentPage>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    const rows = PREVIEW_DOCUMENTS.filter(
      (document) =>
        (!query ||
          document.title.toLowerCase().includes(query) ||
          document.id.toLowerCase().includes(query)) &&
        (!parseStatus.value || document.parseStatus === parseStatus.value) &&
        (!publishStatus.value || document.publishStatus === publishStatus.value) &&
        (!departmentId.value || document.department === departmentId.value) &&
        (!docKindFilter.value || parseDocKind(document.docKind) === docKindFilter.value),
    ).map(mapPreviewDocument)
    const start = (page.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }
  const params = new URLSearchParams()
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  if (parseStatus.value) params.set('status', parseStatus.value)
  if (publishStatus.value) params.set('publishStatus', publishStatus.value)
  if (docKindFilter.value) params.set('docKind', docKindFilter.value)
  if (departmentId.value) params.set('deptId', departmentId.value)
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
  docKindFilter.value = ''
  departmentId.value = ''
  page.value = 1
  reload()
}

function goPage(next: number): void {
  if (next === page.value || next < 1 || next > totalPages.value) return
  page.value = next
  reload()
}

function chooseFiles(): void {
  if (uploading.value) return
  if (!uploadTarget()) return
  uploadInput.value?.click()
}

interface UploadMetaTarget {
  deptId: string
  topicId: string
  docKind: DocKind
  issuer: string | null
}

function uploadTarget(): UploadMetaTarget | null {
  const deptId = uploadDeptId.value.trim()
  const topicId = uploadTopicId.value.trim()
  if (
    !deptId ||
    departmentState.value !== 'ready' ||
    !departments.value.some((item) => item.id === deptId)
  ) {
    ElMessage.warning('请先选择有效的责任部门（需等待部门加载完成）')
    return null
  }
  if (!auth.isPreview && !isPositiveId(deptId)) {
    ElMessage.warning('责任部门 ID 必须为正整数')
    return null
  }
  if (!topicLabel(topicId)) {
    ElMessage.warning('请选择咨询主题')
    return null
  }
  const normalizedKind = parseDocKind(uploadDocKind.value)
  const trimmedIssuer = uploadIssuer.value.trim()
  if (trimmedIssuer.length > 200) {
    const message = '发文机构去空白后长度不能超过 200 字'
    uploadFieldErrors.value = { ...uploadFieldErrors.value, issuer: message }
    ElMessage.warning(message)
    return null
  }
  if (!DOC_KIND_OPTIONS.some((option) => option.value === uploadDocKind.value)) {
    ElMessage.warning('请选择有效的内容类型')
    return null
  }
  const nextErrors = { ...uploadFieldErrors.value }
  delete nextErrors.issuer
  delete nextErrors.docKind
  uploadFieldErrors.value = nextErrors
  return { deptId, topicId, docKind: normalizedKind, issuer: trimmedIssuer || null }
}

function uploadFailureLabel(code: string): string {
  const labels: Record<string, string> = {
    UNSUPPORTED_TYPE: '文件类型不支持（仅支持 PDF、DOCX、PPTX）',
    TOO_LARGE: '文件超过 50 MB',
    NO_TEXT: '文件无可用文本',
    ENCRYPTED_FILE: '文件已加密，无法读取',
    DUPLICATE_FILE: '文件内容已存在',
    STORAGE_ERROR: '文件保存失败，请稍后重试',
    UNKNOWN: '未返回失败原因',
  }
  return labels[code] ?? code
}

function displayNameFromFile(fileName: string): string {
  const name = fileName.trim()
  const stem = name.replace(/\.[^./\\]+$/, '').trim()
  return stem || name || '未命名文档'
}

function duplicateOutcomeMessage(title?: string | null): string {
  const label = title?.trim()
  return label
    ? `内容与已有文档《${label}》完全相同，已为你跳过重复上传`
    : '内容与已有文档完全相同，已为你跳过重复上传'
}

function knownDocumentTitle(id: string): string | undefined {
  return documents.value.find((item) => item.id === id)?.title
}

function buildUploadOutcomes(items: unknown[], files: File[]): UploadOutcome[] {
  if (!Array.isArray(items) || !items.length) return []
  const byIndex = new Map<number, Record<string, unknown>>()
  items.forEach((raw, position) => {
    if (!raw || typeof raw !== 'object') return
    const item = raw as Record<string, unknown>
    const indexValue = item.index
    const index =
      typeof indexValue === 'number' &&
      Number.isInteger(indexValue) &&
      indexValue >= 0 &&
      indexValue < files.length
        ? indexValue
        : position
    if (index < files.length && !byIndex.has(index)) byIndex.set(index, item)
  })
  if (!byIndex.size) return []
  return files.map((file, index) => {
    const fileName = file.name || `第 ${index + 1} 个文件`
    const item = byIndex.get(index)
    if (!item) {
      return {
        index,
        fileName,
        kind: 'failed',
        message: '上传失败：服务端未返回该文件处理结果',
      }
    }
    const documentId = typeof item.documentId === 'string' ? item.documentId : ''
    if (documentId) {
      const versionNo = nullableInt(item.versionNo)
      const pendingText = item.status === 'pending' ? '待解析' : ''
      const detail = [versionNo == null ? '' : `候选版本 v${versionNo}`, pendingText]
        .filter(Boolean)
        .join('，')
      return {
        index,
        fileName,
        kind: 'success',
        targetId: documentId,
        message: `上传成功：《${displayNameFromFile(fileName)}》${detail ? `（${detail}）` : ''}`,
      }
    }
    const code = typeof item.code === 'string' && item.code ? item.code : 'UNKNOWN'
    if (code === 'DUPLICATE_FILE') {
      const rawExistingId = item.existingId
      const existingId =
        typeof rawExistingId === 'string'
          ? rawExistingId.trim()
          : typeof rawExistingId === 'number'
            ? String(rawExistingId)
            : ''
      return {
        index,
        fileName,
        kind: 'duplicate',
        targetId: existingId || undefined,
        message: duplicateOutcomeMessage(
          existingId ? knownDocumentTitle(existingId) : undefined,
        ),
      }
    }
    return {
      index,
      fileName,
      kind: 'failed',
      message: `上传失败：${uploadFailureLabel(code)}`,
    }
  })
}

async function hydrateDuplicateOutcomes(outcomes: UploadOutcome[]): Promise<UploadOutcome[]> {
  const ids = Array.from(
    new Set(
      outcomes
        .filter((outcome) => outcome.kind === 'duplicate' && outcome.targetId)
        .map((outcome) => outcome.targetId as string),
    ),
  )
  const unresolved = ids.filter((id) => !knownDocumentTitle(id))
  if (!unresolved.length) return outcomes
  const titles = new Map<string, string>()
  await Promise.all(
    unresolved.map(async (id) => {
      try {
        const payload = await apiGet<unknown>(`/admin/documents/${encodeURIComponent(id)}`)
        const record =
          payload && typeof payload === 'object'
            ? (payload as Record<string, unknown>)
            : {}
        const nested =
          record.document && typeof record.document === 'object'
            ? (record.document as Record<string, unknown>)
            : record
        const title = typeof nested.title === 'string' ? nested.title.trim() : ''
        if (title) titles.set(id, title)
      } catch {
        // 标题查询失败时保留不暴露内部编号的中性文案，查看入口仍可用。
      }
    }),
  )
  if (!titles.size) return outcomes
  return outcomes.map((outcome) =>
    outcome.kind === 'duplicate' && outcome.targetId && titles.has(outcome.targetId)
      ? { ...outcome, message: duplicateOutcomeMessage(titles.get(outcome.targetId)) }
      : outcome,
  )
}

function outcomeChipLabel(outcome: UploadOutcome): string {
  if (outcome.kind === 'success') return '已受理'
  if (outcome.kind === 'duplicate') return '已跳过重复文件'
  return '未通过'
}

function outcomeChipTone(outcome: UploadOutcome): ChipTone {
  if (outcome.kind === 'success') return 'ok'
  if (outcome.kind === 'duplicate') return 'info'
  return 'danger'
}

function viewUploadOutcome(outcome: UploadOutcome): void {
  if (!outcome.targetId) return
  void router.push(`/admin/docs/${encodeURIComponent(outcome.targetId)}`)
}

function hasPerFileDetails(details: unknown[]): boolean {
  return details.some(
    (raw) =>
      raw && typeof raw === 'object' && typeof (raw as Record<string, unknown>).index === 'number',
  )
}

function reportUploadOutcomes(outcomes: UploadOutcome[]): void {
  for (const outcome of outcomes) {
    const message = `${outcome.fileName}：${outcome.message}`
    if (outcome.kind === 'success') ElMessage.success(message)
    else if (outcome.kind === 'duplicate') ElMessage.info(message)
    else ElMessage.warning(message)
  }
}

function uploadSignature(target: UploadMetaTarget, files: File[]): string {
  return JSON.stringify([
    target.deptId,
    target.topicId,
    target.docKind,
    target.issuer,
    ...files.map((file) => [file.name, file.size, file.lastModified, file.type]),
  ])
}

function uploadMayHaveStarted(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 0 || error.status >= 500 || error.code === 'IN_PROGRESS')
  )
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
  const target = uploadTarget()
  if (!target) return
  if (auth.isPreview) {
    const deptName =
      departments.value.find((item) => item.id === target.deptId)?.name ?? target.deptId
    ElMessage.success(
      `已校验 ${files.length} 个文件（${deptName}，${topicLabel(target.topicId)}）。预览模式不会上传或创建解析任务。`,
    )
    return
  }
  uploading.value = true
  uploadResults.value = []
  uploadFieldErrors.value = {}
  const signature = uploadSignature(target, files)
  if (uploadAttempt?.signature !== signature) {
    uploadAttempt = { signature, key: createUuid() }
  }
  const idempotencyKey = uploadAttempt.key
  try {
    const body = new FormData()
    body.append('deptId', target.deptId)
    body.append('topicId', target.topicId)
    body.append('docKind', target.docKind)
    if (target.issuer) body.append('issuer', target.issuer)
    for (const file of files) body.append('files', file)
    const payload = await apiPost<unknown>('/admin/documents/upload', body, {
      headers: { 'Idempotency-Key': idempotencyKey },
    })
    uploadAttempt = undefined
    let outcomes = buildUploadOutcomes(extractItems<unknown>(payload), files)
    if (!outcomes.length) throw new Error('上传接口未返回逐件结果')
    outcomes = await hydrateDuplicateOutcomes(outcomes)
    uploadResults.value = outcomes
    reportUploadOutcomes(outcomes)
    page.value = 1
    await reload()
  } catch (error) {
    if (
      error instanceof ApiError &&
      error.status === 422 &&
      Array.isArray(error.details) &&
      hasPerFileDetails(error.details)
    ) {
      const outcomes = await hydrateDuplicateOutcomes(buildUploadOutcomes(error.details, files))
      if (outcomes.length) {
        uploadAttempt = undefined
        uploadResults.value = outcomes
        reportUploadOutcomes(outcomes)
        return
      }
    }
    if (error instanceof ApiError && error.status === 422) {
      const fieldErrors: Record<string, string> = {}
      for (const issue of normalizeApiError(error, '上传文档').fieldIssues) {
        if (['docKind', 'issuer', 'deptId', 'topicId'].includes(issue.field) && issue.message) {
          fieldErrors[issue.field] = issue.message
        }
      }
      if (Object.keys(fieldErrors).length) uploadFieldErrors.value = fieldErrors
    }
    if (!uploadMayHaveStarted(error)) uploadAttempt = undefined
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
      description="审核通过并发布后，师生即可查阅文档。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="uploading || departmentState !== 'ready'"
          @click="uploadOpen = !uploadOpen"
        >
          <AppIcon name="upload" :size="15" />
          {{ uploading ? '上传中…' : uploadOpen ? '收起上传' : '上传文档' }}
        </button>
        <input
          ref="uploadInput"
          class="sr-only"
          type="file"
          multiple
          accept=".pdf,.docx,.pptx"
          @change="uploadFiles"
        />
      </template>
    </PageHeader>

    <section class="panel docs-panel">
      <div v-show="uploadOpen" class="docs-upload-panel" data-testid="upload-config">
        <label class="field docs-upload-dept">
          <span>责任部门</span>
          <select
            v-model="uploadDeptId"
            class="select"
            aria-label="上传责任部门"
            :disabled="departmentState !== 'ready' || uploading"
          >
            <option value="">
              {{
                departmentState === 'ready'
                  ? '请选择部门'
                  : departmentState === 'loading'
                    ? '部门加载中…'
                    : departmentState === 'error'
                      ? '部门加载失败'
                      : '部门未加载'
              }}
            </option>
            <option v-for="item in departments" :key="item.id" :value="item.id">
              {{ item.name }}
            </option>
          </select>
          <small
            v-if="uploadFieldErrors.deptId"
            class="field-error"
            role="alert"
            data-testid="upload-error-deptId"
          >{{ uploadFieldErrors.deptId }}</small>
        </label>
        <label class="field docs-upload-topic">
          <span>咨询主题</span>
          <select v-model="uploadTopicId" class="select" aria-label="上传主题" :disabled="topicLoading || !topics.length || uploading">
            <option disabled value="">{{ topicLoading ? '正在加载主题…' : '请选择上传主题' }}</option>
            <option v-if="uploadTopicId && !topicLabel(uploadTopicId)" disabled :value="uploadTopicId">当前主题不可用</option>
            <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
          <small v-if="topicError" role="alert" data-testid="topic-dict-status">
            {{ topicError }}
            <button type="button" class="btn btn-ghost btn-sm" data-testid="retry-topics" @click="loadTopics">重试</button>
          </small>
          <small v-if="uploadFieldErrors.topicId" class="field-error" role="alert" data-testid="upload-error-topicId">{{ uploadFieldErrors.topicId }}</small>
        </label>
        <label class="field docs-upload-kind">
          <span>内容类型</span>
          <select
            v-model="uploadDocKind"
            class="select"
            aria-label="上传内容类型"
            :disabled="uploading"
          >
            <option v-for="option in DOC_KIND_OPTIONS" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
          <small v-if="uploadDocKind === 'form'">空白表单仅供查阅，不用于回答问题。</small>
          <small
            v-if="uploadFieldErrors.docKind"
            class="field-error"
            role="alert"
            data-testid="upload-error-docKind"
          >{{ uploadFieldErrors.docKind }}</small>
        </label>
        <label class="field docs-upload-issuer">
          <span>发文机构（选填）</span>
          <input
            v-model="uploadIssuer"
            class="input"
            type="text"
            aria-label="上传发文机构"
            placeholder="联合发文用顿号分隔"
            :disabled="uploading"
          />
          <small
            v-if="uploadFieldErrors.issuer"
            class="field-error"
            role="alert"
            data-testid="upload-error-issuer"
          >{{ uploadFieldErrors.issuer }}</small>
        </label>
        <div class="docs-upload-actions">
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="uploading"
            @click="chooseFiles"
          >
            <AppIcon name="upload" :size="14" />
            {{ uploading ? '上传中…' : '选择文件并上传' }}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="uploading"
            @click="uploadOpen = false"
          >
            取消
          </button>
          <small>支持文本 PDF、DOCX、PPTX，每次最多 10 份，每份不超过 50 MB。</small>
        </div>
      </div>
      <div v-if="departmentState === 'error'" class="docs-dict-status" role="alert" data-testid="department-dict-status">
        {{ departmentError }}
        <button type="button" class="btn btn-ghost btn-sm" @click="loadDepartments">重新加载</button>
      </div>
      <div
        v-if="uploadResults.length"
        class="docs-upload-results"
        data-testid="upload-results"
        role="status"
      >
        <strong>上传结果</strong>
        <ul>
          <li
            v-for="outcome in uploadResults"
            :key="`${outcome.index}-${outcome.fileName}`"
            :class="`is-${outcome.kind}`"
            :data-testid="`upload-outcome-${outcome.index}`"
          >
            <StatusChip
              :label="outcomeChipLabel(outcome)"
              :tone="outcomeChipTone(outcome)"
            />
            <span>
              <strong>{{ outcome.fileName }}</strong>
              <small>{{ outcome.message }}</small>
            </span>
            <button
              v-if="outcome.targetId"
              type="button"
              class="btn btn-ghost btn-sm"
              data-testid="upload-outcome-view"
              @click="viewUploadOutcome(outcome)"
            >
              {{ outcome.kind === 'duplicate' ? '查看该文档' : '查看' }}
            </button>
          </li>
        </ul>
      </div>
      <div class="docs-toolbar">
        <form class="docs-toolbar__query" @submit.prevent="search">
          <AppIcon name="search" :size="16" />
          <input
            v-model="keyword"
            type="search"
            placeholder="搜索文档标题"
            aria-label="搜索文档"
          />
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
        <select v-model="docKindFilter" class="select" aria-label="内容类型" @change="search">
          <option value="">全部内容类型</option>
          <option v-for="option in DOC_KIND_OPTIONS" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
        <select
          v-model="departmentId"
          class="select"
          aria-label="责任部门"
          :disabled="departmentState !== 'ready'"
          @change="search"
        >
          <option value="">
            {{
              departmentState === 'ready'
                ? '全部部门'
                : departmentState === 'loading'
                  ? '部门加载中…'
                  : departmentState === 'error'
                    ? '部门加载失败'
                    : '全部部门'
            }}
          </option>
          <option v-for="item in departments" :key="item.id" :value="item.id">
            {{ item.name }}
          </option>
        </select>
        <button type="button" class="btn btn-ghost btn-sm" @click="reset">
          <AppIcon name="x" :size="14" />
          重置
        </button>
      </div>

      <div class="table-scroll">
        <ApiState
          :state="state"
          :api-ids="['API-033']"
          :hint="'文档工作台列表加载失败，请重试。'"
          :rows="7"
          @retry="reload"
        >
          <table v-if="documents.length" class="data-table docs-table">
            <thead>
              <tr>
                <th>文档</th>
                <th>责任部门</th>
                <th>解析状态</th>
                <th>发布状态</th>
                <th>版本</th>
                <th>更新时间</th>
                <th><span class="sr-only">操作</span></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="document in documents"
                :key="document.id"
                @click="router.push(`/admin/docs/${document.id}`)"
              >
                <td>
                  <div class="doc-title-cell">
                    <span class="doc-icon"><AppIcon name="file" :size="17" /></span>
                    <div>
                      <strong>{{ document.title }}</strong>
                      <span class="doc-kind-badges">
                        <StatusChip
                          :label="DOC_KIND_LABELS[document.docKind]"
                          :tone="DOC_KIND_TONES[document.docKind]"
                          :dot="false"
                        />
                        <small v-if="topicLabel(document.topicId)">{{ topicLabel(document.topicId) }}</small>
                        <small v-if="document.issuer" class="doc-issuer">落款：{{ document.issuer }}</small>
                      </span>
                    </div>
                  </div>
                </td>
                <td class="doc-department">{{ departmentLabel(document.deptId) }}</td>
                <td class="doc-parse">
                  <StatusChip
                    :label="parseLabel(document.status)"
                    :tone="parseTone(document.status)"
                  />
                </td>
                <td class="doc-publish">
                  <StatusChip
                    :label="publishLabel(document.publishStatus)"
                    :tone="publishTone(document.publishStatus)"
                  />
                </td>
                <td class="doc-version">
                  <span v-if="document.versionNo != null && document.versionNo === document.publishedVersionNo">v{{ document.versionNo }}</span>
                  <template v-else>
                    <span>{{ candidateVersionLabel(document) }}</span>
                    <small v-if="document.publishedVersionNo != null" class="cell-sub">线上版本 v{{ document.publishedVersionNo }}</small>
                  </template>
                </td>
                <td class="cell-muted">
                  {{ campusTime(document.updatedAt) }}
                </td>
                <td>
                  <RouterLink
                    :to="`/admin/docs/${document.id}`"
                    class="row-link"
                    :aria-label="`查看${document.title}`"
                    @click.stop
                  >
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
            <button type="button" class="btn btn-primary btn-sm" @click="uploadOpen = true">
              <AppIcon name="upload" :size="15" />
              上传文档
            </button>
          </div>
        </ApiState>
      </div>

      <div
        v-if="!state.loading && !state.error && !state.notImplemented && documents.length"
        class="table-foot"
      >
        <span>共 {{ total }} 份文档</span>
        <div class="table-pager">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="page === 1"
            @click="goPage(page - 1)"
          >
            <AppIcon name="chevron-left" :size="14" /> 上一页
          </button>
          <span>第 {{ page }} / {{ totalPages }} 页</span>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="page === totalPages"
            @click="goPage(page + 1)"
          >
            下一页 <AppIcon name="chevron-right" :size="14" />
          </button>
        </div>
      </div>
    </section>

  </div>
</template>

<style scoped>
.docs-panel {
  overflow: hidden;
}

.docs-upload-panel {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 0.8rem;
  padding: 0.9rem 1rem 0.4rem;
  border-bottom: 1px solid var(--line);
  background: #fbf7ef;
}

.docs-upload-dept {
  min-width: min(14rem, 100%);
}

.docs-upload-panel .field {
  max-width: 100%;
}

.doc-version {
  white-space: nowrap;
}

.docs-upload-topic {
  flex: 1 1 18rem;
}

.docs-upload-kind {
  min-width: 12rem;
}

.docs-upload-issuer {
  flex: 1 1 20rem;
}

.docs-upload-panel .field .field-error {
  color: var(--danger);
  font-weight: 600;
}

.doc-kind-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.3rem;
}

.doc-issuer {
  color: var(--muted);
  font-size: 0.7rem;
}

.docs-upload-panel .field small {
  color: var(--muted);
  font-size: 0.63rem;
  line-height: 1.5;
}

.docs-dict-status {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  padding: 0.35rem 1rem;
  color: var(--muted);
  font-size: 0.66rem;
  border-bottom: 1px solid var(--line);
  background: #fffdf8;
}

.docs-upload-results {
  padding: 0.65rem 1rem;
  border-bottom: 1px solid var(--line);
  background: #fffdf8;
}

.docs-upload-results > strong {
  display: block;
  margin-bottom: 0.35rem;
  color: var(--ink);
  font-size: 0.72rem;
}

.docs-upload-results ul {
  display: grid;
  gap: 0.35rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.docs-upload-results li {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  font-size: 0.69rem;
}

.docs-upload-results li small {
  display: block;
  margin-top: 0.1rem;
  color: var(--muted);
  font-size: 0.64rem;
}

.docs-upload-results li > span {
  flex: 1;
  min-width: 0;
}

.docs-upload-results li > button {
  flex: 0 0 auto;
}

.docs-upload-results li.is-duplicate {
  color: var(--ink);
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
  font-size: 0.875rem;
  font-weight: 600;
  line-height: 1.5;
}

.doc-title-cell small,
.cell-sub {
  display: block;
  margin-top: 0.12rem;
  color: var(--muted);
  font-size: 0.75rem;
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

@media (max-width: 900px) {
  .docs-upload-panel .field {
    flex: 1 1 100%;
    min-width: 0;
  }

  .docs-upload-panel .docs-upload-actions {
    flex-wrap: wrap;
  }

  .docs-upload-actions small {
    flex-basis: 100%;
    color: var(--muted);
  }

  .table-foot {
    align-items: flex-start;
    flex-direction: column;
  }
}

@media (max-width: 760px) {
  .docs-table,
  .docs-table tbody {
    display: block;
    min-width: 0;
  }

  .docs-table thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }

  .docs-table tbody tr {
    display: grid;
    grid-template-columns: auto 1fr auto;
    align-items: center;
    gap: 0.65rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
    overflow-wrap: anywhere;
  }

  #app .docs-table td {
    padding: 0;
    border: 0;
  }

  .doc-title-cell {
    min-width: 0;
  }

  .docs-table td:first-child,
  .doc-department {
    grid-column: 1 / -1;
  }

  .doc-department,
  .doc-parse,
  .doc-publish {
    font-size: 0.75rem;
  }

  .doc-version,
  .cell-muted {
    grid-column: 1 / 3;
    white-space: normal;
  }

  .doc-version {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0.4rem;
  }

  .row-link {
    min-height: 2.5rem;
    font-size: 0.85rem;
  }
}
</style>
