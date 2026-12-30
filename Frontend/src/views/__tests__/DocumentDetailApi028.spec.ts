import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import DocumentReaderView from '../user/DocumentReaderView.vue'

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => {
    resolve = r
  })
  return { promise, resolve }
}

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

function api028Detail(overrides: Record<string, unknown> = {}) {
  return {
    id: '401',
    title: '本科生学籍管理办法（2026 修订）',
    summary: '规定学籍注册、休学与复学的基本条件。',
    policy: {
      policyNo: '莞工教〔2026〕12号',
      issuedOn: '2026-09-01',
      validFrom: '2026-09-01',
      validTo: null,
      audiences: ['undergraduate'],
      grades: [2026],
      campuses: [],
      sourceUrl: 'https://jwc.dgut.edu.cn/policy/401',
    },
    versionNo: 3,
    previewAvailable: true,
    chapters: [
      { title: '第一章 入学与注册', page: 1 },
      { title: '第二章 休学与复学', page: 4 },
    ],
    deptId: '11',
    deptName: '教务处',
    topicId: '9901',
    topicName: '学籍与考务',
    versionLabel: '第 3 版',
    issuedOn: '2026-09-01',
    validFrom: '2026-09-01',
    validTo: null,
    pages: 12,
    chunkCount: 48,
    updatedAt: '2026-12-20T10:00:00+08:00',
    source: 'https://jwc.dgut.edu.cn/policy/401',
    fileType: 'pdf',
    ...overrides,
  }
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
  return { router, wrapper }
}

test('API-028 详情 DTO 完整渲染责任部门、版本、政策有效期、主题与章节目录', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/v1/kb/documents/401')) {
      return Response.json(api028Detail(), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/401/preview')) {
      return Response.json({ code: 'NOT_IMPLEMENTED' }, { status: 501 })
    }
    if (url.startsWith('/api/v1/favorites')) {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 }, { status: 200 })
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { wrapper } = await mountReader('/kb/401')
  await flushPromises()
  await flushPromises()

  const text = wrapper.text()
  expect(text).toContain('本科生学籍管理办法（2026 修订）')
  expect(text).toContain('教务处')
  expect(text).toContain('第 3 版')
  expect(text).toContain('学籍与考务')
  expect(text).toContain('2026-09-01 起长期有效')
  expect(text).toContain('12 页')
  expect(text).not.toContain('检索片段')
  expect(text).toContain('2026-12-20 10:00')
  expect(wrapper.get('.paper__meta a').attributes('href')).toBe('https://jwc.dgut.edu.cn/policy/401')
  expect(text).not.toContain('undefined')
  const tocItems = wrapper.findAll('.toc-item')
  expect(tocItems.length).toBe(2)
  expect(tocItems[1].text()).toContain('第二章 休学与复学')
  expect(tocItems[1].text()).toContain('P.4')
  wrapper.unmount()
})

test('API-028 deferred：A→B 路由切换且 B 详情挂起时不展示旧 A 收藏按钮，B 就绪后渲染 B 字段', async () => {
  const bDetail = deferred<Response>()
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'DELETE') return new Response(null, { status: 204 })
    if (url.startsWith('/api/v1/favorites')) {
      return Response.json(
        {
          items: [
            {
              id: '8801',
              targetType: 'document',
              targetId: '401',
              title: 'A',
              available: true,
              invalidatedAt: null,
              createdAt: '2026-12-24T10:00:00+08:00',
            },
          ],
          page: 1,
          pageSize: 100,
          total: 1,
        },
        { status: 200 },
      )
    }
    if (url.includes('/preview')) return Response.json({ pages: [] }, { status: 200 })
    if (url.endsWith('/api/v1/kb/documents/401')) {
      return Response.json(api028Detail(), { status: 200 })
    }
    if (url.endsWith('/api/v1/kb/documents/402')) return bDetail.promise
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { router, wrapper } = await mountReader('/kb/401')
  await flushPromises()
  await flushPromises()
  expect(wrapper.find('.favorite-btn').exists()).toBe(true)

  await router.push('/kb/402')
  await flushPromises()
  // B 详情仍在途：绝不因旧 A 数据渲染可操作收藏按钮
  expect(wrapper.find('.favorite-btn').exists()).toBe(false)

  bDetail.resolve(
    Response.json(
      api028Detail({
        id: '402',
        title: '研究生奖助实施办法',
        deptName: '研究生院',
        topicName: '奖助评优',
        versionNo: 1,
        versionLabel: '第 1 版',
      }),
      { status: 200 },
    ),
  )
  await flushPromises()
  expect(wrapper.text()).toContain('研究生奖助实施办法')
  expect(wrapper.text()).toContain('研究生院')
  expect(wrapper.text()).not.toContain('本科生学籍管理办法（2026 修订）')
  wrapper.unmount()
})

test('API-028 返回 404 NOT_FOUND 时展示明确错误态与重试入口，不渲染伪造正文', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/v1/kb/documents/403')) {
      return Response.json(
        { code: 'NOT_FOUND', message: '文档不存在或当前不可查看', requestId: 'r-1' },
        { status: 404 },
      )
    }
    return Response.json({ pages: [] }, { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const { wrapper } = await mountReader('/kb/403')
  await flushPromises()
  await flushPromises()

  expect(wrapper.find('.reader-layout').exists()).toBe(false)
  expect(wrapper.text()).toContain('内容不存在')
  expect(wrapper.text()).toContain('NOT_FOUND')
  wrapper.unmount()
})
