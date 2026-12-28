import { flushPromises, mount } from '@vue/test-utils'
import { ElMessageBox } from 'element-plus'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminFaqsView from '@/views/admin/AdminFaqsView.vue'

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'faq-test-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '演示管理员', role: 'admin' },
  })
  return pinia
}

function faqItem(overrides: Record<string, unknown> = {}) {
  return {
    id: '1',
    question: '学生社区入住需要什么材料？',
    answer: '应提交入住申请表[1]。',
    topicId: 'academic',
    documentId: '5',
    versionNo: 1,
    chunkIds: ['101'],
    citationCount: 1,
    status: 'published',
    enabled: true,
    revision: 2,
    hitCount: 0,
    createdBy: '3',
    createdByName: '演示管理员',
    reviewedBy: '3',
    reviewedByName: '审核管理员',
    reviewedAt: '2026-12-26T08:00:00+08:00',
    createdAt: '2026-12-26T08:00:00+08:00',
    updatedAt: '2026-12-26T08:00:00+08:00',
    ...overrides,
  }
}

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

test('FAQ 工作区读取真实 DTO、Idempotency-Key 与来源知识块绑定', async () => {
  let faqs = [faqItem({ status: 'review', enabled: false, revision: 1 })]
  const calls: Array<{ url: string; method: string; headers: Headers; body: unknown }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    const body =
      typeof init?.body === 'string' && init.body
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : undefined
    calls.push({ url: `${url.pathname}${url.search}`, method, headers: new Headers(init?.headers), body })
    if (url.pathname === '/api/v1/admin/standard-questions') {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
    }
    if (url.pathname === '/api/v1/admin/faqs' && method === 'GET') {
      return Response.json({ items: faqs, page: 1, pageSize: 100, total: faqs.length })
    }
    if (url.pathname === '/api/v1/admin/faqs' && method === 'POST') {
      const created = faqItem({
        id: '9',
        status: 'draft',
        enabled: false,
        revision: 1,
        question: body?.question,
        answer: body?.answer,
        documentId: body?.documentId,
        versionNo: body?.versionNo,
        chunkIds: body?.chunkIds,
        citationCount: 1,
      })
      faqs = [created, ...faqs]
      return Response.json(created, { status: 201 })
    }
    if (url.pathname === '/api/v1/admin/documents' && method === 'GET') {
      return Response.json({
        items: [
          {
            id: '5',
            title: '学生社区入住申请表',
            topicId: 'academic',
            publishStatus: 'published',
            publishedVersionNo: 1,
          },
        ],
        page: 1,
        pageSize: 100,
        total: 1,
      })
    }
    if (url.pathname === '/api/v1/admin/documents/5/chunks' && method === 'GET') {
      return Response.json({
        items: [
          {
            id: '101',
            chunkIndex: 1,
            sectionTitle: '入住申请',
            content: '学生社区入住申请表：申请人须提交入住申请表。',
          },
        ],
        page: 1,
        pageSize: 100,
        total: 1,
        versionNo: 1,
        revision: 1,
      })
    }
    return Response.json({ code: 'NOT_FOUND' }, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(AdminFaqsView, { global: { plugins: [adminPinia()] } })
  try {
    await flushPromises()
    await wrapper.findAll('.ap-tabs button')[1]!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('学生社区入住需要什么材料？')
    expect(wrapper.text()).toContain('待复核')
    expect(wrapper.text()).toContain('审核管理员')

    const createButton = wrapper.findAll('button').find((button) => button.text().includes('新增 FAQ 草稿'))!
    await createButton.trigger('click')
    await flushPromises()
    const modal = wrapper.get('.ap-modal')
    const sourceSelect = modal.findAll('select')[1]!
    await sourceSelect.setValue('5')
    await flushPromises()
    const checkbox = modal.get('.faq-chunk input[type="checkbox"]')
    await checkbox.setValue(true)
    await modal.get('input[type="text"]').setValue('新的 FAQ 问题')
    await modal.get('textarea').setValue('应提交入住申请表[1]。')
    await modal.findAll('button').find((button) => button.text().includes('保存'))!.trigger('click')
    await flushPromises()

    const post = calls.find((call) => call.method === 'POST' && call.url === '/api/v1/admin/faqs')
    expect(post).toBeTruthy()
    expect(post!.headers.get('Idempotency-Key')).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    )
    expect(post!.body).toMatchObject({
      question: '新的 FAQ 问题',
      answer: '应提交入住申请表[1]。',
      documentId: '5',
      versionNo: 1,
      chunkIds: ['101'],
    })
  } finally {
    wrapper.unmount()
  }
})

test('FAQ 状态流转携带 If-Match，删除未发布记录携带 If-Match', async () => {
  let faqs = [
    faqItem({ id: '1', status: 'published', revision: 2 }),
    faqItem({ id: '2', status: 'draft', revision: 1, question: '待删除草稿' }),
  ]
  const calls: Array<{ url: string; method: string; headers: Headers; body: unknown }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = requestUrl(input)
      const method = init?.method ?? 'GET'
      const body =
        typeof init?.body === 'string' && init.body
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : undefined
      calls.push({ url: `${url.pathname}${url.search}`, method, headers: new Headers(init?.headers), body })
      if (url.pathname === '/api/v1/admin/standard-questions') {
        return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
      }
      if (url.pathname === '/api/v1/admin/faqs' && method === 'GET') {
        return Response.json({ items: faqs, page: 1, pageSize: 100, total: faqs.length })
      }
      if (url.pathname === '/api/v1/admin/faqs/1' && method === 'PATCH') {
        faqs = faqs.map((item) => (item.id === '1' ? { ...item, ...body, revision: 3 } : item))
        return Response.json(faqs[0])
      }
      if (url.pathname === '/api/v1/admin/faqs/2' && method === 'DELETE') {
        faqs = faqs.filter((item) => item.id !== '2')
        return new Response(null, { status: 204 })
      }
      return Response.json({ code: 'NOT_FOUND' }, { status: 404 })
    }),
  )
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
  const wrapper = mount(AdminFaqsView, { global: { plugins: [adminPinia()] } })
  try {
    await flushPromises()
    await wrapper.findAll('.ap-tabs button')[1]!.trigger('click')
    await flushPromises()
    const disableButton = wrapper.findAll('.faq-card')[0]!.findAll('button').find((button) => button.text().includes('停用'))!
    await disableButton.trigger('click')
    await flushPromises()
    const patch = calls.find((call) => call.method === 'PATCH' && call.url === '/api/v1/admin/faqs/1')
    expect(patch).toBeTruthy()
    expect(patch!.headers.get('If-Match')).toBe('2')
    expect(patch!.body).toEqual({ status: 'disabled' })

    const draftCard = wrapper.findAll('.faq-card').find((card) => card.text().includes('待删除草稿'))!
    const deleteButton = draftCard.findAll('button').find((button) => button.text().includes('删除'))!
    await deleteButton.trigger('click')
    await flushPromises()
    const del = calls.find((call) => call.method === 'DELETE' && call.url === '/api/v1/admin/faqs/2')
    expect(del).toBeTruthy()
    expect(del!.headers.get('If-Match')).toBe('1')
  } finally {
    wrapper.unmount()
  }
})

test('G4-B 标准问创建携带 UUID Idempotency-Key 与真实数字 topicId（不提交 note），启停携带 If-Match', async () => {
  let items = [
    { id: '11', question: '缓考怎么办理？', topicId: '3', enabled: false, revision: 4 },
  ]
  const calls: Array<{ url: string; method: string; headers: Headers; body: Record<string, unknown> | undefined }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = requestUrl(input)
      const method = init?.method ?? 'GET'
      const body = typeof init?.body === 'string' && init.body
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : undefined
      calls.push({ url: `${url.pathname}${url.search}`, method, headers: new Headers(init?.headers), body })
      if (url.pathname === '/api/v1/kb/topics') {
        return Response.json([{ id: '3', name: '教务', sortOrder: 1 }, { id: '4', name: '后勤', sortOrder: 2 }])
      }
      if (url.pathname === '/api/v1/admin/standard-questions' && method === 'GET') {
        return Response.json({ items, page: 1, pageSize: 100, total: items.length })
      }
      if (url.pathname === '/api/v1/admin/standard-questions' && method === 'POST') {
        items = [{ id: '12', question: String(body?.question), topicId: String(body?.topicId), enabled: false, revision: 1 }, ...items]
        return Response.json(items[0], { status: 201 })
      }
      if (url.pathname === '/api/v1/admin/standard-questions/11' && method === 'PATCH') {
        items = [{ ...items[0]!, enabled: true, revision: 5 }]
        return Response.json(items[0])
      }
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
    }),
  )
  const wrapper = mount(AdminFaqsView, { global: { plugins: [adminPinia()] } })
  try {
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text().includes('新增标准问'))?.trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    await dialog.get('input.input').setValue('学分认定怎么申请？')
    await dialog.findAll('button').find((b) => b.text().trim() === '新增')?.trigger('click')
    await flushPromises()

    const createCall = calls.find((c) => c.method === 'POST' && c.url === '/api/v1/admin/standard-questions')
    expect(createCall).toBeTruthy()
    expect(createCall!.headers.get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/)
    expect(createCall!.body).toEqual({ question: '学分认定怎么申请？', topicId: '3', enabled: false })
    expect(createCall!.body).not.toHaveProperty('note')
    expect(wrapper.text()).toContain('学分认定怎么申请？')

    const targetRow = wrapper.findAll('tbody tr').find((row) => row.text().includes('缓考怎么办理？'))!
    const enableBtn = targetRow.findAll('button').find((b) => b.text().includes('启用'))
    await enableBtn?.trigger('click')
    await flushPromises()
    const patchCall = calls.find((c) => c.method === 'PATCH' && c.url.endsWith('/11'))
    expect(patchCall?.headers.get('If-Match')).toBe('4')
  } finally {
    wrapper.unmount()
  }
})
