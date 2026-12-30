import { createUuid } from '@/utils/uuid'

/**
 * 分块写操作幂等键管理：同一签名（操作+payload+修订号）复用同一个 key，
 * 网络超时重试不会重复建块/合并/拆分；payload/修订号变化或冲突刷新后换新 key。
 */
export function useChunkOps() {
  const keys = new Map<string, string>()

  function keyFor(signature: string): string {
    const existing = keys.get(signature)
    if (existing) return existing
    const key = createUuid()
    keys.set(signature, key)
    return key
  }

  function clearKey(signature: string): void {
    keys.delete(signature)
  }

  function resetKeys(): void {
    keys.clear()
  }

  return { keyFor, clearKey, resetKeys }
}
