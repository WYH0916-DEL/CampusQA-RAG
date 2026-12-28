import { computed, ref } from 'vue'

import { apiGet } from '@/api/http'
import { previewSessions } from '@/stores/previewChat'
import { useAuthStore } from '@/stores/auth'
import type { ChatSession } from '@/types/domain'

export interface RecentSession {
  id: string
  title: string
  isPinned: boolean
  updatedAt: string
}

const RECENT_LIMIT = 8

const realRecents = ref<RecentSession[]>([])

function sortRecents(items: RecentSession[]): RecentSession[] {
  return [...items].sort(
    (a, b) => Number(b.isPinned) - Number(a.isPinned) || b.updatedAt.localeCompare(a.updatedAt),
  )
}

export const recentSessions = computed<RecentSession[]>(() => {
  const auth = useAuthStore()
  if (auth.isPreview) {
    return sortRecents(
      previewSessions.value.map((session: ChatSession) => ({
        id: session.id,
        title: session.title,
        isPinned: session.isPinned,
        updatedAt: session.updatedAt,
      })),
    ).slice(0, RECENT_LIMIT)
  }
  return sortRecents(realRecents.value).slice(0, RECENT_LIMIT)
})

function parseSessionTime(value: string): number | null {
  if (!value) return null
  const normalized = value.includes('T') ? value : value.replace(' ', 'T')
  const time = Date.parse(normalized)
  return Number.isFinite(time) ? time : null
}

export interface RecentSessionGroup {
  label: string
  items: RecentSession[]
}

/** 按"7 天内 / 30 天内 / 更早"分组，空组不返回；无法解析日期的会话归入"更早"。 */
export const recentSessionGroups = computed<RecentSessionGroup[]>(() => {
  const DAY = 24 * 3600 * 1000
  const now = Date.now()
  const buckets: RecentSessionGroup[] = [
    { label: '7 天内', items: [] },
    { label: '30 天内', items: [] },
    { label: '更早', items: [] },
  ]
  for (const item of recentSessions.value) {
    const time = parseSessionTime(item.updatedAt)
    const age = time === null ? null : now - time
    if (age !== null && age <= 7 * DAY) buckets[0]?.items.push(item)
    else if (age !== null && age <= 30 * DAY) buckets[1]?.items.push(item)
    else buckets[2]?.items.push(item)
  }
  return buckets.filter((group) => group.items.length > 0)
})

/**
 * 拉取侧栏"最近会话"。失败时静默保留旧数据——侧栏是辅助导航，不应打断主流程。
 */
export async function refreshRecentSessions(): Promise<void> {
  const auth = useAuthStore()
  if (auth.isPreview) return
  try {
    const payload = await apiGet<unknown>('/chat/sessions?page=1&pageSize=20')
    const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
    const items = Array.isArray(record.items) ? record.items : []
    realRecents.value = items
      .map((item) => {
        const session = item && typeof item === 'object' ? (item as Record<string, unknown>) : {}
        if (typeof session.id !== 'string' || !session.id) return null
        return {
          id: session.id,
          title: typeof session.title === 'string' && session.title ? session.title : '未命名会话',
          isPinned: Boolean(session.isPinned),
          updatedAt: typeof session.updatedAt === 'string' ? session.updatedAt : '',
        }
      })
      .filter((item): item is RecentSession => item !== null)
  } catch {
    // 静默失败：保留旧列表
  }
}
