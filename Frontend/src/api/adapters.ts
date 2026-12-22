function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/**
 * 后端契约仍标记为 TODO 时，同时兼容裸数组和常见的分页包裹结构；
 * 待 OpenAPI 中的响应结构固定后，调用方应收紧这里的解析。
 */
export function extractItems<T>(payload: unknown): T[] {
  if (Array.isArray(payload)) return payload as T[]
  if (!isRecord(payload)) return []
  for (const key of ['items', 'data', 'records', 'list']) {
    const candidate = payload[key]
    if (Array.isArray(candidate)) return candidate as T[]
  }
  return []
}
