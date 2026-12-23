import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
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
    expect(publishedRow.text()).toContain('主题 #3')
    expect(publishedRow.text()).toContain('修订号 8')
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
    expect(draftRow.text()).toContain('线上：未发布')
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
    expect(wrapper.get('[data-testid="department-dict-status"]').text()).toContain('部门字典加载失败')
    expect(wrapper.get('[data-testid="department-dict-status"]').text()).toContain('UNAVAILABLE')
    expect(wrapper.get('select[aria-label="责任部门"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('tbody tr').text()).toContain('部门 #7（部门字典不可用）')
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
    await wrapper.get('input[aria-label="上传主题 ID"]').setValue('3')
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
    expect(results[0].text()).toContain('上传成功：文档 #201')
    expect(results[1].text()).toContain('notes.txt')
    expect(results[1].text()).toContain('未通过')
    expect(results[1].text()).toContain('文件类型不支持')
    expect(document.body.textContent).toContain('policy.pdf：上传成功：文档 #201')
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
    expect(wrapper.text()).toContain('线上：未发布')
    expect(wrapper.get('form select[aria-label="责任部门"]').element).toHaveProperty('value', '7')
    expect(wrapper.get('form input[aria-label="咨询主题 ID"]').element).toHaveProperty('value', '3')
    expect(wrapper.find('form input[placeholder*="2026 修订"]').exists()).toBe(false)
    expect(wrapper.find('form textarea').exists()).toBe(false)

    await wrapper.get('form input[maxlength="200"]').setValue('更新后的标题')
    await wrapper.get('form select[aria-label="责任部门"]').setValue('9')
    await wrapper.get('form input[aria-label="咨询主题 ID"]').setValue('4')
    const dateInputs = wrapper.findAll('form input[type="date"]')
    await dateInputs[1].setValue('2026-10-01')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(patchBody).not.toBeNull()
    expect(patchIfMatch).toBe('6')
    expect(Object.keys(patchBody ?? {}).sort()).toEqual([
      'deptId', 'issuedOn', 'policy', 'sourceUrl', 'title', 'topicId',
    ])
    expect(patchBody).toEqual({
      title: '更新后的标题',
      deptId: '9',
      topicId: '4',
      issuedOn: '2026-08-20',
      sourceUrl: 'https://www.dgut.edu.cn/policy.pdf',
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
