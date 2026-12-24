export interface HighlightSegment {
  text: string
  highlighted: boolean
}

/**
 * 将 API-031 返回的码点索引高亮区间切分为安全文本片段。
 * 使用 Array.from 按 Unicode 码点切片（与后端索引口径一致），调用方仅以文本节点渲染。
 */
export function highlightSegments(snippet: string, highlights?: number[][]): HighlightSegment[] {
  const chars = Array.from(snippet)
  if (chars.length === 0) return []
  const ranges: Array<[number, number]> = []
  for (const raw of highlights ?? []) {
    if (!Array.isArray(raw) || raw.length !== 2) continue
    const start = raw[0]
    const end = raw[1]
    if (
      typeof start !== 'number' ||
      typeof end !== 'number' ||
      !Number.isInteger(start) ||
      !Number.isInteger(end)
    ) {
      continue
    }
    const clampedStart = Math.max(0, Math.min(chars.length, start))
    const clampedEnd = Math.max(0, Math.min(chars.length, end))
    if (clampedEnd > clampedStart) ranges.push([clampedStart, clampedEnd])
  }
  if (ranges.length === 0) return [{ text: snippet, highlighted: false }]
  ranges.sort((left, right) => left[0] - right[0] || left[1] - right[1])
  const merged: Array<[number, number]> = []
  for (const [start, end] of ranges) {
    const last = merged.at(-1)
    if (last && start <= last[1]) {
      last[1] = Math.max(last[1], end)
    } else {
      merged.push([start, end])
    }
  }
  const segments: HighlightSegment[] = []
  let cursor = 0
  for (const [start, end] of merged) {
    if (start > cursor) {
      segments.push({ text: chars.slice(cursor, start).join(''), highlighted: false })
    }
    segments.push({ text: chars.slice(start, end).join(''), highlighted: true })
    cursor = end
  }
  if (cursor < chars.length) {
    segments.push({ text: chars.slice(cursor).join(''), highlighted: false })
  }
  return segments
}
