import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminDocDetailView from '@/views/admin/AdminDocDetailView.vue'

interface ChunkFixture {
  id: string
  chunkIndex: number
  section: string
  sectionTitle: string
  content: string
  revision: number
  charCount: number
  enabled: boolean
  versionNo: number
  charStart: number
  charEnd: number
  pageStart: number | null
  pageEnd: number | null
}

interface RecordedCall {
  method: string
  path: string
  search: string
  body: Record<string, unknown> | undefined
  headers: Headers
}

const BASE_CHUNKS: ChunkFixture[] = [
  {
    id: 'c1',
    chunkIndex: 1,
    section: '第一章',
    sectionTitle: '第一章',
    content: '第一条 A😀转专业',
    revision: 1,
    charCount: 9,
    enabled: true,
    versionNo: 1,
    charStart: 0,
    charEnd: 9,
    pageStart: 1,
    pageEnd: 1,
  },
  {
    id: 'c2',
    chunkIndex: 2,
    section: '第二章',
    sectionTitle: '第二章',
    content: '第二条 学籍管理',
    revision: 1,
    charCount: 7,
    enabled: true,
    versionNo: 1,
    charStart: 9,
    charEnd: 16,
    pageStart: 1,
    pageEnd: 1,
  },
  {
    id: 'c3',
    chunkIndex: 3,
    section: '第三章',
    sectionTitle: '第三章',
    content: '第三条 奖学金申请',
    revision: 1,
    charCount: 8,
    enabled: true,
    versionNo: 1,
    charStart: 16,
    charEnd: 24,
    pageStart: 2,
    pageEnd: 2,
  },
]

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
    fileName: 'policy.docx',
    fileType: 'docx',
    fileSize: 2048,
    progress: 100,
    step: 'ready',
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
    chunkCount: 3,
    ...overrides,
  }
}

async function mountPage(options: {
  detail?: Record<string, unknown>
  chunks?: ChunkFixture[]
  revision?: number
  sourceText?: string
  onApi?: (call: RecordedCall, callIndex: number) => Response | Promise<Response> | null
  onGet?: (path: string, search: string) => Response | Promise<Response> | null
} = {}) {
  const detail = detailFixture(options.detail)
  const chunkItems = structuredClone(options.chunks ?? BASE_CHUNKS)
  let revision = options.revision ?? 7
  const calls: RecordedCall[] = []
  const getCalls: string[] = []

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = init?.method ?? 'GET'
    if (method === 'GET') {
      getCalls.push(`${url.pathname}${url.search}`)
      const custom = await options.onGet?.(url.pathname, url.search)
      if (custom) return custom
    } else {
      const record: RecordedCall = {
        method,
        path: url.pathname,
        search: url.search,
        body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined,
        headers: new Headers(init?.headers),
      }
      calls.push(record)
      const custom = await options.onApi?.(record, calls.length - 1)
      if (custom) return custom
      if (url.pathname === '/api/v1/admin/documents/101/chunks') {
        return Response.json({
          id: 'c-new',
          documentId: '101',
          versionNo: 1,
          chunkIndex: 4,
          sectionTitle: '新章节',
          pageStart: null,
          pageEnd: null,
          charStart: 1,
          charEnd: 4,
          content: '😀转专',
          revision: 1,
        })
      }
      if (url.pathname === '/api/v1/admin/chunks/merge') {
        return Response.json({ ...chunkItems[0], revision: 2 })
      }
      if (url.pathname === '/api/v1/admin/chunks/c1/split') {
        return Response.json({ items: [chunkItems[0], { ...chunkItems[0], id: 'c-split' }] })
      }
      return Response.json({})
    }
    if (url.pathname === '/api/v1/kb/departments') {
      return Response.json([{ id: '5', name: '研究生院', sortOrder: 5 }])
    }
    if (url.pathname === '/api/v1/kb/topics') {
      return Response.json([{ id: '3', name: '教务', enabled: true, sortOrder: 1 }])
    }
    if (url.pathname.match(/\/admin\/documents\/(101|102)\/chunks$/)) {
      return Response.json({
        items: chunkItems,
        page: 1,
        pageSize: 20,
        total: chunkItems.length,
        versionNo: 1,
        revision,
      })
    }
    if (url.pathname.match(/\/admin\/documents\/(101|102)\/versions$/)) {
      return Response.json({ items: [] })
    }
    if (url.pathname.match(/\/admin\/documents\/(101|102)$/)) {
      return Response.json({
        ...detail,
        id: url.pathname.split('/').at(-1),
        ...(url.searchParams.get('includeExtractedText') === 'true'
          ? { extractedText: options.sourceText ?? 'A😀转专业B' }
          : {}),
      })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/admin/docs', component: { template: '<div />' } },
      { path: '/admin/docs/:id', component: { template: '<div />' } },
      { path: '/kb/:documentId', component: { template: '<div />' } },
    ],
  })
  await router.push('/admin/docs/101')
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'chunk-ops-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { wrapper, router, fetchMock, calls, getCalls, setRevision: (value: number) => { revision = value } }
}

async function openChunks(wrapper: VueWrapper): Promise<void> {
  const tab = wrapper.findAll('.detail-tabs button').find((button) => button.text().includes('分块'))
  expect(tab).toBeDefined()
  await tab!.trigger('click')
  await flushPromises()
}

async function openAddDialog(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-testid="chunk-add-open"]').trigger('click')
  await flushPromises()
}

async function selectSourceRange(
  wrapper: VueWrapper,
  startUnit: number,
  endUnit: number,
): Promise<void> {
  const source = wrapper.get('[data-testid="chunk-add-source"]')
  const el = source.element as HTMLTextAreaElement
  el.selectionStart = startUnit
  el.selectionEnd = endUnit
  await source.trigger('select')
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

test('只读/处理中状态禁用新增、合并、拆分并展示中文原因', async () => {
  const readOnly = await mountPage({
    detail: { publishStatus: 'published', versionNo: 1, publishedVersionNo: 1 },
  })
  try {
    await openChunks(readOnly.wrapper)
    expect(readOnly.wrapper.get('[data-testid="chunk-add-open"]').attributes('disabled')).toBeDefined()
    expect(readOnly.wrapper.get('[data-testid="chunk-merge-open"]').attributes('disabled')).toBeDefined()
    expect(readOnly.wrapper.get('[data-testid="chunk-split-c1"]').attributes('disabled')).toBeDefined()
    expect(readOnly.wrapper.get('[data-testid="chunk-ops-disabled-reason"]').text()).toContain('只读')
    expect(readOnly.wrapper.find('[data-testid="chunk-select-c1"]').exists()).toBe(false)
  } finally {
    readOnly.wrapper.unmount()
  }

  const processing = await mountPage({ detail: { status: 'processing' } })
  try {
    await openChunks(processing.wrapper)
    expect(processing.wrapper.get('[data-testid="chunk-add-open"]').attributes('disabled')).toBeDefined()
    expect(processing.wrapper.get('[data-testid="chunk-ops-disabled-reason"]').text()).toContain('处理中')
  } finally {
    processing.wrapper.unmount()
  }
})

test('新增块按 Unicode 码点换算选区，携带 If-Match/Idempotency-Key 且不发送 reason', async () => {
  const page = await mountPage({ sourceText: 'A😀转专业B' })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    expect(page.getCalls.some((url) => url.includes('includeExtractedText=true'))).toBe(true)
    expect(page.wrapper.get('[data-testid="chunk-add-submit"]').attributes('disabled')).toBeDefined()
    // UTF-16 单位 [1,5) 对应 emoji + 两个中文字符 = 码点 [1,4)
    await selectSourceRange(page.wrapper, 1, 5)
    expect(page.wrapper.get('[data-testid="chunk-add-preview"]').text()).toContain('😀转专')
    expect(page.wrapper.get('[data-testid="chunk-add-range"]').text()).toContain('1～4')
    await page.wrapper.get('[data-testid="chunk-add-section-title"]').setValue('表情章节')
    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()

    expect(page.calls).toHaveLength(1)
    const call = page.calls[0]
    expect(call.method).toBe('POST')
    expect(call.path).toBe('/api/v1/admin/documents/101/chunks')
    expect(call.body).toEqual({
      versionNo: 1,
      charStart: 1,
      charEnd: 4,
      sectionTitle: '表情章节',
    })
    expect(call.body).not.toHaveProperty('reason')
    expect(call.headers.get('If-Match')).toBe('7')
    expect(call.headers.get('Idempotency-Key')).toBeTruthy()
    expect(page.wrapper.find('[data-testid="chunk-add-dialog"]').exists()).toBe(false)
  } finally {
    page.wrapper.unmount()
  }
})

test('新增请求挂起时禁止重复写入，成功后才关闭和刷新', async () => {
  const pending = Promise.withResolvers<Response>()
  const page = await mountPage({ onApi: () => pending.promise })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 1, 5)
    const button = page.wrapper.get('[data-testid="chunk-add-submit"]')
    await button.trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(1)
    expect(button.attributes('disabled')).toBeDefined()
    const before = page.getCalls.length
    await button.trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(1)
    expect(page.getCalls).toHaveLength(before)
    expect(page.wrapper.find('[data-testid="chunk-add-dialog"]').exists()).toBe(true)
    pending.resolve(Response.json({ id: 'c-new' }))
    await flushPromises()
    expect(page.wrapper.find('[data-testid="chunk-add-dialog"]').exists()).toBe(false)
    expect(page.getCalls.slice(before).some((url) => url.includes('/chunks?'))).toBe(true)
  } finally {
    page.wrapper.unmount()
  }
})

test.each(['成功', '失败'])('切换文档后旧提交晚到%s不影响新弹窗', async (result) => {
  const pending = Promise.withResolvers<Response>()
  const page = await mountPage({ onApi: () => pending.promise })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 0, 1)
    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(1)
    await page.router.push('/admin/docs/102')
    await flushPromises()
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 1, 5)
    const before = page.getCalls.length
    if (result === '成功') pending.resolve(Response.json({ id: 'c-new' }))
    else pending.reject(new TypeError('network down'))
    await flushPromises()
    expect(page.wrapper.get('[data-testid="chunk-add-preview"]').text()).toContain('😀转专')
    expect(page.wrapper.find('[data-testid="chunk-add-error"]').exists()).toBe(false)
    expect(page.wrapper.get('[data-testid="chunk-add-submit"]').attributes('disabled')).toBeUndefined()
    expect(page.getCalls).toHaveLength(before)
    expect(page.calls).toHaveLength(1)
  } finally {
    page.wrapper.unmount()
  }
})

test('修订预查挂起期间切换文档，不向新文档发送旧选区写请求', async () => {
  const refresh = Promise.withResolvers<Response>()
  let holdNextChunks = false
  const page = await mountPage({
    onGet: (path) => {
      if (holdNextChunks && path === '/api/v1/admin/documents/101/chunks') {
        holdNextChunks = false
        return refresh.promise
      }
      return null
    },
  })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 1, 5)
    holdNextChunks = true
    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(0)
    await page.router.push('/admin/docs/102')
    await flushPromises()
    refresh.resolve(
      Response.json({
        items: BASE_CHUNKS,
        page: 1,
        pageSize: 20,
        total: BASE_CHUNKS.length,
        versionNo: 1,
        revision: 7,
      }),
    )
    await flushPromises()
    expect(page.calls).toHaveLength(0)
  } finally {
    page.wrapper.unmount()
  }
})

test('新增块网络失败保留选区，同 payload 手动重试复用同一 Idempotency-Key', async () => {
  let attempts = 0
  const page = await mountPage({
    onApi: (call) => {
      if (call.path === '/api/v1/admin/documents/101/chunks') {
        attempts += 1
        if (attempts === 1) throw new TypeError('network down')
        return Response.json({ id: 'c-new', revision: 1 })
      }
      return null
    },
  })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 0, 1)
    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.wrapper.find('[data-testid="chunk-add-dialog"]').exists()).toBe(true)
    expect(page.wrapper.get('[data-testid="chunk-add-error"]').text().length).toBeGreaterThan(0)

    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(2)
    expect(page.calls[0].headers.get('Idempotency-Key')).toBe(
      page.calls[1].headers.get('Idempotency-Key'),
    )
    expect(page.calls[0].body).toEqual(page.calls[1].body)
  } finally {
    page.wrapper.unmount()
  }
})

test('新增块 409 REVISION_CONFLICT 不自动重提，刷新后手动重试使用新 revision 与新 key', async () => {
  const page = await mountPage({
    onApi: (call) => {
      if (call.path !== '/api/v1/admin/documents/101/chunks') return null
      if (page.calls.length === 1) {
        page.setRevision(8)
        return Response.json(
          { code: 'REVISION_CONFLICT', message: '资源版本已变化，请刷新后重试', requestId: 'r1' },
          { status: 409 },
        )
      }
      return Response.json({ id: 'c-new', revision: 1 })
    },
  })
  try {
    await openChunks(page.wrapper)
    await openAddDialog(page.wrapper)
    await selectSourceRange(page.wrapper, 0, 1)
    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(1)
    expect(page.wrapper.find('[data-testid="chunk-add-dialog"]').exists()).toBe(true)
    expect(page.wrapper.get('[data-testid="chunk-add-error"]').text()).toContain('更新')

    await page.wrapper.get('[data-testid="chunk-add-submit"]').trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(2)
    expect(page.calls[0].headers.get('If-Match')).toBe('7')
    expect(page.calls[1].headers.get('If-Match')).toBe('8')
    expect(page.calls[0].headers.get('Idempotency-Key')).not.toBe(
      page.calls[1].headers.get('Idempotency-Key'),
    )
  } finally {
    page.wrapper.unmount()
  }
})

test('合并块仅允许连续相邻块，按 chunkIndex 升序提交且成功后清空选择', async () => {
  const page = await mountPage()
  try {
    await openChunks(page.wrapper)
    await page.wrapper.get('[data-testid="chunk-select-c1"]').setValue(true)
    await page.wrapper.get('[data-testid="chunk-select-c3"]').setValue(true)
    await flushPromises()
    expect(page.wrapper.get('[data-testid="chunk-merge-validation"]').text()).toContain('缺少第 2 块')
    expect(page.wrapper.get('[data-testid="chunk-merge-open"]').attributes('disabled')).toBeDefined()
    await page.wrapper.get('[data-testid="chunk-select-c1"]').setValue(false)
    await page.wrapper.get('[data-testid="chunk-select-c3"]').setValue(false)

    // 逆序勾选 c2 -> c1，提交仍按 chunkIndex 升序。
    await page.wrapper.get('[data-testid="chunk-select-c2"]').setValue(true)
    await page.wrapper.get('[data-testid="chunk-select-c1"]').setValue(true)
    await flushPromises()
    expect(page.wrapper.find('[data-testid="chunk-merge-validation"]').exists()).toBe(false)
    await page.wrapper.get('[data-testid="chunk-merge-open"]').trigger('click')
    await flushPromises()
    await page.wrapper.get('[data-testid="chunk-merge-reason"]').setValue('合并相邻条款')
    await page.wrapper.get('[data-testid="chunk-merge-submit"]').trigger('click')
    await flushPromises()

    expect(page.calls).toHaveLength(1)
    const call = page.calls[0]
    expect(call.path).toBe('/api/v1/admin/chunks/merge')
    expect(call.body).toEqual({
      chunkIds: ['c1', 'c2'],
      revision: 7,
      reason: '合并相邻条款',
    })
    expect(call.headers.get('Idempotency-Key')).toBeTruthy()
    expect(call.headers.get('If-Match')).toBeNull()
    expect(page.wrapper.find('[data-testid="chunk-merge-tray"]').exists()).toBe(false)
  } finally {
    page.wrapper.unmount()
  }
})

test('拆分块支持点击/滑块同步码点边界、实时左右预览与正确请求字段', async () => {
  const page = await mountPage()
  try {
    await openChunks(page.wrapper)
    await page.wrapper.get('[data-testid="chunk-split-c1"]').trigger('click')
    await flushPromises()
    const slider = page.wrapper.get('[data-testid="chunk-split-slider"]')
    expect(slider.attributes('min')).toBe('1')
    expect(slider.attributes('max')).toBe('8')

    const content = page.wrapper.get('[data-testid="chunk-split-content"]')
    const textarea = content.element as HTMLTextAreaElement
    textarea.selectionStart = 7
    await content.trigger('click')
    await flushPromises()
    expect(page.wrapper.get('[data-testid="chunk-split-left"]').text()).toBe('第一条 A😀')
    expect(page.wrapper.get('[data-testid="chunk-split-right"]').text()).toBe('转专业')
    expect(page.wrapper.get('[data-testid="chunk-split-offset"]').text()).toContain('第 6 个字')

    const sliderEl = slider.element as HTMLInputElement
    sliderEl.value = '8'
    await slider.trigger('input')
    await flushPromises()
    expect(page.wrapper.get('[data-testid="chunk-split-left"]').text()).toBe('第一条 A😀转专')
    expect(page.wrapper.get('[data-testid="chunk-split-right"]').text()).toBe('业')
    await page.wrapper.get('[data-testid="chunk-split-submit"]').trigger('click')
    await flushPromises()

    expect(page.calls).toHaveLength(1)
    const call = page.calls[0]
    expect(call.path).toBe('/api/v1/admin/chunks/c1/split')
    expect(call.body).toEqual({ offset: 8, revision: 7 })
    expect(call.body).not.toHaveProperty('reason')
    expect(call.headers.get('Idempotency-Key')).toBeTruthy()
    expect(call.headers.get('If-Match')).toBeNull()
  } finally {
    page.wrapper.unmount()
  }
})

test('拆分边界超出原块字符范围或产生空白半边时禁用提交并提示', async () => {
  const edited: ChunkFixture = {
    ...BASE_CHUNKS[0],
    content: '第一条 A😀转专业额外延伸',
    revision: 2,
    charEnd: 9,
  }
  const page = await mountPage({ chunks: [edited] })
  try {
    await openChunks(page.wrapper)
    await page.wrapper.get('[data-testid="chunk-split-c1"]').trigger('click')
    await flushPromises()
    const slider = page.wrapper.get('[data-testid="chunk-split-slider"]')
    const sliderEl = slider.element as HTMLInputElement
    sliderEl.value = '9'
    await slider.trigger('input')
    await flushPromises()
    expect(page.wrapper.get('[data-testid="chunk-split-validation"]').text()).toContain('超出块原文字符范围')
    expect(page.wrapper.get('[data-testid="chunk-split-submit"]').attributes('disabled')).toBeDefined()
    expect(page.calls).toHaveLength(0)
  } finally {
    page.wrapper.unmount()
  }
})

test('编辑块仍使用块级 chunk.revision 作为 If-Match，与版本 revision 隔离', async () => {
  const page = await mountPage({ revision: 7 })
  try {
    await openChunks(page.wrapper)
    const firstChunk = page.wrapper.findAll('.chunk-item')[0]
    const editButton = firstChunk.findAll('button').find((button) => button.text().includes('编辑'))
    expect(editButton).toBeDefined()
    await editButton!.trigger('click')
    await flushPromises()
    await page.wrapper.get('textarea.textarea').setValue('第一条 修改后的正文')
    const reasonInput = page.wrapper
      .findAll('input.input')
      .find((input) => input.attributes('placeholder')?.includes('修正'))
    expect(reasonInput).toBeDefined()
    await reasonInput!.setValue('修正 OCR 错字')
    const saveButton = page.wrapper.findAll('button').find((button) => button.text().includes('保存候选分块'))
    expect(saveButton).toBeDefined()
    await saveButton!.trigger('click')
    await flushPromises()
    expect(page.calls).toHaveLength(1)
    expect(page.calls[0].method).toBe('PATCH')
    expect(page.calls[0].path).toBe('/api/v1/admin/chunks/c1')
    expect(page.calls[0].headers.get('If-Match')).toBe('1')
  } finally {
    page.wrapper.unmount()
  }
})
