import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import {
  createFavorite,
  listFavorites,
  mapFavoriteItem,
} from '@/api/favorites'
import { cancelFavorite } from '@/api/favorites'
import { clearStoredAuth } from '@/api/http'
import FavoriteButton from '@/components/FavoriteButton.vue'
import FavoritesView from '../user/FavoritesView.vue'

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  localStorage.removeItem('campusqa.preview.role')
  clearStoredAuth()
})

afterEach(() => {
  vi.unstubAllGlobals()
  clearStoredAuth()
  localStorage.clear()
  sessionStorage.clear()
})

function backendItem(overrides: Record<string, unknown> = {}) {
  return {
    id: '501',
    targetType: 'message',
    targetId: '9001',
    title: '国家励志奖学金申请时间',
    available: true,
    invalidatedAt: null,
    createdAt: '2026-12-24T10:30:00+08:00',
    sessionId: '7001',
    summary: '秋季学期开学后启动申请',
    ...overrides,
  }
}

test('契约字段映射：message 转 qa，失效项清空摘要和会话跳转', () => {
  const mapped = mapFavoriteItem(backendItem())
  expect(mapped.type).toBe('qa')
  expect(mapped.valid).toBe(true)
  expect(mapped.excerpt).toBe('秋季学期开学后启动申请')
  expect(mapped.sessionId).toBe('7001')
  expect(mapped.savedAt).toBe('2026-12-24 10:30')

  const invalid = mapFavoriteItem(
    backendItem({ available: false, invalidatedAt: '2026-12-24T11:00:00+08:00', summary: null }),
  )
  expect(invalid.valid).toBe(false)
  expect(invalid.excerpt).toBe('')
  expect(invalid.sessionId).toBeUndefined()
  expect(invalid.invalidReason).toContain('原会话')

  const doc = mapFavoriteItem(
    backendItem({ id: '502', targetType: 'document', targetId: '3002', title: '缓考办法', summary: null }),
  )
  expect(doc.type).toBe('document')
  expect(doc.documentId).toBe('3002')
})

test('收藏 API 封装：查询参数、Idempotency-Key 透传与 204 取消', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)

  fetchMock.mockResolvedValueOnce(
    Response.json({ items: [backendItem()], page: 1, pageSize: 100, total: 1 }, { status: 200 }),
  )
  const page = await listFavorites({ targetType: 'message', page: 1, pageSize: 100 })
  expect(page.total).toBe(1)
  expect(page.items[0]?.type).toBe('qa')
  const listUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
  expect(listUrl.pathname).toBe('/api/v1/favorites')
  expect(listUrl.searchParams.get('targetType')).toBe('message')
  expect(listUrl.searchParams.get('pageSize')).toBe('100')

  fetchMock.mockResolvedValueOnce(Response.json(backendItem({ id: '503' }), { status: 201 }))
  const created = await createFavorite('message', '9001', '11111111-1111-4111-8111-111111111111')
  expect(created.id).toBe('503')
  const postInit = fetchMock.mock.calls[1]?.[1] as RequestInit
  expect(postInit.method).toBe('POST')
  expect(new Headers(postInit.headers).get('Idempotency-Key')).toBe(
    '11111111-1111-4111-8111-111111111111',
  )
  expect(JSON.parse(String(postInit.body))).toEqual({ targetType: 'message', targetId: '9001' })

  fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
  await cancelFavorite('503')
  expect(fetchMock.mock.calls[2]?.[1]).toMatchObject({ method: 'DELETE' })
  expect(String(fetchMock.mock.calls[2]?.[0])).toBe('/api/v1/favorites/503')
})

test('FavoriteButton 非预览：首次收藏后变为已收藏，再次点击取消并恢复回显', async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(Response.json(backendItem(), { status: 201 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001' },
    global: { plugins: [createPinia()] },
  })

  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  expect(wrapper.text()).toContain('已收藏')
  expect(wrapper.emitted('saved')).toHaveLength(1)

  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  expect(wrapper.text()).toContain('收藏')
  expect(wrapper.emitted('removed')).toHaveLength(1)
  expect(fetchMock.mock.calls[1]?.[1]).toMatchObject({ method: 'DELETE' })
  wrapper.unmount()
})

test('FavoriteButton 对 409 MESSAGE_NOT_READY 不误标已收藏', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValueOnce(
      Response.json(
        { code: 'MESSAGE_NOT_READY', message: '仅本人未删会话内已完成的助手消息可收藏' },
        { status: 409 },
      ),
    ),
  )
  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9002' },
    global: { plugins: [createPinia()] },
  })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  expect(wrapper.emitted('saved')).toBeUndefined()
  wrapper.unmount()
})

test('FavoritesView 非预览：渲染列表、失效卡片仅给提示与取消入口、取消后刷新', async () => {
  const validItem = backendItem({ id: '601', sessionId: '7788' })
  const invalidItem = backendItem({
    id: '602',
    targetId: '9002',
    title: '已失效的问答收藏',
    available: false,
    invalidatedAt: '2026-12-24T11:00:00+08:00',
    sessionId: null,
    summary: null,
  })
  let deleted = false
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE' && url.endsWith('/api/v1/favorites/602')) {
      deleted = true
      return new Response(null, { status: 204 })
    }
    if (url.startsWith('/api/v1/favorites?')) {
      return Response.json(
        { items: deleted ? [validItem] : [validItem, invalidItem], page: 1, pageSize: 100, total: deleted ? 1 : 2 },
        { status: 200 },
      )
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const blank = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/favorites', component: FavoritesView },
      { path: '/kb', component: blank },
      { path: '/kb/:documentId', component: blank },
      { path: '/chat/:sessionId?', component: blank },
    ],
  })
  await router.push('/favorites')
  await router.isReady()

  const wrapper = mount(FavoritesView, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()

  const cards = wrapper.findAll('.favorite-card')
  expect(cards.length).toBe(2)
  expect(cards[0]?.find('a[href="/chat/7788"]').exists()).toBe(true)
  expect(cards[1]?.classes()).toContain('is-invalid')
  expect(cards[1]?.find('a').exists()).toBe(false)
  expect(cards[1]?.text()).toContain('暂不可用')
  expect(cards[1]?.text()).toContain('取消收藏')

  const removeButtons = wrapper.findAll('.bookmark-remove')
  await removeButtons[1]?.trigger('click')
  await flushPromises()

  expect(deleted).toBe(true)
  expect(wrapper.findAll('.favorite-card').length).toBe(1)
  wrapper.unmount()
})
