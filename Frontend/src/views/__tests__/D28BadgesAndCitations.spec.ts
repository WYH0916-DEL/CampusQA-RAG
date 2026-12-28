import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { fetchKbSearch } from '@/api/knowledge'
import { useAuthStore } from '@/stores/auth'
import ChatView from '@/views/user/ChatView.vue'
import DocumentReaderView from '@/views/user/DocumentReaderView.vue'
import KbView from '@/views/user/KbView.vue'

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function userPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'd28-user-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '9', username: 'stu', nickname: '学生', role: 'user' },
  })
  return pinia
}

function makeKbRouter(initialPath: string, view: unknown) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb', name: 'kb', component: view },
      { path: '/kb/:documentId', name: 'kb-detail', component: { template: '<div />' } },
      { path: '/chat', name: 'chat', component: { template: '<div />' } },
    ],
  })
  return router
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

test('KbView 列表显示 form/reference/guide 中文徽标与 form 下载提示', async () => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json([{ id: '5', name: '研究生院', sortOrder: 5 }])
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '1', name: '教务', sortOrder: 1 }])
    if (url.pathname.startsWith('/api/v1/favorites')) return Response.json({ items: [], total: 0 })
    if (url.pathname === '/api/v1/kb/documents') {
      return Response.json({
        items: [
          { id: '101', title: '研究生培养办法', deptId: '5', deptName: '研究生院', topicId: '1', topicName: '教务', versionNo: 1, docKind: 'policy', issuer: '研究生院' },
          { id: '102', title: '上级学籍参考规定', deptId: '5', deptName: '研究生院', topicId: '1', topicName: '教务', versionNo: 1, docKind: 'reference', issuer: '教育部' },
          { id: '103', title: '缓考办事指南', deptId: '5', deptName: '研究生院', topicId: '1', topicName: '教务', versionNo: 1, docKind: 'guide', issuer: '教务处' },
          { id: '104', title: '缓考申请表下载', deptId: '5', deptName: '研究生院', topicId: '1', topicName: '教务', versionNo: 1, docKind: 'form', issuer: '教务处' },
        ],
        page: 1,
        pageSize: 8,
        total: 4,
      })
    }
    return Response.json({}, { status: 404 })
  })
  const router = makeKbRouter('/kb', KbView)
  await router.push('/kb')
  await router.isReady()
  const wrapper = mount(KbView, { global: { plugins: [userPinia(), router] } })
  await flushPromises()
  try {
    const cards = wrapper.findAll('.kb-card')
    expect(cards).toHaveLength(4)
    expect(cards[0]!.text()).not.toContain('本校制度')
    expect(cards[1]!.text()).toContain('上级/外部参考')
    expect(cards[2]!.text()).toContain('办事指南')
    expect(cards[3]!.text()).toContain('空白表单模板')
    expect(cards[3]!.text()).toContain('仅供下载参考，非政策依据')
    expect(wrapper.text()).not.toContain('policy')
  } finally {
    wrapper.unmount()
  }
})

test('KbView 搜索命中 form 显示提示且不依赖 issuer，mapSearch 不输出 issuer', async () => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json([])
    if (url.pathname === '/api/v1/kb/topics') return Response.json([])
    if (url.pathname.startsWith('/api/v1/favorites')) return Response.json({ items: [] })
    if (url.pathname === '/api/v1/kb/search') {
      return Response.json({
        items: [
          { documentId: '104', title: '缓考申请表模板', chunkId: '9001', section: '全文', pageStart: 1, pageEnd: 1, snippet: '缓考申请表模板下载与填写说明', highlights: [], docKind: 'form' },
          { documentId: '105', title: '上级缓考规定', chunkId: '9002', section: '第三条', pageStart: 2, pageEnd: 2, snippet: '缓考申请须经研究生院批准', highlights: [], docKind: 'reference' },
        ],
        page: 1,
        pageSize: 10,
        total: 2,
      })
    }
    return Response.json({}, { status: 404 })
  })
  const router = makeKbRouter('/kb', KbView)
  await router.push({ path: '/kb', query: { q: '缓考申请表' } })
  await router.isReady()
  const wrapper = mount(KbView, { global: { plugins: [userPinia(), router] } })
  await flushPromises()
  try {
    const results = wrapper.findAll('.kb-result')
    expect(results).toHaveLength(2)
    expect(results[0]!.text()).toContain('空白表单模板')
    expect(results[0]!.text()).toContain('仅供下载参考，非政策依据')
    expect(results[1]!.text()).toContain('上级/外部参考')
  } finally {
    wrapper.unmount()
  }

  vi.stubGlobal('fetch', async () =>
    Response.json({
      items: [
        { documentId: '1', title: 'x', chunkId: '2', section: 's', pageStart: 1, pageEnd: 1, snippet: 'abc', highlights: [], issuer: '不应出现的字段' },
      ],
      page: 1,
      pageSize: 10,
      total: 1,
    }),
  )
  const mapped = await fetchKbSearch({ q: '测试', page: 1, pageSize: 10 })
  expect(mapped.items[0]!.docKind).toBe('policy')
  expect('issuer' in mapped.items[0]!).toBe(false)
})

async function mountReaderWith(detail: Record<string, unknown>) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb/:documentId', component: DocumentReaderView },
      { path: '/chat', component: { template: '<div />' } },
    ],
  })
  await router.push('/kb/401')
  await router.isReady()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/documents/401') return Response.json(detail)
    if (url.pathname.startsWith('/api/v1/favorites')) return Response.json({ items: [] })
    return Response.json({}, { status: 404 })
  })
  const wrapper = mount(DocumentReaderView, {
    global: { plugins: [userPinia(), router], stubs: { PdfPreview: true } },
  })
  await flushPromises()
  await flushPromises()
  return wrapper
}

test('阅读页头部显示 reference 徽标与发文机构，form 显示专属提示条', async () => {
  const base = {
    id: '401', title: '研究生学位授予细则', deptName: '研究生院', topicId: '1', topicName: '教务',
    versionNo: 2, versionLabel: '第 2 版', issuedOn: '2026-09-01', pages: 3, chunkCount: 10,
    chapters: [{ title: '总则', page: 1 }], fileType: 'pdf', previewAvailable: false,
  }
  const refWrapper = await mountReaderWith({ ...base, docKind: 'reference', issuer: '教育部、研究生院' })
  try {
    expect(refWrapper.text()).toContain('上级/外部参考')
    expect(refWrapper.text()).toContain('发文机构')
    expect(refWrapper.text()).toContain('教育部、研究生院')
  } finally {
    refWrapper.unmount()
  }

  const formWrapper = await mountReaderWith({ ...base, docKind: 'form', issuer: '教务处' })
  try {
    expect(formWrapper.text()).toContain('空白表单模板')
    expect(formWrapper.get('.form-kind-banner').text()).toContain('不作为政策依据')
  } finally {
    formWrapper.unmount()
  }
})

test('ChatView 引用列表与弹窗显示 reference 徽标和落款，旧引用无 docKind 回退正常', async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/chat/:sessionId', name: 'chat', component: ChatView }],
  })
  await router.push('/chat/101')
  await router.isReady()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/chat/sessions/101/messages') {
      return Response.json({
        items: [
          { id: '1', sessionId: '101', role: 'user', content: '如何申请', status: 'done', createdAt: '2026-12-28T10:00:00+08:00', clientRequestId: 'r1', citations: [] },
          {
            id: '2', sessionId: '101', role: 'assistant', content: '可申请。[1][2]', status: 'done', outcome: 'answered',
            createdAt: '2026-12-28T10:00:05+08:00', clientRequestId: 'r1',
            citations: [
              { rank: 1, citationId: '11', documentId: '201', chunkId: '301', versionNo: 1, docTitle: '教育部学籍规定', section: '第二条', page: 1, pageEnd: 1, score: 0.9, excerpt: '学籍规定摘录', docKind: 'reference', issuer: '教育部' },
              { rank: 2, citationId: '12', documentId: '202', chunkId: '302', versionNo: 1, docTitle: '本校管理办法', section: '第三条', page: 2, pageEnd: 2, score: 0.8, excerpt: '本校办法摘录' },
            ],
          },
        ],
        page: 1,
        pageSize: 20,
        total: 2,
      })
    }
    if (url.pathname.startsWith('/api/v1/favorites')) return Response.json({ items: [] })
    if (url.pathname.startsWith('/api/v1/questions')) return Response.json({ items: [] })
    if (url.pathname.startsWith('/api/v1/kb/')) return Response.json([])
    return Response.json({}, { status: 200 })
  })
  const wrapper = mount(ChatView, { global: { plugins: [userPinia(), router] } })
  await flushPromises()
  await flushPromises()
  try {
    const asideItems = wrapper.findAll('.aside-citation')
    expect(asideItems.length).toBeGreaterThanOrEqual(2)
    expect(asideItems[0]!.text()).toContain('上级/外部参考')
    expect(asideItems[0]!.text()).toContain('落款：教育部')
    expect(asideItems[1]!.text()).not.toContain('上级/外部参考')

    const cards = wrapper.findAll('.citation-card')
    await cards[0]!.trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"][aria-label="引用原文"]')
    expect(dialog.text()).toContain('上级/外部参考')
    expect(dialog.text()).toContain('教育部')
    await wrapper.get('button[aria-label="关闭引用原文"]').trigger('click')
    await flushPromises()

    await wrapper.findAll('.citation-card')[1]!.trigger('click')
    await flushPromises()
    const policyDialog = wrapper.get('[role="dialog"][aria-label="引用原文"]')
    expect(policyDialog.text()).not.toContain('上级/外部参考')
    expect(policyDialog.text()).not.toContain('落款机构')
  } finally {
    wrapper.unmount()
  }
})
