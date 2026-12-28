import { apiGet } from '@/api/http'
import type { KbDocumentItem, KbOption, KbSearchItem } from '@/types/domain'
import { parseDocKind } from '@/utils/labels'

const MAX_INT64_ID = '9223372036854775807'

/** API-027 `GET /kb/documents` 分页响应（与后端 KbDocumentPage 对齐）。 */
export interface KbDocumentPageResult {
  items: KbDocumentItem[]
  page: number
  pageSize: number
  total: number
}

export interface KbDocumentQuery {
  deptId?: string
  topicId?: string
  page: number
  pageSize: number
}

export interface KbSearchQuery {
  q: string
  deptId?: string
  topicId?: string
  page: number
  pageSize: number
}

/** API-031 `GET /kb/search` 分页响应（与后端 KbSearchPage 对齐）。 */
export interface KbSearchPageResult {
  items: KbSearchItem[]
  page: number
  pageSize: number
  total: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 后端 IdStr 契约：1～9223372036854775807 的十进制正整数字符串。
 * 全程保持字符串传输，不转 JS Number，避免超过 2^53-1 时精度丢失。
 */
export function isKbId(value: unknown): value is string {
  if (typeof value !== 'string' || !/^[1-9]\d{0,18}$/.test(value)) return false
  return value.length < MAX_INT64_ID.length || value <= MAX_INT64_ID
}

export function firstQueryValue(value: unknown): string {
  if (typeof value === 'string') return value
  if (Array.isArray(value)) {
    const [first] = value
    return typeof first === 'string' ? first : ''
  }
  return ''
}

/** URL 查询参数清洗：非法部门/主题 ID 直接忽略，防止脏参数触发后端 422。 */
export function sanitizeKbIdQuery(value: unknown): string {
  const raw = firstQueryValue(value)
  return isKbId(raw) ? raw : ''
}

export function sanitizePageQuery(value: unknown): number {
  const raw = firstQueryValue(value)
  if (!/^[1-9]\d{0,6}$/.test(raw)) return 1
  const parsed = Number(raw)
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : 1
}

function mapOption(raw: unknown): KbOption | null {
  if (!isRecord(raw) || !isKbId(raw.id) || typeof raw.name !== 'string' || !raw.name) return null
  const option: KbOption = { id: raw.id, name: raw.name }
  if (typeof raw.sortOrder === 'number' && Number.isFinite(raw.sortOrder)) {
    option.sortOrder = raw.sortOrder
  }
  return option
}

function parseOptions(payload: unknown): KbOption[] {
  if (!Array.isArray(payload)) return []
  return payload
    .map(mapOption)
    .filter((option): option is KbOption => option !== null)
}

/** API-025 部门选项：裸数组；错误（如 503）原样抛出，由调用方决定展示方式。 */
export async function fetchDepartments(): Promise<KbOption[]> {
  return parseOptions(await apiGet<unknown>('/kb/departments'))
}

/** API-026 主题选项：裸数组；未挂载时的 501 由调用方做降级提示，不静默吞错。 */
export async function fetchTopics(): Promise<KbOption[]> {
  return parseOptions(await apiGet<unknown>('/kb/topics'))
}

function mapDocumentItem(raw: unknown): KbDocumentItem | null {
  if (!isRecord(raw) || !isKbId(raw.id) || typeof raw.title !== 'string') return null
  return {
    id: raw.id,
    title: raw.title,
    deptId: typeof raw.deptId === 'string' ? raw.deptId : '',
    deptName: typeof raw.deptName === 'string' ? raw.deptName : '',
    topicId: typeof raw.topicId === 'string' ? raw.topicId : '',
    topicName: typeof raw.topicName === 'string' ? raw.topicName : '',
    versionNo: typeof raw.versionNo === 'number' && raw.versionNo >= 1 ? raw.versionNo : 1,
    issuer: typeof raw.issuer === 'string' ? raw.issuer : null,
    docKind: parseDocKind(raw.docKind),
  }
}

/**
 * API-027 按部门/主题交集分页浏览已发布文档。
 * 仅拼接后端允许的 deptId/topicId/page/pageSize，绝不附带 q、status 等参数（否则 422）。
 */
export async function fetchKbDocuments(query: KbDocumentQuery): Promise<KbDocumentPageResult> {
  const params = new URLSearchParams()
  if (query.deptId && isKbId(query.deptId)) params.set('deptId', query.deptId)
  if (query.topicId && isKbId(query.topicId)) params.set('topicId', query.topicId)
  params.set('page', String(query.page))
  params.set('pageSize', String(query.pageSize))

  const payload = await apiGet<unknown>(`/kb/documents?${params.toString()}`)
  const record = isRecord(payload) ? payload : {}
  const items = Array.isArray(record.items)
    ? record.items
        .map(mapDocumentItem)
        .filter((item): item is KbDocumentItem => item !== null)
    : []

  return {
    items,
    page: typeof record.page === 'number' && record.page >= 1 ? record.page : query.page,
    pageSize:
      typeof record.pageSize === 'number' && record.pageSize >= 1
        ? record.pageSize
        : query.pageSize,
    total: typeof record.total === 'number' && record.total >= 0 ? record.total : items.length,
  }
}

function parseHighlights(raw: unknown): number[][] {
  if (!Array.isArray(raw)) return []
  const ranges: number[][] = []
  for (const item of raw) {
    if (!Array.isArray(item) || item.length !== 2) continue
    const [start, end] = item
    if (
      typeof start !== 'number' ||
      typeof end !== 'number' ||
      !Number.isInteger(start) ||
      !Number.isInteger(end) ||
      start < 0 ||
      end <= start
    ) {
      continue
    }
    ranges.push([start, end])
  }
  return ranges
}

function positivePage(raw: unknown): number | null {
  return typeof raw === 'number' && Number.isInteger(raw) && raw >= 1 ? raw : null
}

function mapSearchItem(raw: unknown): KbSearchItem | null {
  if (!isRecord(raw)) return null
  if (!isKbId(raw.documentId) || !isKbId(raw.chunkId)) return null
  if (typeof raw.title !== 'string' || typeof raw.snippet !== 'string') return null
  const section = typeof raw.section === 'string' && raw.section ? raw.section : raw.title
  return {
    documentId: raw.documentId,
    title: raw.title,
    chunkId: raw.chunkId,
    section,
    pageStart: positivePage(raw.pageStart),
    pageEnd: positivePage(raw.pageEnd),
    snippet: raw.snippet,
    highlights: parseHighlights(raw.highlights),
    docKind: parseDocKind(raw.docKind),
  }
}

/** API-031 全文检索：仅拼接 q/deptId/topicId/page/pageSize，返回经字段校验的安全片段 DTO。 */
export async function fetchKbSearch(query: KbSearchQuery): Promise<KbSearchPageResult> {
  const params = new URLSearchParams()
  params.set('q', query.q)
  if (query.deptId && isKbId(query.deptId)) params.set('deptId', query.deptId)
  if (query.topicId && isKbId(query.topicId)) params.set('topicId', query.topicId)
  params.set('page', String(query.page))
  params.set('pageSize', String(query.pageSize))

  const payload = await apiGet<unknown>(`/kb/search?${params.toString()}`)
  const record = isRecord(payload) ? payload : {}
  const items = Array.isArray(record.items)
    ? record.items.map(mapSearchItem).filter((item): item is KbSearchItem => item !== null)
    : []
  return {
    items,
    page: positivePage(record.page) ?? query.page,
    pageSize: positivePage(record.pageSize) ?? query.pageSize,
    total: typeof record.total === 'number' && record.total >= 0 ? record.total : items.length,
  }
}
