import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import KbView from '@/views/user/KbView.vue'

const DEPARTMENTS = [
  { id: '1', name: '教务处', sortOrder: 10 },
  { id: '2', name: '图书馆', sortOrder: 20 },
]
const TOPICS = [{ id: '10', name: '学籍与考务', sortOrder: 1 }]

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

function searchPayload(q: string, overrides: Record<string, unknown> = {}) {
  return {
    items: [
      {
        documentId: '7',
        title: `匹配文档：${q}`,
        chunkId: '81',
        section: '第三章 转专业',
        pageStart: 2,
        pageEnd: 3,
        snippet: '<script>alert(1)</script>转专业申请说明',
        highlights: [[25, 28]],
      },
    ],
    page: 1,
    pageSize: 10,
    total: 1,
    ...overrides,
  }
}

interface SearchHarnessOptions {
  onSearch?: (url: URL, q: string) => Promise<Response> | Response
}

async function setupFetch(options: SearchHarnessOptions = {}) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/kb/search') {
      const q = url.searchParams.get('q') ?? ''
      if (options.onSearch) return options.onSearch(url, q)
      return Response.json(searchPayload(q, { page: Number(url.searchParams.get('page') ?? '1') }))
    }
    if (url.pathname === '/api/v1/kb/documents') {
      return Response.json({ items: [], page: 1, pageSize: 8, total: 0 })
    }
    throw new Error(`unexpected request: ${url.pathname}${url.search}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function searchCalls(fetchMock: ReturnType<typeof vi.fn>): URL[] {
  return fetchMock.mock.calls
    .map((call) => requestUrl(call[0] as RequestInfo | URL))
    .filter((url) => url.pathname === '/api/v1/kb/search')
}

async function mountKb(initialRoute = '/kb'): Promise<{ wrapper: VueWrapper; router: Router }> {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'kb-search-test-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '5', username: 'student01', nickname: '测试学生', role: 'user' },
  })
  const empty = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb', name: 'kb', component: KbView },
      { path: '/kb/:documentId', name: 'kb-document', component: empty },
      { path: '/chat', name: 'chat', component: empty },
    ],
  })
  await router.push(initialRoute)
  await router.isReady()
  const wrapper = mount(KbView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router }
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('URL q 触发 API-031 检索，安全渲染高亮且不把脚本标签当 HTML', async () => {
  const fetchMock = await setupFetch()
  const { wrapper } = await mountKb('/kb?q=转专业&deptId=1&page=1')
  try {
    const calls = searchCalls(fetchMock)
    expect(calls).toHaveLength(1)
    expect(calls[0].searchParams.get('q')).toBe('转专业')
    expect(calls[0].searchParams.get('deptId')).toBe('1')
    expect(calls[0].searchParams.get('page')).toBe('1')
    expect(calls[0].searchParams.get('pageSize')).toBe('10')

    const result = wrapper.get('.kb-result')
    expect(result.text()).toContain('匹配文档：转专业')
    expect(result.text()).toContain('第三章 转专业')
    expect(result.text()).toContain('第 2–3 页')
    expect(result.get('mark').text()).toBe('转专业')
    expect(result.get('.kb-result__snippet').text()).toContain('<script>alert(1)</script>')
    expect(result.find('.kb-result__snippet script').exists()).toBe(false)
    expect(result.get('a').attributes('href')).toBe('/kb/7?chunk=81&page=2')
    expect(wrapper.find('.kb-card').exists()).toBe(false)
    expect(wrapper.text()).toContain('全文检索结果')
    expect(wrapper.text()).toContain('共 1 条')
  } finally {
    wrapper.unmount()
  }
})

test('提交关键词校验≥2 字、清空恢复浏览，部门筛选保留关键词并重新请求', async () => {
  const fetchMock = await setupFetch()
  const { wrapper, router } = await mountKb()
  try {
    const form = wrapper.get('form.kb-fulltext')
    await wrapper.get('#kb-search-input').setValue('转')
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('至少 2 个字符')
    expect(searchCalls(fetchMock)).toHaveLength(0)

    await wrapper.get('#kb-search-input').setValue('转专业')
    await form.trigger('submit')
    await flushPromises()
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBe('转专业')
    expect(searchCalls(fetchMock)).toHaveLength(1)

    await wrapper.get('select[aria-label="责任部门"]').setValue('1')
    await flushPromises()
    const calls = searchCalls(fetchMock)
    expect(calls.at(-1)?.searchParams.get('q')).toBe('转专业')
    expect(calls.at(-1)?.searchParams.get('deptId')).toBe('1')
    expect(calls.at(-1)?.searchParams.get('page')).toBe('1')

    await wrapper.get('.kb-toolbar .kb-toolbar__actions button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.q).toBeUndefined()
    expect(router.currentRoute.value.query.deptId).toBe('1')
    expect(wrapper.find('.kb-result').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('无结果展示空状态并支持去智能咨询；快速改词时迟到旧响应不覆盖最新结果', async () => {
  const oldGate = deferred<Response>()
  const newGate = deferred<Response>()
  const fetchMock = await setupFetch({
    onSearch: (_url, q) => {
      if (q === '旧词') return oldGate.promise
      if (q === '新词') return newGate.promise
      if (q === '不存在') return Response.json({ items: [], page: 1, pageSize: 10, total: 0 })
      return Response.json(searchPayload(q))
    },
  })
  const { wrapper, router } = await mountKb('/kb?q=不存在')
  try {
    expect(wrapper.text()).toContain('未找到与“不存在”匹配的内容')
    const askButton = wrapper.findAll('.kb-search-empty__actions button').find((button) =>
      button.text().includes('去智能咨询'),
    )
    await askButton!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/chat')
    expect(router.currentRoute.value.query.q).toBe('不存在')

    await router.push('/kb')
    await flushPromises()
    const form = wrapper.get('form.kb-fulltext')
    await wrapper.get('#kb-search-input').setValue('旧词')
    await form.trigger('submit')
    await flushPromises()
    await wrapper.get('#kb-search-input').setValue('新词')
    await form.trigger('submit')
    await flushPromises()
    expect(searchCalls(fetchMock).map((url) => url.searchParams.get('q'))).toContain('新词')

    newGate.resolve(Response.json(searchPayload('新词')))
    await flushPromises()
    expect(wrapper.text()).toContain('匹配文档：新词')
    oldGate.resolve(Response.json(searchPayload('旧词')))
    await flushPromises()
    expect(wrapper.text()).toContain('匹配文档：新词')
    expect(wrapper.text()).not.toContain('匹配文档：旧词')
  } finally {
    wrapper.unmount()
  }
})
