import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminDocDetailView from '@/views/admin/AdminDocDetailView.vue'
import AdminDocsView from '@/views/admin/AdminDocsView.vue'

const DEPARTMENTS = [
  { id: '5', name: '研究生院', sortOrder: 5 },
  { id: '7', name: '教务部（招生办公室）', sortOrder: 1 },
  { id: '8', name: '财务处', sortOrder: 7 },
]

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'd28-admin-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function makeRouter() {
  const empty = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/admin/docs', component: empty },
      { path: '/admin/docs/:id', component: empty },
      { path: '/kb/:documentId', component: empty },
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

async function mountDetail(detail: Record<string, unknown>, overridesFetch?: (init?: RequestInit, method?: string, url?: URL) => Promise<Response> | null) {
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '3', name: '学工', sortOrder: 3 }])
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions') return Response.json({ items: [] })
    const custom = await overridesFetch?.(init, method, url)
    if (custom) return custom
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      return Response.json(detail)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  await flushPromises()
  return wrapper
}

async function mountList(fetchMock: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  await flushPromises()
  return wrapper
}

test('上传 FormData 携带 docKind 与 trim 后 issuer，空或纯空白 issuer 省略不传', async () => {
  const bodies: FormData[] = []
  const wrapper = await mountList(async (input, init) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '3', name: '学工', sortOrder: 3 }])
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      bodies.push(init?.body as FormData)
      return Response.json(
        { items: [{ index: 0, documentId: '201', versionNo: 1, status: 'pending', publishStatus: 'draft' }] },
        { status: 202 },
      )
    }
    if (url.pathname === '/api/v1/admin/documents') return Response.json({ items: [], total: 0 })
    throw new Error(`unexpected ${method} ${url.pathname}`)
  })
  try {
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('5')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    await wrapper.get('select[aria-label="上传内容类型"]').setValue('guide')
    await wrapper.get('input[aria-label="上传发文机构"]').setValue('  研究生院  ')
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['%PDF-1.4 a'], 'a.pdf', { type: 'application/pdf' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()

    expect(bodies).toHaveLength(1)
    expect(bodies[0]?.get('docKind')).toBe('guide')
    expect(bodies[0]?.get('issuer')).toBe('研究生院')

    // 纯空白 issuer 省略该 Form 字段，docKind 默认 policy 仍传
    await wrapper.get('select[aria-label="上传内容类型"]').setValue('policy')
    await wrapper.get('input[aria-label="上传发文机构"]').setValue('   ')
    await fileInput.trigger('change')
    await flushPromises()
    expect(bodies).toHaveLength(2)
    expect(bodies[1]?.get('docKind')).toBe('policy')
    expect(bodies[1]?.has('issuer')).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('上传 issuer 超长前端拦截不发请求，后端 422 field 映射到控件提示', async () => {
  let uploadCalls = 0
  let return422 = false
  const wrapper = await mountList(async (input, init) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '3', name: '学工', sortOrder: 3 }])
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      uploadCalls += 1
      if (return422) {
        return Response.json(
          {
            code: 'VALIDATION_ERROR',
            message: '提交的数据不满足约束',
            details: [
              { field: 'docKind', message: '必须是四值之一' },
              { field: 'issuer', message: 'issuer 长度不合法' },
            ],
          },
          { status: 422 },
        )
      }
      return Response.json({ items: [{ index: 0, documentId: '202' }] }, { status: 202 })
    }
    if (url.pathname === '/api/v1/admin/documents') return Response.json({ items: [], total: 0 })
    throw new Error(`unexpected ${method} ${url.pathname}`)
  })
  try {
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('5')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    await wrapper.get('input[aria-label="上传发文机构"]').setValue('长'.repeat(201))
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['%PDF-1.4'], 'a.pdf', { type: 'application/pdf' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    expect(uploadCalls).toBe(0)
    expect(wrapper.get('[data-testid="upload-error-issuer"]').text()).toContain('200')

    await wrapper.get('input[aria-label="上传发文机构"]').setValue('教务处')
    return422 = true
    await fileInput.trigger('change')
    await flushPromises()
    expect(uploadCalls).toBe(1)
    expect(wrapper.get('[data-testid="upload-error-docKind"]').text()).toContain('四值')
    expect(wrapper.get('[data-testid="upload-error-issuer"]').text()).toContain('不合法')
  } finally {
    wrapper.unmount()
  }
})

test('管理列表显示中文类型标签并按 docKind 筛选传参、重置取消', async () => {
  const listUrls: string[] = []
  const wrapper = await mountList(async (input) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '3', name: '学工', sortOrder: 3 }])
    if (url.pathname === '/api/v1/admin/documents') {
      listUrls.push(`${url.pathname}${url.search}`)
      return Response.json({
        items: [
          { id: '1', title: '政策A', deptId: '7', topicId: '3', status: 'ready', publishStatus: 'published', versionNo: 1, publishedVersionNo: 1, revision: 1, createdAt: '', updatedAt: '', docKind: 'policy', issuer: null },
          { id: '2', title: '参考B', deptId: '7', topicId: '3', status: 'ready', publishStatus: 'published', versionNo: 1, publishedVersionNo: 1, revision: 1, createdAt: '', updatedAt: '', docKind: 'reference', issuer: '教育部' },
          { id: '3', title: '指南C', deptId: '7', topicId: '3', status: 'ready', publishStatus: 'published', versionNo: 1, publishedVersionNo: 1, revision: 1, createdAt: '', updatedAt: '', docKind: 'guide', issuer: null },
          { id: '4', title: '表单D', deptId: '5', topicId: '3', status: 'ready', publishStatus: 'published', versionNo: 1, publishedVersionNo: 1, revision: 1, createdAt: '', updatedAt: '', docKind: 'form', issuer: '教务处' },
        ],
        total: 4,
        page: 1,
        pageSize: 8,
      })
    }
    throw new Error(`unexpected ${url.pathname}`)
  })
  try {
    const text = wrapper.text()
    expect(text).toContain('本校制度')
    expect(text).toContain('上级/外部参考')
    expect(text).toContain('办事指南')
    expect(text).toContain('空白表单模板')
    expect(text).toContain('落款：教育部')

    await wrapper.get('select[aria-label="内容类型"]').setValue('form')
    await flushPromises()
    expect(listUrls.at(-1)).toContain('docKind=form')

    await wrapper.get('select[aria-label="内容类型"]').setValue('')
    await flushPromises()
    expect(listUrls.at(-1)).not.toContain('docKind=')
  } finally {
    wrapper.unmount()
  }
})

test('草稿 PATCH issuer 清空传 null、docKind 提交并展示后端 422 issuer 提示', async () => {
  let patchBody: Record<string, unknown> | null = null
  let failNext = false
  const wrapper = await mountDetail(detailFixture({ issuer: '教务处', docKind: 'guide' }), async (_init, method) => {
    if (method === 'PATCH') {
      if (failNext) {
        return Response.json(
          { code: 'VALIDATION_ERROR', message: '校验失败', details: [{ field: 'issuer', message: '发文机构过长或格式不符' }] },
          { status: 422 },
        )
      }
      return Response.json(detailFixture({ issuer: null, docKind: 'form' }))
    }
    return null
  })
  try {
    const issuerInput = wrapper.get('input[aria-label="发文机构"]')
    expect((issuerInput.element as HTMLInputElement).value).toBe('教务处')
    expect((wrapper.get('select[aria-label="编辑内容类型"]').element as HTMLSelectElement).value).toBe('guide')

    await issuerInput.setValue('   ')
    await wrapper.get('select[aria-label="编辑内容类型"]').setValue('form')
    await wrapper.get('form#doc-metadata-form').trigger('submit')
    await flushPromises()
    expect(patchBody === null || typeof patchBody === 'object').toBe(true)
    const lastPatch = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls.findLast(
      (call) => (call[1]?.method ?? 'GET') === 'PATCH',
    )
    patchBody = JSON.parse(String(lastPatch?.[1]?.body)) as Record<string, unknown>
    expect(patchBody.issuer).toBeNull()
    expect(patchBody.docKind).toBe('form')

    failNext = true
    await issuerInput.setValue('另一个机构')
    await wrapper.get('form#doc-metadata-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="metadata-error-issuer"]').text()).toContain('发文机构过长')
  } finally {
    wrapper.unmount()
  }
})

test('严格档无 validTo 须勾长期有效与 scopeVerified，齐全后提交两个布尔', async () => {
  const publishBodies: Array<Record<string, unknown>> = []
  const wrapper = await mountDetail(
    detailFixture({ policy: { validFrom: null, validTo: null, audiences: [], grades: [], campuses: [] } }),
    async (_init, method) => {
      if (method === 'POST') {
        publishBodies.push(JSON.parse(String(_init?.body)))
        return Response.json({ id: '101', versionNo: 1, publishStatus: 'published', revision: 6 })
      }
      return null
    },
  )
  try {
    await wrapper.get('button').trigger('focus')
    const publishBtn = wrapper.findAll('button').find((b) => b.text().includes('发布当前稿'))!
    await publishBtn.trigger('click')
    await flushPromises()

    const confirmBtn = () => wrapper.get('[data-testid="publish-confirm"]')
    expect(confirmBtn().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="publish-missing-hints"]').text()).toContain('长期有效')
    expect(wrapper.get('[data-testid="publish-missing-hints"]').text()).toContain('适用人群')

    await wrapper.get('[data-testid="publish-long-term-check"]').setValue(true)
    await flushPromises()
    expect(confirmBtn().attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="publish-missing-hints"]').text()).not.toContain('长期有效')
    expect(wrapper.get('[data-testid="publish-missing-hints"]').text()).toContain('适用人群')

    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await flushPromises()
    expect(confirmBtn().attributes('disabled')).toBeUndefined()
    await confirmBtn().trigger('click')
    await flushPromises()
    expect(publishBodies).toEqual([
      { versionNo: 1, longTermValidConfirmed: true, scopeVerified: true },
    ])
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('form 档发布弹窗豁免有效期但强制 scopeVerified', async () => {
  const publishBodies: Array<Record<string, unknown>> = []
  const wrapper = await mountDetail(
    detailFixture({
      docKind: 'form',
      issuedOn: null,
      sourceUrl: 'https://www.dgut.edu.cn/forms/1',
      policy: { validFrom: null, validTo: null, audiences: [], grades: [], campuses: [] },
    }),
    async (_init, method) => {
      if (method === 'POST') {
        publishBodies.push(JSON.parse(String(_init?.body)))
        return Response.json({ id: '101', versionNo: 1, publishStatus: 'published', revision: 6 })
      }
      return null
    },
  )
  try {
    await wrapper.findAll('button').find((b) => b.text().includes('发布当前稿'))!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="publish-form-notice"]').text()).toContain('不会进入 AI 问答检索')
    expect(wrapper.find('[data-testid="publish-long-term-check"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('确认本文件长期有效')
    expect(wrapper.get('[data-testid="publish-confirm"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await flushPromises()
    expect(wrapper.get('[data-testid="publish-confirm"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="publish-confirm"]').trigger('click')
    await flushPromises()
    expect(publishBodies).toEqual([
      { versionNo: 1, longTermValidConfirmed: false, scopeVerified: true },
    ])
  } finally {
    wrapper.unmount()
  }
})

test('后端返回 422 多字段 details 时弹窗保持打开并逐字段高亮显示 message', async () => {
  const wrapper = await mountDetail(detailFixture(), async (_init, method) => {
    if (method === 'POST') {
      return Response.json(
        {
          code: 'VALIDATION_ERROR',
          message: '发布元数据门禁校验未通过',
          details: [
            { field: 'validTo', message: '有效期已失效需重新核对' },
            { field: 'scopeVerified', message: '请重新确认适用范围' },
          ],
        },
        { status: 422 },
      )
    }
    return null
  })
  try {
    await wrapper.findAll('button').find((b) => b.text().includes('发布当前稿'))!.trigger('click')
    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await wrapper.get('[data-testid="publish-confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="publish-error-summary"]').text()).toContain('有效期已失效需重新核对')
    expect(wrapper.get('[data-testid="publish-field-error-validTo"]').text()).toContain('有效期已失效需重新核对')
    expect(wrapper.get('[data-testid="publish-field-error-scopeVerified"]').text()).toContain('请重新确认适用范围')
    // 用户勾选状态保留
    expect((wrapper.get('[data-testid="publish-scope-check"]').element as HTMLInputElement).checked).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

test('缺 sourceUrl/issuedOn 时禁用确认并引导去编辑元数据补全', async () => {
  const wrapper = await mountDetail(detailFixture({ sourceUrl: null, issuedOn: null }))
  try {
    await wrapper.findAll('button').find((b) => b.text().includes('发布当前稿'))!.trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await wrapper.get('[data-testid="publish-long-term-check"]').setValue(true)
    await flushPromises()

    expect(wrapper.get('[data-testid="publish-confirm"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="publish-hard-blockers"]').text()).toContain('http(s)')
    expect(wrapper.get('[data-testid="publish-hard-blockers"]').text()).toContain('印发日期')

    await wrapper.get('[data-testid="publish-go-edit-metadata"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)
    expect(wrapper.find('#doc-metadata-form').exists()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})
