import { flushPromises, mount } from '@vue/test-utils'
import { ElMessageBox } from 'element-plus'
import { createPinia } from 'pinia'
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
    accessToken: 'review-test-session',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function mountReview() {
  return mount(AdminReviewView, {
    global: { plugins: [adminPinia()], stubs: { Teleport: true } },
  })
}

function mountGaps() {
  return mount(AdminGapsView, {
    global: { plugins: [adminPinia()], stubs: { Teleport: true } },
  })
}

function qaRecord(overrides: Record<string, unknown> = {}) {
  return {
    messageId: '501',
    questionId: '301',
    userId: '42',
    topicId: '7',
    question: '缓考如何办理？',
    answer: '请提交申请表与证明材料。',
    createdAt: '2026-12-23T09:00:00+08:00',
    status: 'done',
    outcome: null,
    satisfaction: 'none',
    sessionDeleted: true,
    ...overrides,
  }
}

function qualityMark(overrides: Record<string, unknown> = {}) {
  return {
    id: '91',
    messageId: '501',
    adminId: '3',
    reason: 'off_topic',
    note: '回答偏离问题',
    status: 'open',
    resolvedBy: null,
    resolvedAt: null,
    createdAt: '2026-12-23T10:00:00+08:00',
    updatedAt: '2026-12-23T10:00:00+08:00',
    revision: 2,
    ...overrides,
  }
}

function gapDetail(overrides: Record<string, unknown> = {}) {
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

test('问答审计真实列表与标记映射字段、禁用 API-054 且真实 trace 不发请求', async () => {
  const calls: string[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    const key = `${method} ${url.pathname}${url.search}`
    calls.push(key)
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({
        items: [
          qaRecord(),
          qaRecord({
            messageId: '502', questionId: '302', userId: '43', topicId: null,
            question: '图书馆开放时间？', status: 'done', outcome: 'partial',
            satisfaction: 'up', sessionDeleted: false,
          }),
        ],
        page: 1,
        pageSize: 8,
        total: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      return Response.json({
        items: [
          qualityMark(),
          qualityMark({ id: '92', messageId: '502', reason: 'bad_citation', note: '引用与正文不一致', status: 'resolved' }),
        ],
        page: 1,
        pageSize: 100,
        total: 2,
      })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
      return Response.json({
        ...qaRecord(),
        citations: [{
          id: 'c1', messageId: '501', chunkId: 'chunk-1', documentId: '9', versionNo: 2,
          docTitle: '学生手册', sectionTitle: '缓考', pageStart: 12, pageEnd: 13,
          excerpt: '缓考须提交申请表。', rank: 1, score: 0.92,
          createdAt: '2026-12-23T09:00:00+08:00',
        }],
        qualityMarks: [qualityMark()],
        corrections: [{
          id: 'co1', messageId: '501', userId: '42', kind: 'supplement',
          content: '补充学院审批材料', status: 'open', handledBy: null, handledAt: null,
          resolution: null, createdAt: '2026-12-23T11:00:00+08:00',
          updatedAt: '2026-12-23T11:00:00+08:00', revision: 1,
        }],
      })
    }
    throw new Error(`unexpected request ${key}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('用户 #42')
    expect(rows[0].text()).toContain('主题 #7')
    expect(rows[0].text()).toContain('未终态')
    expect(rows[0].text()).toContain('会话已删除')
    expect(rows[0].text()).not.toContain('部分回答')
    expect(rows[0].text()).not.toContain('0 条引用')
    expect(rows[0].text()).not.toContain('匿名用户')
    expect(rows[0].text()).not.toContain('综合咨询')
    expect(rows[1].text()).toContain('用户 #43')
    expect(rows[1].text()).toContain('部分回答')
    expect(rows[1].text()).toContain('有帮助')

    const marksTab = wrapper.findAll('button').find((button) => button.text().includes('低质量标记'))
    await marksTab?.trigger('click')
    await flushPromises()
    const cards = wrapper.findAll('.flag-card')
    expect(cards).toHaveLength(2)
    expect(cards[0].text()).toContain('偏离主题')
    expect(cards[0].text()).not.toContain('其他')
    expect(cards[1].text()).toContain('引用不当')
    expect(cards[0].text()).toContain('处理/解决')
    const resolveButton = cards[0].get('button')
    expect(resolveButton.attributes('disabled')).toBeUndefined()
    expect(cards[1].get('button').text()).toContain('重开')
    expect(calls.some((call) => call.startsWith('PATCH '))).toBe(false)

    const recordsTab = wrapper.findAll('button').find((button) => button.text().includes('问答记录'))
    await recordsTab?.trigger('click')
    await flushPromises()
    await wrapper.findAll('tbody tr')[0].trigger('click')
    await flushPromises()
    expect(calls).toContain('GET /api/v1/admin/qa-records/501')
    expect(calls.some((call) => call.includes('/trace'))).toBe(false)
    expect(wrapper.text()).toContain('学生手册')
    expect(wrapper.text()).toContain('缓考须提交申请表')
    expect(wrapper.text()).toContain('补充学院审批材料')
    expect(wrapper.text()).toContain('偏离主题')

    const traceTab = wrapper.findAll('button').find((button) => button.text() === '检索链路')
    await traceTab?.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('诊断待 API-052')
    expect(calls.some((call) => call.includes('/trace'))).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('真实标记提交带 UUID 幂等键、同操作重试复用同键并刷新标记选中', async () => {
  const markCalls: Array<{ key: string | null; body: Record<string, unknown> }> = []
  let marks = [qualityMark()]
  let attempt = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({ items: [qaRecord()], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      return Response.json({ items: marks, page: 1, pageSize: 100, total: marks.length })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
      return Response.json({
        ...qaRecord(), citations: [], qualityMarks: marks, corrections: [],
      })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501/mark' && method === 'POST') {
      attempt += 1
      markCalls.push({
        key: new Headers(init?.headers).get('Idempotency-Key'),
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
      })
      if (attempt === 1) {
        return Response.json({ code: 'UNAVAILABLE', message: '服务暂时不可用' }, { status: 503 })
      }
      const created = qualityMark({ id: 'new-mark-1', reason: 'incomplete', note: '缺少材料清单', status: 'open' })
      marks = [created, ...marks]
      return Response.json(
        { id: 'new-mark-1', messageId: '501', status: 'open', revision: 1 },
        { status: 201 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    await wrapper.findAll('tbody tr')[0].trigger('click')
    await flushPromises()
    const markButton = wrapper.findAll('button').find((button) => button.text().includes('标记为低质量'))
    await markButton?.trigger('click')
    await flushPromises()
    const reasonSelect = wrapper.get('select')
    // 选择抽屉/窗口内的原因下拉（最后一个 select）
    const reasonOptions = wrapper.findAll('select')
    await reasonOptions.at(-1)?.setValue('incomplete')
    await wrapper.get('textarea[placeholder*="缺少的依据"]').setValue('缺少材料清单')
    const confirm = wrapper.findAll('button').find((button) => button.text() === '确认标记')
    await confirm?.trigger('click')
    await flushPromises()
    expect(markCalls).toHaveLength(1)
    expect(markCalls[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(markCalls[0]?.body).toEqual({ reason: 'incomplete', note: '缺少材料清单' })

    await confirm?.trigger('click')
    await flushPromises()
    expect(markCalls).toHaveLength(2)
    expect(markCalls[1]?.key).toBe(markCalls[0]?.key)
    expect(wrapper.findAll('.flag-card.is-selected')).toHaveLength(1)
    expect(wrapper.text()).toContain('本次选中')
    expect(wrapper.text()).toContain('缺少材料清单')
    expect(reasonSelect).toBeDefined()
  } finally {
    wrapper.unmount()
  }
})

test('问答详情加载失败明确提示且可重试', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({ items: [qaRecord()], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks') {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
    }
    if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
      return Response.json({ code: 'UNAVAILABLE', message: '详情服务不可用' }, { status: 503 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    await wrapper.findAll('tbody tr')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('问答详情加载失败')
    expect(wrapper.text()).toContain('详情服务不可用')
    expect(wrapper.findAll('button').some((button) => button.text().includes('重试加载详情'))).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

test('知识缺口真实列表映射、创建携带幂等键并选中新缺口', async () => {
  const listCalls: string[] = []
  let gaps = [
    gapDetail({ id: '11', title: '缺口甲', topicId: '7', count: 5, status: 'open', ownerId: null, revision: 3, messageIds: ['9001'] }),
    gapDetail({ id: '12', title: '缺口乙', topicId: '8', count: 2, status: 'working', ownerId: '5', revision: 2, messageIds: ['9002'] }),
  ].map((item) => {
    const { messageIds: _messageIds, resolution: _resolution, verification: _verification, verifiedBy: _verifiedBy, verifiedAt: _verifiedAt, closedAt: _closedAt, history: _history, ...summary } = item
    return summary
  })
  let createBody: Record<string, unknown> | null = null
  let createKey: string | null = null
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      listCalls.push(`${url.pathname}${url.search}`)
      return Response.json({ items: gaps, page: 1, pageSize: 100, total: gaps.length })
    }
    if (url.pathname === '/api/v1/admin/gaps' && method === 'POST') {
      createBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      createKey = new Headers(init?.headers).get('Idempotency-Key')
      const created = gapDetail({
        id: '20', title: '新缺口', topicId: '7', count: 1, status: 'open',
        ownerId: null, revision: 1, messageIds: ['9001'],
      })
      gaps = [created, ...gaps]
      return Response.json(created, { status: 201 })
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    expect(listCalls[0]).toContain('page=1')
    expect(listCalls[0]).toContain('pageSize=100')
    const cards = wrapper.findAll('.gap-card')
    expect(cards).toHaveLength(2)
    expect(cards[0].text()).toContain('缺口甲')
    expect(cards[0].text()).toContain('主题 #7')
    expect(cards[0].text()).not.toContain('综合咨询')
    expect(cards[0].text()).toContain('未指派')
    expect(cards[0].text()).toContain('r3')
    expect(cards[1].text()).toContain('管理员 #5')

    const filter = wrapper.get('select[aria-label="缺口状态"]')
    await filter.setValue('working')
    await flushPromises()
    expect(listCalls.at(-1)).toContain('status=working')
    await wrapper.findAll('button').find((button) => button.text() === '重置')?.trigger('click')
    await flushPromises()

    const openCreate = wrapper.findAll('button').find((button) => button.text().includes('登记缺口'))
    await openCreate?.trigger('click')
    await flushPromises()
    await wrapper.get('input[aria-label="来源回答消息 ID"]').setValue('9001')
    await wrapper.get('input[placeholder*="概括反复出现"]').setValue('新缺口')
    await wrapper.get('input[aria-label="咨询主题 ID"]').setValue('7')
    const confirm = wrapper.findAll('button').find((button) => button.text() === '确认登记')
    await confirm?.trigger('click')
    await flushPromises()
    expect(createBody).toEqual({ messageId: '9001', title: '新缺口', topicId: '7' })
    expect(createKey).toMatch(/^[0-9a-f-]{36}$/)
    expect(wrapper.find('[data-testid="gap-detail-panel"]').text()).toContain('新缺口')
    expect(document.body.textContent).toContain('知识缺口已登记或合并')
  } finally {
    wrapper.unmount()
  }
})

test('知识缺口合法状态机 PATCH 带 If-Match、展示历史并处理 409 刷新', async () => {
  let current = gapDetail({ id: '11', title: '缺口甲', topicId: '7', count: 5, status: 'open', ownerId: null, revision: 3 })
  let conflict = false
  const patchCalls: Array<{ body: Record<string, unknown>; ifMatch: string | null }> = []
  let listCount = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/gaps' && method === 'GET') {
      listCount += 1
      const { messageIds: _m, resolution: _r, verification: _v, verifiedBy: _vb, verifiedAt: _va, closedAt: _ca, history: _h, ...summary } = current
      return Response.json({ items: [summary], page: 1, pageSize: 100, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/gaps/11' && method === 'PATCH') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patchCalls.push({ body, ifMatch: new Headers(init?.headers).get('If-Match') })
      if (conflict) {
        return Response.json({ code: 'REVISION_CONFLICT', message: '资源版本已变化，请刷新后重试' }, { status: 409 })
      }
      current = {
        ...current,
        ...body,
        status: String(body.status),
        ownerId: typeof body.ownerId === 'string' ? body.ownerId : current.ownerId,
        revision: Number(current.revision) + 1,
        resolution: body.status === 'verified' ? String(body.note) : current.resolution,
        history: [
          ...(current.history ?? []),
          {
            action: 'gap.transition',
            actorId: '3',
            detail: { from: current.status, to: body.status, note: body.note },
            createdAt: '2026-12-23T12:00:00+08:00',
          },
        ],
      }
      return Response.json(current)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountGaps()
  try {
    await flushPromises()
    await wrapper.findAll('.gap-card')[0].trigger('click')
    await flushPromises()
    const panel = () => wrapper.get('[data-testid="gap-detail-panel"]')
    expect(panel().text()).toContain('缺口甲')
    expect(panel().text()).toContain('领取')
    expect(panel().text()).not.toContain('提交验证')
    expect(panel().text()).not.toContain('确认关闭')

    await panel().get('textarea[aria-label="处置说明"]').setValue('开始处理')
    await panel().get('input[aria-label="负责人 ID"]').setValue('3')
    await panel().findAll('button').find((button) => button.text() === '领取')?.trigger('click')
    await flushPromises()
    expect(patchCalls[0]).toEqual({
      body: { status: 'working', note: '开始处理', ownerId: '3' },
      ifMatch: '3',
    })
    expect(panel().text()).toContain('处理中')
    expect(panel().text()).toContain('提交验证')
    expect(panel().text()).toContain('gap.transition')
    expect(panel().text()).toContain('开始处理')

    await panel().get('textarea[aria-label="处置说明"]').setValue('验证通过')
    await panel().get('input[aria-label="复测回答消息 ID"]').setValue('9002')
    await panel().findAll('button').find((button) => button.text() === '提交验证')?.trigger('click')
    await flushPromises()
    expect(patchCalls[1]).toEqual({
      body: { status: 'verified', note: '验证通过', verificationMessageId: '9002' },
      ifMatch: '4',
    })
    expect(panel().text()).toContain('确认关闭')
    expect(panel().text()).toContain('复测不通过')

    conflict = true
    const before = listCount
    await panel().get('textarea[aria-label="处置说明"]').setValue('确认关闭')
    await panel().findAll('button').find((button) => button.text() === '确认关闭')?.trigger('click')
    await flushPromises()
    expect(patchCalls[2]?.body).toEqual({ status: 'closed', note: '确认关闭' })
    expect(patchCalls[2]?.ifMatch).toBe('5')
    expect(document.body.textContent).toContain('REVISION_CONFLICT')
    expect(document.body.textContent).toContain('刷新')
    expect(listCount).toBeGreaterThan(before)
  } finally {
    wrapper.unmount()
  }
})

test('真实低质量标记处理成功：PATCH 带 If-Match 与 note、刷新列表并保持选中', async () => {
  let marks = [qualityMark()]
  let flagsGets = 0
  let recordsGets = 0
  const patchCalls: Array<{
    method: string
    url: string
    body: Record<string, unknown>
    ifMatch: string | null
    idempotencyKey: string | null
  }> = []
  const promptSpy = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({ value: '已核实处理' } as never)
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      recordsGets += 1
      return Response.json({ items: [qaRecord()], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      flagsGets += 1
      return Response.json({ items: marks, page: 1, pageSize: 100, total: marks.length })
    }
    if (url.pathname === '/api/v1/admin/quality-marks/91' && method === 'PATCH') {
      const headers = new Headers(init?.headers)
      patchCalls.push({
        method,
        url: url.pathname,
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        ifMatch: headers.get('If-Match'),
        idempotencyKey: headers.get('Idempotency-Key'),
      })
      const updated = qualityMark({
        status: 'resolved',
        note: '已核实处理',
        revision: 3,
        resolvedBy: '3',
        resolvedAt: '2026-12-24T09:00:00+08:00',
        updatedAt: '2026-12-24T09:00:00+08:00',
      })
      marks = [updated]
      return Response.json(updated)
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    const marksTab = wrapper.findAll('button').find((button) => button.text().includes('低质量标记'))
    await marksTab?.trigger('click')
    await flushPromises()
    const card = wrapper.get('.flag-card')
    expect(card.text()).toContain('待处理')
    const button = card.get('button')
    expect(button.text()).toContain('处理/解决')
    expect(button.attributes('disabled')).toBeUndefined()
    const beforeFlags = flagsGets
    const beforeRecords = recordsGets

    await button.trigger('click')
    await flushPromises()
    expect(promptSpy).toHaveBeenCalledTimes(1)
    expect(patchCalls).toHaveLength(1)
    expect(patchCalls[0]).toMatchObject({
      method: 'PATCH',
      url: '/api/v1/admin/quality-marks/91',
      body: { status: 'resolved', note: '已核实处理' },
      ifMatch: '2',
      idempotencyKey: null,
    })
    expect(flagsGets).toBeGreaterThan(beforeFlags)
    expect(recordsGets).toBeGreaterThan(beforeRecords)
    expect(document.body.textContent).toContain('低质量标记已处理')
    const updatedCard = wrapper.get('.flag-card')
    expect(updatedCard.classes()).toContain('is-selected')
    expect(updatedCard.text()).toContain('已处理')
    expect(updatedCard.text()).toContain('已核实处理')
    expect(updatedCard.text()).toContain('本次选中')
    expect(updatedCard.get('button').text()).toContain('重开')
  } finally {
    wrapper.unmount()
  }
})

test('真实低质量标记 note 必填/长度校验与 409 REVISION_CONFLICT 重新 GET 列表', async () => {
  let flagsGets = 0
  const patchCalls: Array<{ body: Record<string, unknown>; ifMatch: string | null }> = []
  const promptSpy = vi.spyOn(ElMessageBox, 'prompt')
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({ items: [qaRecord()], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      flagsGets += 1
      return Response.json({ items: [qualityMark()], page: 1, pageSize: 100, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks/91' && method === 'PATCH') {
      patchCalls.push({
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        ifMatch: new Headers(init?.headers).get('If-Match'),
      })
      return Response.json(
        { code: 'REVISION_CONFLICT', message: '资源版本已变化，请刷新后重试' },
        { status: 409 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('低质量标记'))?.trigger('click')
    await flushPromises()
    const markButton = () => wrapper.get('.flag-card button')
    const beforeFlags = flagsGets

    promptSpy.mockResolvedValueOnce({ value: '   ' } as never)
    await markButton().trigger('click')
    await flushPromises()
    expect(patchCalls).toHaveLength(0)
    expect(document.body.textContent).toContain('请填写处理/重开说明')

    promptSpy.mockResolvedValueOnce({ value: 'x'.repeat(1001) } as never)
    await markButton().trigger('click')
    await flushPromises()
    expect(patchCalls).toHaveLength(0)
    expect(document.body.textContent).toContain('说明不能超过 1000 字')

    promptSpy.mockResolvedValueOnce({ value: '核实后处理' } as never)
    await markButton().trigger('click')
    await flushPromises()
    expect(patchCalls).toHaveLength(1)
    expect(patchCalls[0]).toEqual({
      body: { status: 'resolved', note: '核实后处理' },
      ifMatch: '2',
    })
    expect(flagsGets).toBeGreaterThan(beforeFlags)
    expect(document.body.textContent).toContain('资源版本已变化，请刷新后重试')
    expect(wrapper.get('.flag-card').text()).toContain('待处理')
    expect(wrapper.get('.flag-card button').text()).toContain('处理/解决')
  } finally {
    wrapper.unmount()
  }
})

test('真实已处理标记重开遇到 409 MARK_EXISTS 提示错误并保持真实状态', async () => {
  let flagsGets = 0
  const patchCalls: Array<{
    body: Record<string, unknown>
    ifMatch: string | null
    idempotencyKey: string | null
  }> = []
  const resolvedMark = qualityMark({
    id: '92',
    status: 'resolved',
    note: '此前已处理',
    revision: 4,
    resolvedBy: '3',
    resolvedAt: '2026-12-24T08:00:00+08:00',
  })
  const promptSpy = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({ value: '重新复核' } as never)
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    const method = init?.method ?? 'GET'
    if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
      return Response.json({ items: [qaRecord()], page: 1, pageSize: 8, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
      flagsGets += 1
      return Response.json({ items: [resolvedMark], page: 1, pageSize: 100, total: 1 })
    }
    if (url.pathname === '/api/v1/admin/quality-marks/92' && method === 'PATCH') {
      const headers = new Headers(init?.headers)
      patchCalls.push({
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        ifMatch: headers.get('If-Match'),
        idempotencyKey: headers.get('Idempotency-Key'),
      })
      return Response.json(
        { code: 'MARK_EXISTS', message: '该回答已存在同原因开放标记' },
        { status: 409 },
      )
    }
    throw new Error(`unexpected request ${method} ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mountReview()
  try {
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text().includes('低质量标记'))?.trigger('click')
    await flushPromises()
    const button = wrapper.get('.flag-card button')
    expect(button.text()).toContain('重开')
    await button.trigger('click')
    await flushPromises()
    expect(promptSpy).toHaveBeenCalledTimes(1)
    expect(patchCalls).toEqual([{
      body: { status: 'open', note: '重新复核' },
      ifMatch: '4',
      idempotencyKey: null,
    }])
    expect(flagsGets).toBeGreaterThan(0)
    expect(document.body.textContent).toContain('该回答已存在同原因开放标记')
    expect(wrapper.get('.flag-card').text()).toContain('已处理')
    expect(wrapper.get('.flag-card button').text()).toContain('重开')
  } finally {
    wrapper.unmount()
  }
})
