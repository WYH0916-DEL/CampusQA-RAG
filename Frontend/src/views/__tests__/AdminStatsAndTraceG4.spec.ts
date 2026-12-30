import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { ElMessageBox } from 'element-plus'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminReviewView from '@/views/admin/AdminReviewView.vue'
import AdminStatsView from '@/views/admin/AdminStatsView.vue'

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'g4-stats-trace-test-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function reqUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function overviewBody(overrides: Record<string, unknown> = {}) {
  return {
    fromAt: '2026-12-18T16:00:00Z',
    toAt: '2026-12-25T16:00:00Z',
    generatedAt: '2026-12-25T08:00:00Z',
    questionCount: 10,
    activeUsers: 3,
    successCount: 10,
    coveredCount: 6,
    coverage: 0.6,
    refusedCount: 2,
    refusalRate: 0.2,
    errorCount: 2,
    cancelledCount: 1,
    streamingCount: 0,
    avgLatencyMs: null,
    topicCounts: [
      { topicId: '7', topicName: '奖助贷政策', count: 7 },
      { topicId: null, topicName: null, count: 3 },
    ],
    ...overrides,
  }
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  clearStoredAuth()
})

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('AdminStatsView 真实接线与 A09 口径', () => {
  function stubStatsFetch(options?: { failOverview?: boolean; zeroVotesAfterRefresh?: boolean }) {
    let satCalls = 0
    const urls: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = reqUrl(input)
      urls.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/api/v1/admin/stats/overview') {
        if (options?.failOverview) {
          return Response.json(
            { code: 'UNAVAILABLE', message: '统计数据暂不可用', requestId: 'req-503' },
            { status: 503 },
          )
        }
        return Response.json(overviewBody(), { status: 200 })
      }
      if (url.pathname === '/api/v1/admin/stats/trends') {
        const gran = url.searchParams.get('granularity') ?? 'day'
        return Response.json(
          {
            granularity: gran,
            fromAt: '2026-12-18T16:00:00Z',
            toAt: '2026-12-25T16:00:00Z',
            generatedAt: '2026-12-25T08:00:00Z',
            items: [
              { start: '2026-12-19', questionCount: 10, successCount: 10, coveredCount: 6, coverage: 0.6 },
              { start: '2026-12-20', questionCount: 0, successCount: 0, coveredCount: 0, coverage: null },
            ],
          },
          { status: 200 },
        )
      }
      if (url.pathname === '/api/v1/admin/stats/satisfaction') {
        satCalls += 1
        if (options?.zeroVotesAfterRefresh && satCalls > 1) {
          return Response.json(
            {
              fromAt: '',
              toAt: '',
              generatedAt: '2026-12-25T08:05:00Z',
              up: 0,
              down: 0,
              unrated: 8,
              validVotes: 0,
              questionCount: 8,
              satisfaction: null,
            },
            { status: 200 },
          )
        }
        return Response.json(
          {
            fromAt: '',
            toAt: '',
            generatedAt: '2026-12-25T08:00:00Z',
            up: 2,
            down: 1,
            unrated: 5,
            validVotes: 3,
            questionCount: 8,
            satisfaction: 2 / 3,
          },
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)
    return urls
  }

  it('展示 60% 覆盖率、66.7% 满意度与分子分母，空桶比率与平均耗时为 null 显示横线', async () => {
    stubStatsFetch()
    const wrapper = mount(AdminStatsView, { global: { plugins: [adminPinia()] } })
    try {
      await flushPromises()
      await flushPromises()
      expect(wrapper.get('[data-testid="coverage-value"]').text()).toBe('60.0%')
      expect(wrapper.get('[data-testid="coverage-value"]').element.parentElement?.textContent).toContain('有据 6 / 成功终态 10')
      expect(wrapper.get('[data-testid="question-count"]').text()).toBe('10')
      expect(wrapper.get('[data-testid="refusal-value"]').text()).toBe('20.0%')
      expect(wrapper.get('[data-testid="avg-latency-value"]').text()).toBe('—')
      expect(wrapper.get('[data-testid="error-cancel-value"]').text()).toBe('2 / 1')
      expect(wrapper.get('[data-testid="satisfaction-rate"]').text()).toBe('66.7%')
      expect(wrapper.get('[data-testid="valid-votes"]').text()).toBe('3')
      expect(wrapper.text()).toContain('奖助贷政策')
      expect(wrapper.text()).toContain('其他（未归类）')
      const trendTableText = wrapper.findAll('.data-table tbody').map((el) => el.text()).join(' ')
      expect(trendTableText).toContain('2026-12-20')
      expect(trendTableText).toContain('—')
    } finally {
      wrapper.unmount()
    }
  })

  it('零有效票刷新后满意度显示横线而非 0%，周粒度切换传递 granularity=week', async () => {
    const urls = stubStatsFetch({ zeroVotesAfterRefresh: true })
    const wrapper = mount(AdminStatsView, { global: { plugins: [adminPinia()] } })
    try {
      await flushPromises()
      await flushPromises()
      expect(wrapper.get('[data-testid="satisfaction-rate"]').text()).toBe('66.7%')

      const refreshBtn = wrapper.findAll('button').find((btn) => btn.text().includes('刷新全部'))
      await refreshBtn?.trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="satisfaction-rate"]').text()).toBe('—')
      expect(wrapper.text()).toContain('当前无有效投票')

      await wrapper.get('[data-testid="granularity-week"]').trigger('click')
      await flushPromises()
      expect(urls.some((u) => u.includes('/api/v1/admin/stats/trends') && u.includes('granularity=week'))).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  it('统计接口 503 时显示错误与重试，不渲染零值 KPI 假卡片', async () => {
    stubStatsFetch({ failOverview: true })
    const wrapper = mount(AdminStatsView, { global: { plugins: [adminPinia()] } })
    try {
      await flushPromises()
      await flushPromises()
      expect(wrapper.find('[data-testid="overview-kpis"]').exists()).toBe(false)
      expect(wrapper.find('[role="alert"]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })
})

describe('AdminReviewView 检索链路真实接线与 A12 口径', () => {
  const record = {
    messageId: '501',
    questionId: '500',
    userId: '42',
    topicId: '7',
    question: '缓考申请条件是什么？',
    answer: '根据办法绩点达标可申请。',
    createdAt: '2026-12-20T08:00:00+08:00',
    status: 'done',
    outcome: 'answered',
    satisfaction: 'none',
    sessionDeleted: false,
  }

  function baseTrace(overrides: Record<string, unknown> = {}) {
    return {
      messageId: '501',
      questionId: '500',
      sessionId: '88',
      status: 'done',
      outcome: 'answered',
      path: 'rag',
      completeness: 'full',
      sessionDeleted: false,
      latencyMs: 1200,
      firstTokenMs: 200,
      tokenCount: 120,
      model: 'deepseek-chat',
      modelRouteName: 'main',
      configVersionNo: 2,
      rewrittenQuery: '缓考申请条件',
      stages: [
        { stage: 'rewrite', status: 'completed', ms: 20, degraded: false, reason: null },
        { stage: 'retrieve', status: 'completed', ms: 80, degraded: false, reason: null },
        { stage: 'rerank', status: 'completed', ms: 100, degraded: false, reason: null },
        { stage: 'generate', status: 'completed', ms: 900, degraded: false, reason: null },
        { stage: 'verify', status: 'completed', ms: 30, degraded: false, reason: null },
      ],
      retrieval: { vectorCount: 2, fulltextCount: 1, vectorDegraded: false, fulltextDegraded: false, rrfTopCount: 2, policyExcludedCount: 0 },
      rerank: { skippedByConfig: false, executed: true, degraded: false },
      candidates: [],
      citations: [],
      unmatchedCitationCount: 0,
      verify: { passedCount: 1, blockedCount: 0, blockedReasons: {} },
      modelAttempts: [],
      ...overrides,
    }
  }

  function stubTraceFetch(traceResponse: () => Response) {
    const traceCalls: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = reqUrl(input)
      const method = (init?.method ?? 'GET').toUpperCase()
      if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
        return Response.json({ items: [record], page: 1, pageSize: 8, total: 1 })
      }
      if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
        return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
      }
      if (url.pathname === '/api/v1/admin/qa-records/501/trace' && method === 'GET') {
        traceCalls.push(url.pathname)
        return traceResponse()
      }
      if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
        return Response.json({ ...record, citations: [], qualityMarks: [], corrections: [] })
      }
      throw new Error(`unexpected request ${method} ${url.pathname}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    return traceCalls
  }

  it('翻到第二页查看原回答，处理和重开标记使用最新修订号及依据', async () => {
    const prompt = vi.spyOn(ElMessageBox, 'prompt').mockResolvedValue({ value: ' 已核实 ', action: 'confirm' })
    const changes: unknown[] = []
    const flag = { id: '17', messageId: '501', status: 'open', revision: 3, reason: 'inaccurate' }
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = reqUrl(input)
      if (url.pathname.endsWith('/kb/topics')) return Response.json([{ id: '7', name: '学工' }])
      if (url.pathname.endsWith('/quality-marks/17') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body))
        changes.push([new Headers(init.headers).get('If-Match'), body])
        flag.status = body.status
        flag.revision++
        return Response.json(flag)
      }
      if (url.pathname.endsWith('/quality-marks')) {
        return Response.json({ items: url.searchParams.get('page') === '2' ? [flag] : [], total: 101 })
      }
      if (url.pathname.endsWith('/qa-records/501')) return Response.json({ ...record, answer: '原始答案' })
      return Response.json({ items: [], total: 0 })
    }))
    const wrapper = mount(AdminReviewView, { global: { plugins: [adminPinia()], stubs: { Teleport: true } } })
    try {
      await flushPromises()
      for (const label of ['低质量标记', '下一页', '查看原回答']) {
        await wrapper.findAll('button').find(b => b.text().includes(label))!.trigger('click')
        await flushPromises()
      }
      expect(wrapper.get('.answer-text').text()).toBe('原始答案')
      await wrapper.get('[aria-label="关闭详情"]').trigger('click')
      for (const label of ['标记已处理', '重新打开']) {
        await wrapper.findAll('button').find(b => b.text().includes(label))!.trigger('click')
        await flushPromises()
      }
      expect(changes).toEqual([['3', { status: 'resolved', note: '已核实' }], ['4', { status: 'open', note: '已核实' }]])
    } finally {
      prompt.mockRestore()
      wrapper.unmount()
    }
  })

  async function mountAndOpenRecord() {
    const wrapper = mount(AdminReviewView, {
      global: { plugins: [adminPinia()], stubs: { Teleport: true } },
    })
    await flushPromises()
    await wrapper.findAll('tbody tr')[0]!.trigger('click')
    await flushPromises()
    return wrapper
  }

  it('真实模式点击检索链路页签才请求 API-052，重排关闭显示跳过且候选引用对齐、无金丝雀泄露', async () => {
    const traceCalls = stubTraceFetch(() =>
      Response.json(
        baseTrace({
          rerank: { skippedByConfig: true, executed: false, degraded: false },
          stages: [
            { stage: 'rewrite', status: 'completed', ms: 20, degraded: false, reason: null },
            { stage: 'retrieve', status: 'completed', ms: 80, degraded: false, reason: null },
            { stage: 'rerank', status: 'skipped', ms: null, degraded: false, reason: 'rerank_disabled_by_config' },
            { stage: 'generate', status: 'completed', ms: 900, degraded: false, reason: null },
            { stage: 'verify', status: 'completed', ms: 30, degraded: false, reason: null },
          ],
          candidates: [
            {
              chunkId: '101',
              docTitle: '缓考管理办法',
              vecRank: 1,
              textRank: 3,
              rrfScore: 0.032,
              rrfRank: 1,
              rerankScore: null,
              kept: true,
              cited: true,
              citationRanks: [1],
              fusionKept: true,
              policyExcluded: false,
              dropReason: null,
            },
          ],
          citations: [
            { id: '9001', chunkId: '101', docTitle: '缓考管理办法', versionNo: 1, rank: 1, score: null },
          ],
          systemPrompt: 'UI_SECRET_SYSTEM_PROMPT_CANARY',
        }),
      ),
    )
    const wrapper = await mountAndOpenRecord()
    try {
      // 点开行默认在回答页签，不预先请求 trace（也不写多余审计）。
      expect(traceCalls.length).toBe(0)
      expect(wrapper.find('[data-testid="trace-todo"]').exists()).toBe(false)

      await wrapper.get('[data-testid="tab-trace"]').trigger('click')
      await flushPromises()

      expect(traceCalls.length).toBe(1)
      expect(wrapper.find('[data-testid="trace-facts"]').exists()).toBe(true)
      expect(wrapper.get('[data-testid="rerank-skipped-banner"]').text()).toContain('关闭重排')
      const stageRows = wrapper.findAll('[data-testid="trace-stage-row"]')
      expect(stageRows.length).toBe(5)
      expect(stageRows[2].text()).toContain('已跳过')
      expect(stageRows[2].text()).toContain('跳过')
      expect(stageRows[2].text()).toContain('重排按当次配置关闭')
      expect(wrapper.get('[data-testid="trace-candidate-row"]').text()).toContain('已引用 #1')
      expect(wrapper.get('[data-testid="trace-citations"]').text()).toContain('9001')
      expect(wrapper.html()).not.toContain('UI_SECRET_SYSTEM_PROMPT_CANARY')
    } finally {
      wrapper.unmount()
    }
  })

  it('FAQ 直答无候选时显示 FAQ 说明且不渲染虚构候选表', async () => {
    stubTraceFetch(() =>
      Response.json(
        baseTrace({
          path: 'faq_direct',
          faqId: '77',
          candidates: [],
          citations: [{ id: '9009', chunkId: '201', docTitle: 'FAQ 政策', versionNo: 1, rank: 1, score: null }],
          stages: [
            { stage: 'rewrite', status: 'skipped', ms: null, degraded: false, reason: 'faq_direct_answer' },
            { stage: 'retrieve', status: 'skipped', ms: null, degraded: false, reason: 'faq_direct_answer' },
            { stage: 'rerank', status: 'skipped', ms: null, degraded: false, reason: 'faq_direct_answer' },
            { stage: 'generate', status: 'skipped', ms: null, degraded: false, reason: 'faq_direct_answer' },
            { stage: 'verify', status: 'skipped', ms: null, degraded: false, reason: 'faq_direct_answer' },
          ],
        }),
      ),
    )
    const wrapper = await mountAndOpenRecord()
    try {
      await wrapper.get('[data-testid="tab-trace"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="trace-candidates"]').exists()).toBe(false)
      expect(wrapper.get('[data-testid="trace-empty-candidates"]').text()).toContain('FAQ 直答命中')
      expect(wrapper.get('[data-testid="trace-empty-candidates"]').text()).toContain('不展示虚构候选')
    } finally {
      wrapper.unmount()
    }
  })

  it('trace 返回 404 TRACE_NOT_FOUND 或 403 FORBIDDEN 时展示错误提示而非伪造链路', async () => {
    let mode: '404' | '403' = '404'
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = reqUrl(input)
      const method = (init?.method ?? 'GET').toUpperCase()
      if (url.pathname === '/api/v1/admin/qa-records' && method === 'GET') {
        return Response.json({ items: [record], page: 1, pageSize: 8, total: 1 })
      }
      if (url.pathname === '/api/v1/admin/quality-marks' && method === 'GET') {
        return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
      }
      if (url.pathname === '/api/v1/admin/qa-records/501/trace' && method === 'GET') {
        if (mode === '404') {
          return Response.json({ code: 'TRACE_NOT_FOUND', message: '诊断记录不存在', requestId: 'r-404' }, { status: 404 })
        }
        return Response.json({ code: 'FORBIDDEN', message: '需要管理员权限', requestId: 'r-403' }, { status: 403 })
      }
      if (url.pathname === '/api/v1/admin/qa-records/501' && method === 'GET') {
        return Response.json({ ...record, citations: [], qualityMarks: [], corrections: [] })
      }
      throw new Error(`unexpected request ${method} ${url.pathname}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = await mountAndOpenRecord()
    try {
      await wrapper.get('[data-testid="tab-trace"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="trace-facts"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('FAQ 直答命中')
      expect(wrapper.find('[role="alert"]').exists()).toBe(true)

      mode = '403'
      await wrapper.get('[data-testid="tab-trace"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="trace-facts"]').exists()).toBe(false)
      expect(wrapper.find('[role="alert"]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })
})
