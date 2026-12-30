import { extractItems } from '@/api/adapters'
import { apiGet } from '@/api/http'

// 供需要跨页匹配已选条目或引用顺序的列表使用。首批总数限定本次读取范围。
export async function collectPages(path: string, size = 100, current = () => true) {
  const rows: Record<string, unknown>[] = []
  const separator = path.includes('?') ? '&' : '?'
  let total = 0
  for (let page = 1; current(); page++) {
    const payload = await apiGet<{ total?: number }>(`${path}${separator}page=${page}&pageSize=${size}`)
    if (!current()) return []
    const batch = extractItems<Record<string, unknown>>(payload)
    if (page === 1) total = payload.total ?? batch.length
    rows.push(...batch)
    if (!batch.length || rows.length >= total) break
  }
  return rows
}
