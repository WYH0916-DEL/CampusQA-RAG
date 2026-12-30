<script setup lang="ts">
import { useDocumentTopics } from '@/composables/useDocumentTopics'
import { campusTime } from '@/utils/campusTime'
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElDialog, ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { collectPages } from '@/api/collectPages'
import { ApiError, apiDelete, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import ChunkAddDialog from '@/components/admin/chunks/ChunkAddDialog.vue'
import ChunkMergeDialog from '@/components/admin/chunks/ChunkMergeDialog.vue'
import ChunkSplitDialog from '@/components/admin/chunks/ChunkSplitDialog.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { useChunkOps } from '@/composables/useChunkOps'
import { PREVIEW_DOCUMENTS, findDocument } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { DocKind, KbDocument, ParseStatus, PublishStatus } from '@/types/domain'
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

interface AdminPolicy {
  validFrom: string | null
  validTo: string | null
  audiences: string[]
  grades: number[]
  campuses: string[]
  supersedesId: string | null
}

interface AdminDocumentDetail {
  id: string
  title: string
  deptId: string
  topicId: string
  status: ParseStatus | ''
  publishStatus: PublishStatus | ''
  versionNo: number | null
  publishedVersionNo: number | null
  revision: number | null
  createdAt: string
  updatedAt: string
  uploadedBy: string
  fileName: string
  fileType: string
  fileSize: number | null
  progress: number | null
  step: string
  errorCode: string | null
  errorMsg: string | null
  policy: AdminPolicy
  policyNo: string | null
  sourceUrl: string | null
  issuedOn: string | null
  issuer: string | null
  docKind: DocKind
  chunkCount: number | null
  pageGate?: string | null
  pageReport?: { noTextPages?: number[] } | null
}

interface AdminChunk {
  id: string
  chunkIndex: number
  section: string
  sectionTitle: string | null
  content: string
  revision: number
  charCount: number
  enabled: boolean
  versionNo: number
  charStart: number
  charEnd: number
  pageStart: number | null
  pageEnd: number | null
}

interface VersionRow {
  id: string
  versionNo: number
  changeType: string
  label: string
  status: string
  stage: string
  progress: number | null
  chunkCount: number | null
  fileName: string
  fileType: string
  fileSize: number | null
  publishedAt: string | null
  createdAt: string
  note: string
}

interface DiffChunkItem {
  id: string
  chunkIndex: number | null
  sectionTitle: string | null
  pageStart: number | null
  pageEnd: number | null
  charStart: number | null
  charEnd: number | null
  content: string
  revision: number | null
}

interface DiffChangedItem {
  chunkIndex: number | null
  from: DiffChunkItem | null
  to: DiffChunkItem | null
  changedFields: string[]
}

interface VersionDiff {
  documentId: string
  fromVersionNo: number | null
  toVersionNo: number | null
  added: DiffChunkItem[]
  removed: DiffChunkItem[]
  changed: DiffChangedItem[]
  policyDiff: Record<string, { from: unknown; to: unknown }>
  relatedFaqCount: number | null
  faqComparisonAvailable: boolean
  faqUnavailableReason: string
}

const DECIMAL_ID = /^[1-9][0-9]{0,18}$/
const MAX_BIGINT_TEXT = '9223372036854775807'
const AUDIENCE_OPTIONS = [
  { value: 'undergraduate', label: '本科生' },
  { value: 'graduate', label: '研究生' },
  { value: 'staff', label: '教职工' },
] as const
const PREVIEW_DEPARTMENTS: DepartmentOption[] = Array.from(
  new Set(PREVIEW_DOCUMENTS.map((item) => item.department.trim()).filter(Boolean)),
).map((name) => ({ id: name, name }))

function isPositiveId(value: string): boolean {
  return DECIMAL_ID.test(value) && (value.length < 19 || value <= MAX_BIGINT_TEXT)
}

function textValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function nullableInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function parseStatusOf(value: unknown): ParseStatus | '' {
  return value === 'pending' || value === 'processing' || value === 'ready' || value === 'failed' ? value : ''
}

function publishStatusOf(value: unknown): PublishStatus | '' {
  return value === 'draft' || value === 'published' || value === 'disabled' || value === 'deleted' ? value : ''
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function integerArray(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isInteger(item))
    : []
}

function mapPolicy(raw: unknown): AdminPolicy {
  const record = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {}
  return {
    validFrom: typeof record.validFrom === 'string' && record.validFrom ? record.validFrom : null,
    validTo: typeof record.validTo === 'string' && record.validTo ? record.validTo : null,
    audiences: stringArray(record.audiences),
    grades: integerArray(record.grades),
    campuses: stringArray(record.campuses),
    supersedesId:
      typeof record.supersedesId === 'string' && record.supersedesId ? record.supersedesId : null,
  }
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

function mapPageReport(raw: unknown): { noTextPages?: number[] } | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const report = raw as Record<string, unknown>
  return { noTextPages: integerArray(report.noTextPages) }
}

function mapRealDocument(record: Record<string, unknown>): AdminDocumentDetail {
  return {
    id: String(record.id ?? ''),
    title: textValue(record.title),
    deptId: String(record.deptId ?? ''),
    topicId: String(record.topicId ?? ''),
    status: parseStatusOf(record.status),
    publishStatus: publishStatusOf(record.publishStatus),
    versionNo: nullableInt(record.versionNo),
    publishedVersionNo: nullableInt(record.publishedVersionNo),
    revision: nullableInt(record.revision),
    createdAt: textValue(record.createdAt),
    updatedAt: textValue(record.updatedAt),
    uploadedBy: String(record.uploadedBy ?? ''),
    fileName: textValue(record.fileName),
    fileType: textValue(record.fileType).toUpperCase(),
    fileSize: nullableInt(record.fileSize),
    progress: nullableInt(record.progress),
    step: textValue(record.step),
    errorCode: typeof record.errorCode === 'string' ? record.errorCode : null,
    errorMsg: typeof record.errorMsg === 'string' ? record.errorMsg : null,
    policy: mapPolicy(record.policy),
    policyNo: typeof record.policyNo === 'string' ? record.policyNo : null,
    sourceUrl: typeof record.sourceUrl === 'string' ? record.sourceUrl : null,
    issuedOn: typeof record.issuedOn === 'string' ? record.issuedOn : null,
    issuer: typeof record.issuer === 'string' ? record.issuer : null,
    docKind: parseDocKind(record.docKind),
    chunkCount: nullableInt(record.chunkCount),
    pageGate: typeof record.pageGate === 'string' ? record.pageGate : null,
    pageReport: mapPageReport(record.pageReport),
  }
}

function mapPreviewDocument(record: KbDocument): AdminDocumentDetail {
  const matchedVersion = /第\s*(\d+)\s*版/.exec(record.versionLabel)
  const versionNo = matchedVersion ? Number(matchedVersion[1]) : null
  return {
    id: record.id,
    title: record.title,
    deptId: record.department,
    topicId: record.topicId,
    status: record.parseStatus,
    publishStatus: record.publishStatus,
    versionNo,
    publishedVersionNo: record.publishStatus === 'published' ? versionNo : null,
    revision: 1,
    createdAt: record.updatedAt,
    updatedAt: record.updatedAt,
    uploadedBy: '',
    fileName: '',
    fileType: record.fileType ?? '',
    fileSize: null,
    progress: record.processingProgress ?? null,
    step: record.parseStatus,
    errorCode: null,
    errorMsg: record.parseMessage ?? null,
    policy: {
      validFrom: record.validFrom ?? null,
      validTo: record.validTo ?? null,
      audiences: [],
      grades: [],
      campuses: [],
      supersedesId: null,
    },
    policyNo: null,
    sourceUrl: record.source || null,
    issuedOn: record.issuedOn || null,
    issuer: record.issuer ?? null,
    docKind: parseDocKind(record.docKind),
    chunkCount: record.chunkCount,
    pageGate: null,
    pageReport: null,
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
const editingChunkRevision = ref(0)
const chunkEditContent = ref('')
const chunkEditReason = ref('')
const chunkOps = useChunkOps()
const selectedChunkMap = ref<Record<string, AdminChunk>>({})
const addChunkOpen = ref(false)
const addChunkLoadingSource = ref(false)
const addChunkSourceError = ref('')
const addChunkSourceText = ref('')
const addChunkSubmitting = ref(false)
const addChunkError = ref('')
let addChunkExpectedRevision: number | null = null
const mergeDialogOpen = ref(false)
const mergeSubmitting = ref(false)
const mergeError = ref('')
let mergeExpectedRevision: number | null = null
const splitDialogOpen = ref(false)
const splitTarget = ref<AdminChunk | null>(null)
const splitSubmitting = ref(false)
const splitError = ref('')
let splitExpectedRevision: number | null = null
let documentRouteGeneration = 0
const { topics, topicLabel, topicLoading, topicError, loadTopics } = useDocumentTopics(auth.isPreview)
const departments = ref<DepartmentOption[]>([])
const departmentState = ref<DepartmentState>('idle')
const departmentError = ref('')
const rollingBackNo = ref<number | null>(null)
const rollbackDialogOpen = ref(false)
const rollbackTargetVersion = ref<VersionRow | null>(null)
const rollbackReason = ref('')
const rollbackError = ref('')
const rollbackDiff = ref<VersionDiff | null>(null)
const rollbackDiffLoading = ref(false)
const rollbackDiffError = ref('')
const rollbackDiffKey = ref('')
const rollbackDiffNotice = ref('')
let rollbackDiffSequence = 0
const diffFromNo = ref('')
const diffToNo = ref('')
const diffData = ref<VersionDiff | null>(null)
const diffLoading = ref(false)
const diffError = ref('')
const expandedDiffs = ref<Set<string>>(new Set())
let pendingRollback: { signature: string; key: string } | undefined

const POLICY_FIELD_LABELS: Record<string, string> = {
  title: '标题',
  deptId: '责任部门',
  topicId: '咨询主题',
  policyNo: '政策文号',
  sourceUrl: '原文来源',
  issuedOn: '发布日期',
  validFrom: '生效开始日',
  validTo: '生效结束日',
  audiences: '适用对象',
  grades: '适用年级',
  campuses: '适用校区',
  supersedesId: '替代版本 ID',
  issuer: '发文机构',
  docKind: '内容类型',
}

const CHANGE_TYPE_LABELS: Record<string, string> = {
  upload: '上传原件',
  alternative: '替代原件',
  reprocess: '重新处理',
  rollback: '回滚恢复',
}

const CHUNK_DIFF_FIELD_LABELS: Record<string, string> = {
  content: '正文',
  sectionTitle: '章节标题',
  pageStart: '起始页',
  pageEnd: '结束页',
  charStart: '起始字符偏移',
  charEnd: '结束字符偏移',
}

const DIFF_COLLAPSED_LIMIT = 120
const DIFF_EXPANDED_LIMIT = 400

const departmentById = computed(() => new Map(departments.value.map((item) => [item.id, item.name])))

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

function candidateVersionLabel(document: AdminDocumentDetail): string {
  return document.versionNo == null ? '候选版本待生成' : `候选版本 v${document.versionNo}`
}

function publishedVersionLabel(document: AdminDocumentDetail): string {
  return document.publishedVersionNo == null
    ? '线上：未发布'
    : `线上版本 v${document.publishedVersionNo}`
}

function versionSummary(doc: AdminDocumentDetail) {
  if (doc.versionNo == null) return candidateVersionLabel(doc)
  if (doc.versionNo === doc.publishedVersionNo) {
    return doc.publishStatus === 'published' ? publishedVersionLabel(doc) : `第 ${doc.versionNo} 版`
  }
  if (!doc.publishedVersionNo || doc.publishStatus !== 'published') return candidateVersionLabel(doc)
  return `${candidateVersionLabel(doc)} · ${publishedVersionLabel(doc)}`
}

function isRecordValue(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function versionParseLabel(status: string): string {
  const parsed = parseStatusOf(status)
  return parsed ? parseLabel(parsed) : status || '状态未返回'
}

function versionParseTone(status: string): ChipTone {
  const parsed = parseStatusOf(status)
  return parsed ? parseTone(parsed) : 'neutral'
}

function previewPublishLabel(status: string): string {
  return PUBLISH_LABELS[status as PublishStatus] ?? status
}

function previewPublishTone(status: string): ChipTone {
  return PUBLISH_TONES[status as PublishStatus] ?? 'neutral'
}

function mapRealVersion(item: Record<string, unknown>, index: number): VersionRow {
  const versionNo = nullableInt(item.versionNo) ?? index + 1
  const changeType = textValue(item.changeType)
  return {
    id: String(item.id ?? ''),
    versionNo,
    changeType,
    label: CHANGE_TYPE_LABELS[changeType] ?? (changeType || `第 ${versionNo} 版`),
    status: textValue(item.status),
    stage: textValue(item.stage),
    progress: nullableInt(item.progress),
    chunkCount: nullableInt(item.chunkCount),
    fileName: textValue(item.fileName),
    fileType: textValue(item.fileType),
    fileSize: nullableInt(item.fileSize),
    publishedAt: typeof item.publishedAt === 'string' ? item.publishedAt : null,
    createdAt: textValue(item.createdAt),
    note: textValue(item.summary),
  }
}

function mapDiffChunk(value: unknown): DiffChunkItem | null {
  if (!isRecordValue(value)) return null
  return {
    id: String(value.id ?? ''),
    chunkIndex: nullableInt(value.chunkIndex),
    sectionTitle: typeof value.sectionTitle === 'string' ? value.sectionTitle : null,
    pageStart: nullableInt(value.pageStart),
    pageEnd: nullableInt(value.pageEnd),
    charStart: nullableInt(value.charStart),
    charEnd: nullableInt(value.charEnd),
    content: textValue(value.content),
    revision: nullableInt(value.revision),
  }
}

function mapVersionDiff(payload: unknown, fromFallback: number, toFallback: number): VersionDiff {
  const record = isRecordValue(payload) ? payload : {}
  const added = Array.isArray(record.added)
    ? record.added.map(mapDiffChunk).filter((item): item is DiffChunkItem => item !== null)
    : []
  const removed = Array.isArray(record.removed)
    ? record.removed.map(mapDiffChunk).filter((item): item is DiffChunkItem => item !== null)
    : []
  const changed: DiffChangedItem[] = Array.isArray(record.changed)
    ? record.changed.filter(isRecordValue).map((item) => {
        const from = mapDiffChunk(item.from)
        const to = mapDiffChunk(item.to)
        const explicit = Array.isArray(item.changedFields)
          ? item.changedFields.filter((field): field is string => typeof field === 'string')
          : []
        const inferred =
          from && to
            ? (
                ['content', 'sectionTitle', 'pageStart', 'pageEnd', 'charStart', 'charEnd'] as const
              ).filter((key) => from[key] !== to[key])
            : []
        return {
          chunkIndex: nullableInt(item.chunkIndex),
          from,
          to,
          changedFields: explicit.length ? explicit : inferred,
        }
      })
    : []
  const policyDiff: Record<string, { from: unknown; to: unknown }> = {}
  if (isRecordValue(record.policyDiff)) {
    for (const [field, value] of Object.entries(record.policyDiff)) {
      if (isRecordValue(value)) {
        policyDiff[field] = { from: value.from, to: value.to }
      }
    }
  }
  return {
    documentId: textValue(record.documentId),
    fromVersionNo: nullableInt(record.fromVersionNo) ?? fromFallback,
    toVersionNo: nullableInt(record.toVersionNo) ?? toFallback,
    added,
    removed,
    changed,
    policyDiff,
    relatedFaqCount: nullableInt(record.relatedFaqCount),
    faqComparisonAvailable: record.faqComparisonAvailable === true,
    faqUnavailableReason: textValue(record.faqUnavailableReason),
  }
}

function policyDiffEntries(
  policyDiff: Record<string, { from: unknown; to: unknown }>,
): Array<{ field: string; from: unknown; to: unknown }> {
  return Object.entries(policyDiff).map(([field, value]) => ({
    field,
    from: value.from,
    to: value.to,
  }))
}

function policyFieldLabel(field: string): string {
  return POLICY_FIELD_LABELS[field] ?? field
}

function chunkDiffFieldLabel(field: string): string {
  return CHUNK_DIFF_FIELD_LABELS[field] ?? field
}

function positionChangeText(change: DiffChangedItem): string {
  const fields = [
    ['pageStart', '起始页'],
    ['pageEnd', '结束页'],
    ['charStart', '起始字符偏移'],
    ['charEnd', '结束字符偏移'],
  ] as const
  return fields
    .filter(([key]) => (change.from?.[key] ?? null) !== (change.to?.[key] ?? null))
    .map(([key, label]) => `${label} ${change.from?.[key] ?? '—'} → ${change.to?.[key] ?? '—'}`)
    .join('；')
}

function formatPolicyValue(field: string, value: unknown): string {
  if (value == null) return '未设置'
  if (Array.isArray(value)) {
    if (!value.length) return '空'
    if (field === 'audiences') {
      return value
        .map((item) => {
          const option = AUDIENCE_OPTIONS.find((candidate) => candidate.value === item)
          return option ? option.label : String(item)
        })
        .join('、')
    }
    return value.map((item) => String(item)).join('、')
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'string') return value || '空'
  return JSON.stringify(value)
}

function truncateDiffText(value: string, limit: number): string {
  if (value.length <= limit) return value
  return `${value.slice(0, limit)}…（已截断，原长 ${value.length} 字）`
}

function diffText(key: string, content: string): string {
  return truncateDiffText(
    content,
    expandedDiffs.value.has(key) ? DIFF_EXPANDED_LIMIT : DIFF_COLLAPSED_LIMIT,
  )
}

function canExpandDiff(content: string): boolean {
  return content.length > DIFF_COLLAPSED_LIMIT
}

function isDiffExpanded(key: string): boolean {
  return expandedDiffs.value.has(key)
}

function toggleDiff(key: string): void {
  const next = new Set(expandedDiffs.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedDiffs.value = next
}

let diffRequest = 0
function invalidateDiff(): void {
  diffRequest++
  diffLoading.value = false
  diffData.value = null
  diffError.value = ''
  expandedDiffs.value = new Set()
}

function parseVersionNumber(value: string): number | null {
  const trimmed = value.trim()
  if (!/^[1-9][0-9]*$/.test(trimmed)) return null
  const parsed = Number(trimmed)
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null
}

function previousOtherVersion(currentVersion: VersionRow): number | null {
  const rows = versionsResult.data.value ?? []
  const other = rows.find((item) => item.versionNo !== currentVersion.versionNo)
  return other ? other.versionNo : null
}

const form = reactive({
  title: '',
  deptId: '',
  topicId: '',
  issuedOn: '',
  validFrom: '',
  validTo: '',
  grades: '',
  campuses: '',
  audiences: [] as string[],
  sourceUrl: '',
  issuer: '',
  docKind: 'policy' as DocKind,
})
const metadataFieldErrors = ref<Record<string, string>>({})
const policyValues = reactive<AdminPolicy>({
  validFrom: null,
  validTo: null,
  audiences: [],
  grades: [],
  campuses: [],
  supersedesId: null,
})

function parseGrades(raw: string): { values: number[]; error: string | null } {
  const tokens = raw.split(/[\s,，]+/).map((token) => token.trim()).filter(Boolean)
  const values: number[] = []
  const seen = new Set<number>()
  for (const token of tokens) {
    if (!/^\d{4}$/.test(token)) {
      return { values: [], error: `适用年级“${token}”必须为四位年份（如 2024）` }
    }
    const value = Number(token)
    if (value < 1000 || value > 9999) {
      return { values: [], error: `适用年级 ${token} 超出范围，须在 1000–9999 之间` }
    }
    if (!seen.has(value)) {
      seen.add(value)
      values.push(value)
    }
  }
  return { values, error: null }
}

function parseCampuses(raw: string): { values: string[]; error: string | null } {
  const values: string[] = []
  const seen = new Set<string>()
  for (const part of raw.split(/[,，\n]+/)) {
    const value = part.trim()
    if (!value) continue
    if (value.length > 80) {
      return { values: [], error: `适用校区“${value.slice(0, 12)}…”不能超过 80 个字符` }
    }
    if (!seen.has(value)) {
      seen.add(value)
      values.push(value)
    }
  }
  return { values, error: null }
}

function syncPolicyForm(policy: AdminPolicy): void {
  Object.assign(policyValues, {
    validFrom: policy.validFrom,
    validTo: policy.validTo,
    audiences: [...policy.audiences],
    grades: [...policy.grades],
    campuses: [...policy.campuses],
    supersedesId: policy.supersedesId,
  })
  form.validFrom = policy.validFrom ?? ''
  form.validTo = policy.validTo ?? ''
  form.grades = policy.grades.join(', ')
  form.campuses = policy.campuses.join(', ')
  form.audiences = [...policy.audiences]
}

function buildPreviewChunks(document: KbDocument): AdminChunk[] {
  const chapters = document.chapters.length ? document.chapters : [{ title: '正文', page: 1 }]
  let codePointOffset = 0
  return chapters.slice(0, 5).map((chapter, index) => {
    const content = `【预览示例片段 ${index + 1}】${document.title} · ${chapter.title}。${index === 0 ? document.summary : '此处为候选分块正文的占位示例，真实内容须由解析与分块服务生成。'}`
    const charStart = codePointOffset
    const charEnd = charStart + Array.from(content).length
    codePointOffset = charEnd
    return {
      id: `chunk-preview-${document.id}-${String(index + 1).padStart(2, '0')}`,
      chunkIndex: index + 1,
      section: chapter.title,
      sectionTitle: chapter.title,
      content,
      revision: 1,
      charCount: Array.from(content).length,
      enabled: true,
      versionNo: 1,
      charStart,
      charEnd,
      pageStart: chapter.page ?? null,
      pageEnd: chapter.page ?? null,
    }
  })
}

function buildPreviewVersions(document: KbDocument): VersionRow[] {
  return [
    {
      id: 'ver-preview-02',
      versionNo: 2,
      changeType: 'preview',
      label: document.versionLabel || '当前候选稿',
      status: document.publishStatus,
      stage: document.parseStatus,
      progress: 100,
      chunkCount: document.chunkCount,
      fileName: '',
      fileType: document.fileType ?? '',
      fileSize: null,
      publishedAt: document.publishStatus === 'published' ? document.updatedAt : null,
      createdAt: document.updatedAt,
      note: '示例：当前候选稿 / 线上版本',
    },
    {
      id: 'ver-preview-01',
      versionNo: 1,
      changeType: 'preview',
      label: '上一版本（示例）',
      status: 'disabled',
      stage: 'ready',
      progress: 100,
      chunkCount: null,
      fileName: '',
      fileType: '',
      fileSize: null,
      publishedAt: null,
      createdAt: document.issuedOn || '2026-08-20',
      note: '示例：历史版本保留用于回答引用与追溯。',
    },
  ]
}

const documentResult = useApiData<AdminDocumentDetail>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    if (!found) throw new Error('未找到该文档，请返回工作台确认编号。')
    return mapPreviewDocument(found)
  }
  const payload = await apiGet<unknown>(`/admin/documents/${documentId.value}`)
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  const nested = record.document && typeof record.document === 'object' ? record.document : record
  return mapRealDocument(nested as Record<string, unknown>)
})
const document = computed(() => documentResult.data.value)

const chunkPage = ref(1)
const chunkSize = 20
const chunksPanel = ref<HTMLElement | null>(null)
const chunksResult = useApiData(async () => {
  const page = chunkPage.value
  const id = documentId.value
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    const items = found ? buildPreviewChunks(found) : []
    return {
      items,
      total: items.length,
      page,
      id,
      versionNo: 1,
      revision: 1,
    }
  }
  const payload = await apiGet<{
    total?: number
    versionNo?: number
    revision?: number
    items?: unknown[]
  }>(
    `/admin/documents/${documentId.value}/chunks?page=${page}&pageSize=${chunkSize}`,
  )
  const items = extractItems<Record<string, unknown>>(payload).map((item, index) => ({
    id: String(item.id ?? ''),
    chunkIndex: Number(item.chunkIndex ?? (page - 1) * chunkSize + index + 1),
    section: String(item.sectionTitle ?? item.section ?? '未命名章节'),
    sectionTitle:
      typeof item.sectionTitle === 'string' && item.sectionTitle.trim()
        ? item.sectionTitle
        : null,
    content: String(item.content ?? ''),
    revision: Number(item.revision ?? 1),
    charCount: Array.from(String(item.content ?? '')).length,
    enabled: item.enabled !== false,
    versionNo: Number(item.versionNo ?? payload.versionNo ?? document.value?.versionNo ?? 0),
    charStart: Number(item.charStart ?? 0),
    charEnd: Number(item.charEnd ?? 0),
    pageStart: nullableInt(item.pageStart),
    pageEnd: nullableInt(item.pageEnd),
  }))
  return {
    items,
    total: payload.total ?? items.length,
    page,
    id,
    versionNo: nullableInt(payload.versionNo) ?? Number(document.value?.versionNo ?? 0),
    revision: nullableInt(payload.revision),
  }
}, { immediate: false })
const chunkTotal = computed(() => {
  const result = chunksResult.data.value
  return result?.id === documentId.value ? result.total : document.value?.chunkCount ?? 0
})
const chunkPages = computed(() => auth.isPreview ? 1 : Math.max(1, Math.ceil(chunkTotal.value / chunkSize)))
watch(chunksResult.data, result => {
  if (result?.id === documentId.value && activeTab.value === 'chunks' && result.page > chunkPages.value) {
    void showChunks(chunkPages.value)
  }
})
async function showChunks(page: number) {
  const paging = activeTab.value === 'chunks' && page !== chunkPage.value
  activeTab.value = 'chunks'
  chunkPage.value = page
  await chunksResult.reload()
  if (paging && page === chunkPage.value) chunksPanel.value?.scrollIntoView?.({ block: 'start' })
}

const versionsResult = useApiData<VersionRow[]>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    return found ? buildPreviewVersions(found) : []
  }
  const id = documentId.value
  return (await collectPages(`/admin/documents/${id}/versions`, 20, () => id === documentId.value)).map(mapRealVersion)
})

const readOnlyVersion = computed(() => {
  const doc = document.value
  if (auth.isPreview) return false
  if (doc?.versionNo == null || doc.versionNo === doc.publishedVersionNo) return true
  return Boolean(versionsResult.data.value?.find(row => row.versionNo === doc.versionNo)?.publishedAt)
})

async function loadDiff(fromArg?: number, toArg?: number): Promise<void> {
  if (diffLoading.value) return
  const fromNo = fromArg ?? parseVersionNumber(diffFromNo.value)
  const toNo = toArg ?? parseVersionNumber(diffToNo.value)
  if (fromNo == null || toNo == null) {
    ElMessage.warning('请选择有效的正整数版本号后再加载差异')
    return
  }
  diffFromNo.value = String(fromNo)
  diffToNo.value = String(toNo)
  const request = ++diffRequest
  diffLoading.value = true
  diffError.value = ''
  expandedDiffs.value = new Set()
  try {
    const payload = await apiGet<unknown>(
      `/admin/documents/${encodeURIComponent(documentId.value)}/versions/diff?from=${fromNo}&to=${toNo}`,
    )
    if (request === diffRequest) diffData.value = mapVersionDiff(payload, fromNo, toNo)
  } catch (error) {
    if (request !== diffRequest) return
    diffData.value = null
    diffError.value = error instanceof Error ? error.message : '版本差异加载失败'
    notifyApiError(error, '加载版本差异')
  } finally {
    if (request === diffRequest) diffLoading.value = false
  }
}

function compareVersion(version: VersionRow): void {
  const currentVersionNo = document.value?.versionNo
  const toNo =
    currentVersionNo != null && currentVersionNo !== version.versionNo
      ? currentVersionNo
      : previousOtherVersion(version) ?? version.versionNo
  diffFromNo.value = String(version.versionNo)
  diffToNo.value = String(toNo)
  expandedDiffs.value = new Set()
  void loadDiff(version.versionNo, toNo)
}

const rollbackCompareInfo = computed(() => {
  const current = document.value
  const target = rollbackTargetVersion.value
  if (!current || !target) return null
  if (current.publishedVersionNo != null && current.publishedVersionNo !== target.versionNo) {
    return {
      fromNo: current.publishedVersionNo,
      toNo: target.versionNo,
      sourceLabel: '当前线上版本',
    }
  }
  if (current.versionNo != null) {
    return {
      fromNo: current.versionNo,
      toNo: target.versionNo,
      sourceLabel: '当前候选版本',
    }
  }
  if (current.publishedVersionNo != null) {
    return {
      fromNo: current.publishedVersionNo,
      toNo: target.versionNo,
      sourceLabel: '当前线上版本',
    }
  }
  return { fromNo: target.versionNo, toNo: target.versionNo, sourceLabel: '目标版本' }
})

const rollbackContextKey = computed(() => {
  const current = document.value
  const info = rollbackCompareInfo.value
  if (!current || !info || current.revision == null) return ''
  return JSON.stringify([current.id, current.revision, info.fromNo, info.toNo])
})

const rollbackDiffStale = computed(
  () =>
    !rollbackDiff.value ||
    rollbackDiffLoading.value ||
    !rollbackContextKey.value ||
    rollbackDiffKey.value !== rollbackContextKey.value,
)

function rollbackErrorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return `${error.code}：${error.message}`
  if (error instanceof Error && error.message) return error.message
  return fallback
}

function clearRollbackDiffSnapshot(notice = ''): void {
  rollbackDiff.value = null
  rollbackDiffKey.value = ''
  rollbackDiffNotice.value = notice
  rollbackDiffSequence += 1
  rollbackDiffLoading.value = false
}

async function loadRollbackDiff(): Promise<void> {
  const info = rollbackCompareInfo.value
  const contextKey = rollbackContextKey.value
  if (!info || !contextKey || !documentId.value) return
  const sequence = ++rollbackDiffSequence
  rollbackDiffLoading.value = true
  rollbackDiffError.value = ''
  rollbackDiff.value = null
  rollbackDiffKey.value = ''
  try {
    const payload = await apiGet<unknown>(
      `/admin/documents/${encodeURIComponent(documentId.value)}/versions/diff?from=${info.fromNo}&to=${info.toNo}`,
    )
    if (sequence !== rollbackDiffSequence || !rollbackDialogOpen.value) return
    rollbackDiff.value = mapVersionDiff(payload, info.fromNo, info.toNo)
    rollbackDiffKey.value = contextKey
    rollbackDiffNotice.value = ''
  } catch (error) {
    if (sequence !== rollbackDiffSequence || !rollbackDialogOpen.value) return
    rollbackDiff.value = null
    rollbackDiffKey.value = ''
    rollbackDiffError.value = rollbackErrorText(error, '版本差异加载失败')
    if (rollbackDiffNotice.value) {
      rollbackDiffNotice.value = '差异摘要重取失败，确认已禁用；请点击“重新加载差异”重试'
    }
  } finally {
    if (sequence === rollbackDiffSequence) rollbackDiffLoading.value = false
  }
}

function rollbackVersion(version: VersionRow): void {
  const current = document.value
  if (!current || rollingBackNo.value != null) return
  if (version.status !== 'ready') {
    ElMessage.warning('仅解析就绪（ready）的版本可恢复为新候选')
    return
  }
  rollbackTargetVersion.value = version
  rollbackReason.value = ''
  rollbackError.value = ''
  rollbackDiff.value = null
  rollbackDiffKey.value = ''
  rollbackDiffNotice.value = ''
  rollbackDiffError.value = ''
  rollbackDialogOpen.value = true
  void loadRollbackDiff()
}

function closeRollbackDialog(): void {
  if (rollingBackNo.value != null) return
  rollbackDialogOpen.value = false
  rollbackError.value = ''
  rollbackTargetVersion.value = null
  clearRollbackDiffSnapshot()
}

async function submitRollback(): Promise<void> {
  const current = document.value
  const target = rollbackTargetVersion.value
  if (!current || !target || rollingBackNo.value != null || rollbackDiffStale.value) return
  if (target.status !== 'ready') {
    rollbackError.value = '仅解析就绪（ready）的版本可恢复为新候选，请重新选择版本'
    return
  }
  const reason = rollbackReason.value.trim()
  if (!reason) {
    rollbackError.value = '请填写恢复原因（必填，≤500 字）'
    return
  }
  if (reason.length > 500) {
    rollbackError.value = '恢复原因不能超过 500 字'
    return
  }
  if (current.revision == null) {
    rollbackError.value = '文档修订号未返回，请先刷新文档后再重试'
    return
  }
  const signature = JSON.stringify([current.id, target.versionNo, reason])
  if (pendingRollback?.signature !== signature) {
    pendingRollback = { signature, key: createUuid() }
  }
  const idempotencyKey = pendingRollback.key
  rollbackError.value = ''
  rollingBackNo.value = target.versionNo
  try {
    const response = await apiPost<unknown>(
      `/admin/documents/${encodeURIComponent(current.id)}/versions/${target.versionNo}/rollback`,
      { reason },
      {
        headers: {
          'If-Match': String(document.value?.revision ?? current.revision),
          'Idempotency-Key': idempotencyKey,
        },
      },
    )
    pendingRollback = undefined
    const record = isRecordValue(response) ? response : {}
    const newVersionNo = nullableInt(record.versionNo)
    const taskId = textValue(record.taskId)
    rollbackDialogOpen.value = false
    rollbackReason.value = ''
    rollbackError.value = ''
    rollbackTargetVersion.value = null
    rollbackDiff.value = null
    rollbackDiffKey.value = ''
    rollbackDiffNotice.value = ''
    rollbackDiffSequence += 1
    invalidateDiff()
    ElMessage.success(
      `已生成新候选版本${newVersionNo == null ? '' : ` v${newVersionNo}`}，任务号 ${taskId || '—'}；未直接发布（新候选未发布，线上版本保持不变）`,
    )
    await Promise.all([
      documentResult.reload(),
      versionsResult.reload(),
      chunksResult.reload(),
    ])
  } catch (error) {
    if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
      clearRollbackDiffSnapshot('旧差异摘要已失效，版本已变化，正在重新获取差异对比…')
      rollbackError.value = `${rollbackErrorText(error, 'REVISION_CONFLICT：资源版本已变化')}：已填原因保留；正在刷新修订号并重取差异对比，差异加载成功后可点击重试`
      await Promise.allSettled([
        documentResult.reload(),
        versionsResult.reload(),
        chunksResult.reload(),
      ])
      if (rollbackDialogOpen.value && rollbackTargetVersion.value?.versionNo === target.versionNo) {
        await loadRollbackDiff()
      }
    } else {
      rollbackError.value = `${rollbackErrorText(error, '恢复历史版本为新候选失败')}（已填原因保留，可直接点击重试或修改原因后重试）`
    }
  } finally {
    rollingBackNo.value = null
  }
}

watch(
  () => versionsResult.data.value,
  (list) => {
    const rows = list ?? []
    if (!rows.length) {
      diffFromNo.value = ''
      diffToNo.value = ''
      invalidateDiff()
      return
    }
    const numbers = new Set(rows.map((item) => String(item.versionNo)))
    if (!numbers.has(diffFromNo.value)) {
      const currentVersionNo = document.value?.versionNo
      diffFromNo.value = String(
        currentVersionNo != null && numbers.has(String(currentVersionNo))
          ? currentVersionNo
          : rows[0]!.versionNo,
      )
    }
    if (!numbers.has(diffToNo.value) || diffToNo.value === diffFromNo.value) {
      const other = rows.find((item) => String(item.versionNo) !== diffFromNo.value)
      diffToNo.value = String(other ? other.versionNo : diffFromNo.value)
    }
  },
  { immediate: true },
)

watch(
  document,
  (value) => {
    if (!value) return
    form.title = value.title
    form.deptId = value.deptId
    form.topicId = value.topicId
    form.issuedOn = value.issuedOn ?? ''
    syncPolicyForm(value.policy)
    form.sourceUrl = value.sourceUrl ?? ''
    form.issuer = value.issuer ?? ''
    form.docKind = parseDocKind(value.docKind)
    metadataFieldErrors.value = {}
    parseProgress.value =
      value.progress == null ? null : Math.max(0, Math.min(100, value.progress))
  },
  { immediate: true },
)

watch(rollbackContextKey, (next, prev) => {
  if (!rollbackDialogOpen.value || !prev || !next || next === prev) return
  clearRollbackDiffSnapshot('旧差异摘要已失效，版本修订号或对比范围已变化，正在重新获取差异对比…')
  if (rollingBackNo.value == null) void loadRollbackDiff()
})

watch(
  () => route.params.id,
  () => {
    documentRouteGeneration += 1
    activeTab.value = 'overview'
    diffFromNo.value = ''
    diffToNo.value = ''
    invalidateDiff()
    rollbackDialogOpen.value = false
    rollbackTargetVersion.value = null
    rollbackReason.value = ''
    rollbackError.value = ''
    rollbackDiff.value = null
    rollbackDiffKey.value = ''
    rollbackDiffNotice.value = ''
    rollbackDiffSequence += 1
    pendingRollback = undefined
    chunkPage.value = 1
    chunksResult.data.value = null
    chunkDialogOpen.value = false
    addChunkOpen.value = false
    mergeDialogOpen.value = false
    splitDialogOpen.value = false
    splitTarget.value = null
    selectedChunkMap.value = {}
    documentResult.reload()
    versionsResult.reload()
  },
)

function checkRequired(): string | null {
  if (!form.title.trim()) return '请填写文档标题'
  if (!form.deptId.trim()) return '请选择责任部门'
  if (!auth.isPreview && !isPositiveId(form.deptId.trim())) return '责任部门 ID 必须为正整数'
  if (!topicLabel(form.topicId)) return '请选择可用的咨询主题'
  if (!auth.isPreview) {
    if (!form.issuedOn) return '请填写发布日期'
    if (!form.sourceUrl.trim()) return '请填写原文来源地址'
  }
  if (form.issuer.trim().length > 200) return '发文机构去空白后长度不能超过 200 字'
  if (form.validFrom && form.validTo && form.validTo < form.validFrom) return '有效期结束日不能早于开始日'
  if (!auth.isPreview && !/^https?:\/\//i.test(form.sourceUrl.trim())) return '原文来源须为 http(s) 地址'
  const gradesResult = parseGrades(form.grades)
  if (gradesResult.error) return gradesResult.error
  const campusesResult = parseCampuses(form.campuses)
  if (campusesResult.error) return campusesResult.error
  if (!auth.isPreview && !gradesResult.values.length) {
    return '适用年级至少填写 1 个四位年份（如 2024）'
  }
  if (!auth.isPreview && !campusesResult.values.length) {
    return '适用校区至少填写 1 个规范校区名称'
  }
  if (form.audiences.some((item) => !AUDIENCE_OPTIONS.some((option) => option.value === item))) {
    return '适用对象仅支持本科生（undergraduate）、研究生（graduate）或教职工（staff）'
  }
  return null
}

async function saveMetadata(): Promise<void> {
  const current = document.value
  if (!current || actionBusy.value) return
  const problem = checkRequired()
  if (problem) {
    ElMessage.warning(problem)
    return
  }
  const gradesResult = parseGrades(form.grades)
  const campusesResult = parseCampuses(form.campuses)
  const policy: AdminPolicy = {
    ...current.policy,
    validFrom: form.validFrom || null,
    validTo: form.validTo || null,
    audiences: Array.from(new Set(form.audiences)),
    grades: gradesResult.values,
    campuses: campusesResult.values,
    supersedesId: policyValues.supersedesId,
  }
  const payload = {
    title: form.title.trim(),
    deptId: form.deptId.trim(),
    topicId: form.topicId.trim(),
    issuedOn: form.issuedOn || null,
    sourceUrl: form.sourceUrl.trim() || null,
    issuer: form.issuer.trim() || null,
    docKind: form.docKind,
    policy,
  }
  if (auth.isPreview) {
    documentResult.data.value = {
      ...current,
      title: payload.title,
      deptId: payload.deptId,
      topicId: payload.topicId,
      issuedOn: payload.issuedOn,
      sourceUrl: payload.sourceUrl,
      issuer: payload.issuer,
      docKind: payload.docKind,
      policy,
    }
    ElMessage.success('已保存到本地预览（不会修改真实文档）')
    return
  }
  if (current.revision == null) {
    ElMessage.warning('文档修订号未返回，请刷新后重试')
    return
  }
  actionBusy.value = 'save'
  metadataFieldErrors.value = {}
  try {
    await apiPatch(`/admin/documents/${documentId.value}`, payload, {
      headers: { 'If-Match': String(current.revision) },
    })
    await documentResult.reload()
    ElMessage.success('文档元数据已保存')
  } catch (error) {
    const fieldErrors: Record<string, string> = {}
    for (const issue of normalizeApiError(error, '保存文档元数据').fieldIssues) {
      if (['issuer', 'docKind'].includes(issue.field) && issue.message) {
        fieldErrors[issue.field] = issue.message
      }
    }
    metadataFieldErrors.value = fieldErrors
    notifyApiError(error, '保存文档元数据')
  } finally {
    actionBusy.value = null
  }
}

const publishDialogOpen = ref(false)
const longTermValidConfirmed = ref(false)
const scopeVerified = ref(false)
const publishConfirmNoTextPages = ref(false)
const publishConfirmReason = ref('')
const publishFieldErrors = ref<Record<string, string>>({})
const publishErrorSummary = ref('')
let publishAttempt: { signature: string; key: string } | undefined

const publishDocKind = computed<DocKind>(() =>
  document.value ? parseDocKind(document.value.docKind) : 'policy',
)
const publishIsForm = computed(() => publishDocKind.value === 'form')

function isHttpUrl(value: string): boolean {
  if (!value || !/^https?:\/\//i.test(value)) return false
  try {
    return Boolean(new URL(value).host)
  } catch {
    return false
  }
}

const publishHasValidSourceUrl = computed(() =>
  isHttpUrl((document.value?.sourceUrl ?? '').trim()),
)
const publishHasIssuedOn = computed(() => Boolean((document.value?.issuedOn ?? '').trim()))
const publishHasValidTo = computed(() => Boolean(document.value?.policy.validTo))

const publishHardBlockers = computed<string[]>(() => {
  const reasons: string[] = []
  if (!publishHasValidSourceUrl.value) reasons.push('原文来源 URL 缺失或不是合法的 http(s) 地址')
  if (!publishIsForm.value && !publishHasIssuedOn.value) reasons.push('未填写发布/印发日期')
  return reasons
})

const publishPageGateBlocked = computed(
  () => (document.value?.pageGate ?? null) === 'blocked_no_text_pages',
)
const publishNoTextPagesLabel = computed(() => {
  const pages = document.value?.pageReport?.noTextPages
  if (!Array.isArray(pages)) return ''
  const validPages = pages.filter((item): item is number => Number.isInteger(item))
  return validPages.length ? validPages.join('、') : ''
})

const publishMissingChecklist = computed<string[]>(() => {
  const reasons: string[] = []
  if (!publishIsForm.value && !publishHasValidTo.value && !longTermValidConfirmed.value) {
    reasons.push('未设置失效日期，须勾选“确认本文件长期有效”')
  }
  if (!scopeVerified.value) {
    reasons.push(
      publishIsForm.value
        ? '请勾选确认本表非个人名单且来源已核对'
        : '请勾选确认已核对适用人群、年级、校区',
    )
  }
  if (publishPageGateBlocked.value && !publishConfirmNoTextPages.value) {
    reasons.push('存在未提取到正文的页面，请核对原文后勾选无文本页确认')
  }
  return reasons
})

const publishConfirmDisabled = computed(
  () =>
    publishHardBlockers.value.length > 0 ||
    publishMissingChecklist.value.length > 0 ||
    actionBusy.value === 'publish',
)

const publishScopeSummary = computed(() => {
  const policy = document.value?.policy
  const audienceLabels = (policy?.audiences ?? [])
    .map((item) => AUDIENCE_OPTIONS.find((option) => option.value === item)?.label ?? item)
    .join('、')
  return [
    `人群：${audienceLabels || '不限人群'}`,
    `年级：${policy?.grades?.length ? policy.grades.join('、') : '不限年级'}`,
    `校区：${policy?.campuses?.length ? policy.campuses.join('、') : '不限校区'}`,
  ].join(' · ')
})

function closePublishDialog(): void {
  if (actionBusy.value === 'publish') return
  publishDialogOpen.value = false
}

function goEditMetadataFromPublish(): void {
  publishDialogOpen.value = false
  activeTab.value = 'overview'
  void nextTick(() => {
    const formEl = globalThis.document.getElementById('doc-metadata-form')
    formEl?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    formEl?.querySelector('input')?.focus?.()
  })
}


function goReviewNoTextChunksFromPublish(): void {
  publishDialogOpen.value = false
  activeTab.value = 'chunks'
  void chunksResult.reload()
  void nextTick(() => {
    chunksPanel.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  })
}

function publishDocument(): void {
  const current = document.value
  if (!current || actionBusy.value) return
  if (current.status !== 'ready') {
    ElMessage.warning('解析未完成或失败，不能发布当前候选稿')
    return
  }
  if (current.publishedVersionNo != null && current.publishedVersionNo === current.versionNo) {
    ElMessage.info('当前候选版本已是线上版本，无需重复发布')
    return
  }
  if (auth.isPreview && current.publishStatus === 'published') {
    ElMessage.info('当前版本已经是发布状态')
    return
  }
  longTermValidConfirmed.value = false
  scopeVerified.value = false
  publishConfirmNoTextPages.value = false
  publishConfirmReason.value = ''
  publishFieldErrors.value = {}
  publishErrorSummary.value = ''
  publishDialogOpen.value = true
}

async function confirmPublish(): Promise<void> {
  const current = document.value
  if (!current || actionBusy.value === 'publish' || publishConfirmDisabled.value) return
  if (current.versionNo == null) {
    ElMessage.warning('当前文档没有可发布的候选版本号')
    return
  }
  let trimmedNoTextReason = ''
  if (publishConfirmNoTextPages.value) {
    trimmedNoTextReason = publishConfirmReason.value.trim()
    if (!trimmedNoTextReason || trimmedNoTextReason.length > 500) {
      publishFieldErrors.value = {
        confirmReason: '确认原因必填且去空白后 1～500 字',
      }
      publishErrorSummary.value = '确认无文本页时须填写非空确认原因（不超过 500 字）'
      return
    }
  }
  const body: Record<string, unknown> = {
    versionNo: current.versionNo,
    longTermValidConfirmed: publishIsForm.value ? false : longTermValidConfirmed.value,
    scopeVerified: scopeVerified.value,
  }
  if (publishConfirmNoTextPages.value) {
    body.confirmNoTextPages = true
    body.confirmReason = trimmedNoTextReason
  }
  if (auth.isPreview) {
    documentResult.data.value = { ...current, publishStatus: 'published', updatedAt: '2026-12-28' }
    publishDialogOpen.value = false
    ElMessage.success('本地预览：已模拟发布当前候选稿')
    return
  }
  if (current.revision == null) {
    ElMessage.warning('文档修订号未返回，请刷新后重试')
    return
  }
  const signature = JSON.stringify([
    current.versionNo,
    current.revision,
    body.longTermValidConfirmed,
    body.scopeVerified,
    body.confirmNoTextPages ?? false,
    body.confirmReason ?? '',
  ])
  if (publishAttempt?.signature !== signature) {
    publishAttempt = { signature, key: createUuid() }
  }
  const idempotencyKey = publishAttempt.key
  actionBusy.value = 'publish'
  publishFieldErrors.value = {}
  publishErrorSummary.value = ''
  try {
    await apiPost(`/admin/documents/${documentId.value}/publish`, body, {
      headers: {
        'If-Match': String(current.revision),
        'Idempotency-Key': idempotencyKey,
      },
    })
    publishAttempt = undefined
    await documentResult.reload()
    publishDialogOpen.value = false
    ElMessage.success('发布成功')
  } catch (error) {
    const info = normalizeApiError(error, '发布文档')
    const fieldErrors: Record<string, string> = {}
    for (const issue of info.fieldIssues) {
      if (
        ['sourceUrl', 'issuedOn', 'validTo', 'scopeVerified', 'confirmNoTextPages', 'confirmReason'].includes(
          issue.field,
        ) &&
        issue.message
      ) {
        fieldErrors[issue.field] = issue.message
      }
    }
    publishFieldErrors.value = fieldErrors
    const displayMessage =
      error instanceof ApiError && error.message.trim() ? error.message : info.message
    if (Object.keys(fieldErrors).length) {
      publishErrorSummary.value = `${displayMessage}：${Object.values(fieldErrors).join('；')}`
    } else {
      publishErrorSummary.value = displayMessage
      notifyApiError(error, '发布文档')
    }
    if (error instanceof ApiError && error.status === 409) {
      await documentResult.reload()
    }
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
    if (current.revision == null) {
      ElMessage.warning('文档修订号未返回，请刷新后重试')
      return
    }
    await apiPost(`/admin/documents/${documentId.value}/disable`, { reason }, {
      headers: {
        'If-Match': String(current.revision),
        'Idempotency-Key': createUuid(),
      },
    })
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
  if (current.status === 'processing') {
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
    if (current.revision == null) {
      ElMessage.warning('文档修订号未返回，请刷新后重试')
      return
    }
    await apiPost(`/admin/documents/${documentId.value}/reprocess`, {}, {
      headers: {
        'If-Match': String(current.revision),
        'Idempotency-Key': createUuid(),
      },
    })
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
  editingChunkRevision.value = chunk.revision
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
    if (!chunksResult.data.value) return
    chunksResult.data.value.items = chunksResult.data.value.items.map((chunk) =>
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
    await apiPatch(
      `/admin/chunks/${editingChunkId.value}`,
      {
        content: chunkEditContent.value.trim(),
        reason: chunkEditReason.value.trim(),
      },
      { headers: { 'If-Match': String(editingChunkRevision.value) } },
    )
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
    const result = chunksResult.data.value
    if (!result) return
    result.items = result.items.filter((item) => item.id !== chunk.id)
    result.total = result.items.length
    ElMessage.success('已在本地预览中移除该候选分块')
    return
  }
  try {
    await ElMessageBox.confirm('移除候选分块不会影响已发布版本或历史引用，确认继续？', '移除分块', { type: 'warning' })
  } catch {
    return
  }
  try {
    await apiDelete(`/admin/chunks/${chunk.id}`, {
      headers: { 'If-Match': String(chunk.revision) },
    })
    await chunksResult.reload()
    ElMessage.success('候选分块已移除')
  } catch (error) {
    notifyApiError(error, '移除分块')
  }
}

const chunksEditable = computed(() => {
  const doc = document.value
  const result = chunksResult.data.value
  if (!doc || !result || auth.isPreview || readOnlyVersion.value) return false
  if (doc.status === 'pending' || doc.status === 'processing') return false
  if (doc.versionNo == null || result.versionNo !== doc.versionNo) return false
  return result.revision != null
})

const chunksDisabledReason = computed(() => {
  if (auth.isPreview) return '预览模式不执行真实分块变更，不发送请求'
  if (readOnlyVersion.value) return '当前版本只读，如需修改请先生成新的候选稿'
  if (document.value?.status === 'pending' || document.value?.status === 'processing') {
    return '候选稿仍在处理中，请等待解析完成后再编辑分块'
  }
  if (!chunksResult.data.value) return '分块数据尚未加载完成，请先重试加载'
  return '当前候选稿与分块版本不一致，请刷新页面后重试'
})

const selectedChunks = computed(() =>
  Object.values(selectedChunkMap.value).sort((a, b) => a.chunkIndex - b.chunkIndex),
)

const mergeValidation = computed(() => {
  const list = selectedChunks.value
  if (list.length < 2) return ''
  if (list.length > 100) return '单次最多合并 100 个知识块'
  const versionNo = chunksResult.data.value?.versionNo
  if (versionNo != null && list.some((chunk) => chunk.versionNo !== versionNo)) {
    return '所选知识块不属于当前候选稿版本，请重新选择'
  }
  for (let index = 1; index < list.length; index += 1) {
    const previous = list[index - 1]
    const current = list[index]
    if (previous && current && current.chunkIndex !== previous.chunkIndex + 1) {
      return `只能合并连续相邻块：缺少第 ${previous.chunkIndex + 1} 块`
    }
  }
  return ''
})

const mergeSelectionSummary = computed(() => {
  const list = selectedChunks.value
  if (!list.length) return ''
  const first = list[0]?.chunkIndex ?? 0
  const last = list[list.length - 1]?.chunkIndex ?? first
  return `已选 ${list.length} 块（#${first}～#${last}）`
})

const canOpenMergeDialog = computed(
  () => chunksEditable.value && selectedChunks.value.length >= 2 && !mergeValidation.value,
)

watch(
  [
    () => documentId.value,
    () => document.value?.versionNo ?? null,
    () => document.value?.revision ?? null,
    () => chunksResult.data.value?.versionNo ?? null,
    () => chunksResult.data.value?.revision ?? null,
  ],
  () => {
    selectedChunkMap.value = {}
  },
)

function clearChunkSelection(): void {
  selectedChunkMap.value = {}
}

function isChunkSelected(chunkId: string): boolean {
  return chunkId in selectedChunkMap.value
}

function onChunkCheckboxChange(chunk: AdminChunk, event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  if (!checked) {
    const next = { ...selectedChunkMap.value }
    delete next[chunk.id]
    selectedChunkMap.value = next
    return
  }
  if (!chunksEditable.value) return
  if (Object.keys(selectedChunkMap.value).length >= 100) {
    ElMessage.warning('单次最多选择 100 个知识块进行合并')
    return
  }
  selectedChunkMap.value = { ...selectedChunkMap.value, [chunk.id]: chunk }
}

function chunkErrorText(error: unknown, fallback: string): string {
  const info = normalizeApiError(error, fallback)
  return info.message || info.title || fallback
}

function isConflictError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409
}

async function reloadChunkData(): Promise<void> {
  await Promise.all([chunksResult.reload(), documentResult.reload(), versionsResult.reload()])
}

async function refreshChunkRevision(): Promise<number | null> {
  await chunksResult.reload()
  const result = chunksResult.data.value
  if (!result || result.revision == null) return null
  if (document.value?.versionNo != null && result.versionNo !== document.value.versionNo) {
    return null
  }
  return result.revision
}

function currentChunkRevision(): number | null {
  return chunksResult.data.value?.revision ?? null
}

async function loadAddChunkSource(): Promise<void> {
  addChunkLoadingSource.value = true
  addChunkSourceError.value = ''
  try {
    const payload = await apiGet<Record<string, unknown>>(
      `/admin/documents/${encodeURIComponent(documentId.value)}?includeExtractedText=true`,
    )
    const text = payload.extractedText
    if (typeof text !== 'string' || !text.length) {
      addChunkSourceText.value = ''
      addChunkSourceError.value = '当前候选稿没有可用原文，无法新增分块'
      return
    }
    addChunkSourceText.value = text
  } catch (error) {
    addChunkSourceText.value = ''
    addChunkSourceError.value = chunkErrorText(error, '加载候选稿原文失败，请重试')
  } finally {
    addChunkLoadingSource.value = false
  }
}

async function openAddChunkDialog(): Promise<void> {
  if (!chunksEditable.value) {
    ElMessage.warning(chunksDisabledReason.value)
    return
  }
  const revision = currentChunkRevision()
  if (revision == null) {
    ElMessage.warning('分块修订号尚未就绪，请刷新后重试')
    return
  }
  addChunkExpectedRevision = revision
  addChunkError.value = ''
  addChunkSourceText.value = ''
  addChunkSourceError.value = ''
  addChunkOpen.value = true
  await loadAddChunkSource()
}

async function submitChunkAdd(payload: {
  charStart: number
  charEnd: number
  sectionTitle?: string
}): Promise<void> {
  if (addChunkSubmitting.value || !chunksEditable.value) return
  const doc = document.value
  const expected = addChunkExpectedRevision
  if (!doc || doc.versionNo == null || expected == null) {
    addChunkError.value = '候选稿修订号未就绪，请刷新后重试'
    return
  }
  addChunkSubmitting.value = true
  addChunkError.value = ''
  const requestGeneration = documentRouteGeneration
  const requestDocumentId = documentId.value
  const requestVersionNo = doc.versionNo
  try {
    const freshRevision = await refreshChunkRevision()
    if (requestGeneration !== documentRouteGeneration || documentId.value !== requestDocumentId) return
    if (freshRevision == null) {
      addChunkError.value = '候选稿状态已变化，已刷新最新数据，请核对后重新选择原文'
      addChunkExpectedRevision = currentChunkRevision()
      return
    }
    if (freshRevision !== expected) {
      addChunkExpectedRevision = freshRevision
      addChunkError.value = '候选稿已被更新，已加载最新修订号；请核对原文选区后手动再次提交'
      return
    }
    const body = {
      versionNo: requestVersionNo,
      charStart: payload.charStart,
      charEnd: payload.charEnd,
      ...(payload.sectionTitle ? { sectionTitle: payload.sectionTitle } : {}),
    }
    const signature = JSON.stringify(['add', requestDocumentId, requestVersionNo, expected, body])
    const key = chunkOps.keyFor(signature)
    try {
      await apiPost(`/admin/documents/${encodeURIComponent(requestDocumentId)}/chunks`, body, {
        headers: { 'If-Match': String(expected), 'Idempotency-Key': key },
      })
      if (requestGeneration !== documentRouteGeneration) return
      chunkOps.clearKey(signature)
      addChunkOpen.value = false
      await reloadChunkData()
      const total = chunksResult.data.value?.total ?? 0
      const lastPage = Math.max(1, Math.ceil(total / chunkSize))
      if (chunkPage.value !== lastPage) {
        chunkPage.value = lastPage
        await chunksResult.reload()
      }
      ElMessage.success('已新增候选分块')
    } catch (error) {
      if (requestGeneration !== documentRouteGeneration) return
      if (isConflictError(error)) {
        chunkOps.clearKey(signature)
        addChunkError.value = `${chunkErrorText(error, '新增分块冲突')}；已加载最新修订号，请核对后手动再次提交`
        await reloadChunkData()
        addChunkExpectedRevision = currentChunkRevision()
        return
      }
      addChunkError.value = chunkErrorText(error, '新增候选分块失败')
    }
  } finally {
    addChunkSubmitting.value = false
  }
}

function openMergeDialog(): void {
  if (!chunksEditable.value) {
    ElMessage.warning(chunksDisabledReason.value)
    return
  }
  if (selectedChunks.value.length < 2 || mergeValidation.value) {
    if (mergeValidation.value) ElMessage.warning(mergeValidation.value)
    return
  }
  const revision = currentChunkRevision()
  if (revision == null) {
    ElMessage.warning('分块修订号尚未就绪，请刷新后重试')
    return
  }
  mergeExpectedRevision = revision
  mergeError.value = ''
  mergeDialogOpen.value = true
}

async function submitChunkMerge(payload: {
  chunkIds: string[]
  reason?: string
}): Promise<void> {
  if (mergeSubmitting.value || !chunksEditable.value) return
  const expected = mergeExpectedRevision
  if (expected == null) {
    mergeError.value = '分块修订号未就绪，请关闭弹窗后刷新重试'
    return
  }
  mergeSubmitting.value = true
  mergeError.value = ''
  const requestGeneration = documentRouteGeneration
  try {
    const freshRevision = await refreshChunkRevision()
    if (requestGeneration !== documentRouteGeneration) return
    if (freshRevision == null) {
      mergeError.value = '候选稿状态已变化，已刷新最新数据，请核对所选块后重试'
      mergeExpectedRevision = currentChunkRevision()
      return
    }
    if (freshRevision !== expected) {
      mergeExpectedRevision = freshRevision
      mergeError.value = '候选稿已被更新，已加载最新分块与修订号；请核对所选块后手动再次提交'
      return
    }
    const sortedIds = [...payload.chunkIds].sort((a, b) => {
      const left = selectedChunks.value.find((chunk) => chunk.id === a)?.chunkIndex ?? 0
      const right = selectedChunks.value.find((chunk) => chunk.id === b)?.chunkIndex ?? 0
      return left - right
    })
    const body = {
      chunkIds: sortedIds,
      revision: expected,
      ...(payload.reason ? { reason: payload.reason } : {}),
    }
    const signature = JSON.stringify(['merge', documentId.value, expected, body])
    const key = chunkOps.keyFor(signature)
    try {
      await apiPost('/admin/chunks/merge', body, {
        headers: { 'Idempotency-Key': key },
      })
      chunkOps.clearKey(signature)
      mergeDialogOpen.value = false
      clearChunkSelection()
      await reloadChunkData()
      ElMessage.success('已合并所选候选分块')
    } catch (error) {
      if (isConflictError(error)) {
        chunkOps.clearKey(signature)
        mergeError.value = `${chunkErrorText(error, '合并分块冲突')}；已加载最新分块，请核对后手动再次提交`
        await reloadChunkData()
        mergeExpectedRevision = currentChunkRevision()
        return
      }
      mergeError.value = chunkErrorText(error, '合并候选分块失败')
    }
  } finally {
    mergeSubmitting.value = false
  }
}

function openSplitDialog(chunk: AdminChunk): void {
  if (!chunksEditable.value) {
    ElMessage.warning(chunksDisabledReason.value)
    return
  }
  const revision = currentChunkRevision()
  if (revision == null) {
    ElMessage.warning('分块修订号尚未就绪，请刷新后重试')
    return
  }
  splitExpectedRevision = revision
  splitTarget.value = chunk
  splitError.value = ''
  splitDialogOpen.value = true
}

async function submitChunkSplit(payload: { offset: number; reason?: string }): Promise<void> {
  if (splitSubmitting.value || !chunksEditable.value) return
  const target = splitTarget.value
  const expected = splitExpectedRevision
  if (!target || expected == null) {
    splitError.value = '分块数据已变化，请关闭弹窗后重新选择'
    return
  }
  splitSubmitting.value = true
  splitError.value = ''
  const requestGeneration = documentRouteGeneration
  try {
    const freshRevision = await refreshChunkRevision()
    if (requestGeneration !== documentRouteGeneration) return
    if (freshRevision == null) {
      splitError.value = '候选稿状态已变化，已刷新最新数据，请核对后重试'
      splitExpectedRevision = currentChunkRevision()
      return
    }
    if (freshRevision !== expected) {
      splitExpectedRevision = freshRevision
      splitError.value = '候选稿已被更新，已加载最新修订号；请核对拆分位置后手动再次提交'
      return
    }
    const body = {
      offset: payload.offset,
      revision: expected,
      ...(payload.reason ? { reason: payload.reason } : {}),
    }
    const signature = JSON.stringify(['split', documentId.value, target.id, expected, body])
    const key = chunkOps.keyFor(signature)
    try {
      await apiPost(`/admin/chunks/${encodeURIComponent(target.id)}/split`, body, {
        headers: { 'Idempotency-Key': key },
      })
      chunkOps.clearKey(signature)
      splitDialogOpen.value = false
      splitTarget.value = null
      await reloadChunkData()
      ElMessage.success('已拆分为两个候选分块')
    } catch (error) {
      if (isConflictError(error)) {
        chunkOps.clearKey(signature)
        splitError.value = `${chunkErrorText(error, '拆分分块冲突')}；已加载最新分块，请核对后手动再次提交`
        await reloadChunkData()
        splitExpectedRevision = currentChunkRevision()
        return
      }
      splitError.value = chunkErrorText(error, '拆分候选分块失败')
    }
  } finally {
    splitSubmitting.value = false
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
      :description="document ? `${departmentLabel(document.deptId)} · ${topicLabel(document.topicId) || '—'} · ${versionSummary(document)}` : ''"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="actionBusy === 'reprocess'" @click="reprocessDocument">
          <AppIcon name="refresh" :size="15" />
          {{ actionBusy === 'reprocess' ? '处理中…' : '重新处理' }}
        </button>
        <button v-if="document?.publishStatus === 'published'" type="button" class="btn btn-danger btn-sm" :disabled="actionBusy === 'disable'" @click="disableDocument">
          停用
        </button>
        <button v-if="document?.status === 'ready' && (!readOnlyVersion || document.publishStatus === 'disabled')" type="button" class="btn btn-primary btn-sm" :disabled="actionBusy === 'publish'" @click="publishDocument">
          <AppIcon name="check-circle" :size="15" />
          {{ actionBusy === 'publish' ? '发布中…' : '发布当前稿' }}
        </button>
      </template>
    </PageHeader>

    <ApiState :state="documentResult.state" :api-ids="['API-034']" :hint="'文档详情加载失败，请重试。'" @retry="documentResult.reload">
      <template v-if="document">
        <section class="doc-status-strip panel">
          <div class="doc-status-strip__main">
            <StatusChip :label="parseLabel(document.status)" :tone="parseTone(document.status)" />
            <StatusChip :label="publishLabel(document.publishStatus)" :tone="publishTone(document.publishStatus)" />
            <StatusChip :label="DOC_KIND_LABELS[document.docKind]" :tone="DOC_KIND_TONES[document.docKind]" :dot="false" />
            <span class="doc-status-strip__meta">
              {{ [document.fileName, document.fileType].filter(Boolean).join(' · ') }}
            </span>
          </div>
          <div v-if="document.errorMsg || parseProgress != null" class="doc-status-strip__message">
            <span>{{ document.errorMsg || `解析进度 ${parseProgress ?? 0}%` }}</span>
            <div v-if="parseProgress != null" class="progress-track"><span :style="{ width: `${parseProgress}%` }"></span></div>
          </div>
        </section>

        <nav class="detail-tabs" aria-label="文档详情分区">
          <button type="button" :class="{ 'is-active': activeTab === 'overview' }" @click="activeTab = 'overview'">
            <AppIcon name="file" :size="16" />
            基本信息
          </button>
          <button type="button" :class="{ 'is-active': activeTab === 'chunks' }" @click="showChunks(chunkPage)">
            <AppIcon name="layers" :size="16" />
            分块审核
            <span class="tab-count">{{ chunkTotal }}</span>
          </button>
          <button type="button" :class="{ 'is-active': activeTab === 'versions' }" @click="activeTab = 'versions'; versionsResult.reload()">
            <AppIcon name="clock" :size="16" />
            版本历史
            <span class="tab-count">{{ versionsResult.data.value?.length ?? 0 }}</span>
          </button>
        </nav>

        <template v-if="activeTab === 'overview'">
          <div class="overview-grid">
            <form id="doc-metadata-form" class="panel panel-pad" @submit.prevent="saveMetadata">
              <div class="panel-heading">
                <div>
                  <h2>元数据与适用范围</h2>
                  <p v-if="readOnlyVersion">当前版本只读。需要修改时，请先生成新的候选稿。</p>
                </div>
                <span v-if="auth.isPreview" class="chip chip--gold">本地示意</span>
              </div>
              <fieldset class="metadata-fields" :disabled="readOnlyVersion">
              <label class="field field--full">
                <span>文档标题</span>
                <input v-model="form.title" class="input" type="text" maxlength="200" />
              </label>
              <div class="form-grid form-grid--pair">
                <label class="field">
                  <span>责任部门</span>
                  <select
                    v-model="form.deptId"
                    class="select"
                    aria-label="责任部门"
                    :disabled="departmentState === 'loading'"
                  >
                    <option
                      v-if="form.deptId && !departments.some((item) => item.id === form.deptId)"
                      :value="form.deptId"
                    >
                      部门 #{{ form.deptId }}
                    </option>
                    <option v-for="item in departments" :key="item.id" :value="item.id">{{ item.name }}</option>
                  </select>
                  <small v-if="departmentState === 'error'" role="status">
                    {{ departmentError }}
                    <button type="button" class="btn btn-ghost btn-sm" @click="loadDepartments">重试</button>
                  </small>
                  <small v-else-if="departmentState === 'loading'" role="status">
                    正在加载部门…
                  </small>
                </label>
                <label class="field">
                  <span>咨询主题</span>
                  <select v-model="form.topicId" class="select" aria-label="咨询主题" :disabled="topicLoading || !topics.length">
                    <option disabled value="">{{ topicLoading ? '正在加载主题…' : '请选择主题' }}</option>
                    <option v-if="form.topicId && !topicLabel(form.topicId)" disabled :value="form.topicId">当前主题不可用</option>
                    <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
                  </select>
                  <small v-if="topicError" role="alert">{{ topicError }} <button type="button" class="btn btn-ghost btn-sm" @click="loadTopics">重试</button></small>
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
                  <span>内容类型</span>
                  <select v-model="form.docKind" class="select" aria-label="编辑内容类型">
                    <option v-for="option in DOC_KIND_OPTIONS" :key="option.value" :value="option.value">
                      {{ option.label }}
                    </option>
                  </select>
                  <small v-if="metadataFieldErrors.docKind" class="field-error" role="alert" data-testid="metadata-error-docKind">{{ metadataFieldErrors.docKind }}</small>
                </label>
                <label class="field">
                  <span>发文机构（选填）</span>
                  <input
                    v-model="form.issuer"
                    class="input"
                    type="text"
                    aria-label="发文机构"
                    placeholder="联合发文用顿号分隔"
                  />
                  <small>留空会清除原发文机构，重新发布后生效。</small>
                  <small v-if="metadataFieldErrors.issuer" class="field-error" role="alert" data-testid="metadata-error-issuer">{{ metadataFieldErrors.issuer }}</small>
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
                <label class="field">
                  <span>适用年级</span>
                  <input
                    v-model="form.grades"
                    class="input"
                    type="text"
                    aria-label="适用年级"
                    placeholder="四位年份，逗号或空格分隔，如 2024, 2025"
                  />
                  <small>填写入学年份，多个年份用逗号或空格分隔。</small>
                </label>
                <label class="field">
                  <span>适用校区</span>
                  <input
                    v-model="form.campuses"
                    class="input"
                    type="text"
                    aria-label="适用校区"
                    placeholder="逗号分隔规范校区名，如 松山湖,莞城"
                  />
                  <small>多个校区用逗号分隔。</small>
                </label>
              </div>
              <div class="field field--full policy-audiences">
                <span>适用对象</span>
                <div class="policy-audience-options" role="group" aria-label="适用对象">
                  <label
                    v-for="option in AUDIENCE_OPTIONS"
                    :key="option.value"
                    class="policy-audience-option"
                  >
                    <input v-model="form.audiences" type="checkbox" :value="option.value" />
                    <span>{{ option.label }}</span>
                  </label>
                </div>
                <small>不选表示适用于所有人。</small>
              </div>
              </fieldset>
              <div class="form-actions">
                <RouterLink v-if="document.publishStatus === 'published'" :to="`/kb/${document.id}`" class="btn btn-ghost btn-sm" target="_blank">
                  <AppIcon name="external" :size="15" />
                  查看用户端阅读页
                </RouterLink>
                <button v-if="!readOnlyVersion" type="submit" class="btn btn-primary btn-sm" :disabled="actionBusy === 'save'">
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
                  <li :class="{ 'is-done': document.status === 'ready' }">
                    <span><AppIcon :name="document.status === 'ready' ? 'check' : 'clock'" :size="14" /></span>
                    <div><strong>解析与分块完成</strong><small>当前：{{ parseLabel(document.status) }}</small></div>
                  </li>
                  <li :class="{ 'is-done': document.publishStatus === 'published' }">
                    <span><AppIcon name="check-circle" :size="14" /></span>
                    <div><strong>发布状态</strong><small>当前：{{ publishLabel(document.publishStatus) }}</small></div>
                  </li>
                </ul>
                <p class="side-note">发布前请逐段核对分块、适用范围和有效期。</p>
              </section>
              <section class="panel panel-pad source-panel">
                <span class="eyebrow">Source & ownership</span>
                <dl class="source-list">
                  <div><dt>来源</dt><dd>{{ document.sourceUrl || '待确认' }}</dd></div>
                  <div><dt>内容类型</dt><dd>{{ DOC_KIND_LABELS[document.docKind] }}</dd></div>
                  <div><dt>发文机构</dt><dd>{{ document.issuer || '—' }}</dd></div>
                  <div><dt>政策文号</dt><dd>{{ document.policyNo || '—' }}</dd></div>
                  <div><dt>最近更新</dt><dd>{{ campusTime(document.updatedAt) }}</dd></div>
                </dl>
              </section>
            </aside>
          </div>
        </template>

        <section v-else-if="activeTab === 'chunks'" id="doc-chunks-panel" ref="chunksPanel" class="panel chunks-panel">
          <div class="chunks-head">
            <div>
              <span class="eyebrow">Candidate chunks</span>
              <h2>{{ readOnlyVersion ? '分块预览' : '候选分块审核' }}</h2>
              <p v-if="readOnlyVersion">当前版本仅供查阅。</p>
              <p v-else>请逐段核对原文。修改时请填写原因。</p>
            </div>
            <div class="chunk-ops-toolbar" data-testid="chunk-ops-toolbar">
              <button
                type="button"
                class="btn btn-soft btn-sm"
                data-testid="chunk-add-open"
                :disabled="!chunksEditable"
                :title="chunksEditable ? '从当前候选稿原文选范围新增知识块' : chunksDisabledReason"
                @click="openAddChunkDialog"
              >
                从原文新增块
              </button>
              <button
                type="button"
                class="btn btn-soft btn-sm"
                data-testid="chunk-merge-open"
                :disabled="!canOpenMergeDialog"
                :title="
                  chunksEditable
                    ? mergeValidation || (selectedChunks.length < 2 ? '先勾选至少两个相邻知识块' : '合并所选相邻块')
                    : chunksDisabledReason
                "
                @click="openMergeDialog"
              >
                合并所选块
              </button>
              <span
                v-if="!chunksEditable"
                class="chunk-ops-disabled-reason"
                data-testid="chunk-ops-disabled-reason"
              >
                {{ chunksDisabledReason }}
              </span>
            </div>
          </div>
          <div
            v-if="chunksEditable && selectedChunks.length"
            class="chunk-merge-tray"
            data-testid="chunk-merge-tray"
          >
            <span>{{ mergeSelectionSummary }}</span>
            <span v-if="mergeValidation" class="chunk-ops-warning" data-testid="chunk-merge-validation">
              {{ mergeValidation }}
            </span>
            <button type="button" class="btn btn-ghost btn-sm" @click="clearChunkSelection">
              清空选择
            </button>
          </div>
          <ApiState :state="chunksResult.state" :api-ids="['API-040']" :hint="'文档分块加载失败，请重试。'" @retry="chunksResult.reload">
            <div v-if="chunksResult.data.value?.items.length" class="chunk-list">
              <article v-for="chunk in chunksResult.data.value.items" :key="chunk.id" class="chunk-item">
                <label v-if="chunksEditable" class="chunk-select-box">
                  <input
                    type="checkbox"
                    :data-testid="`chunk-select-${chunk.id}`"
                    :checked="isChunkSelected(chunk.id)"
                    :aria-label="`选择合并第 ${chunk.chunkIndex} 块`"
                    @change="onChunkCheckboxChange(chunk, $event)"
                  />
                </label>
                <div class="chunk-item__index">{{ String(chunk.chunkIndex).padStart(2, '0') }}</div>
                <div class="chunk-item__body">
                  <div class="chunk-item__head">
                    <strong>{{ chunk.section }}</strong>
                    <StatusChip :label="`${chunk.charCount} 字`" tone="neutral" :dot="false" />
                  </div>
                  <p>{{ chunk.content }}</p>
                </div>
                <div
                  v-if="!readOnlyVersion && !['pending', 'processing'].includes(document.status)"
                  class="chunk-item__actions"
                >
                  <template>
                    <button type="button" class="btn btn-ghost btn-sm" @click="openChunkEdit(chunk)">
                      <AppIcon name="edit" :size="14" />
                      编辑
                    </button>
                    <button type="button" class="btn btn-ghost btn-sm chunk-remove" @click="removeChunk(chunk)">
                      <AppIcon name="trash" :size="14" />
                      移除
                    </button>
                  </template>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    :data-testid="`chunk-split-${chunk.id}`"
                    :disabled="!chunksEditable"
                    :title="chunksEditable ? '按块内位置拆分为两个知识块' : chunksDisabledReason"
                    @click="openSplitDialog(chunk)"
                  >
                    拆分
                  </button>
                </div>
                <button
                  v-else
                  type="button"
                  class="btn btn-ghost btn-sm chunk-split-disabled"
                  :data-testid="`chunk-split-${chunk.id}`"
                  :disabled="!chunksEditable"
                  :title="chunksDisabledReason"
                  @click="openSplitDialog(chunk)"
                >
                  拆分
                </button>
              </article>
            </div>
            <div v-else class="empty-block">
              <AppIcon name="layers" :size="30" class="empty-block__icon" />
              <h3>暂无可查看的候选分块</h3>
              <p>解析完成后，可在这里按原文顺序核对内容。</p>
            </div>
            <nav v-if="chunkPages > 1" class="chunk-pagination" aria-label="分块分页">
              <button class="btn btn-soft btn-sm" :disabled="chunkPage <= 1" @click="showChunks(chunkPage - 1)">上一页</button>
              <span>第 {{ chunkPage }} / {{ chunkPages }} 页</span>
              <button class="btn btn-soft btn-sm" :disabled="chunkPage >= chunkPages" @click="showChunks(chunkPage + 1)">下一页</button>
            </nav>
          </ApiState>
        </section>

        <section v-else class="panel versions-panel">
          <div class="chunks-head">
            <div>
              <span class="eyebrow">Version ledger</span>
              <h2>版本历史</h2>
              <p>替代原件、回滚或差异对比都只创建新候选稿，不覆盖线上版本；历史引用保留其当时的版本。</p>
            </div>
            <StatusChip :label="auth.isPreview ? '历史版本只读' : '差异对比 · 恢复为新候选'" tone="neutral" />
          </div>
          <div v-if="!auth.isPreview" class="version-compare-bar" data-testid="version-compare-bar">
            <label class="field">
              <span>基准版本</span>
              <select v-model="diffFromNo" class="select" aria-label="对比基准版本" @change="invalidateDiff">
                <option v-for="version in versionsResult.data.value ?? []" :key="version.id" :value="String(version.versionNo)">
                  v{{ version.versionNo }}
                </option>
              </select>
            </label>
            <label class="field">
              <span>目标版本</span>
              <select v-model="diffToNo" class="select" aria-label="对比目标版本" @change="invalidateDiff">
                <option v-for="version in versionsResult.data.value ?? []" :key="version.id" :value="String(version.versionNo)">
                  v{{ version.versionNo }}
                </option>
              </select>
            </label>
            <button type="button" class="btn btn-primary btn-sm" :disabled="diffLoading || !diffFromNo || !diffToNo || diffFromNo === diffToNo" @click="loadDiff()">
              {{ diffLoading ? '差异加载中…' : '加载差异' }}
            </button>
          </div>
          <ApiState :state="versionsResult.state" :api-ids="['API-046']" :hint="'文档版本列表加载失败，请重试。'" @retry="versionsResult.reload">
            <div class="table-scroll">
              <table v-if="versionsResult.data.value?.length" class="data-table">
                <thead>
                  <tr>
                    <th>版本</th>
                    <th>解析状态</th>
                    <th>时间</th>
                    <th>说明</th>
                    <th>版本号</th>
                    <th v-if="!auth.isPreview">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="version in versionsResult.data.value" :key="version.id">
                    <td>
                      <strong>{{ version.label }}</strong>
                      <small v-if="version.publishedAt" class="cell-sub">已发布记录：{{ campusTime(version.publishedAt) }}</small>
                    </td>
                    <td>
                      <template v-if="auth.isPreview">
                        <StatusChip
                          :label="previewPublishLabel(version.status)"
                          :tone="previewPublishTone(version.status)"
                        />
                      </template>
                      <template v-else>
                        <StatusChip :label="versionParseLabel(version.status)" :tone="versionParseTone(version.status)" />
                        <small v-if="version.stage || version.progress != null" class="cell-sub">
                          {{ version.stage || '—' }}<template v-if="version.progress != null"> · {{ version.progress }}%</template>
                        </small>
                      </template>
                    </td>
                    <td class="cell-muted">{{ campusTime(version.createdAt) }}</td>
                    <td>{{ version.note || '—' }}</td>
                    <td class="mono">v{{ version.versionNo }}</td>
                    <td v-if="!auth.isPreview">
                      <div class="version-actions">
                        <button type="button" class="btn btn-ghost btn-sm" @click="compareVersion(version)">
                          对比
                        </button>
                        <button
                          type="button"
                          class="btn btn-ghost btn-sm"
                          :disabled="version.status !== 'ready' || rollingBackNo != null"
                          :title="
                            version.status !== 'ready'
                              ? '仅解析就绪（ready）的版本可恢复为新候选'
                              : version.versionNo === document?.versionNo
                                ? '当前候选版本；恢复将复制生成更大版本号的新候选稿'
                                : '从该历史版本复制生成版本号更大的新候选稿'
                          "
                          @click="rollbackVersion(version)"
                        >
                          {{ rollingBackNo === version.versionNo ? '恢复中…' : '恢复为新候选' }}
                        </button>
                        <small v-if="version.status !== 'ready'" class="version-hint">仅 ready 可恢复</small>
                        <small
                          v-else-if="version.versionNo === document?.versionNo"
                          class="version-hint"
                        >
                          当前候选版本；恢复将生成更大版本号的新候选
                        </small>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="empty-block">
                <AppIcon name="clock" :size="30" class="empty-block__icon" />
                <h3>暂无历史版本</h3>
              </div>
            </div>
          </ApiState>
          <section
            v-if="!auth.isPreview && (diffLoading || diffError || diffData)"
            class="version-diff-panel"
            data-testid="version-diff"
          >
            <div class="diff-head">
              <h3>
                版本差异
                <template v-if="diffData">v{{ diffData.fromVersionNo }} → v{{ diffData.toVersionNo }}</template>
              </h3>
              <span v-if="diffLoading" role="status">版本差异加载中…</span>
            </div>
            <p v-if="diffError && !diffLoading" class="diff-error" role="alert">{{ diffError }}</p>
            <template v-if="diffData">
              <div class="diff-summary">
                <span>新增 {{ diffData.added.length }}</span>
                <span>删除 {{ diffData.removed.length }}</span>
                <span>变化 {{ diffData.changed.length }}</span>
              </div>
              <p class="diff-faq" data-testid="diff-faq">
                <template v-if="diffData.faqComparisonAvailable && diffData.relatedFaqCount != null">
                  基准版本 v{{ diffData.fromVersionNo }} 关联 FAQ：{{ diffData.relatedFaqCount }} 条
                </template>
                <template v-else>
                  FAQ 关联数暂不可用，请稍后重试
                  <small v-if="diffData.faqUnavailableReason">（{{ diffData.faqUnavailableReason }}）</small>
                </template>
              </p>
              <p
                v-if="!diffData.added.length && !diffData.removed.length && !diffData.changed.length"
                class="version-hint"
              >
                两个版本的块内容无差异。
              </p>
              <section v-if="diffData.added.length" class="diff-group" data-testid="diff-added">
                <h4>新增块（{{ diffData.added.length }}）</h4>
                <div
                  v-for="(chunk, index) in diffData.added"
                  :key="`added-${chunk.id}-${index}`"
                  class="diff-item"
                >
                  <div class="diff-item-head">
                    <strong>#{{ chunk.chunkIndex ?? index + 1 }}</strong>
                    <span>{{ chunk.sectionTitle || '未命名章节' }}</span>
                  </div>
                  <p>{{ diffText(`added-${index}`, chunk.content) }}</p>
                  <button
                    v-if="canExpandDiff(chunk.content)"
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="toggleDiff(`added-${index}`)"
                  >
                    {{ isDiffExpanded(`added-${index}`) ? '收起内容' : '展开内容' }}
                  </button>
                </div>
              </section>
              <section v-if="diffData.removed.length" class="diff-group" data-testid="diff-removed">
                <h4>删除块（{{ diffData.removed.length }}）</h4>
                <div
                  v-for="(chunk, index) in diffData.removed"
                  :key="`removed-${chunk.id}-${index}`"
                  class="diff-item"
                >
                  <div class="diff-item-head">
                    <strong>#{{ chunk.chunkIndex ?? index + 1 }}</strong>
                    <span>{{ chunk.sectionTitle || '未命名章节' }}</span>
                  </div>
                  <p>{{ diffText(`removed-${index}`, chunk.content) }}</p>
                  <button
                    v-if="canExpandDiff(chunk.content)"
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="toggleDiff(`removed-${index}`)"
                  >
                    {{ isDiffExpanded(`removed-${index}`) ? '收起内容' : '展开内容' }}
                  </button>
                </div>
              </section>
              <section v-if="diffData.changed.length" class="diff-group" data-testid="diff-changed">
                <h4>变化块（{{ diffData.changed.length }}）</h4>
                <div
                  v-for="(change, index) in diffData.changed"
                  :key="`changed-${change.chunkIndex ?? index}-${index}`"
                  class="diff-item"
                >
                  <div class="diff-item-head">
                    <strong>#{{ change.chunkIndex ?? index + 1 }}</strong>
                    <span>变化前 → 变化后</span>
                  </div>
                  <p v-if="change.changedFields.length" class="version-hint">
                    变更字段：{{ change.changedFields.map(chunkDiffFieldLabel).join('、') }}
                  </p>
                  <p
                    v-if="positionChangeText(change)"
                    class="version-hint diff-position-change"
                    data-testid="diff-position-change"
                  >
                    位置差异：{{ positionChangeText(change) }}
                  </p>
                  <div class="diff-side">
                    <small>变化前</small>
                    <p>{{ change.from ? diffText(`changed-${index}-from`, change.from.content) : '（无）' }}</p>
                    <button
                      v-if="change.from && canExpandDiff(change.from.content)"
                      type="button"
                      class="btn btn-ghost btn-sm"
                      @click="toggleDiff(`changed-${index}-from`)"
                    >
                      {{ isDiffExpanded(`changed-${index}-from`) ? '收起内容' : '展开内容' }}
                    </button>
                  </div>
                  <div class="diff-side">
                    <small>变化后</small>
                    <p>{{ change.to ? diffText(`changed-${index}-to`, change.to.content) : '（无）' }}</p>
                    <button
                      v-if="change.to && canExpandDiff(change.to.content)"
                      type="button"
                      class="btn btn-ghost btn-sm"
                      @click="toggleDiff(`changed-${index}-to`)"
                    >
                      {{ isDiffExpanded(`changed-${index}-to`) ? '收起内容' : '展开内容' }}
                    </button>
                  </div>
                </div>
              </section>
              <section class="diff-policy" data-testid="diff-policy">
                <h4>政策字段差异</h4>
                <ul v-if="policyDiffEntries(diffData.policyDiff).length">
                  <li
                    v-for="entry in policyDiffEntries(diffData.policyDiff)"
                    :key="entry.field"
                  >
                    <strong>{{ policyFieldLabel(entry.field) }}</strong>
                    <span>
                      {{ formatPolicyValue(entry.field, entry.from) }} → {{ formatPolicyValue(entry.field, entry.to) }}
                    </span>
                  </li>
                </ul>
                <p v-else class="version-hint">政策字段无差异。</p>
              </section>
            </template>
          </section>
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
          <input v-model="chunkEditReason" maxlength="500" class="input" type="text" placeholder="例如：修正 OCR 识别错字，核对原文第 3 页" />
        </label>
      </div>
      <template #footer>
        <button type="button" class="btn btn-ghost btn-sm" @click="chunkDialogOpen = false">取消</button>
        <button type="button" class="btn btn-primary btn-sm" :disabled="savingChunk" @click="saveChunkEdit">{{ savingChunk ? '保存中…' : '保存候选分块' }}</button>
      </template>
    </ElDialog>

    <ChunkAddDialog
      v-model="addChunkOpen"
      :source-text="addChunkSourceText"
      :source-loading="addChunkLoadingSource"
      :source-error="addChunkSourceError"
      :submitting="addChunkSubmitting"
      :error="addChunkError"
      @retry-source="loadAddChunkSource"
      @submit="submitChunkAdd"
    />

    <ChunkMergeDialog
      v-model="mergeDialogOpen"
      :chunks="selectedChunks"
      :submitting="mergeSubmitting"
      :error="mergeError"
      @submit="submitChunkMerge"
    />

    <ChunkSplitDialog
      v-model="splitDialogOpen"
      :chunk="splitTarget"
      :submitting="splitSubmitting"
      :error="splitError"
      @submit="submitChunkSplit"
    />

    <div
      v-if="publishDialogOpen && document"
      class="rollback-modal-backdrop"
      data-testid="publish-backdrop"
      @click.self="closePublishDialog"
      @keydown.esc.stop="closePublishDialog"
    >
      <section
        class="rollback-modal publish-modal panel panel-pad"
        role="dialog"
        aria-modal="true"
        aria-labelledby="publish-dialog-title"
        tabindex="-1"
        data-testid="publish-dialog"
      >
        <div class="panel-heading">
          <div>
            <span class="eyebrow">Publish confirmation</span>
            <h2 id="publish-dialog-title">确认发布当前候选稿</h2>
            <p>候选版本 v{{ document.versionNo }} · {{ DOC_KIND_LABELS[publishDocKind] }}</p>
          </div>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            aria-label="关闭发布确认"
            :disabled="actionBusy === 'publish'"
            @click="closePublishDialog"
          >
            关闭
          </button>
        </div>

        <p
          v-if="publishErrorSummary"
          class="publish-error-banner"
          role="alert"
          data-testid="publish-error-summary"
        >
          {{ publishErrorSummary }}
        </p>

        <div v-if="publishIsForm" class="publish-form-notice" data-testid="publish-form-notice">
          <strong>空白表单模板说明</strong>
          <p>仅作空白模板供学生下载，不作为政策依据，不会进入 AI 问答检索。</p>
        </div>

        <dl class="publish-meta-summary" data-testid="publish-meta-summary">
          <div>
            <dt>内容类型</dt>
            <dd>{{ DOC_KIND_LABELS[publishDocKind] }}</dd>
          </div>
          <div>
            <dt>发文机构</dt>
            <dd>{{ document.issuer || '—' }}</dd>
          </div>
          <div class="publish-meta-wide">
            <dt>原文来源 URL</dt>
            <dd
              :class="{ 'publish-invalid-text': !publishHasValidSourceUrl }"
              data-testid="publish-summary-sourceUrl"
            >
              {{ document.sourceUrl || '未填写' }}
            </dd>
            <small
              v-if="publishFieldErrors.sourceUrl"
              class="field-error"
              role="alert"
              data-testid="publish-field-error-sourceUrl"
            >{{ publishFieldErrors.sourceUrl }}</small>
          </div>
          <div v-if="!publishIsForm">
            <dt>发布/印发日期</dt>
            <dd :class="{ 'publish-invalid-text': !publishHasIssuedOn }" data-testid="publish-summary-issuedOn">
              {{ document.issuedOn || '未填写' }}
            </dd>
            <small
              v-if="publishFieldErrors.issuedOn"
              class="field-error"
              role="alert"
              data-testid="publish-field-error-issuedOn"
            >{{ publishFieldErrors.issuedOn }}</small>
          </div>
          <div v-if="!publishIsForm">
            <dt>有效期</dt>
            <dd data-testid="publish-summary-validTo">
              {{
                document.policy.validTo
                  ? `已设置失效日期：${document.policy.validTo}`
                  : '未设置失效日期'
              }}
            </dd>
          </div>
          <div class="publish-meta-wide">
            <dt>适用范围</dt>
            <dd data-testid="publish-summary-scope">{{ publishScopeSummary }}</dd>
          </div>
        </dl>

        <div
          v-if="publishHardBlockers.length"
          class="publish-hard-blocker"
          data-testid="publish-hard-blockers"
        >
          <ul>
            <li v-for="reason in publishHardBlockers" :key="reason">{{ reason }}</li>
          </ul>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            data-testid="publish-go-edit-metadata"
            @click="goEditMetadataFromPublish"
          >
            去编辑元数据补全
          </button>
        </div>

        <div
          v-if="publishPageGateBlocked"
          class="publish-no-text-warning"
          data-testid="publish-no-text-warning"
          role="region"
          aria-label="无文本页人工确认"
        >
          <p class="publish-no-text-message">
            检测到第 {{ publishNoTextPagesLabel || '未标注' }} 页未提取到正文文本（可能是扫描附表，也可能是正当空白/封面页）。请先预览原文核对这些页；确认没有遗漏政策内容后再勾选下方确认。
          </p>
          <div class="publish-no-text-actions">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              data-testid="publish-check-no-text-pages"
              :disabled="actionBusy === 'publish'"
              @click="goReviewNoTextChunksFromPublish"
            >
              前往分块审核核对提取内容
            </button>
            <a
              v-if="publishHasValidSourceUrl && document.sourceUrl"
              :href="document.sourceUrl"
              target="_blank"
              rel="noopener"
              class="btn btn-ghost btn-sm"
              data-testid="publish-source-url-link"
            >
              打开来源网页核对原文
            </a>
          </div>
          <label
            class="publish-check-item"
            :class="{ 'is-invalid': publishFieldErrors.confirmNoTextPages }"
          >
            <input
              v-model="publishConfirmNoTextPages"
              type="checkbox"
              data-testid="publish-no-text-check"
              :disabled="actionBusy === 'publish'"
            />
            <span>我已核对上述页面，确认无漏政策内容</span>
          </label>
          <small
            v-if="publishFieldErrors.confirmNoTextPages"
            class="field-error publish-inline-error"
            role="alert"
            data-testid="publish-field-error-confirmNoTextPages"
          >{{ publishFieldErrors.confirmNoTextPages }}</small>
          <textarea
            v-model="publishConfirmReason"
            class="textarea"
            rows="2"
            aria-label="无文本页确认原因"
            maxlength="500"
            placeholder="必填：说明人工核对了哪些页、为何确认无漏"
            :disabled="actionBusy === 'publish'"
          ></textarea>
          <small
            v-if="publishFieldErrors.confirmReason"
            class="field-error publish-inline-error"
            role="alert"
            data-testid="publish-field-error-confirmReason"
          >{{ publishFieldErrors.confirmReason }}</small>
        </div>

        <div class="publish-confirm-checks">
          <template v-if="!publishIsForm">
            <label class="publish-check-item" :class="{ 'is-invalid': publishFieldErrors.validTo }">
              <input
                v-model="longTermValidConfirmed"
                type="checkbox"
                data-testid="publish-long-term-check"
                :disabled="actionBusy === 'publish'"
              />
              <span>确认本文件长期有效（未设置失效日期时必选）</span>
            </label>
            <small
              v-if="publishFieldErrors.validTo"
              class="field-error publish-inline-error"
              role="alert"
              data-testid="publish-field-error-validTo"
            >{{ publishFieldErrors.validTo }}</small>
          </template>
          <label class="publish-check-item" :class="{ 'is-invalid': publishFieldErrors.scopeVerified }">
            <input
              v-model="scopeVerified"
              type="checkbox"
              data-testid="publish-scope-check"
              :disabled="actionBusy === 'publish'"
            />
            <span>
              {{
                publishIsForm
                  ? '确认本表非个人名单、不含敏感个人信息，且来源已核对'
                  : '已核对适用人群、年级、校区（未勾选的范围代表不限定）'
              }}
            </span>
          </label>
          <small
            v-if="publishFieldErrors.scopeVerified"
            class="field-error publish-inline-error"
            role="alert"
            data-testid="publish-field-error-scopeVerified"
          >{{ publishFieldErrors.scopeVerified }}</small>
        </div>

        <ul
          v-if="publishMissingChecklist.length"
          class="publish-missing-list"
          data-testid="publish-missing-hints"
        >
          <li v-for="reason in publishMissingChecklist" :key="reason">{{ reason }}</li>
        </ul>

        <div class="form-actions publish-modal-actions">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="actionBusy === 'publish'"
            @click="closePublishDialog"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            data-testid="publish-confirm"
            :disabled="publishConfirmDisabled"
            @click="confirmPublish"
          >
            {{ actionBusy === 'publish' ? '发布中…' : '确认发布' }}
          </button>
        </div>
      </section>
    </div>

    <div
      v-if="rollbackDialogOpen && rollbackTargetVersion"
      class="rollback-modal-backdrop"
      data-testid="rollback-backdrop"
      @click.self="closeRollbackDialog"
      @keydown.esc.stop="closeRollbackDialog"
    >
      <section
        class="rollback-modal panel panel-pad"
        role="dialog"
        aria-modal="true"
        aria-labelledby="rollback-dialog-title"
        tabindex="-1"
        data-testid="rollback-dialog"
      >
        <div class="panel-heading">
          <div>
            <span class="eyebrow">Rollback confirmation</span>
            <h2 id="rollback-dialog-title">确认恢复为新候选</h2>
            <p>将从目标历史版本复制生成更大版本号的新候选稿，不会改写旧版本或直接发布线上版本。</p>
          </div>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            aria-label="关闭回滚确认"
            :disabled="rollingBackNo != null"
            @click="closeRollbackDialog"
          >
            关闭
          </button>
        </div>

        <dl class="rollback-version-grid" data-testid="rollback-versions">
          <div>
            <dt>目标版本</dt>
            <dd>
              v{{ rollbackTargetVersion.versionNo }}
              <small>{{ rollbackTargetVersion.label }}</small>
            </dd>
          </div>
          <div>
            <dt>当前线上版本</dt>
            <dd>{{ document?.publishedVersionNo != null ? `v${document.publishedVersionNo}` : '未发布' }}</dd>
          </div>
          <div>
            <dt>当前候选版本</dt>
            <dd>{{ document?.versionNo != null ? `v${document.versionNo}` : '—' }}</dd>
          </div>
        </dl>

        <section class="rollback-diff-box" data-testid="rollback-diff" :aria-busy="rollbackDiffLoading">
          <div class="diff-head">
            <h3>差异摘要</h3>
            <span v-if="rollbackCompareInfo" data-testid="rollback-diff-direction">
              对比方向：v{{ rollbackCompareInfo.fromNo }}（{{ rollbackCompareInfo.sourceLabel }}）→
              v{{ rollbackCompareInfo.toNo }}（目标版本）
            </span>
          </div>
          <p
            v-if="rollbackDiffNotice && rollbackDiffStale"
            class="rollback-stale-hint"
            role="status"
            data-testid="rollback-diff-stale"
          >
            {{ rollbackDiffNotice }}
          </p>
          <p v-if="rollbackDiffLoading" role="status" data-testid="rollback-diff-loading">差异摘要加载中…</p>
          <div v-else-if="rollbackDiffError" class="diff-error" data-testid="rollback-diff-error">
            <p>差异摘要暂不可用（{{ rollbackDiffError }}）</p>
            <button type="button" class="btn btn-ghost btn-sm" @click="loadRollbackDiff">重新加载差异</button>
          </div>
          <template v-else-if="rollbackDiff">
            <div class="diff-summary" data-testid="rollback-diff-counts">
              <span>新增块数：{{ rollbackDiff.added.length }}</span>
              <span>删除块数：{{ rollbackDiff.removed.length }}</span>
              <span>改动块数：{{ rollbackDiff.changed.length }}</span>
            </div>
            <p class="version-hint" data-testid="rollback-diff-brief">
              差异摘要：v{{ rollbackDiff.fromVersionNo }} → v{{ rollbackDiff.toVersionNo }} 将新增
              {{ rollbackDiff.added.length }} 块、删除 {{ rollbackDiff.removed.length }} 块、改动
              {{ rollbackDiff.changed.length }} 块，政策/适用范围变更
              {{ policyDiffEntries(rollbackDiff.policyDiff).length }} 项。
            </p>
            <div class="diff-policy rollback-policy-diff" data-testid="rollback-policy-diff">
              <h4>适用范围差异</h4>
              <ul v-if="policyDiffEntries(rollbackDiff.policyDiff).length">
                <li v-for="entry in policyDiffEntries(rollbackDiff.policyDiff)" :key="entry.field">
                  <strong>{{ policyFieldLabel(entry.field) }}</strong>
                  <span>
                    {{ formatPolicyValue(entry.field, entry.from) }} → {{ formatPolicyValue(entry.field, entry.to) }}
                  </span>
                </li>
              </ul>
              <p v-else class="version-hint">适用范围/政策字段无差异。</p>
            </div>
          </template>
          <p class="rollback-faq" data-testid="rollback-faq">
            <template v-if="rollbackDiffLoading">
              受影响 FAQ：差异摘要加载中…
            </template>
            <template v-else-if="rollbackDiffError">
              受影响 FAQ 统计暂不可用，请重试差异加载
            </template>
            <template v-else-if="rollbackDiff && rollbackDiff.faqComparisonAvailable && rollbackDiff.relatedFaqCount != null">
              基准版本 v{{ rollbackDiff.fromVersionNo }} 关联 FAQ：{{ rollbackDiff.relatedFaqCount }} 条（切换后需复核）
            </template>
            <template v-else-if="rollbackDiff">
              受影响 FAQ 统计暂不可用
            </template>
          </p>
        </section>

        <div v-if="rollbackError" class="diff-error rollback-submit-error" role="alert" data-testid="rollback-error">
          {{ rollbackError }}
        </div>

        <label class="field field--full rollback-reason-field">
          <span>恢复原因（必填，≤500 字）</span>
          <textarea
            v-model="rollbackReason"
            class="textarea"
            rows="3"
            maxlength="500"
            aria-label="恢复原因"
            placeholder="填写恢复原因（必填，≤500 字）"
            :disabled="rollingBackNo != null"
          ></textarea>
          <small>{{ rollbackReason.length }}/500；提交失败不会关闭窗口或清空已填原因</small>
        </label>
        <p class="version-hint">确认后复制目标历史版本的知识块快照生成新候选稿（保留人工校订正文与定位，后台校验收尾而非重切原件），线上发布指针不变，恢复后仍需另行确认发布。</p>

        <div class="form-actions">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="rollingBackNo != null"
            @click="closeRollbackDialog"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            data-testid="rollback-submit"
            :disabled="rollingBackNo != null || rollbackDiffStale"
            @click="submitRollback"
          >
            {{ rollingBackNo != null ? '提交中…' : (rollbackError ? '重试恢复' : '确认恢复为新候选') }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.metadata-fields { border: 0; padding: 0; margin: 0; min-width: 0; display: grid; gap: 1rem; }
.chunks-panel { scroll-margin-top: 5rem; }
.chunk-pagination { display: flex; justify-content: center; align-items: center; gap: 1rem; margin-top: 1rem; }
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

.policy-audiences {
  margin-bottom: 0.8rem;
}

.policy-audience-options {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem 1rem;
  margin-top: 0.35rem;
}

.policy-audience-option {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--ink-soft);
  font-size: 0.72rem;
  cursor: pointer;
}

.policy-audiences small,
.form-grid--pair .field small {
  color: var(--muted);
  font-size: 0.63rem;
  line-height: 1.5;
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

.publish-modal {
  max-height: 90vh;
  overflow-y: auto;
}

.publish-error-banner {
  margin: 0 0 0.8rem;
  padding: 0.65rem 0.8rem;
  border: 1px solid #fecaca;
  border-radius: 10px;
  color: #991b1b;
  background: #fef2f2;
  font-size: 0.78rem;
  line-height: 1.6;
}

.publish-form-notice {
  margin-bottom: 0.8rem;
  padding: 0.7rem 0.85rem;
  border: 1px solid #bfdbfe;
  border-radius: 10px;
  color: #1e40af;
  background: #eff6ff;
  font-size: 0.8rem;
}

.publish-form-notice p {
  margin: 0.25rem 0 0;
  line-height: 1.6;
}

.publish-meta-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.6rem;
  margin: 0 0 0.8rem;
}

.publish-meta-summary > div {
  padding: 0.55rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #f8f4ea;
  min-width: 0;
}

.publish-meta-wide {
  grid-column: 1 / -1;
}

.publish-meta-summary dt {
  color: var(--muted);
  font-size: 0.68rem;
}

.publish-meta-summary dd {
  margin: 0.2rem 0 0;
  color: var(--ink);
  font-size: 0.78rem;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.publish-invalid-text {
  color: var(--danger) !important;
  font-weight: 600;
}

.publish-hard-blocker {
  margin-bottom: 0.8rem;
  padding: 0.6rem 0.8rem;
  border-left: 3px solid var(--danger);
  background: #fff7f7;
  font-size: 0.76rem;
}

.publish-hard-blocker ul {
  margin: 0 0 0.5rem;
  padding-left: 1.1rem;
  color: #991b1b;
  line-height: 1.6;
}

.publish-no-text-warning {
  display: grid;
  gap: 0.55rem;
  margin-bottom: 0.8rem;
  padding: 0.7rem 0.8rem;
  border: 1px solid #f59e0b;
  border-left: 4px solid #d97706;
  border-radius: 10px;
  background: #fffbeb;
}

.publish-no-text-message {
  margin: 0;
  color: #78350f;
  font-size: 0.78rem;
  font-weight: 600;
  line-height: 1.6;
}

.publish-no-text-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.publish-no-text-warning .publish-check-item {
  background: #ffffff;
}

.publish-confirm-checks {
  display: grid;
  gap: 0.55rem;
  margin-bottom: 0.7rem;
}

.publish-check-item {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.6rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fffdf8;
  cursor: pointer;
  font-size: 0.8rem;
  line-height: 1.5;
}

.publish-check-item.is-invalid {
  border-color: #fca5a5;
  background: #fff5f5;
}

.publish-check-item input {
  margin-top: 0.2rem;
  flex: none;
}

.field-error,
.publish-inline-error,
.publish-modal .field-error,
.metadata-form-error {
  color: var(--danger);
  font-weight: 600;
  font-size: 0.7rem;
  line-height: 1.5;
}

.publish-missing-list {
  margin: 0 0 0.8rem;
  padding: 0.55rem 0.7rem 0.55rem 1.5rem;
  border-radius: 10px;
  color: #92400e;
  background: #fffbeb;
  font-size: 0.74rem;
  line-height: 1.6;
}

.publish-modal-actions {
  justify-content: flex-end;
}

@media (max-width: 640px) {
  .publish-meta-summary {
    grid-template-columns: 1fr;
  }

  .publish-meta-wide {
    grid-column: auto;
  }
}

.rollback-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: grid;
  place-items: center;
  padding: 1rem;
  background: rgb(30 37 33 / 42%);
}

.rollback-modal {
  width: min(44rem, 96vw);
  max-height: 88vh;
  overflow-y: auto;
  background: #fffdf8;
  box-shadow: var(--shadow-lg, 0 18px 44px rgb(30 37 33 / 20%));
}

.rollback-version-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.6rem;
  margin: 0 0 0.8rem;
}

.rollback-version-grid > div {
  padding: 0.6rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #f8f4ea;
}

.rollback-version-grid dt {
  color: var(--muted);
  font-size: 0.64rem;
}

.rollback-version-grid dd {
  margin: 0.2rem 0 0;
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 0.88rem;
  font-weight: 700;
}

.rollback-version-grid dd small {
  display: block;
  margin-top: 0.15rem;
  color: var(--muted);
  font-family: inherit;
  font-size: 0.6rem;
  font-weight: 400;
}

.rollback-diff-box {
  margin-bottom: 0.8rem;
  padding: 0.75rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffef9;
}

.rollback-faq {
  margin: 0.6rem 0 0;
  color: var(--ink-soft);
  font-size: 0.68rem;
  line-height: 1.6;
}

.rollback-stale-hint {
  margin: 0 0 0.6rem;
  padding: 0.5rem 0.65rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.66rem;
  line-height: 1.6;
}

.rollback-submit-error {
  margin-bottom: 0.75rem;
  line-height: 1.6;
}

.rollback-reason-field {
  margin-bottom: 0.4rem;
}

.rollback-reason-field small {
  color: var(--muted);
  font-size: 0.62rem;
}

@media (max-width: 640px) {
  .rollback-version-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 1000px) {
  .overview-grid {
    grid-template-columns: 1fr;
  }
}

.version-compare-bar {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 0.6rem;
  margin-bottom: 0.8rem;
  padding: 0.7rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fffdf8;
}

.version-compare-bar .field {
  min-width: 8rem;
  margin: 0;
}

.version-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.25rem;
  min-width: 9.5rem;
}

.version-hint {
  display: block;
  color: var(--muted);
  font-size: 0.61rem;
  line-height: 1.5;
}

.version-diff-panel {
  margin-top: 1rem;
  padding: 0.85rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffdf8;
}

.diff-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.7rem;
  margin-bottom: 0.55rem;
}

.diff-head h3 {
  font-size: 0.86rem;
}

.diff-head span {
  color: var(--muted);
  font-size: 0.64rem;
}

.diff-error {
  padding: 0.55rem 0.65rem;
  border: 1px solid #e2b6ab;
  border-radius: 8px;
  color: var(--danger);
  background: #fff7f4;
  font-size: 0.68rem;
}

.diff-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.5rem;
}

.diff-summary span {
  padding: 0.22rem 0.5rem;
  border-radius: 99px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.64rem;
}

.diff-faq {
  margin-bottom: 0.7rem;
  color: var(--muted);
  font-size: 0.66rem;
  line-height: 1.6;
}

.diff-group,
.diff-policy {
  margin-top: 0.8rem;
  padding-top: 0.65rem;
  border-top: 1px solid var(--line);
}

.diff-group h4,
.diff-policy h4 {
  margin-bottom: 0.45rem;
  font-size: 0.75rem;
}

.diff-item {
  margin-bottom: 0.45rem;
  padding: 0.55rem 0.65rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fffef9;
  font-size: 0.67rem;
}

.diff-item-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.25rem;
}

.diff-item-head strong {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 0.65rem;
}

.diff-item p {
  color: var(--ink-soft);
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.diff-side {
  margin-top: 0.35rem;
}

.diff-side small {
  display: block;
  margin-bottom: 0.12rem;
  color: var(--muted);
  font-size: 0.6rem;
}

.diff-policy ul {
  display: grid;
  gap: 0.35rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.diff-policy li {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  align-items: baseline;
  font-size: 0.67rem;
}

.diff-policy li strong {
  color: var(--ink);
}

.diff-policy li span {
  color: var(--ink-soft);
  overflow-wrap: anywhere;
}

.chunk-ops-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.chunk-ops-disabled-reason {
  color: var(--ink-soft);
  font-size: 0.82rem;
}

.chunk-merge-tray {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  margin: 0.5rem 0 0.75rem;
  padding: 0.6rem 0.8rem;
  border: 1px solid var(--line, #dbe3ef);
  border-radius: 0.6rem;
  background: rgba(47, 111, 237, 0.05);
  font-size: 0.86rem;
}

.chunk-select-box {
  display: flex;
  align-items: center;
  justify-content: center;
}

.chunk-item__actions {
  flex-wrap: wrap;
}

:deep(.chunk-ops-dialog) {
  display: flex;
  flex-direction: column;
  gap: 0.8rem;
}

:deep(.chunk-ops-source) {
  width: 100%;
  min-height: 9rem;
  resize: vertical;
  font-family: inherit;
  line-height: 1.7;
  white-space: pre-wrap;
}

:deep(.chunk-ops-preview) {
  border: 1px solid var(--line, #dbe3ef);
  border-radius: 0.6rem;
  padding: 0.6rem 0.75rem;
  background: #f8fafc;
}

:deep(.chunk-ops-preview__head) {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  font-size: 0.82rem;
  color: var(--ink-soft);
  margin-bottom: 0.4rem;
}

:deep(.chunk-ops-preview__text) {
  margin: 0;
  max-height: 9rem;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: inherit;
  font-size: 0.88rem;
  line-height: 1.6;
}

:deep(.chunk-ops-meta) {
  display: flex;
  gap: 0.6rem;
  align-items: center;
  font-size: 0.86rem;
  color: var(--ink-soft);
}

:deep(.chunk-split-slider) {
  width: 100%;
}

:deep(.chunk-split-previews) {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.65rem;
}

:deep(.chunk-merge-list) {
  margin: 0;
  padding-left: 1.2rem;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

:deep(.chunk-merge-list li) {
  display: flex;
  gap: 0.55rem;
  align-items: baseline;
}

:deep(.chunk-merge-list small) {
  color: var(--ink-soft);
}

:deep(.chunk-ops-error) {
  color: #b42318;
  background: #fef3f2;
  border: 1px solid #fecdca;
  border-radius: 0.5rem;
  padding: 0.5rem 0.65rem;
  font-size: 0.85rem;
}

:deep(.chunk-ops-warning) {
  color: #92400e;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 0.5rem;
  padding: 0.45rem 0.65rem;
  font-size: 0.84rem;
}

:deep(.chunk-ops-status) {
  color: var(--ink-soft);
  font-size: 0.86rem;
  padding: 0.75rem 0;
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
