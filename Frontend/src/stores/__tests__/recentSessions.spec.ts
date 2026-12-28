import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useRecentSessionsStore } from '@/stores/recentSessions'
import type { LoginResponse } from '@/types/api'
import { displayDocTitle } from '@/utils/docTitle'

const request = vi.fn<() => Promise<Response>>()

function account(id: string): LoginResponse {
  return {
    accessToken: `fixture-session-${id}`,
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id, username: `demo0${id}`, nickname: `测试账号 ${id}`, role: 'user' },
  }
}

function login(id: string) {
  const auth = useAuthStore()
  auth.setSession(account(id))
  return auth
}

function list(title: string) {
  return Response.json({ items: [{ id: '10', title, updatedAt: new Date().toISOString() }] })
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.stubGlobal('fetch', request)
})

afterEach(() => {
  clearStoredAuth()
  request.mockReset()
  vi.unstubAllGlobals()
})

test('退出后立即清空，另一账号断网和迟到的旧响应都不能显示上一人的标题', async () => {
  const auth = login('1')
  const store = useRecentSessionsStore()
  request.mockResolvedValueOnce(list('A'))
  await store.refreshRecentSessions()
  expect(store.recentSessions[0]?.title).toBe('A')
  let finish!: (value: Response) => void
  request.mockReturnValueOnce(new Promise<Response>((resolve) => { finish = resolve }))
  const late = store.refreshRecentSessions()
  auth.clearSession()
  expect(store.realRecents).toEqual([])
  login('2')
  request.mockRejectedValueOnce(new TypeError('offline'))
  const pending = store.refreshRecentSessions()
  expect(store.recentSessions).toEqual([])
  await pending
  expect(store.recentSessions).toEqual([])
  request.mockResolvedValueOnce(list('B'))
  await store.refreshRecentSessions()
  finish(list('A'))
  await late
  expect(store.recentSessions.map((item) => item.title)).toEqual(['B'])
})

test('直接换号、认证过期与预览模式均同步清理缓存', async () => {
  const auth = login('1')
  const store = useRecentSessionsStore()
  request.mockResolvedValueOnce(list('A')).mockResolvedValueOnce(list('B'))
  await store.refreshRecentSessions()
  login('2')
  expect(store.recentSessions).toEqual([])
  await store.refreshRecentSessions()
  auth.expireSession()
  expect(store.realRecents).toEqual([])
  login('2')
  request.mockResolvedValueOnce(list('B'))
  await store.refreshRecentSessions()
  auth.preview = true
  expect(store.realRecents).toEqual([])
  await store.refreshRecentSessions()
  expect(request).toHaveBeenCalledTimes(3)
})

test('同账号较早的失败响应不能清除新结果，最新请求被拒后清空', async () => {
  login('1')
  const store = useRecentSessionsStore()
  let fail!: (reason: Error) => void
  request.mockReturnValueOnce(new Promise<Response>((_, reject) => { fail = reject }))
  const late = store.refreshRecentSessions()
  request.mockResolvedValueOnce(list('new'))
  await store.refreshRecentSessions()
  fail(new TypeError('offline'))
  await late
  expect(store.recentSessions[0]?.title).toBe('new')
  request.mockResolvedValueOnce(Response.json({ code: 'FORBIDDEN' }, { status: 403 }))
  await store.refreshRecentSessions()
  expect(store.recentSessions).toEqual([])
})

test('置顶优先，时间分组按日期归类且无效日期归入最早一组', async () => {
  login('1')
  const store = useRecentSessionsStore()
  const daysAgo = (days: number) => new Date(Date.now() - days * 86400000).toISOString()
  request.mockResolvedValueOnce(Response.json({ items: [
    { id: '1', updatedAt: daysAgo(1) },
    { id: '2', updatedAt: daysAgo(8), isPinned: true },
    { id: '3', updatedAt: daysAgo(31) },
    { id: '4', updatedAt: 'invalid' },
  ] }))
  await store.refreshRecentSessions()
  expect(store.recentSessions[0]?.id).toBe('2')
  expect(store.recentSessionGroups.map((group) => group.items.map((item) => item.id))).toEqual([
    ['1'],
    ['2'],
    expect.arrayContaining(['3', '4']),
  ])
})

test('只移除标题末尾连续的演示后缀', () => {
  expect(displayDocTitle('X（联调演示资料）（预览示例）')).toBe('X')
  expect(displayDocTitle('X（预览示例）正文（2026）')).toBe('X（预览示例）正文（2026）')
})
