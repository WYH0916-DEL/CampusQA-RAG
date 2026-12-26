import { afterEach, expect, test, vi } from 'vitest'

import { createUuid } from '@/utils/uuid'

afterEach(() => {
  vi.unstubAllGlobals()
})

test('非安全上下文缺少 randomUUID 时使用 getRandomValues 生成 v4 UUID', () => {
  vi.stubGlobal('crypto', {
    getRandomValues: (bytes: Uint8Array) => {
      for (let index = 0; index < bytes.length; index += 1) bytes[index] = index
      return bytes
    },
  })
  const value = createUuid()
  expect(value).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
})

test('没有安全随机数来源时明确失败而不是退回 Math.random', () => {
  vi.stubGlobal('crypto', {})
  expect(() => createUuid()).toThrow('安全随机数')
})
