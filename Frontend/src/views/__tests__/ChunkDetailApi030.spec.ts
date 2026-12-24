import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import DocumentReaderView from '../user/DocumentReaderView.vue'

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  clearStoredAuth()
})

afterEach(() => {
  vi.unstubAllGlobals()
  clearStoredAuth()
  localStorage.clear()
  sessionStorage.clear()
})

function docDetail() {
  return {
    id: '401',
    title: '本科生缓考管理办法',
    summary: '缓考办理说明',
    policy: { policyNo: '莞工教〔2026〕1号', validFrom: null, validTo: null },
    versionNo: 2,
    previewAvailable: false,
    chapters: [],
    deptName: '教务处',
    topicId: '11',
    topicName: '学籍',
    issuedOn: null,
    pages: 3,
    chunkCount: 10,
    updatedAt: '2026-12-20T10:00:00+08:00',
    fileType: 'pdf',
  }
}

function stubFetchWithChunk(chunkBody: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/v1/kb/documents/401')) {
      return Response.json(docDetail(), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/401/preview')) {
      return Response.json({ code: 'NOT_IMPLEMENTED' }, { status: 501 })
    }
    if (url.includes('/api/v1/kb/chunks/')) {
      return Response.json(chunkBody, { status: 200 })
    }
    if (url.startsWith('/api/v1/favorites')) {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 }, { status: 200 })
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function mountReader(initialPath: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb/:documentId', component: DocumentReaderView },
      { path: '/chat', component: { template: '<div />' } },
    ],
  })
  await router.push(initialPath)
  await router.isReady()
  const wrapper = mount(DocumentReaderView, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  await flushPromises()
  return { router, wrapper }
}

test('API-030 模式 A：携带 citationId 请求实时块原文并渲染 content，无快照提示', async () => {
  const fetchMock = stubFetchWithChunk({
    chunkId: '88',
    id: '88',
    documentId: '401',
    versionNo: 2,
    docTitle: '本科生缓考管理办法',
    section: '第三条',
    page: 1,
    content: '考试前三天提交缓考申请。',
    snapshot: false,
    contentSource: 'chunk',
    stale: false,
  })
  const { wrapper } = await mountReader('/kb/401?chunk=88&citationId=501')
  const chunkCalls = fetchMock.mock.calls
    .map((call) => String(call[0]))
    .filter((url) => url.includes('/api/v1/kb/chunks/'))
  expect(chunkCalls).toContain('/api/v1/kb/chunks/88?citationId=501')
  const banner = wrapper.get('.chunk-banner')
  expect(banner.text()).toContain('考试前三天提交缓考申请。')
  expect(banner.text()).not.toContain('历史引用快照')
  wrapper.unmount()
})

test('API-030 模式 B：snapshot=true 时展示历史快照提醒与原版本号，正文用保留片段', async () => {
  const fetchMock = stubFetchWithChunk({
    chunkId: '88',
    id: '88',
    documentId: '401',
    versionNo: 1,
    currentVersionNo: 2,
    docTitle: '本科生缓考管理办法',
    section: '第三条',
    page: 1,
    content: '当时保留的引用摘录片段。',
    excerpt: '当时保留的引用摘录片段。',
    snapshot: true,
    contentSource: 'citation_snapshot',
    stale: true,
    staleReason: 'version_superseded',
  })
  const { wrapper } = await mountReader('/kb/401?chunk=88&citationId=502')
  const banner = wrapper.get('.chunk-banner')
  expect(banner.text()).toContain('历史引用快照（第 1 版）')
  expect(banner.text()).toContain('当时保留的引用摘录片段。')
  const urls = fetchMock.mock.calls.map((call) => String(call[0]))
  expect(urls.some((u) => u.endsWith('/api/v1/kb/chunks/88?citationId=502'))).toBe(true)
  wrapper.unmount()
})

test('API-030 路由清理：仅有 citationId 无 chunk 不发块请求，移除 chunk 参数后清空横幅内容', async () => {
  const fetchMock = stubFetchWithChunk({
    chunkId: '88',
    id: '88',
    documentId: '401',
    versionNo: 2,
    content: '实时原文片段',
    snapshot: false,
  })
  const { router, wrapper } = await mountReader('/kb/401?citationId=501')
  await flushPromises()
  const chunkCalls1 = fetchMock.mock.calls.filter((call) =>
    String(call[0]).includes('/api/v1/kb/chunks/'),
  )
  expect(chunkCalls1).toHaveLength(0)
  expect(wrapper.find('.chunk-banner').exists()).toBe(false)

  await router.push('/kb/401?chunk=88')
  await flushPromises()
  await flushPromises()
  expect(wrapper.get('.chunk-banner').text()).toContain('实时原文片段')

  await router.push('/kb/401')
  await flushPromises()
  await flushPromises()
  expect(wrapper.text()).not.toContain('实时原文片段')
  wrapper.unmount()
})
