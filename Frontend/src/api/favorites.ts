import { apiDelete, apiGet, apiPost } from '@/api/http'
import type { FavoriteItem } from '@/types/domain'

export type FavoriteTargetType = 'message' | 'document'

/** 收藏页/按钮使用的视图模型：在通用 FavoriteItem 上保留后端 targetId 便于状态同步。 */
export interface FavoriteViewRecord extends FavoriteItem {
  targetId: string
}

export interface FavoritePageResult {
  items: FavoriteViewRecord[]
  page: number
  pageSize: number
  total: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** 将后端 RFC3339 时间转为页面既有的 YYYY-MM-DD HH:mm 展示格式。 */
export function formatSavedAt(raw: unknown): string {
  if (typeof raw !== 'string' || !raw) return ''
  const match = raw.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/)
  return match ? `${match[1]} ${match[2]}` : raw
}

/**
 * 后端契约（API-016/017）-> 前端 FavoriteItem 视图模型。
 * 契约字段：id/targetType/targetId/title/available/invalidatedAt/createdAt/sessionId/summary。
 * 失效项强制不保留摘要、原会话跳转参数，仅保留占位原因与取消入口。
 */
export function mapFavoriteItem(payload: unknown): FavoriteViewRecord {
  if (!isRecord(payload)) throw new Error('收藏数据格式异常')
  const id = typeof payload.id === 'string' ? payload.id : ''
  const targetType: FavoriteTargetType | null =
    payload.targetType === 'message' || payload.targetType === 'document'
      ? payload.targetType
      : null
  const targetId = typeof payload.targetId === 'string' ? payload.targetId : ''
  if (!id || !targetType || !targetId) {
    throw new Error('收藏数据缺少必要字段')
  }

  const available = payload.available === true
  const type = targetType === 'message' ? 'qa' : 'document'
  const invalidReason = available
    ? undefined
    : type === 'qa'
      ? '原会话已删除或回答不再可用，仅保留收藏记录'
      : '原文档已停用、删除或超出有效期，仅保留收藏记录'

  return {
    id,
    type,
    targetId,
    title: typeof payload.title === 'string' && payload.title ? payload.title : '收藏项',
    excerpt: available && typeof payload.summary === 'string' ? payload.summary : '',
    savedAt: formatSavedAt(payload.createdAt),
    valid: available,
    invalidReason,
    sessionId:
      available &&
      type === 'qa' &&
      typeof payload.sessionId === 'string' &&
      payload.sessionId
        ? payload.sessionId
        : undefined,
    documentId: type === 'document' ? targetId : undefined,
  }
}

export async function listFavorites(
  options: { targetType?: FavoriteTargetType; page?: number; pageSize?: number } = {},
): Promise<FavoritePageResult> {
  const page = options.page ?? 1
  const pageSize = Math.min(Math.max(options.pageSize ?? 100, 1), 100)
  const query = new URLSearchParams()
  if (options.targetType) query.set('targetType', options.targetType)
  query.set('page', String(page))
  query.set('pageSize', String(pageSize))
  const suffix = query.toString()

  const payload = await apiGet<unknown>(`/favorites${suffix ? `?${suffix}` : ''}`)
  if (Array.isArray(payload)) {
    const items = payload.map(mapFavoriteItem)
    return { items, page: 1, pageSize: items.length || pageSize, total: items.length }
  }
  if (!isRecord(payload) || !Array.isArray(payload.items)) {
    throw new Error('收藏列表响应格式异常')
  }
  const rawItems: unknown[] = payload.items
  return {
    items: rawItems.map(mapFavoriteItem),
    page: typeof payload.page === 'number' ? payload.page : page,
    pageSize: typeof payload.pageSize === 'number' ? payload.pageSize : pageSize,
    total: typeof payload.total === 'number' ? payload.total : rawItems.length,
  }
}

export function createIdempotencyKey(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40
  bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** 新增收藏（首次 201、已收藏 200 原项），由调用方管理幂等键生命周期。 */
export async function createFavorite(
  targetType: FavoriteTargetType,
  targetId: string,
  idempotencyKey: string,
): Promise<FavoriteViewRecord> {
  const payload = await apiPost<unknown>(
    '/favorites',
    { targetType, targetId },
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
  return mapFavoriteItem(payload)
}

/** 取消收藏（204 无响应体）。 */
export async function cancelFavorite(favoriteId: string): Promise<void> {
  await apiDelete<void>(`/favorites/${encodeURIComponent(favoriteId)}`)
}
