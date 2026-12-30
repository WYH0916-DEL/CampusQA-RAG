import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { nextTick } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminDocDetailView from '@/views/admin/AdminDocDetailView.vue'
import AdminDocsView from '@/views/admin/AdminDocsView.vue'

const DEPARTMENTS = [
  { id: '7', name: '教务部（招生办公室）', sortOrder: 1 },
  { id: '9', name: '图书馆', sortOrder: 2 },
]

const TOPICS = [
  { id: '2', name: '教务', sortOrder: 2 },
  { id: '3', name: '学工', sortOrder: 3 },
]

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'docs-test-session',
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

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

test('文档列表使用 API-025 真实字典与 DocumentSummary 字段并保留真实筛选 ID', async () => {
  const listCalls: string[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents' && (init?.method ?? 'GET') === 'GET') {
      listCalls.push(`${url.pathname}${url.search}`)
      return Response.json({
        items: [
          {
            id: '101', title: '真实文档标题', deptId: '7', topicId: '3', status: 'ready',
            publishStatus: 'published', versionNo: 4, publishedVersionNo: 3, revision: 8,
            createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
          },
          {
            id: '102', title: '未发布候选文档', deptId: '9', topicId: '2', status: 'processing',
            publishStatus: 'draft', versionNo: 5, publishedVersionNo: null, revision: 2,
            createdAt: '2026-12-21T09:00:00+08:00', updatedAt: '2026-12-23T09:00:00+08:00',
          },
        ],
        total: 2,
        page: 1,
        pageSize: 8,
      })
    }
    throw new Error(`unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    const deptFilter = wrapper.get('select[aria-label="责任部门"]')
    expect(deptFilter.findAll('option').map((option) => option.text())).toEqual([
      '全部部门', '教务部（招生办公室）', '图书馆',
    ])
    expect(deptFilter.findAll('option').map((option) => option.attributes('value'))).toEqual(['', '7', '9'])
    expect(wrapper.text()).not.toContain('财务处')
    expect(wrapper.text()).not.toContain('后勤保障部')

    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    const publishedRow = rows[0]
    expect(publishedRow.text()).toContain('真实文档标题')
    expect(publishedRow.text()).toContain('教务部（招生办公室）')
    expect(publishedRow.text()).toContain('学工')
    expect(publishedRow.text()).toContain('2026-12-22 11:00')
    expect(publishedRow.text()).not.toContain('主题 #')
    expect(publishedRow.text()).not.toContain('修订号')
    expect(publishedRow.text()).toContain('解析就绪')
    expect(publishedRow.text()).toContain('已发布')
    expect(publishedRow.text()).toContain('候选版本 v4')
    expect(publishedRow.text()).toContain('线上版本 v3')
    expect(publishedRow.text()).not.toContain('0 页')
    expect(publishedRow.text()).not.toContain('0 段')
    expect(publishedRow.text()).not.toContain('发布日期待确认')

    const draftRow = rows[1]
    expect(draftRow.text()).toContain('未发布候选文档')
    expect(draftRow.text()).toContain('图书馆')
    expect(draftRow.text()).toContain('解析中')
    expect(draftRow.text()).toContain('草稿')
    expect(draftRow.text()).toContain('候选版本 v5')
    expect(draftRow.text()).not.toContain('线上版本')
    expect(draftRow.text()).not.toContain('待生成候选稿')

    await deptFilter.setValue('7')
    await flushPromises()
    expect(listCalls.at(-1)).toContain('deptId=7')
    expect(listCalls.at(-1)).not.toContain('deptId=1')
  } finally {
    wrapper.unmount()
  }
})

test('部门字典失败时显示明确 API 状态且不伪造部门名称', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') {
      return Response.json({ code: 'UNAVAILABLE', message: '部门服务不可用' }, { status: 503 })
    }
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents') {
      return Response.json({
        items: [{
          id: '101', title: '待解析文档', deptId: '7', topicId: '3', status: 'pending',
          publishStatus: 'draft', versionNo: 1, publishedVersionNo: null, revision: 1,
          createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-20T10:00:00+08:00',
        }],
        total: 1,
      })
    }
    throw new Error(`unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(wrapper.get('[data-testid="department-dict-status"]').text()).toContain('加载部门失败')
    expect(wrapper.get('[data-testid="department-dict-status"]').text()).not.toContain('UNAVAILABLE')
    expect(wrapper.get('select[aria-label="责任部门"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('tbody tr').text()).toContain('部门暂不可用')
    expect(wrapper.get('tbody tr').text()).not.toContain('财务处')
    expect(wrapper.findAll('button').find((button) => button.text().includes('上传文档'))?.attributes('disabled')).toBeDefined()
  } finally {
    wrapper.unmount()
  }
})

test('上传使用真实 deptId/topicId 表单字段并按 202 逐件显示成功失败', async () => {
  let uploadBody: FormData | null = null
  let uploadKey: string | null = null
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') {
      return Response.json({ items: [], total: 0 })
    }
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      uploadBody = init?.body as FormData
      uploadKey = new Headers(init?.headers).get('Idempotency-Key')
      return Response.json({
        items: [
          { index: 0, documentId: '201', versionNo: 1, status: 'pending', publishStatus: 'draft' },
          { index: 1, code: 'UNSUPPORTED_TYPE' },
        ],
      }, { status: 202 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(wrapper.get('input[type="file"]').attributes('accept')).toBe('.pdf,.docx,.pptx')
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('7')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    const good = new File(['%PDF-1.4 policy'], 'policy.pdf', { type: 'application/pdf' })
    const bad = new File(['plain text'], 'notes.txt', { type: 'text/plain' })
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', { value: [good, bad], configurable: true })
    await fileInput.trigger('change')
    await flushPromises()

    expect(uploadBody).not.toBeNull()
    expect(uploadKey).toMatch(/^[0-9a-f-]{36}$/)
    expect(uploadBody?.get('deptId')).toBe('7')
    expect(uploadBody?.get('topicId')).toBe('3')
    const uploadedFiles = uploadBody?.getAll('files') as File[]
    expect(uploadedFiles.map((file) => file.name)).toEqual(['policy.pdf', 'notes.txt'])
    expect(wrapper.get('[data-testid="upload-results"]').findAll('li')).toHaveLength(2)
    const results = wrapper.get('[data-testid="upload-results"]').findAll('li')
    expect(results[0].text()).toContain('policy.pdf')
    expect(results[0].text()).toContain('已受理')
    expect(results[0].text()).toContain('上传成功：《policy》（候选版本 v1，待解析）')
    expect(results[0].text()).not.toContain('#201')
    expect(results[0].text()).not.toContain('文档 #')
    expect(results[0].text()).toContain('查看')
    expect(results[1].text()).toContain('notes.txt')
    expect(results[1].text()).toContain('未通过')
    expect(results[1].text()).toContain('文件类型不支持')
    expect(document.body.textContent).toContain(
      'policy.pdf：上传成功：《policy》（候选版本 v1，待解析）',
    )
    expect(document.body.textContent).toContain('notes.txt：上传失败：文件类型不支持')
  } finally {
    wrapper.unmount()
  }
})

test('保存元数据保留真实 policy 数组并发送真实 deptId/topicId', async () => {
  let detail: Record<string, unknown> = {
    id: '101', title: '原始标题', deptId: '7', topicId: '3', uploadedBy: '2', status: 'ready',
    publishStatus: 'draft', versionNo: 4, publishedVersionNo: null, revision: 6,
    createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
    fileName: 'policy.pdf', fileType: 'pdf', fileSize: 2048, progress: 100, step: 'done',
    errorCode: null, errorMsg: null,
    policy: {
      validFrom: '2026-09-01', validTo: '2027-08-31',
      audiences: ['undergraduate', 'graduate'], grades: [2023, 2024],
      campuses: ['松山湖校区', '莞城校区'], supersedesId: '88',
    },
    policyNo: 'DGUT-2026-01', sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
    issuedOn: '2026-08-20', chunkCount: 5,
  }
  let patchBody: Record<string, unknown> | null = null
  let patchIfMatch: string | null = null
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([...TOPICS, { id: '4', name: '后勤' }])
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') return Response.json(detail)
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'PATCH') {
      patchBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      patchIfMatch = new Headers(init?.headers).get('If-Match')
      detail = { ...detail, ...patchBody }
      return Response.json(detail)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('原始标题')
    expect(wrapper.text()).toContain('教务部（招生办公室）')
    expect(wrapper.text()).toContain('候选版本 v4')
    expect(wrapper.text()).not.toContain('线上版本')
    expect(wrapper.get('form select[aria-label="责任部门"]').element).toHaveProperty('value', '7')
    expect(wrapper.get('form select[aria-label="咨询主题"]').element).toHaveProperty('value', '3')
    expect(wrapper.find('form input[placeholder*="2026 修订"]').exists()).toBe(false)
    expect(wrapper.find('form textarea').exists()).toBe(false)

    await wrapper.get('form input[maxlength="200"]').setValue('更新后的标题')
    await wrapper.get('form select[aria-label="责任部门"]').setValue('9')
    await wrapper.get('form select[aria-label="咨询主题"]').setValue('4')
    const dateInputs = wrapper.findAll('form input[type="date"]')
    await dateInputs[1].setValue('2026-10-01')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(patchBody).not.toBeNull()
    expect(patchIfMatch).toBe('6')
    expect(Object.keys(patchBody ?? {}).sort()).toEqual([
      'deptId', 'docKind', 'issuedOn', 'issuer', 'policy', 'sourceUrl', 'title', 'topicId',
    ])
    expect(patchBody).toEqual({
      title: '更新后的标题',
      deptId: '9',
      topicId: '4',
      issuedOn: '2026-08-20',
      sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
      issuer: null,
      docKind: 'policy',
      policy: {
        validFrom: '2026-10-01', validTo: '2027-08-31',
        audiences: ['undergraduate', 'graduate'], grades: [2023, 2024],
        campuses: ['松山湖校区', '莞城校区'], supersedesId: '88',
      },
    })
  } finally {
    wrapper.unmount()
  }
})

test('查看已发布稿时按需加载分块，不能将解析完成标为人工复核', async () => {
  const pages: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname.endsWith('/chunks')) {
      const page = url.searchParams.get('page') ?? ''
      pages.push(page)
      return Response.json({ total: 21, items: [{ id: '99876', content: `第${page}页正文` }] })
    }
    if (url.pathname.endsWith('/documents/101')) return Response.json({
      id: '101', title: '只读文档', status: 'ready', publishStatus: 'published',
      versionNo: 2, publishedVersionNo: 2, chunkCount: 21, deptId: '7', topicId: '3', revision: 3,
    })
    return Response.json({ items: [] })
  }))
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(pages).toEqual([])
    expect(wrapper.text()).not.toContain('已人工复核')
    expect(wrapper.find('form button[type="submit"]').exists()).toBe(false)
    await wrapper.get('.detail-tabs button:nth-child(2)').trigger('click')
    await flushPromises()
    expect(pages).toEqual(['1'])
    expect(wrapper.find('.chunk-item__actions').exists()).toBe(false)
    await wrapper.get('.chunk-pagination button:last-child').trigger('click')
    await flushPromises()
    expect(pages).toEqual(['1', '2'])
    expect(wrapper.get('.chunk-list').text()).toContain('第2页正文')
    expect(wrapper.get('.chunk-list').text()).not.toContain('99876')
  } finally {
    wrapper.unmount()
  }
})

test('已发布文档存在未上线新候选版本时允许调用发布接口并提交候选 versionNo', async () => {
  let detail: Record<string, unknown> = {
    id: '101', title: '已发布政策文档', deptId: '7', topicId: '3', uploadedBy: '2', status: 'ready',
    publishStatus: 'published', versionNo: 2, publishedVersionNo: 1, revision: 7,
    createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
    fileName: 'policy.pdf', fileType: 'pdf', fileSize: 2048, progress: 100, step: 'done',
    errorCode: null, errorMsg: null,
    policy: {
      validFrom: '2026-09-01', validTo: '2027-08-31',
      audiences: ['undergraduate'], grades: [2024], campuses: ['松山湖校区'], supersedesId: null,
    },
    policyNo: 'DGUT-2026-01', sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
    issuedOn: '2026-08-20', chunkCount: 5,
  }
  const publishBodies: Record<string, unknown>[] = []
  const publishHeaders: Array<{ ifMatch: string | null; key: string | null }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') return Response.json(detail)
    if (url.pathname === '/api/v1/admin/documents/101/publish' && method === 'POST') {
      publishBodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
      const headers = new Headers(init?.headers)
      publishHeaders.push({
        ifMatch: headers.get('If-Match'),
        key: headers.get('Idempotency-Key'),
      })
      detail = { ...detail, publishStatus: 'published', publishedVersionNo: 2, revision: 8 }
      return Response.json({ id: '101', versionNo: 2, publishStatus: 'published', revision: 8 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('线上版本 v1')
    const publishButton = () => {
      const button = wrapper.findAll('button').find((item) => item.text().includes('发布当前稿'))
      if (!button) throw new Error('找不到发布当前稿按钮')
      return button
    }
    await publishButton().trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="publish-dialog"]').exists()).toBe(true)
    expect(
      (wrapper.get('[data-testid="publish-confirm"]').element as HTMLButtonElement).disabled,
    ).toBe(true)
    await wrapper.get('[data-testid="publish-scope-check"]').setValue(true)
    await wrapper.get('[data-testid="publish-confirm"]').trigger('click')
    await flushPromises()

    expect(publishBodies).toEqual([
      { versionNo: 2, longTermValidConfirmed: false, scopeVerified: true },
    ])
    expect(publishHeaders[0]?.ifMatch).toBe('7')
    expect(publishHeaders[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(wrapper.text()).toContain('线上版本 v2')
    expect(document.body.textContent).toContain('发布成功')
    expect(wrapper.find('[data-testid="publish-dialog"]').exists()).toBe(false)

    expect(wrapper.findAll('button').some(item => item.text().includes('发布当前稿'))).toBe(false)
    expect(wrapper.get('.metadata-fields').attributes('disabled')).toBeDefined()
    expect(publishBodies).toHaveLength(1)
  } finally {
    wrapper.unmount()
  }
})

test('表单编辑 grades/campuses/audiences 校验后提交真实数组并在保存后回填', async () => {
  let detail: Record<string, unknown> = {
    id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2', status: 'ready',
    publishStatus: 'draft', versionNo: 2, publishedVersionNo: null, revision: 5,
    createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
    fileName: 'policy.pdf', fileType: 'pdf', fileSize: 2048, progress: 100, step: 'done',
    errorCode: null, errorMsg: null,
    policy: {
      validFrom: '2026-09-01', validTo: '2027-08-31',
      audiences: ['undergraduate'], grades: [2023], campuses: ['松山湖校区'], supersedesId: '88',
    },
    policyNo: 'DGUT-2026-01', sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
    issuedOn: '2026-08-20', chunkCount: 5,
  }
  const patchBodies: Record<string, unknown>[] = []
  let patchIfMatch: string | null = null
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') return Response.json(detail)
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'PATCH') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patchBodies.push(body)
      patchIfMatch = new Headers(init?.headers).get('If-Match')
      detail = { ...detail, ...body, revision: Number(detail.revision) + 1 }
      return Response.json(detail)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    const gradesInput = () => wrapper.get('form input[aria-label="适用年级"]')
    const campusesInput = () => wrapper.get('form input[aria-label="适用校区"]')
    const checkbox = (value: string) =>
      wrapper.get(`form input[type="checkbox"][value="${value}"]`)
    const inputValue = (input: { element: Element }) => (input.element as HTMLInputElement).value
    const isChecked = (input: { element: Element }) => (input.element as HTMLInputElement).checked
    const dateInputs = () => wrapper.findAll('form input[type="date"]')

    expect(inputValue(gradesInput())).toBe('2023')
    expect(inputValue(campusesInput())).toBe('松山湖校区')
    expect(isChecked(checkbox('undergraduate'))).toBe(true)
    expect(isChecked(checkbox('graduate'))).toBe(false)
    expect(isChecked(checkbox('staff'))).toBe(false)
    expect(inputValue(dateInputs()[1])).toBe('2026-09-01')
    expect(inputValue(dateInputs()[2])).toBe('2027-08-31')

    await gradesInput().setValue('2024, 20x5')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchBodies).toHaveLength(0)
    expect(document.body.textContent).toContain('必须为四位年份')

    await gradesInput().setValue('2024, 0999')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchBodies).toHaveLength(0)
    expect(document.body.textContent).toContain('超出范围')

    await gradesInput().setValue('2024')
    await campusesInput().setValue(' , ')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchBodies).toHaveLength(0)
    expect(document.body.textContent).toContain('至少填写 1 个规范校区名称')

    await campusesInput().setValue(' 松山湖 , 莞城 , 松山湖 ')
    await checkbox('undergraduate').setValue(false)
    await checkbox('graduate').setValue(true)
    await checkbox('staff').setValue(true)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(patchBodies).toHaveLength(1)
    expect(patchIfMatch).toBe('5')
    expect(patchBodies[0]).toEqual({
      title: '政策文档',
      deptId: '7',
      issuer: null,
      docKind: 'policy',
      topicId: '3',
      issuedOn: '2026-08-20',
      sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
      policy: {
        validFrom: '2026-09-01', validTo: '2027-08-31',
        audiences: ['graduate', 'staff'], grades: [2024], campuses: ['松山湖', '莞城'],
        supersedesId: '88',
      },
    })

    expect(inputValue(gradesInput())).toBe('2024')
    expect(inputValue(campusesInput())).toBe('松山湖, 莞城')
    expect(isChecked(checkbox('undergraduate'))).toBe(false)
    expect(isChecked(checkbox('graduate'))).toBe(true)
    expect(isChecked(checkbox('staff'))).toBe(true)
    expect(inputValue(dateInputs()[1])).toBe('2026-09-01')
    expect(inputValue(dateInputs()[2])).toBe('2027-08-31')

    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(patchBodies).toHaveLength(2)
    expect(patchBodies[1]?.policy).toEqual({
      validFrom: '2026-09-01', validTo: '2027-08-31',
      audiences: ['graduate', 'staff'], grades: [2024], campuses: ['松山湖', '莞城'],
      supersedesId: '88',
    })
  } finally {
    wrapper.unmount()
  }
})

function versionOut(overrides: Record<string, unknown> = {}) {
  return {
    id: 'v1',
    documentId: '101',
    versionNo: 1,
    changeType: 'upload',
    summary: '历史修订',
    status: 'ready',
    stage: 'done',
    progress: 100,
    chunkCount: 2,
    fileName: 'policy.pdf',
    fileType: 'pdf',
    fileSize: 1024,
    createdAt: '2026-12-20T10:00:00+08:00',
    publishedAt: null,
    ...overrides,
  }
}

function rollbackDiffPayload(overrides: Record<string, unknown> = {}) {
  return {
    documentId: '101',
    fromVersionNo: 2,
    toVersionNo: 1,
    added: [{
      id: 'ca', chunkIndex: 3, sectionTitle: '恢复新增', pageStart: 1, pageEnd: 1,
      charStart: 0, charEnd: 6, content: '恢复后新增正文', revision: 1,
    }],
    removed: [{
      id: 'cr', chunkIndex: 2, sectionTitle: '恢复删除', pageStart: 1, pageEnd: 1,
      charStart: 0, charEnd: 6, content: '恢复后删除正文', revision: 1,
    }],
    changed: [{
      chunkIndex: 1,
      from: { id: 'cf1', chunkIndex: 1, sectionTitle: '章节', content: '当前正文', revision: 1 },
      to: { id: 'ct1', chunkIndex: 1, sectionTitle: '章节', content: '目标正文', revision: 1 },
    }],
    policyDiff: {
      grades: { from: [2026], to: [2025] },
      campuses: { from: ['莞城校区'], to: ['松山湖校区'] },
    },
    relatedFaqCount: 0,
    faqComparisonAvailable: true,
    faqUnavailableReason: null,
    ...overrides,
  }
}

test('真实版本列表区分解析状态，点击对比请求正确 from/to 并展示截断差异与 FAQ 关联数', async () => {
  const diffCalls: string[] = []
  let diffFail = false
  const longContent = '超长新增正文'.repeat(160)
  const sourceUrl = 'https://www.dgut.edu.cn/policy.pdf'
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions' && method === 'GET') {
      return Response.json({
        items: [
          versionOut({ id: 'v2', versionNo: 2, summary: '当前候选', status: 'ready', publishedAt: null }),
          versionOut({ id: 'v1', versionNo: 1, summary: '历史版本', status: 'ready', publishedAt: '2026-12-21T10:00:00+08:00' }),
        ],
        page: 1,
        pageSize: 20,
        total: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/diff' && method === 'GET') {
      diffCalls.push(`${url.pathname}${url.search}`)
      if (diffFail) {
        return Response.json({ code: 'NOT_FOUND', message: '待比较的版本不存在' }, { status: 404 })
      }
      return Response.json({
        documentId: '101',
        fromVersionNo: 1,
        toVersionNo: 2,
        added: [{
          id: 'c3', chunkIndex: 3, sectionTitle: '新增章节', pageStart: 2, pageEnd: 2,
          charStart: 0, charEnd: longContent.length, content: longContent, revision: 1,
        }],
        removed: [{
          id: 'c0', chunkIndex: 0, sectionTitle: '删除章节', pageStart: 1, pageEnd: 1,
          charStart: 0, charEnd: 4, content: '旧内容', revision: 1,
        }],
        changed: [{
          chunkIndex: 1,
          from: {
            id: 'c1', chunkIndex: 1, sectionTitle: '变更章节', content: '变化前内容', revision: 1,
            pageStart: 1, pageEnd: 1, charStart: 10, charEnd: 30,
          },
          to: {
            id: 'c2', chunkIndex: 1, sectionTitle: '变更章节', content: '变化后内容', revision: 2,
            pageStart: 2, pageEnd: 3, charStart: 20, charEnd: 40,
          },
          changedFields: ['content', 'pageStart', 'pageEnd', 'charStart', 'charEnd'],
        }],
        policyDiff: {
          title: { from: '旧标题', to: '新标题' },
          audiences: { from: ['undergraduate'], to: ['undergraduate', 'staff'] },
        },
        relatedFaqCount: 2,
        faqComparisonAvailable: true,
        faqUnavailableReason: null,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      return Response.json({
        id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2',
        status: 'ready', publishStatus: 'draft', versionNo: 2, publishedVersionNo: null,
        revision: 6, createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
        fileName: 'policy.pdf', fileType: 'pdf', fileSize: 1024, progress: 100, step: 'done',
        errorCode: null, errorMsg: null,
        policy: { validFrom: null, validTo: null, audiences: [], grades: [2024], campuses: ['松山湖'], supersedesId: null },
        policyNo: null, sourceUrl, issuedOn: '2026-08-20', chunkCount: 2,
      })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    const versionsTab = wrapper.findAll('button').find((button) => button.text().includes('版本历史'))
    await versionsTab?.trigger('click')
    await flushPromises()
    const rows = wrapper.findAll('.versions-panel tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.findAll('.chip')[0]?.text()).toBe('解析就绪')
    expect(rows[0]!.text()).not.toContain('已发布记录')
    expect(rows[1]!.findAll('.chip')[0]?.text()).toBe('解析就绪')
    expect(rows[1]!.text()).toContain('已发布记录：2026-12-21 10:00')

    await rows[1]!.findAll('button').find((button) => button.text() === '对比')?.trigger('click')
    await flushPromises()
    expect(diffCalls[0]).toBe('/api/v1/admin/documents/101/versions/diff?from=1&to=2')
    const diffPanel = wrapper.get('[data-testid="version-diff"]')
    expect(diffPanel.text()).toContain('新增 1')
    expect(diffPanel.text()).toContain('删除 1')
    expect(diffPanel.text()).toContain('变化 1')
    expect(diffPanel.text()).toContain('新增章节')
    expect(diffPanel.text()).toContain('已截断，原长 960 字')
    expect(diffPanel.text()).not.toContain(longContent)
    await diffPanel.find('[data-testid="diff-added"] button').trigger('click')
    expect(diffPanel.text()).toContain('已截断，原长 960 字')
    expect(diffPanel.text()).not.toContain(longContent)
    expect(wrapper.get('[data-testid="diff-removed"]').text()).toContain('删除章节')
    expect(wrapper.get('[data-testid="diff-removed"]').text()).toContain('旧内容')
    expect(wrapper.get('[data-testid="diff-changed"]').text()).toContain('变化前内容')
    expect(wrapper.get('[data-testid="diff-changed"]').text()).toContain('变化后内容')
    expect(wrapper.get('[data-testid="diff-changed"]').text()).toContain('变更字段')
    expect(wrapper.get('[data-testid="diff-changed"]').text()).toContain('结束页')
    const positionDiff = wrapper.get('[data-testid="diff-position-change"]').text()
    expect(positionDiff).toContain('起始页 1 → 2')
    expect(positionDiff).toContain('结束页 1 → 3')
    expect(positionDiff).toContain('起始字符偏移 10 → 20')
    expect(positionDiff).toContain('结束字符偏移 30 → 40')
    const policy = wrapper.get('[data-testid="diff-policy"]')
    expect(policy.text()).toContain('标题')
    expect(policy.text()).toContain('旧标题 → 新标题')
    expect(policy.text()).toContain('适用对象')
    expect(policy.text()).toContain('本科生 → 本科生、教职工')
    const faq = wrapper.get('[data-testid="diff-faq"]').text()
    expect(faq).toContain('基准版本 v1 关联 FAQ：2 条')

    diffFail = true
    await wrapper.findAll('.version-compare-bar button').find((button) => button.text().includes('加载差异'))?.trigger('click')
    await flushPromises()
    expect(diffCalls).toHaveLength(2)
    expect(diffPanel.get('[role="alert"]').text()).toContain('待比较的版本不存在')
    expect(wrapper.findAll('.versions-panel tbody tr')).toHaveLength(2)
  } finally {
    wrapper.unmount()
  }
})

test('真实版本回滚仅 ready 可用，携带 If-Match 与重试复用幂等键并刷新三组数据', async () => {
  let rolledBack = false
  let rollbackAttempts = 0
  const diffCalls: string[] = []
  const rollbackCalls: Array<{ url: string; body: Record<string, unknown>; ifMatch: string | null; key: string | null }> = []
  const reloadCounts = { detail: 0, versions: 0, chunks: 0 }
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/versions/diff' && method === 'GET') {
      diffCalls.push(`${url.pathname}${url.search}`)
      return Response.json(rollbackDiffPayload())
    }
    if (url.pathname === '/api/v1/admin/documents/101/chunks' && method === 'GET') {
      reloadCounts.chunks += 1
      return Response.json({ items: [] })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions' && method === 'GET') {
      reloadCounts.versions += 1
      const items = [
        versionOut({ id: 'v2', versionNo: 2, summary: '当前候选', status: 'ready' }),
        versionOut({ id: 'v1', versionNo: 1, summary: '历史可用', status: 'ready' }),
        versionOut({ id: 'v3', versionNo: 3, summary: '解析失败版本', status: 'failed' }),
      ]
      if (rolledBack) {
        items.unshift(versionOut({ id: 'v4', versionNo: 4, summary: '回滚恢复', status: 'pending', changeType: 'rollback' }))
      }
      return Response.json({ items, page: 1, pageSize: 20, total: items.length })
    }
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      reloadCounts.detail += 1
      return Response.json({
        id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2',
        status: rolledBack ? 'pending' : 'ready', publishStatus: 'draft',
        versionNo: rolledBack ? 4 : 2, publishedVersionNo: null,
        revision: rolledBack ? 7 : 6, createdAt: '2026-12-20T10:00:00+08:00',
        updatedAt: '2026-12-22T11:00:00+08:00', fileName: 'policy.pdf', fileType: 'pdf',
        fileSize: 1024, progress: 100, step: 'done', errorCode: null, errorMsg: null,
        policy: { validFrom: null, validTo: null, audiences: [], grades: [2024], campuses: ['松山湖'], supersedesId: null },
        policyNo: null, sourceUrl: 'https://www.dgut.edu.cn/policy.pdf', issuedOn: '2026-08-20', chunkCount: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/1/rollback' && method === 'POST') {
      rollbackAttempts += 1
      rollbackCalls.push({
        url: `${url.pathname}${url.search}`,
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        ifMatch: new Headers(init?.headers).get('If-Match'),
        key: new Headers(init?.headers).get('Idempotency-Key'),
      })
      if (rollbackAttempts === 1) {
        return Response.json({ code: 'UNAVAILABLE', message: '服务暂时不可用' }, { status: 503 })
      }
      rolledBack = true
      return Response.json({
        taskId: 'task-rollback-1',
        documentId: '101',
        versionNo: 4,
        sourceVersionNo: 1,
        status: 'pending',
      }, { status: 202 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('版本历史'))?.trigger('click')
    await flushPromises()
    const rows = wrapper.findAll('.versions-panel tbody tr')
    expect(rows).toHaveLength(3)
    const rowsByText = (text: string) => {
      const row = wrapper.findAll('.versions-panel tbody tr').find((item) => item.text().includes(text))
      if (!row) throw new Error(`missing version row ${text}`)
      return row
    }
    const currentRow = rowsByText('当前候选')
    expect(currentRow.get('button[title*="当前候选版本"]').attributes('title')).toContain('更大版本号')
    const failedRow = rowsByText('解析失败版本')
    const failedButton = failedRow.findAll('button').find((button) => button.text().includes('恢复为新候选'))
    expect(failedButton?.attributes('disabled')).toBeDefined()
    expect(failedRow.text()).toContain('仅 ready 可恢复')
    const readyRow = rowsByText('历史可用')
    const readyButton = readyRow.findAll('button').find((button) => button.text().includes('恢复为新候选'))
    expect(readyButton?.attributes('disabled')).toBeUndefined()

    await readyButton?.trigger('click')
    await flushPromises()
    expect(rollbackCalls).toHaveLength(0)
    expect(diffCalls).toEqual(['/api/v1/admin/documents/101/versions/diff?from=2&to=1'])
    const dialog = () => wrapper.get('[data-testid="rollback-dialog"]')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('目标版本')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('v1')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('当前线上版本')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('当前候选版本')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('v2')
    expect(dialog().get('[data-testid="rollback-diff-direction"]').text()).toContain('v2（当前候选版本）→')
    expect(dialog().get('[data-testid="rollback-diff-direction"]').text()).toContain('v1（目标版本）')
    const counts = dialog().get('[data-testid="rollback-diff-counts"]').text()
    expect(counts).toContain('新增块数：1')
    expect(counts).toContain('删除块数：1')
    expect(counts).toContain('改动块数：1')
    const policy = dialog().get('[data-testid="rollback-policy-diff"]').text()
    expect(policy).toContain('适用年级')
    expect(policy).toContain('2026 → 2025')
    expect(policy).toContain('适用校区')
    expect(policy).toContain('莞城校区 → 松山湖校区')
    expect(dialog().get('[data-testid="rollback-faq"]').text()).toBe(
      '基准版本 v2 关联 FAQ：0 条（切换后需复核）',
    )
    expect(dialog().get('[data-testid="rollback-faq"]').text()).toContain('0 条')

    const reasonInput = () => dialog().get('textarea[aria-label="恢复原因"]')
    await reasonInput().setValue('历史版本更符合现行政策')
    await dialog().get('[data-testid="rollback-submit"]').trigger('click')
    await flushPromises()

    expect(rollbackCalls).toHaveLength(1)
    expect(rollbackCalls[0]).toMatchObject({
      url: '/api/v1/admin/documents/101/versions/1/rollback',
      body: { reason: '历史版本更符合现行政策' },
      ifMatch: '6',
    })
    expect(rollbackCalls[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(true)
    expect((reasonInput().element as HTMLTextAreaElement).value).toBe('历史版本更符合现行政策')
    expect(dialog().get('[data-testid="rollback-error"]').attributes('role')).toBe('alert')
    expect(dialog().get('[data-testid="rollback-error"]').text()).toContain('服务暂时不可用')
    expect(dialog().get('[data-testid="rollback-submit"]').text()).toContain('重试')

    const beforeDetail = reloadCounts.detail
    const beforeVersions = reloadCounts.versions
    const beforeChunks = reloadCounts.chunks
    await dialog().get('[data-testid="rollback-submit"]').trigger('click')
    await flushPromises()
    expect(rollbackCalls).toHaveLength(2)
    expect(rollbackCalls[1]?.key).toBe(rollbackCalls[0]?.key)
    expect(rollbackCalls[1]?.body).toEqual({ reason: '历史版本更符合现行政策' })
    expect(rollbackCalls[1]?.ifMatch).toBe('6')
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(false)
    expect(document.body.textContent).toContain('已生成新候选版本 v4')
    expect(document.body.textContent).toContain('task-rollback-1')
    expect(document.body.textContent).toContain('未直接发布')
    expect(document.body.textContent).toContain('线上版本保持不变')
    expect(reloadCounts.detail).toBeGreaterThan(beforeDetail)
    expect(reloadCounts.versions).toBeGreaterThan(beforeVersions)
    expect(reloadCounts.chunks).toBeGreaterThan(beforeChunks)
    await flushPromises()
    expect(wrapper.findAll('.versions-panel tbody tr').some((row) => row.text().includes('v4'))).toBe(true)

    await rowsByText('历史可用').findAll('button').find((button) => button.text().includes('恢复为新候选'))?.trigger('click')
    await flushPromises()
    expect((wrapper.get('textarea[aria-label="恢复原因"]').element as HTMLTextAreaElement).value).toBe('')
  } finally {
    wrapper.unmount()
  }
})

test('真实版本回滚 409 REVISION_CONFLICT 作废旧 diff 禁用确认，重取成功后用新 revision 重试', async () => {
  let conflict = true
  let rolledBack = false
  let diffCalls = 0
  let resolveSecondDiff: ((response: Response) => void) | undefined
  const reloadCounts = { detail: 0, versions: 0, chunks: 0 }
  const rollbackCalls: Array<{ ifMatch: string | null; key: string | null; body: Record<string, unknown> }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/versions/diff' && method === 'GET') {
      diffCalls += 1
      if (diffCalls === 1) return Response.json(rollbackDiffPayload())
      if (diffCalls === 2) {
        return new Promise<Response>((resolve) => {
          resolveSecondDiff = resolve
        })
      }
      return Response.json(rollbackDiffPayload({
        policyDiff: { title: { from: '重取后线上标题', to: '目标恢复标题' } },
      }))
    }
    if (url.pathname === '/api/v1/admin/documents/101/chunks' && method === 'GET') {
      reloadCounts.chunks += 1
      return Response.json({ items: [] })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions' && method === 'GET') {
      reloadCounts.versions += 1
      const items = [
        versionOut({ id: 'v2', versionNo: 2, summary: '当前线上候选', status: 'ready' }),
        versionOut({ id: 'v1', versionNo: 1, summary: '待恢复历史版', status: 'ready' }),
      ]
      if (rolledBack) items.unshift(versionOut({ id: 'v3', versionNo: 3, summary: '回滚恢复', status: 'pending' }))
      return Response.json({ items, page: 1, pageSize: 20, total: items.length })
    }
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      reloadCounts.detail += 1
      return Response.json({
        id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2',
        status: rolledBack ? 'pending' : 'ready', publishStatus: 'published',
        versionNo: rolledBack ? 3 : 2, publishedVersionNo: 2,
        revision: rolledBack ? 8 : (conflict ? 6 : 7), createdAt: '2026-12-20T10:00:00+08:00',
        updatedAt: '2026-12-22T11:00:00+08:00', fileName: 'policy.pdf', fileType: 'pdf',
        fileSize: 1024, progress: 100, step: 'done', errorCode: null, errorMsg: null,
        policy: { validFrom: null, validTo: null, audiences: [], grades: [2024], campuses: ['松山湖'], supersedesId: null },
        policyNo: null, sourceUrl: 'https://www.dgut.edu.cn/policy.pdf', issuedOn: '2026-08-20', chunkCount: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/1/rollback' && method === 'POST') {
      const headers = new Headers(init?.headers)
      rollbackCalls.push({
        ifMatch: headers.get('If-Match'),
        key: headers.get('Idempotency-Key'),
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
      })
      if (rollbackCalls.length === 1) {
        conflict = false
        return Response.json({ code: 'REVISION_CONFLICT', message: '资源版本已变化，请刷新后重试' }, { status: 409 })
      }
      rolledBack = true
      return Response.json({
        taskId: 'task-conflict-retry', documentId: '101', versionNo: 3, sourceVersionNo: 1, status: 'pending',
      }, { status: 202 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('版本历史'))?.trigger('click')
    await flushPromises()
    const beforeDetail = reloadCounts.detail
    const beforeVersions = reloadCounts.versions
    const beforeChunks = reloadCounts.chunks
    const targetRow = wrapper.findAll('.versions-panel tbody tr').find((row) => row.text().includes('待恢复历史版'))
    await targetRow?.findAll('button').find((button) => button.text().includes('恢复为新候选'))?.trigger('click')
    await flushPromises()

    const dialog = () => wrapper.get('[data-testid="rollback-dialog"]')
    const submitButton = () => dialog().get('[data-testid="rollback-submit"]')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('当前线上版本')
    expect(dialog().get('[data-testid="rollback-versions"]').text()).toContain('当前候选版本')
    expect(dialog().get('[data-testid="rollback-diff-counts"]').text()).toContain('新增块数：1')
    await dialog().get('textarea[aria-label="恢复原因"]').setValue('恢复旧版')
    expect(submitButton().attributes('disabled')).toBeUndefined()
    await submitButton().trigger('click')
    await flushPromises()

    // 409 后 revision 已刷新到 7，但第二次 diff 请求仍在途：旧 diff 作废、确认禁用、原因保留
    expect(diffCalls).toBe(2)
    expect(reloadCounts.detail).toBeGreaterThan(beforeDetail)
    expect(reloadCounts.versions).toBeGreaterThan(beforeVersions)
    expect(reloadCounts.chunks).toBeGreaterThan(beforeChunks)
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(true)
    expect((dialog().get('textarea[aria-label="恢复原因"]').element as HTMLTextAreaElement).value).toBe('恢复旧版')
    const alert = dialog().get('[data-testid="rollback-error"]')
    expect(alert.attributes('role')).toBe('alert')
    expect(alert.text()).toContain('REVISION_CONFLICT')
    expect(alert.text()).toContain('重取差异对比')
    expect(dialog().get('[data-testid="rollback-diff-stale"]').text()).toContain('旧差异摘要已失效')
    expect(dialog().get('[data-testid="rollback-diff-stale"]').text()).toContain('正在重新获取差异对比')
    expect(dialog().find('[data-testid="rollback-diff-counts"]').exists()).toBe(false)
    expect(submitButton().attributes('disabled')).toBeDefined()
    await submitButton().trigger('click')
    await flushPromises()
    expect(rollbackCalls).toHaveLength(1)

    // 新 diff 首次重取失败时确认仍保持禁用，可点“重新加载差异”重试
    resolveSecondDiff?.(Response.json({ code: 'UNAVAILABLE', message: '差异重取暂不可用' }, { status: 503 }))
    await flushPromises()
    expect(submitButton().attributes('disabled')).toBeDefined()
    expect(dialog().get('[data-testid="rollback-diff-error"]').text()).toContain('差异重取暂不可用')
    expect(dialog().get('[data-testid="rollback-diff-stale"]').text()).toContain('确认已禁用')

    const reloadDiffBtn = dialog().findAll('button').find((button) => button.text().includes('重新加载差异'))
    await reloadDiffBtn?.trigger('click')
    await flushPromises()
    expect(diffCalls).toBe(3)
    expect(dialog().get('[data-testid="rollback-policy-diff"]').text()).toContain('重取后线上标题 → 目标恢复标题')
    expect(dialog().find('[data-testid="rollback-diff-stale"]').exists()).toBe(false)
    expect(submitButton().attributes('disabled')).toBeUndefined()

    await submitButton().trigger('click')
    await flushPromises()

    expect(rollbackCalls).toHaveLength(2)
    expect(rollbackCalls[0]).toMatchObject({ ifMatch: '6', body: { reason: '恢复旧版' } })
    expect(rollbackCalls[1]).toMatchObject({ ifMatch: '7', body: { reason: '恢复旧版' } })
    expect(rollbackCalls[1]?.key).toBe(rollbackCalls[0]?.key)
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(false)
    expect(document.body.textContent).toContain('已生成新候选版本 v3')
    expect(document.body.textContent).toContain('task-conflict-retry')
    expect(wrapper.findAll('.versions-panel tbody tr')).toHaveLength(3)
  } finally {
    wrapper.unmount()
  }
})

test('回滚弹窗差异加载中/失败如实提示不伪造 0，重载后可展示真实 FAQ 条数', async () => {
  let diffAttempts = 0
  let resolveSecondDiff: ((response: Response) => void) | undefined
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions' && method === 'GET') {
      return Response.json({
        items: [
          versionOut({ id: 'v2', versionNo: 2, summary: '当前候选' }),
          versionOut({ id: 'v1', versionNo: 1, summary: '历史版本' }),
        ],
        page: 1, pageSize: 20, total: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      return Response.json({
        id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2',
        status: 'ready', publishStatus: 'published', versionNo: 2, publishedVersionNo: 2, revision: 6,
        createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
        fileName: 'policy.pdf', fileType: 'pdf', fileSize: 1024, progress: 100, step: 'done',
        errorCode: null, errorMsg: null,
        policy: { validFrom: null, validTo: null, audiences: [], grades: [2024], campuses: ['松山湖'], supersedesId: null },
        policyNo: null, sourceUrl: 'https://www.dgut.edu.cn/policy.pdf', issuedOn: '2026-08-20', chunkCount: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/diff' && method === 'GET') {
      diffAttempts += 1
      if (diffAttempts === 1) {
        return Response.json({ code: 'UNAVAILABLE', message: '差异服务暂不可用' }, { status: 503 })
      }
      return new Promise<Response>((resolve) => {
        resolveSecondDiff = resolve
      })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('版本历史'))?.trigger('click')
    await flushPromises()
    const targetRow = wrapper.findAll('.versions-panel tbody tr').find((row) => row.text().includes('历史版本'))
    await targetRow?.findAll('button').find((button) => button.text().includes('恢复为新候选'))?.trigger('click')
    await flushPromises()

    const diffBox = () => wrapper.get('[data-testid="rollback-diff"]')
    expect(diffBox().get('[data-testid="rollback-diff-error"]').text()).toContain(
      '差异摘要暂不可用（UNAVAILABLE：差异服务暂不可用）',
    )
    expect(wrapper.find('[data-testid="rollback-diff-counts"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="rollback-faq"]').text()).toContain('受影响 FAQ 统计暂不可用')

    const reloadDiffButton = diffBox().findAll('button').find((button) => button.text().includes('重新加载差异'))
    await reloadDiffButton?.trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="rollback-diff-loading"]').text()).toContain('差异摘要加载中')
    expect(wrapper.find('[data-testid="rollback-diff-counts"]').exists()).toBe(false)

    resolveSecondDiff?.(Response.json(rollbackDiffPayload({
      added: [],
      removed: [],
      changed: [],
      policyDiff: {},
      relatedFaqCount: 3,
      faqComparisonAvailable: true,
      faqUnavailableReason: '',
    })))
    await flushPromises()
    expect(wrapper.get('[data-testid="rollback-diff-counts"]').text()).toContain('新增块数：0')
    expect(wrapper.get('[data-testid="rollback-policy-diff"]').text()).toContain('适用范围/政策字段无差异')
    expect(wrapper.get('[data-testid="rollback-faq"]').text()).toContain('3 条')
    expect(diffAttempts).toBe(2)
  } finally {
    wrapper.unmount()
  }
})

test('回滚 409 NOT_READY 与 500 失败保留原因并弹窗内提示，修改原因换幂等键、同内容重试复用键', async () => {
  const rollbackCalls: Array<{ key: string | null; body: Record<string, unknown> }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents/101/chunks') return Response.json({ items: [] })
    if (url.pathname === '/api/v1/admin/documents/101/versions' && method === 'GET') {
      return Response.json({
        items: [versionOut({ id: 'v1', versionNo: 1, summary: '历史可用版本' })],
        page: 1, pageSize: 20, total: 1,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101' && method === 'GET') {
      return Response.json({
        id: '101', title: '政策文档', deptId: '7', topicId: '3', uploadedBy: '2',
        status: 'ready', publishStatus: 'draft', versionNo: 1, publishedVersionNo: null, revision: 6,
        createdAt: '2026-12-20T10:00:00+08:00', updatedAt: '2026-12-22T11:00:00+08:00',
        fileName: 'policy.pdf', fileType: 'pdf', fileSize: 1024, progress: 100, step: 'done',
        errorCode: null, errorMsg: null,
        policy: { validFrom: null, validTo: null, audiences: [], grades: [2024], campuses: ['松山湖'], supersedesId: null },
        policyNo: null, sourceUrl: 'https://www.dgut.edu.cn/policy.pdf', issuedOn: '2026-08-20', chunkCount: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/diff' && method === 'GET') {
      return Response.json(rollbackDiffPayload({ fromVersionNo: 1, toVersionNo: 1 }))
    }
    if (url.pathname === '/api/v1/admin/documents/101/versions/1/rollback' && method === 'POST') {
      rollbackCalls.push({
        key: new Headers(init?.headers).get('Idempotency-Key'),
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
      })
      if (rollbackCalls.length === 1) {
        return Response.json({ code: 'NOT_READY', message: '目标修订原件不可用，无法恢复' }, { status: 409 })
      }
      if (rollbackCalls.length === 2) {
        return Response.json({ code: 'INTERNAL', message: '服务器内部错误' }, { status: 500 })
      }
      return Response.json({
        taskId: 'task-not-ready-retry', documentId: '101', versionNo: 2, sourceVersionNo: 1, status: 'pending',
      }, { status: 202 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs/101')
  const wrapper = mount(AdminDocDetailView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('版本历史'))?.trigger('click')
    await flushPromises()
    const targetRow = wrapper.findAll('.versions-panel tbody tr').find((row) => row.text().includes('历史可用版本'))
    await targetRow?.findAll('button').find((button) => button.text().includes('恢复为新候选'))?.trigger('click')
    await flushPromises()

    const dialog = () => wrapper.get('[data-testid="rollback-dialog"]')
    const reasonInput = () => dialog().get('textarea[aria-label="恢复原因"]')
    await reasonInput().setValue('恢复缺失原件历史版本')
    await dialog().get('[data-testid="rollback-submit"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(true)
    expect((reasonInput().element as HTMLTextAreaElement).value).toBe('恢复缺失原件历史版本')
    expect(dialog().get('[data-testid="rollback-error"]').text()).toContain('NOT_READY')
    expect(dialog().get('[data-testid="rollback-error"]').text()).toContain('目标修订原件不可用')

    await reasonInput().setValue('已核实原件恢复情况，更换恢复原因')
    await dialog().get('[data-testid="rollback-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(true)
    expect((reasonInput().element as HTMLTextAreaElement).value).toBe('已核实原件恢复情况，更换恢复原因')
    expect(dialog().get('[data-testid="rollback-error"]').text()).toContain('服务器内部错误')

    await dialog().get('[data-testid="rollback-submit"]').trigger('click')
    await flushPromises()
    expect(rollbackCalls).toHaveLength(3)
    expect(rollbackCalls[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(rollbackCalls[1]?.key).toBeTruthy()
    expect(rollbackCalls[1]?.key).not.toBe(rollbackCalls[0]?.key)
    expect(rollbackCalls[2]?.key).toBe(rollbackCalls[1]?.key)
    expect(rollbackCalls[2]?.body).toEqual({ reason: '已核实原件恢复情况，更换恢复原因' })
    expect(wrapper.find('[data-testid="rollback-dialog"]').exists()).toBe(false)
    expect(document.body.textContent).toContain('task-not-ready-retry')
  } finally {
    wrapper.unmount()
  }
})

test('上传主题改为字典下拉框只列启用正整数主题且未选主题拦截上传', async () => {
  let uploadCalls = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') {
      return Response.json([...TOPICS, { id: '0', name: '非法零' }, { id: 'abc', name: '非法文本' }])
    }
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      uploadCalls += 1
      return Response.json({ items: [{ index: 0, documentId: '201', status: 'pending', publishStatus: 'draft' }] }, { status: 202 })
    }
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') return Response.json({ items: [], total: 0 })
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    expect(wrapper.find('input[aria-label="上传主题"]').exists()).toBe(false)
    const topicSelect = wrapper.get('select[aria-label="上传主题"]')
    expect(topicSelect.attributes('disabled')).toBeUndefined()
    expect(topicSelect.findAll('option').map((o) => o.attributes('value'))).toEqual(['', '2', '3'])
    expect(topicSelect.findAll('option').map((o) => o.text())).toEqual(['请选择上传主题', '教务', '学工'])

    await wrapper.get('select[aria-label="上传责任部门"]').setValue('7')
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['%PDF-1.4'], 'a.pdf', { type: 'application/pdf' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    expect(uploadCalls).toBe(0)

    await topicSelect.setValue('2')
    await fileInput.trigger('change')
    await flushPromises()
    expect(uploadCalls).toBe(1)
  } finally {
    wrapper.unmount()
  }
})

test('主题字典加载失败禁用主题下拉并提供重试恢复', async () => {
  let topicOk = false
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') {
      if (!topicOk) return Response.json({ code: 'UNAVAILABLE', message: '主题服务不可用' }, { status: 503 })
      return Response.json(TOPICS)
    }
    if (url.pathname === '/api/v1/admin/documents') return Response.json({ items: [], total: 0 })
    throw new Error(`unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    const select = wrapper.get('select[aria-label="上传主题"]')
    expect(select.attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="topic-dict-status"]').text()).toContain('加载主题失败')
    topicOk = true
    await wrapper.get('[data-testid="retry-topics"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('select[aria-label="上传主题"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('select[aria-label="上传主题"]').findAll('option')).toHaveLength(3)
  } finally {
    wrapper.unmount()
  }
})

test('重复文件显示中性已跳过提示、按批次获取标题并可跳转详情且保留筛选', async () => {
  let detailCalls = 0
  const listCalls: string[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') {
      listCalls.push(`${url.pathname}${url.search}`)
      return Response.json({ items: [], total: 0 })
    }
    if (url.pathname === '/api/v1/admin/documents/129' && method === 'GET') {
      detailCalls += 1
      return Response.json({ id: '129', title: '学籍管理规定' })
    }
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      return Response.json(
        {
          items: [
            { index: 0, code: 'DUPLICATE_FILE', existingId: '129' },
            { index: 1, code: 'DUPLICATE_FILE', existingId: '129' },
          ],
        },
        { status: 202 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('7')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    await wrapper.get('select[aria-label="解析状态"]').setValue('processing')
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [
        new File(['duplicate content'], 'dup-a.docx'),
        new File(['duplicate content'], 'dup-b.docx'),
      ],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()

    expect(detailCalls).toBe(1)
    const results = wrapper.get('[data-testid="upload-results"]').findAll('li')
    expect(results).toHaveLength(2)
    for (const result of results) {
      expect(result.text()).toContain('已跳过重复文件')
      expect(result.text()).toContain('《学籍管理规定》')
      expect(result.text()).toContain('跳过重复上传')
      expect(result.text()).not.toContain('#129')
      expect(result.text()).not.toContain('上传失败')
      expect(result.text()).not.toContain('未通过')
    }
    expect(listCalls.at(-1)).toContain('status=processing')
    const viewButton = wrapper.get('[data-testid="upload-outcome-view"]')
    expect(viewButton.text()).toContain('查看该文档')
    await viewButton.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/admin/docs/129')
  } finally {
    wrapper.unmount()
  }
})

test('成功上传提示使用文件名与版本且不暴露数字文档 ID，可跳转查看', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') {
      return Response.json({ items: [], total: 0 })
    }
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      return Response.json(
        { items: [{ index: 0, documentId: '201', versionNo: 2, status: 'pending' }] },
        { status: 202 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('7')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['%PDF-1.4 new'], '转专业申请指南.pdf', { type: 'application/pdf' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    const result = wrapper.get('[data-testid="upload-outcome-0"]')
    expect(result.text()).toContain('已受理')
    expect(result.text()).toContain('上传成功：《转专业申请指南》（候选版本 v2，待解析）')
    expect(result.text()).not.toContain('#201')
    expect(result.text()).not.toContain('文档 #')
    const viewButton = result.get('[data-testid="upload-outcome-view"]')
    expect(viewButton.text()).toContain('查看')
    expect(viewButton.text()).not.toContain('查看该文档')
    await viewButton.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/admin/docs/201')
  } finally {
    wrapper.unmount()
  }
})

test('重复文件标题查询失败时仍保持中性提示、无数字 ID 且查看入口可用', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') {
      return Response.json({ items: [], total: 0 })
    }
    if (url.pathname === '/api/v1/admin/documents/130' && method === 'GET') {
      return Response.json({ code: 'NOT_FOUND', message: '文档不存在' }, { status: 404 })
    }
    if (url.pathname === '/api/v1/admin/documents/upload' && method === 'POST') {
      return Response.json(
        { items: [{ index: 0, code: 'DUPLICATE_FILE', existingId: '130' }] },
        { status: 202 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const router = makeRouter()
  await router.push('/admin/docs')
  const wrapper = mount(AdminDocsView, { global: { plugins: [adminPinia(), router] } })
  try {
    await flushPromises()
    await wrapper.get('select[aria-label="上传责任部门"]').setValue('7')
    await wrapper.get('select[aria-label="上传主题"]').setValue('3')
    const fileInput = wrapper.get('input[type="file"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['duplicate content'], 'dup.docx')],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    const result = wrapper.get('[data-testid="upload-outcome-0"]')
    expect(result.text()).toContain('已跳过重复文件')
    expect(result.text()).toContain('内容与已有文档完全相同，已为你跳过重复上传')
    expect(result.text()).not.toContain('#130')
    expect(result.text()).not.toContain('上传失败')
    const viewButton = result.get('[data-testid="upload-outcome-view"]')
    expect(viewButton.text()).toContain('查看该文档')
    await viewButton.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/admin/docs/130')
  } finally {
    wrapper.unmount()
  }
})
