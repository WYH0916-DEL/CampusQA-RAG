import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { clearStoredAuth, setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import type { LoginResponse } from '@/types/api'

function account(id: string): LoginResponse {
  return {
    accessToken: `fixture-${id}`,
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id, username: `user-${id}`, nickname: `用户${id}`, role: 'user' },
  }
}

function deferred<T>(factory: () => T) {
  let resolve!: () => void
  const promise = new Promise<T>((res, reject) => {
    resolve = () => {
      try {
        res(factory())
      } catch (error) {
        reject(error)
      }
    }
  })
  return { promise, resolve }
}

beforeEach(() => {
  setActivePinia(createPinia())
  setActiveToken(null)
})

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

test('未读与纠错只请求批准的固定分页参数，并按状态生成回执', async () => {
  const urls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      if (url.includes('/notifications')) {
        return Response.json({ items: [], page: 1, pageSize: 1, total: 7 })
      }
      return Response.json({
        items: [
          { id: '1', messageId: '9001', status: 'accepted', updatedAt: '2026-12-29T10:00:00+08:00', reply: '已处理' },
          { id: '2', messageId: '9002', status: 'review', updatedAt: '2026-12-29T10:01:00+08:00', reply: null },
          { id: '3', messageId: '9003', status: 'pending', updatedAt: '2026-12-29T10:02:00+08:00', reply: null },
        ],
        page: 1,
        pageSize: 100,
        total: 3,
      })
    }),
  )
  const auth = useAuthStore()
  auth.setSession(account('1'))
  const store = useProfileActivityStore()

  await Promise.all([store.ensureUnread(), store.ensureCorrections()])

  expect(urls).toEqual([
    '/api/v1/notifications?unreadOnly=true&page=1&pageSize=1',
    '/api/v1/profile/corrections?page=1&pageSize=100',
  ])
  expect(store.unreadTotal).toBe(7)
  expect(store.receiptFor('9001')).toBe('已回复')
  expect(store.receiptFor('9002')).toBe('已提交 · 待审核')
  expect(store.receiptFor('9003')).toBe('已提交 · 待审核')
  expect(store.receiptFor('9004')).toBeNull()
})

test('退出并切换账号会清空缓存，旧响应不能覆盖新账号状态', async () => {
  const unreadGates = [
    deferred<Response>(() => Response.json({ items: [], total: 9, page: 1, pageSize: 1 })),
    deferred<Response>(() => Response.json({ items: [], total: 2, page: 1, pageSize: 1 })),
  ]
  const correctionGates = [
    deferred<Response>(() =>
      Response.json({
        items: [{ id: 'old', messageId: 'old-message', status: 'accepted', updatedAt: '', reply: null }],
        page: 1,
        pageSize: 100,
        total: 1,
      }),
    ),
    deferred<Response>(() =>
      Response.json({
        items: [{ id: 'new', messageId: 'new-message', status: 'pending', updatedAt: '', reply: null }],
        page: 1,
        pageSize: 100,
        total: 1,
      }),
    ),
  ]
  let unreadCalls = 0
  let correctionCalls = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/notifications')) {
        unreadCalls += 1
        return unreadGates[unreadCalls - 1]!.promise
      }
      correctionCalls += 1
      return correctionGates[correctionCalls - 1]!.promise
    }),
  )
  const auth = useAuthStore()
  auth.setSession(account('1'))
  const store = useProfileActivityStore()

  const oldUnread = store.ensureUnread()
  const oldCorrections = store.ensureCorrections()
  auth.clearSession()
  auth.setSession(account('2'))
  expect(store.unreadTotal).toBe(0)
  expect(store.corrections).toEqual([])

  unreadGates[0]!.resolve()
  correctionGates[0]!.resolve()
  await Promise.all([oldUnread, oldCorrections])
  expect(store.unreadTotal).toBe(0)
  expect(store.corrections).toEqual([])

  const freshUnread = store.ensureUnread()
  const freshCorrections = store.ensureCorrections()
  unreadGates[1]!.resolve()
  correctionGates[1]!.resolve()
  await Promise.all([freshUnread, freshCorrections])
  expect(unreadCalls).toBe(2)
  expect(store.unreadTotal).toBe(2)
  expect(store.receiptFor('new-message')).toBe('已提交 · 待审核')
  expect(store.receiptFor('old-message')).toBeNull()
})
