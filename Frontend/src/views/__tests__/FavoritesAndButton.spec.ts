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
import DocumentReaderView from '../user/DocumentReaderView.vue'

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
  expect(mapFavoriteItem(backendItem({ createdAt: '2026-12-24T23:30:00Z' })).savedAt).toBe('2026-12-25 07:30')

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
  const postInit = fetchMock.mock.calls[1]![1] as RequestInit
  expect(postInit.method).toBe('POST')
  expect(new Headers(postInit.headers).get('Idempotency-Key')).toBe(
    '11111111-1111-4111-8111-111111111111',
  )
  expect(JSON.parse(String(postInit.body))).toEqual({ targetType: 'message', targetId: '9001' })

  fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
  await cancelFavorite('503')
  expect(fetchMock.mock.calls[2]![1]).toMatchObject({ method: 'DELETE' })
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
  expect(fetchMock.mock.calls[1]![1]).toMatchObject({ method: 'DELETE' })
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

test('FavoriteButton 切换收藏目标时重置未完成的幂等键', async () => {
  const fetchMock = vi
    .fn()
    .mockRejectedValueOnce(new TypeError('network down'))
    .mockResolvedValueOnce(
      Response.json(backendItem({ id: '610', targetId: '9002' }), { status: 201 }),
    )
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001' },
    global: { plugins: [createPinia()] },
  })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')

  await wrapper.setProps({ targetId: '9002' })
  await wrapper.get('button').trigger('click')
  await flushPromises()

  const firstKey = new Headers((fetchMock.mock.calls[0]![1] as RequestInit).headers).get(
    'Idempotency-Key',
  )
  const secondInit = fetchMock.mock.calls[1]![1] as RequestInit
  const secondKey = new Headers(secondInit.headers).get('Idempotency-Key')
  expect(firstKey).toBeTruthy()
  expect(secondKey).toBeTruthy()
  expect(secondKey).not.toBe(firstKey)
  expect(JSON.parse(String(secondInit.body))).toEqual({
    targetType: 'message',
    targetId: '9002',
  })
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  wrapper.unmount()
})

test('FavoriteButton 取消收藏可跨页找到第 100 条之后的本人收藏 ID', async () => {
  const otherItems = Array.from({ length: 100 }, (_, i) =>
    backendItem({ id: String(1000 + i), targetId: String(5000 + i) }),
  )
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE') return new Response(null, { status: 204 })
    const parsed = new URL(url, 'http://localhost')
    if (parsed.searchParams.get('page') === '2') {
      return Response.json(
        { items: [backendItem({ id: '1888', targetId: '9001' })], page: 2, pageSize: 100, total: 101 },
        { status: 200 },
      )
    }
    return Response.json(
      { items: otherItems, page: 1, pageSize: 100, total: 101 },
      { status: 200 },
    )
  })
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001', initiallySaved: true },
    global: { plugins: [createPinia()] },
  })
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  await wrapper.get('button').trigger('click')
  await flushPromises()

  const urls = fetchMock.mock.calls.map((call) => String(call[0]))
  expect(urls.some((url) => url.includes('page=2'))).toBe(true)
  const deleteCall = fetchMock.mock.calls.find((call) => call[1]?.method === 'DELETE')
  expect(String(deleteCall?.[0])).toBe('/api/v1/favorites/1888')
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  wrapper.unmount()
})

test('FavoritesView 分页控件通过 API-016 page 参数加载第 2 页并回退', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const parsed = new URL(String(input), 'http://localhost')
    expect(parsed.searchParams.get('pageSize')).toBe('20')
    if (parsed.searchParams.get('page') === '2') {
      return Response.json(
        {
          items: [backendItem({ id: '701', targetId: '9050' })],
          page: 2,
          pageSize: 20,
          total: 21,
        },
        { status: 200 },
      )
    }
    const firstPageItems = Array.from({ length: 20 }, (_, i) =>
      backendItem({ id: String(800 + i), targetId: String(6000 + i) }),
    )
    return Response.json(
      { items: firstPageItems, page: 1, pageSize: 20, total: 21 },
      { status: 200 },
    )
  })
  vi.stubGlobal('fetch', fetchMock)

  const blank = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/favorites', component: FavoritesView },
      { path: '/kb', component: blank },
      { path: '/chat/:sessionId?', component: blank },
    ],
  })
  await router.push('/favorites')
  await router.isReady()
  const wrapper = mount(FavoritesView, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()

  expect(wrapper.findAll('.favorite-card')).toHaveLength(20)
  await wrapper.get('[data-testid="fav-next-page"]').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.favorite-card')).toHaveLength(1)
  expect(wrapper.text()).toContain('第 2 / 2 页')
  expect(
    fetchMock.mock.calls.some((call) =>
      String(call[0]).includes('page=2'),
    ),
  ).toBe(true)

  await wrapper.get('[data-testid="fav-prev-page"]').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.favorite-card')).toHaveLength(20)
  wrapper.unmount()
})

test('收藏搜索覆盖后续页面，离开后保留条件，清空搜索立即恢复', async () => {
  const queries: URLSearchParams[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const params = new URL(url, 'http://localhost').searchParams
    queries.push(params)
    const searching = params.get('keyword') === '跨页问题'
    return Response.json({ items: [backendItem({ title: searching ? '跨页问题' : '最新问题' })], total: searching ? 1 : 25 })
  }))
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/favorites', component: FavoritesView }, { path: '/kb', component: { template: '<div/>' } },
    { path: '/chat/:sessionId', component: { template: '<div/>' } },
  ] })
  await router.push('/favorites')
  const pinia = createPinia()
  const render = () => mount(FavoritesView, { global: { plugins: [pinia, router] } })
  let wrapper = render()
  await flushPromises()
  await wrapper.get('[data-testid="fav-next-page"]').trigger('click')
  await flushPromises()
  await wrapper.get('input[type="search"]').setValue('跨页问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(queries.at(-1)?.get('page')).toBe('1')
  expect(wrapper.get('.favorite-card').text()).toContain('跨页问题')
  wrapper.unmount()
  wrapper = render()
  await flushPromises()
  expect(queries.at(-1)?.get('keyword')).toBe('跨页问题')
  await wrapper.get('input[type="search"]').setValue('')
  await flushPromises()
  expect(wrapper.get('.favorite-card').text()).toContain('最新问题')
  wrapper.unmount()
})

test('DocumentReaderView 回显文档已收藏状态，首次点击直接取消而非重复新增', async () => {
  const docFav = backendItem({
    id: '777',
    targetType: 'document',
    targetId: '3002',
    title: '本科生课程考核与缓考管理办法',
    summary: null,
  })
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE' && url.endsWith('/api/v1/favorites/777')) {
      return new Response(null, { status: 204 })
    }
    if (url.startsWith('/api/v1/favorites?')) {
      return Response.json(
        { items: [docFav], page: 1, pageSize: 100, total: 1 },
        { status: 200 },
      )
    }
    if (url.includes('/preview')) {
      return Response.json({ pages: [] }, { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/3002')) {
      return Response.json(
        {
          id: '3002',
          title: '本科生课程考核与缓考管理办法',
          department: '教务处',
          topicId: '1',
          publishStatus: 'published',
          pages: 1,
          chunkCount: 1,
        },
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
      { path: '/kb/:documentId', component: DocumentReaderView },
      { path: '/kb', component: blank },
      { path: '/chat', component: blank },
    ],
  })
  await router.push('/kb/3002')
  await router.isReady()
  const wrapper = mount(DocumentReaderView, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  await flushPromises()

  const btn = wrapper.get('.favorite-btn')
  expect(btn.attributes('aria-pressed')).toBe('true')
  expect(btn.text()).toContain('已收藏')

  await btn.trigger('click')
  await flushPromises()
  const postCalls = fetchMock.mock.calls.filter((call) => call[1]?.method === 'POST')
  expect(postCalls).toHaveLength(0)
  expect(
    fetchMock.mock.calls.some(
      (call) => call[1]?.method === 'DELETE' && String(call[0]).endsWith('/api/v1/favorites/777'),
    ),
  ).toBe(true)
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('false')
  wrapper.unmount()
})

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

test('FavoriteButton 竞态：A 的 POST 挂起期间切到 B，A 晚到 201 不污染 B 且下次点击不会误删 A', async () => {
  const firstPost = deferred<Response>()
  const fetchMock = vi
    .fn()
    .mockImplementationOnce(() => firstPost.promise)
    .mockResolvedValueOnce(Response.json(backendItem({ id: '620', targetId: '9002' }), { status: 201 }))
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001' },
    global: { plugins: [createPinia()] },
  })

  await wrapper.get('button').trigger('click')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')

  // POST 尚未返回时组件复用到目标 B
  await wrapper.setProps({ targetId: '9002' })
  firstPost.resolve(Response.json(backendItem({ id: '610', targetId: '9001' }), { status: 201 }))
  await flushPromises()

  // B 绝不能被贴上 A 的已收藏状态或收藏 ID，也不发过期 saved 事件
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  expect(wrapper.text()).toContain('收藏')
  expect(wrapper.text()).not.toContain('已收藏')
  expect(wrapper.emitted('saved')).toBeUndefined()

  // 接下来点击 B 必须走新增 B（POST targetId=9002），绝不能拿旧 ID 去 DELETE /610
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(fetchMock.mock.calls[1]![1]?.method).toBe('POST')
  expect(JSON.parse(String((fetchMock.mock.calls[1]![1] as RequestInit).body))).toEqual({
    targetType: 'message',
    targetId: '9002',
  })
  expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('/api/v1/favorites/610'))).toBe(false)
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  expect(wrapper.emitted('saved')).toHaveLength(1)
  wrapper.unmount()
})

test('FavoriteButton 竞态：A 的 DELETE 挂起期间切到已收藏 B，A 返回 204 不把 B 标成未收藏', async () => {
  const firstDelete = deferred<Response>()
  const fetchMock = vi
    .fn()
    .mockImplementationOnce(() => firstDelete.promise)
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001', favoriteId: '610', initiallySaved: true },
    global: { plugins: [createPinia()] },
  })
  await wrapper.get('button').trigger('click')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/favorites/610')

  await wrapper.setProps({ targetId: '9002', favoriteId: '620', initiallySaved: true })
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')

  firstDelete.resolve(new Response(null, { status: 204 }))
  await flushPromises()

  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  expect(wrapper.text()).toContain('已收藏')
  expect(wrapper.emitted('removed')).toBeUndefined()

  // 对 B 再次点击应正常取消 B（DELETE /620），而不是因状态被污染去重复新增
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(fetchMock.mock.calls[1]![1]?.method).toBe('DELETE')
  expect(String(fetchMock.mock.calls[1]?.[0])).toBe('/api/v1/favorites/620')
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('false')
  wrapper.unmount()
})

test('FavoriteButton 竞态：取消前查列表挂起期间切到 B，晚到列表不触发删除也不改写 B', async () => {
  const listPage1 = deferred<Response>()
  const fetchMock = vi.fn().mockImplementationOnce(() => listPage1.promise)
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001', initiallySaved: true },
    global: { plugins: [createPinia()] },
  })
  await wrapper.get('button').trigger('click')
  expect(fetchMock).toHaveBeenCalledTimes(1)

  // 未等分页查找返回就切到同样已收藏的 B
  await wrapper.setProps({ targetId: '9002', initiallySaved: true })
  listPage1.resolve(
    Response.json(
      { items: [backendItem({ id: '610', targetId: '9001' })], page: 1, pageSize: 100, total: 101 },
      { status: 200 },
    ),
  )
  await flushPromises()

  // 过期查找应立即中止：不发第 2 页查询，也绝不发任何 DELETE（防误删 B 或晚删 A）
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(fetchMock.mock.calls.some((call) => call[1]?.method === 'DELETE')).toBe(false)
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  expect(wrapper.emitted('removed')).toBeUndefined()
  wrapper.unmount()
})

test('FavoriteButton 竞态：切到 B 发起新请求后，A 旧任务晚失败不提前解除 B 的 pending 锁', async () => {
  const postA = deferred<Response>()
  const postB = deferred<Response>()
  const fetchMock = vi
    .fn()
    .mockImplementationOnce(() => postA.promise)
    .mockImplementationOnce(() => postB.promise)
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mount(FavoriteButton, {
    props: { targetType: 'message', targetId: '9001' },
    global: { plugins: [createPinia()] },
  })
  await wrapper.get('button').trigger('click')
  await wrapper.setProps({ targetId: '9002' })
  // 切到 B 后不被 A 的旧 pending 卡住，可立即对 B 发起收藏
  expect(wrapper.get('button').attributes('disabled')).toBeUndefined()
  await wrapper.get('button').trigger('click')
  expect(wrapper.text()).toContain('处理中…')
  const keyB = new Headers((fetchMock.mock.calls[1]![1] as RequestInit).headers).get(
    'Idempotency-Key',
  )

  // A 的旧请求晚到失败，不能清掉 B 的 pending 或干扰 B 的在途状态
  postA.reject(new TypeError('A network down'))
  await flushPromises()
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('处理中…')
  expect(wrapper.emitted('saved')).toBeUndefined()

  postB.resolve(Response.json(backendItem({ id: '621', targetId: '9002' }), { status: 201 }))
  await flushPromises()
  expect(wrapper.get('button').attributes('aria-pressed')).toBe('true')
  expect(keyB).toBeTruthy()
  wrapper.unmount()
})

function readerDocPayload(id: string, title: string) {
  return {
    id,
    title,
    department: '教务处',
    topicId: '1',
    publishStatus: 'published',
    pages: 1,
    chunkCount: 1,
  }
}

async function mountReaderWithRouter(initialPath: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb/:documentId', component: DocumentReaderView },
      { path: '/kb', component: { template: '<div />' } },
      { path: '/chat', component: { template: '<div />' } },
    ],
  })
  await router.push(initialPath)
  await router.isReady()
  const wrapper = mount(DocumentReaderView, {
    global: { plugins: [createPinia(), router] },
  })
  return { router, wrapper }
}

test('DocumentReaderView 路由防误删：B 收藏先返回但 B 详情挂起时不挂载按钮、零 DELETE，详情就绪后只绑定 B', async () => {
  const docFavA = backendItem({ id: '777', targetType: 'document', targetId: '3002', title: '文档 A' })
  const docFavB = backendItem({ id: '778', targetType: 'document', targetId: '3003', title: '文档 B' })
  const bDetail = deferred<Response>()
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE') return new Response(null, { status: 204 })
    if (url.startsWith('/api/v1/favorites')) {
      return Response.json({ items: [docFavA, docFavB], page: 1, pageSize: 100, total: 2 }, { status: 200 })
    }
    if (url.includes('/preview')) {
      return Response.json({ pages: [] }, { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/3002')) {
      return Response.json(readerDocPayload('3002', '文档 A 标题'), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/3003')) {
      return bDetail.promise
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { router, wrapper } = await mountReaderWithRouter('/kb/3002')
  await flushPromises()
  await flushPromises()
  // 初始 A：详情与 A 收藏 777 均已匹配
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('true')
  expect(wrapper.text()).toContain('文档 A 标题')

  // 切到 B：B 收藏查询很快返回，但 B 详情仍挂起（旧 documentData.data 仍是 A）
  await router.push('/kb/3003')
  await flushPromises()

  // 详情 ID 未匹配当前路由时按钮不渲染，任何点击都不会发出 DELETE（绝不误删 B 的 778）
  expect(wrapper.find('.favorite-btn').exists()).toBe(false)
  expect(fetchMock.mock.calls.filter((call) => call[1]?.method === 'DELETE')).toHaveLength(0)

  // B 详情随后返回：按钮重新挂载并只绑定 B 自己的收藏 778
  bDetail.resolve(Response.json(readerDocPayload('3003', '文档 B 标题'), { status: 200 }))
  await flushPromises()
  const btnB = wrapper.get('.favorite-btn')
  expect(wrapper.text()).toContain('文档 B 标题')
  expect(btnB.attributes('aria-pressed')).toBe('true')

  // 在路由确为 B 时点击只取消 B 自己的收藏 778，与 A 的 777 无关
  await btnB.trigger('click')
  await flushPromises()
  const deletes = fetchMock.mock.calls
    .filter((call) => call[1]?.method === 'DELETE')
    .map((call) => String(call[0]))
  expect(deletes).toEqual(['/api/v1/favorites/778'])
  wrapper.unmount()
})

test('DocumentReaderView 路由时序二：B 详情先到而 B 收藏慢返回时不错位，收藏到达后收敛到 B 的正确状态', async () => {
  const docFavB = backendItem({ id: '778', targetType: 'document', targetId: '3003', title: '文档 B' })
  const bFavList = deferred<Response>()
  let favListCallCount = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.startsWith('/api/v1/favorites')) {
      favListCallCount += 1
      if (favListCallCount === 1) {
        return Response.json({ items: [], page: 1, pageSize: 100, total: 0 }, { status: 200 })
      }
      return bFavList.promise
    }
    if (url.includes('/preview')) return Response.json({ pages: [] }, { status: 200 })
    if (url.endsWith('/api/v1/kb/documents/3002')) {
      return Response.json(readerDocPayload('3002', '文档 A 标题'), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/3003')) {
      return Response.json(readerDocPayload('3003', '文档 B 标题'), { status: 200 })
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { router, wrapper } = await mountReaderWithRouter('/kb/3002')
  await flushPromises()
  await flushPromises()
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('false')

  await router.push('/kb/3003')
  await flushPromises()
  // B 详情已匹配路由，B 收藏尚未返回：按钮存在但 target 只属 B，初始按未收藏展示且不发 DELETE
  const btn = wrapper.get('.favorite-btn')
  expect(wrapper.text()).toContain('文档 B 标题')
  expect(btn.attributes('aria-pressed')).toBe('false')

  bFavList.resolve(Response.json({ items: [docFavB], page: 1, pageSize: 100, total: 1 }, { status: 200 }))
  await flushPromises()
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('true')
  wrapper.unmount()
})

test('DocumentReaderView 路由防误删：A 慢收藏查询晚于切到 B 才返回时不覆盖 B 的收藏状态', async () => {
  const docFavA = backendItem({ id: '777', targetType: 'document', targetId: '3002', title: '文档 A' })
  const docFavB = backendItem({ id: '778', targetType: 'document', targetId: '3003', title: '文档 B' })
  const aFavList = deferred<Response>()
  let favListCallCount = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE') return new Response(null, { status: 204 })
    if (url.startsWith('/api/v1/favorites')) {
      favListCallCount += 1
      if (favListCallCount === 1) return aFavList.promise
      return Response.json({ items: [docFavB], page: 1, pageSize: 100, total: 1 }, { status: 200 })
    }
    if (url.includes('/preview')) return Response.json({ pages: [] }, { status: 200 })
    if (url.endsWith('/api/v1/kb/documents/3002')) {
      return Response.json(readerDocPayload('3002', '文档 A 标题'), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/3003')) {
      return Response.json(readerDocPayload('3003', '文档 B 标题'), { status: 200 })
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { router, wrapper } = await mountReaderWithRouter('/kb/3002')
  await flushPromises()
  // A 收藏请求仍在挂起时就切到 B，并让 B 的详情与收藏都完成
  await router.push('/kb/3003')
  await flushPromises()
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('true')

  // A 的慢收藏查询晚到，不得覆盖 B 的状态
  aFavList.resolve(Response.json({ items: [docFavA], page: 1, pageSize: 100, total: 1 }, { status: 200 }))
  await flushPromises()
  expect(wrapper.get('.favorite-btn').attributes('aria-pressed')).toBe('true')
  wrapper.unmount()
})
