import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { nextTick } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminGapsView from '@/views/admin/AdminGapsView.vue'
import AdminReviewView from '@/views/admin/AdminReviewView.vue'

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'gaps-test-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function mountGaps() {
  return mount(AdminGapsView, {
    global: { plugins: [adminPinia()] },
  })
}

function gapSummary(overrides: Record<string, unknown> = {}) {
  return {
    id: '11',
    title: '缺口甲',
    topicId: '7',
    count: 5,
    status: 'open',
    ownerId: null,
    revision: 3,
    lastSeenAt: '2026-12-23T10:00:00+08:00',
    createdAt: '2026-12-22T10:00:00+08:00',
    updatedAt: '2026-12-23T10:00:00+08:00',
    ...overrides,
  }
}

function gapDetail(overrides: Record<string, unknown> = {}) {
  return {
    ...gapSummary(),
    messageIds: ['9001'],
    resolution: null,
    verification: null,
    verifiedBy: null,
    verifiedAt: null,
    closedAt: null,
    history: [],
    ...overrides,
  }
}

function historyDetail() {
  return gapDetail({
    id: '11',
    messageIds: ['9001', '9002'],
    resolution: '已补充政策依据',
    verification: {
      messageId: '9002',
      outcome: 'answered',
      citationCount: 2,
      note: '当前复测有引用支持',
      verifiedAt: '2026-12-23T12:00:00+08:00',
    },
    verifiedBy: '3',
    verifiedAt: '2026-12-23T12:00:00+08:00',
    history: [
      {
        action: 'gap.create',
        actorId: '3',
        detail: { messageId: '9001', title: '缺口甲' },
        createdAt: '2026-12-22T10:00:00+08:00',
      },
      {
        action: 'gap.transition',
        actorId: '3',
        detail: {
          from: 'working',
          to: 'verified',
          note: '复测通过',
          ownerId: '3',
          verificationMessageId: '9002',
          before: {
            status: 'working',
            assignedTo: '3',
            resolution: '等待复测',
            verification: {
              messageId: '9001',
              outcome: 'partial',
              citationCount: 1,
              note: '旧复测依据',
              verifiedAt: '2026-12-23T11:00:00+08:00',
            },
            verifiedBy: '3',
            verifiedAt: '2026-12-23T11:00:00+08:00',
            closedAt: null,
          },
          afterRevision: 3,
        },
        createdAt: '2026-12-23T12:00:00+08:00',
      },
    ],
  })
}

test('知识缺口真实列表映射与选中详情加载：loading、API-060 history 变更前验证出处', async () => {
  const detailCalls: string[] = []
  let resolveDetail!: (response: Response) => void
  const pendingDetail = new Promise<Response>((resolve) => {
    resolveDetail = resolve
  })
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '7', name: '学工' }])
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      return Response.json({
        owners: [{id: '3', name: '张老师'}],
        items: [
          gapSummary(),
          gapSummary({
            id: '12', title: '缺口乙：图书馆开放时间', topicId: '8', count: 2,
            status: 'working', ownerId: '5', revision: 2,
          }),
        ],
        page: 1,
        pageSize: 100,
        total: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/gaps/11' && method === 'GET') {
      detailCalls.push(url.pathname)
      return pendingDetail
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    const cards = wrapper.findAll('.gap-card')
    expect(cards).toHaveLength(2)
    expect(cards[0]!.text()).toContain('缺口甲')
    expect(cards[0]!.text()).toContain('学工')
    expect(cards[0]!.text()).not.toContain('综合咨询')
    expect(cards[0]!.text()).toContain('出现次数5')
    expect(cards[0]!.text()).toContain('未指派')
    expect(cards[0]!.text()).not.toContain('r3')
    expect(cards[1]!.text()).toContain('处理中')
    expect(cards[1]!.text()).toContain('原负责人')

    await cards[0]!.trigger('click')
    await nextTick()
    expect(detailCalls).toContain('/api/v1/admin/gaps/11')
    expect(wrapper.get('[data-testid="gap-detail-loading"]').text()).toContain('正在加载详情')

    resolveDetail(Response.json(historyDetail()))
    await flushPromises()
    expect(wrapper.find('[data-testid="gap-detail-loading"]').exists()).toBe(false)
    const panel = wrapper.get('[data-testid="gap-detail-panel"]')
    expect(panel.text()).toContain('已补充政策依据')
    expect(panel.text()).toContain('查看来源问答（2）')
    expect(panel.text()).toContain('当前验证记录')
    expect(panel.text()).toContain('查看复测依据')
    expect(panel.text()).toContain('完整回答')
    expect(panel.text()).toContain('验证人：张老师')
    const historyText = wrapper.get('[data-testid="gap-history"]').text()
    expect(historyText).toContain('状态变更')
    expect(historyText).toContain('变更前状态：处理中')
    expect(historyText).toContain('变更前处置结论：等待复测')
    expect(historyText).toContain('上次复测')
    expect(historyText).not.toContain('#9001')
    expect(historyText).toContain('部分回答')
    expect(historyText).toContain('旧复测依据')
    expect(historyText).toContain('处置说明：复测通过')
    expect(historyText).toContain('负责人 张老师')
    expect(historyText).not.toContain('#9002')
  } finally {
    wrapper.unmount()
  }
})

test('按标题跨页搜索知识缺口，清空关键词后按状态查询', async () => {
  const listCalls: string[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '7', name: '学工' }])
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      listCalls.push(`${url.pathname}${url.search}`)
      return Response.json({
        items: [
          gapSummary({ id: '11', title: '缺口甲：缓考流程' }),
          gapSummary({ id: '12', title: '缺口乙：图书馆开放时间', status: 'working', ownerId: '5' }),
        ].filter(row => row.title.includes(url.searchParams.get('keyword') ?? '')),
        page: 1,
        pageSize: 100,
        total: 2,
      })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    expect(wrapper.findAll('.gap-card')).toHaveLength(2)
    const keyword = wrapper.get('input[aria-label="搜索知识缺口"]')
    await keyword.setValue('图书馆')
    await wrapper.get('form.ap-search').trigger('submit')
    await flushPromises()
    expect(wrapper.findAll('.gap-card')).toHaveLength(1)
    expect(wrapper.get('.gap-card').text()).toContain('缺口乙：图书馆开放时间')
    expect(decodeURIComponent(listCalls.at(-1)!)).toContain('keyword=图书馆')
    expect(listCalls[0]).not.toContain('keyword=')

    await keyword.setValue('不存在的标题')
    await wrapper.get('form.ap-search').trigger('submit')
    await flushPromises()
    expect(wrapper.findAll('.gap-card')).toHaveLength(0)
    expect(wrapper.text()).toContain('没有符合条件的知识缺口')
    expect(listCalls).toHaveLength(3)

    await keyword.setValue('')
    await wrapper.get('select[aria-label="缺口状态"]').setValue('working')
    await flushPromises()
    expect(listCalls.at(-1)).toContain('status=working')
    expect(listCalls.at(-1)).not.toContain('keyword=')
  } finally {
    wrapper.unmount()
  }
})

test('创建缺口带幂等键、合法 PATCH 带 If-Match，并均通过 API-060 重新获取详情', async () => {
  let gaps = [gapSummary({ id: '11', title: '缺口甲' })]
  const details: Record<string, Record<string, unknown>> = {
    '11': gapDetail({ id: '11', title: '缺口甲' }),
  }
  const detailCalls: string[] = []
  let createCall: { key: string | null; body: Record<string, unknown> } | null = null
  const patchCalls: Array<{
    url: string
    body: Record<string, unknown>
    ifMatch: string | null
  }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '7', name: '学工' }])
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      return Response.json({ items: gaps, owners: [{ id: '3', name: '张老师' }], page: 1, pageSize: 12, total: gaps.length })
    }
    if (url.pathname === '/api/v1/admin/qa-records' && url.searchParams.has('gapSource')) {
      return Response.json({ items: [{ messageId: '9001', question: '如何选课', topicId: '7' }], total: 1 })
    }
    if (url.pathname === '/api/v1/admin/gaps' && method === 'POST') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      createCall = {
        key: new Headers(init?.headers).get('Idempotency-Key'),
        body,
      }
      const created = gapDetail({
        id: '20',
        title: body.title,
        topicId: body.topicId,
        count: 1,
        status: 'open',
        ownerId: null,
        revision: 1,
        messageIds: [body.messageId],
        history: [{
          action: 'gap.create', actorId: '3', detail: { messageId: body.messageId },
          createdAt: '2026-12-24T09:00:00+08:00',
        }],
      })
      details['20'] = created
      const { messageIds: _m, resolution: _r, verification: _v, verifiedBy: _vb, verifiedAt: _va, closedAt: _ca, history: _h, ...summary } = created
      gaps = [summary, ...gaps]
      return Response.json(created, { status: 201 })
    }
    if (url.pathname.startsWith('/api/v1/admin/gaps/') && method === 'GET') {
      const id = url.pathname.split('/').at(-1) ?? ''
      detailCalls.push(url.pathname)
      const found = details[id]
      if (!found) return Response.json({ code: 'NOT_FOUND', message: '知识缺口不存在' }, { status: 404 })
      return Response.json(found)
    }
    if (url.pathname === '/api/v1/admin/gaps/20' && method === 'PATCH') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patchCalls.push({
        url: url.pathname,
        body,
        ifMatch: new Headers(init?.headers).get('If-Match'),
      })
      const previous = details['20']!
      const previousHistory = Array.isArray(previous.history) ? previous.history as unknown[] : []
      const updated = {
        ...previous,
        ...body,
        status: body.status,
        ownerId: typeof body.ownerId === 'string' ? body.ownerId : previous.ownerId,
        revision: Number(previous.revision) + 1,
        history: [
          ...previousHistory,
          {
            action: 'gap.transition',
            actorId: '3',
            detail: {
              from: 'open', to: body.status, note: body.note,
              ownerId: body.ownerId ?? null,
              before: {
                status: 'open', assignedTo: null, resolution: null, verification: null,
                verifiedBy: null, verifiedAt: null, closedAt: null,
              },
            },
            createdAt: '2026-12-24T09:30:00+08:00',
          },
        ],
      }
      details['20'] = updated
      const { messageIds: _m, resolution: _r, verification: _v, verifiedBy: _vb, verifiedAt: _va, closedAt: _ca, history: _h, ...summary } = updated
      gaps = gaps.map((item) => item.id === '20' ? summary : item)
      return Response.json(updated)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('登记缺口'))?.trigger('click')
    await flushPromises()
    await wrapper.get('select[aria-label="来源回答"]').setValue('9001')
    await wrapper.get('input[placeholder*="概括反复出现"]').setValue('新缺口')
    await wrapper.get('select[aria-label="咨询主题"]').setValue('7')
    await wrapper.findAll('button').find((button) => button.text() === '确认登记')?.trigger('click')
    await flushPromises()

    expect(createCall?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(createCall?.body).toEqual({ messageId: '9001', title: '新缺口', topicId: '7' })
    expect(detailCalls).toContain('/api/v1/admin/gaps/20')
    let panel = wrapper.get('[data-testid="gap-detail-panel"]')
    expect(panel.text()).toContain('新缺口')
    expect(panel.text()).toContain('登记缺口')
    expect(panel.text()).toContain('领取')

    const detail20CallsBefore = detailCalls.filter((call) => call === '/api/v1/admin/gaps/20').length
    await panel.get('textarea[aria-label="处置说明"]').setValue('开始处理')
    await panel.get('select[aria-label="负责人"]').setValue('3')
    await panel.findAll('button').find((button) => button.text() === '领取')?.trigger('click')
    await flushPromises()

    expect(patchCalls).toEqual([{
      url: '/api/v1/admin/gaps/20',
      body: { status: 'working', note: '开始处理', ownerId: '3' },
      ifMatch: '1',
    }])
    expect(detailCalls.filter((call) => call === '/api/v1/admin/gaps/20').length)
      .toBeGreaterThan(detail20CallsBefore)
    panel = wrapper.get('[data-testid="gap-detail-panel"]')
    expect(panel.text()).toContain('处理中')
    expect(panel.text()).toContain('张老师')
    const historyText = wrapper.get('[data-testid="gap-history"]').text()
    expect(historyText).toContain('状态变更')
    expect(historyText).toContain('处置说明：开始处理')
    expect(historyText).toContain('变更前状态：待处理')
  } finally {
    wrapper.unmount()
  }
})

test('缺口详情加载失败显示 role=alert 与重试按钮，重试后恢复详情', async () => {
  let detailAttempts = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '7', name: '学工' }])
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      return Response.json({
        items: [gapSummary()],
        page: 1,
        pageSize: 100,
        total: 1,
      })
    }
    if (url.pathname === '/api/v1/admin/gaps/11' && method === 'GET') {
      detailAttempts += 1
      if (detailAttempts === 1) {
        return Response.json({ code: 'UNAVAILABLE', message: '详情服务不可用' }, { status: 503 })
      }
      return Response.json(historyDetail())
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    await wrapper.get('.gap-card').trigger('click')
    await flushPromises()
    const errorBox = wrapper.get('[data-testid="gap-detail-error"]')
    expect(errorBox.attributes('role')).toBe('alert')
    expect(errorBox.text()).toContain('缺口详情加载失败')
    expect(errorBox.text()).toContain('详情服务不可用')
    await errorBox.findAll('button').find((button) => button.text().includes('重试加载详情'))?.trigger('click')
    await flushPromises()
    expect(detailAttempts).toBe(2)
    expect(wrapper.find('[data-testid="gap-detail-error"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="gap-detail-panel"]').text()).toContain('已补充政策依据')
    expect(wrapper.get('[data-testid="gap-history"]').text()).toContain('上次复测')
  } finally {
    wrapper.unmount()
  }
})

test('AdminReviewView 真实 mark 请求携带 Idempotency-Key 且 reason 为白名单值', async () => {
  let marks: Record<string, unknown>[] = []
  let markCall: { key: string | null; body: Record<string, unknown> } | null = null
  const record = {
    messageId: '501', questionId: '301', userId: '42', topicId: '7',
    question: '缓考如何办理？', answer: '请提交申请表。', createdAt: '2026-12-24T08:00:00+08:00',
    status: 'done', outcome: 'answered', satisfaction: 'none', sessionDeleted: false,
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/topics') return Response.json([{ id: '7', name: '学工' }])
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({ items: [record], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      return Response.json({ items: marks, page: 1, pageSize: 100, total: marks.length })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
      return Response.json({ ...record, citations: [], qualityMarks: marks, corrections: [] })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501/mark' && method === 'POST') {
      markCall = {
        key: new Headers(init?.headers).get('Idempotency-Key'),
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
      }
      const created = {
        id: 'new-mark-1', messageId: '501', adminId: '3', reason: markCall.body.reason,
        note: markCall.body.note ?? null, status: 'open', resolvedBy: null, resolvedAt: null,
        createdAt: '2026-12-24T08:30:00+08:00', updatedAt: '2026-12-24T08:30:00+08:00', revision: 1,
      }
      marks = [created]
      return Response.json(
        { id: 'new-mark-1', messageId: '501', status: 'open', revision: 1 },
        { status: 201 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(AdminReviewView, {
    global: { plugins: [adminPinia()], stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    await wrapper.findAll('tbody tr')[0]!.trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('标记为低质量'))?.trigger('click')
    await flushPromises()
    const selects = wrapper.findAll('select')
    await selects.at(-1)?.setValue('bad_citation')
    const noteInput = wrapper.get('textarea[placeholder*="缺少的依据"]')
    await noteInput.setValue('引用与正文不一致')
    await wrapper.findAll('button').find((button) => button.text() === '确认标记')?.trigger('click')
    await flushPromises()
    expect(markCall?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(markCall?.body).toEqual({ reason: 'bad_citation', note: '引用与正文不一致' })
    const whitelist = ['inaccurate', 'incomplete', 'off_topic', 'bad_citation']
    expect(whitelist).toContain(String(markCall?.body.reason))
  } finally {
    wrapper.unmount()
  }
})
