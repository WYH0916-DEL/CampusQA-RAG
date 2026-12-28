import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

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

function sortRecents(items: RecentSession[]): RecentSession[] {
  return [...items].sort(
    (a, b) => Number(b.isPinned) - Number(a.isPinned) || b.updatedAt.localeCompare(a.updatedAt),
  )
}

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

export const useRecentSessionsStore = defineStore('recentSessions', () => {
  const auth = useAuthStore()
  const realRecents = ref<RecentSession[]>([])
  let generation = 0

  // 同步作废在途请求，即便同一账号退出后立即重新登录也不能接收旧响应。
  watch(
    [() => auth.user?.id, () => auth.token, () => auth.isPreview],
    () => {
      generation += 1
      realRecents.value = []
    },
    { flush: 'sync' },
  )

  const recentSessions = computed<RecentSession[]>(() => {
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
    if (!auth.user || !auth.token) return []
    return sortRecents(realRecents.value).slice(0, RECENT_LIMIT)
  })

  /** 按"7 天内 / 30 天内 / 更早"分组，空组不返回；无法解析日期的会话归入"更早"。 */
  const recentSessionGroups = computed<RecentSessionGroup[]>(() => {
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

  async function refreshRecentSessions(): Promise<void> {
    const owner = auth.user?.id
    if (!owner || !auth.token || auth.isPreview) return
    const request = ++generation
    try {
      const payload = await apiGet<unknown>('/chat/sessions?page=1&pageSize=20')
      const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
      const items = Array.isArray(record.items) ? record.items : []
      if (request !== generation || auth.user?.id !== owner) return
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
      if (request === generation) realRecents.value = []
    }
  }

  return { realRecents, recentSessions, recentSessionGroups, refreshRecentSessions }
})
