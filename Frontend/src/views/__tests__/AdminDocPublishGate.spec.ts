import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminDocDetailView from '@/views/admin/AdminDocDetailView.vue'

const DEPARTMENTS = [{ id: '5', name: '研究生院', sortOrder: 5 }]

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'pr-b-gate-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function makeRouter() {
  const empty = { template: '<div />' }
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/admin/docs', component: empty },
      { path: '/admin/docs/:id', component: empty },
      { path: '/kb/:documentId', component: empty },
    ],
  })
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function detailFixture(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: '101',
    title: '研究生学籍管理规定',
    deptId: '5',
    topicId: '3',
    uploadedBy: '2',
    status: 'ready',
    publishStatus: 'draft',
    versionNo: 1,
    publishedVersionNo: null,
    revision: 5,
    createdAt: '2026-12-20T10:00:00+08:00',
    updatedAt: '2026-12-22T11:00:00+08:00',
    fileName: 'policy.pdf',
    fileType: 'PDF',
    fileSize: 2048,
    progress: 100,
    step: 'done',
    errorCode: null,
    errorMsg: null,
    policy: {
      validFrom: '2026-09-01',
      validTo: '2027-08-31',
      audiences: ['undergraduate'],
      grades: [2024],
      campuses: ['松山湖'],
      supersedesId: null,
    },
    policyNo: '研〔2026〕1号',
    sourceUrl: 'https://www.dgut.edu.cn/policy/101',
    issuedOn: '2026-08-20',
    issuer: '研究生院',
    docKind: 'policy',
    chunkCount: 6,
    ...overrides,
  }
}

async function mountDetail(
  initialDetail: Record<string, unknown>,
  overridesFetch?: (
    init: RequestInit | undefined,
    method: string,
    url: URL,
  ) => Promise<Response | null> | Response | null,
) {
  let currentDetail = initialDetail
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([])
    if (url.pathname === '/api/v1/admin/documents/101/chunks') {
      return Response.json({
        items: [
          {
            id: 'c1',
            chunkIndex: 1,
            sectionTitle: '总则',
            pageStart: 1,
            pageEnd: 1,
            charStart: 0,
            charEnd: 10,
            content: '第一条 学籍管理规定正文',
            revision: 1,
          },
        ],
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions') {
      return Response.json({ items: [] })
    }
    const custom = await overridesFetch?.(init, method, url)
    if (custom) return custom
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      return Response.json(currentDetail)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  await flushPromises()
  return {
    wrapper,
    fetchMock,
    setDetail(next: Record<string, unknown>) {
      currentDetail = next
    },
  }
}

async function openPublishDialog(wrapper: Awaited<ReturnType<typeof mountDetail>>['wrapper']) {
  const publishBtn = wrapper.findAll('button').find((b) => b.text().includes('发布当前稿'))
  expect(publishBtn).toBeDefined()
  await publishBtn!.trigger('click')
  await flushPromises()
}

test('pageGate=blocked_no_text_pages 展示页码提示块并拦截无原因提交', async () => {
  const publishBodies: Array<Record<string, unknown>> = []
  const { wrapper } = await mountDetail(
    detailFixture({
      pageGate: 'blocked_no_text_pages',
      pageReport: { noTextPages: [2, 7] },
    }),
    async (init, method) => {
      if (method === 'POST') {
        publishBodies.push(JSON.parse(String(init?.body)))
        return Response.json({ id: '101', versionNo: 1, publishStatus: 'published', revision: 6 })
      }
      return null
    },
  )
  try {
    await openPublishDialog(wrapper)
    const warning = wrapper.get('[data-testid="publish-no-text-warning"]')
    expect(warning.text()).toContain('第 2、7 页')
    expect(warning.text()).toContain('检测到第 2、7 页未提取到正文文本')
    expect(warning.text()).toContain('请先预览原文核对这些页；确认没有遗漏政策内容后再勾选下方确认')
    expect(warning.text()).toContain('我已核对上述页面，确认无漏政策内容')

    const reasonInput = warning.get('textarea[aria-label="无文本页确认原因"]')
    expect(reasonInput.attributes('maxlength')).toBe('500')
    expect(reasonInput.attributes('placeholder')).toContain('必填：说明人工核对了哪些页')

    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await flushPromises()
    const confirmBtn = () => wrapper.get('[data-testid="publish-confirm"]')
    expect(confirmBtn().attributes('disabled')).toBeDefined()

    await warning.get('input[type="checkbox"]').setValue(true)
    await flushPromises()
    expect(confirmBtn().attributes('disabled')).toBeUndefined()

    // 原因全空白：显示字段错误且不发请求。
    await reasonInput.setValue('   ')
    await confirmBtn().trigger('click')
    await flushPromises()
    expect(publishBodies).toHaveLength(0)
    expect(wrapper.get('[data-testid="publish-field-error-confirmReason"]').text()).toContain(
      '确认原因',
    )
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(true)

    await reasonInput.setValue('  已对照原 PDF 核对第2、7页扫描附表  ')
    await confirmBtn().trigger('click')
    await flushPromises()
    expect(publishBodies).toEqual([
      {
        versionNo: 1,
        longTermValidConfirmed: false,
        scopeVerified: true,
        confirmNoTextPages: true,
        confirmReason: '已对照原 PDF 核对第2、7页扫描附表',
      },
    ])
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('每次打开发布弹窗重置无文本页勾选与原因', async () => {
  const { wrapper } = await mountDetail(
    detailFixture({
      pageGate: 'blocked_no_text_pages',
      pageReport: { noTextPages: [3] },
    }),
  )
  try {
    await openPublishDialog(wrapper)
    await wrapper.get('[data-testid="publish-no-text-warning"] input[type="checkbox"]').setValue(true)
    await wrapper.get('[aria-label="无文本页确认原因"]').setValue('第一次填写的核对说明')
    await flushPromises()

    await wrapper.get('[data-testid="publish-dialog"] button[aria-label="关闭发布确认"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)

    await openPublishDialog(wrapper)
    expect(
      (wrapper.get('[data-testid="publish-no-text-warning"] input[type="checkbox"]').element as HTMLInputElement).checked,
    ).toBe(false)
    expect(
      (wrapper.get('[aria-label="无文本页确认原因"]').element as HTMLTextAreaElement).value,
    ).toBe('')
  } finally {
    wrapper.unmount()
  }
})

test('核对入口按钮真实切换到分块审核并重载分块、滚动到分块区', async () => {
  const scrollSpy = vi.fn()
  Object.defineProperty(Element.prototype, 'scrollIntoView', {
    configurable: true,
    value: scrollSpy,
  })
  const { wrapper, fetchMock } = await mountDetail(
    detailFixture({
      pageGate: 'blocked_no_text_pages',
      pageReport: { noTextPages: [4] },
    }),
  )
  try {
    const chunksCallsBefore = fetchMock.mock.calls.filter((call) =>
      String(call[0]).includes('/chunks'),
    ).length
    await openPublishDialog(wrapper)
    const reviewBtn = wrapper.get('[data-testid="publish-check-no-text-pages"]')
    await reviewBtn.trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)
    const chunksTab = wrapper
      .findAll('.detail-tabs button')
      .find((b) => b.text().includes('分块审核'))
    expect(chunksTab?.classes()).toContain('is-active')
    expect(wrapper.find('#doc-chunks-panel').exists()).toBe(true)
    const chunksCallsAfter = fetchMock.mock.calls.filter((call) =>
      String(call[0]).includes('/chunks'),
    ).length
    expect(chunksCallsAfter).toBeGreaterThan(chunksCallsBefore)
    expect(scrollSpy).toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

test('pageGate 非 blocked 时隐藏确认块，clear 不带确认直接发布', async () => {
  for (const gate of ['clear', 'confirmed', null]) {
    const publishBodies: Array<Record<string, unknown>> = []
    const { wrapper } = await mountDetail(
      detailFixture({ pageGate: gate, pageReport: { noTextPages: gate === 'confirmed' ? [2] : [] } }),
      async (init, method) => {
        if (method === 'POST') {
          publishBodies.push(JSON.parse(String(init?.body)))
          return Response.json({ id: '101', versionNo: 1, publishStatus: 'published', revision: 6 })
        }
        return null
      },
    )
    try {
      await openPublishDialog(wrapper)
      expect(wrapper.find('[data-testid="publish-no-text-warning"]').exists()).toBe(false)
      await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
      await wrapper.get('[data-testid="publish-confirm"]').trigger('click')
      await flushPromises()
      expect(publishBodies).toHaveLength(1)
      expect(publishBodies[0]?.confirmNoTextPages).toBeFalsy()
    } finally {
      wrapper.unmount()
    }
  }
})

test('后端 409 时保持弹窗展示错误并后台刷新详情同步 pageGate', async () => {
  const initial = detailFixture({
    pageGate: 'blocked_no_text_pages',
    pageReport: { noTextPages: [2] },
  })
  const mounted = await mountDetail(initial, async (_init, method) => {
    if (method === 'POST') {
      mounted.setDetail(
        detailFixture({ pageGate: 'confirmed', pageReport: { noTextPages: [2] } }),
      )
      return Response.json(
        {
          code: 'NOT_READY',
          message: '存在未提取到正文的页面，请核对原文后确认或补传文本版',
          details: [{ field: 'confirmNoTextPages', message: '需人工确认无文本页无漏后发布' }],
        },
        { status: 409 },
      )
    }
    return null
  })
  try {
    const detailGetsBefore = mounted.fetchMock.mock.calls.filter(
      (call) => String(call[0]).endsWith('/admin/documents/101') && (call[1]?.method ?? 'GET') === 'GET',
    ).length
    await openPublishDialog(mounted.wrapper)
    expect(mounted.wrapper.find('[data-testid="publish-no-text-warning"]').exists()).toBe(true)
    await mounted.wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await mounted.wrapper.get('[data-testid="publish-no-text-warning"] input[type="checkbox"]').setValue(true)
    await mounted.wrapper.get('[aria-label="无文本页确认原因"]').setValue('已核对第2页')
    await mounted.wrapper.get('[data-testid="publish-confirm"]').trigger('click')
    await flushPromises()

    expect(mounted.wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(true)
    expect(mounted.wrapper.get('[data-testid="publish-error-summary"]').text()).toContain(
      '存在未提取到正文的页面',
    )
    const detailGetsAfter = mounted.fetchMock.mock.calls.filter(
      (call) => String(call[0]).endsWith('/admin/documents/101') && (call[1]?.method ?? 'GET') === 'GET',
    ).length
    expect(detailGetsAfter).toBeGreaterThan(detailGetsBefore)
    expect(mounted.wrapper.find('[data-testid="publish-no-text-warning"]').exists()).toBe(false)
  } finally {
    mounted.wrapper.unmount()
  }
})
