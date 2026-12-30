import { flushPromises, mount, type DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createPinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { estimateCallsPreview, previewMaxCost } from '@/api/experiments'
import { useAuthStore } from '@/stores/auth'
import AdminExperimentsView from '@/views/admin/AdminExperimentsView.vue'
import {
  buildAcceptedBody,
  buildDetailBody,
  buildFrozenSpecBody,
  buildItemBody,
  buildListBody,
  buildRatingBody,
  buildSummaryBody,
  TEST_SNAP,
} from '@/api/__tests__/experimentTestFixtures'

const SNAP2 = `csnap_${'c'.repeat(64)}`

const wrappers: VueWrapper[] = []
const spies: { mockRestore: () => void }[] = []

function adminPinia(): Pinia {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'g4a13-exp-test-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function mountView(pinia: Pinia = adminPinia()): VueWrapper {
  const w = mount(AdminExperimentsView, {
    global: { plugins: [pinia] },
    attachTo: document.body,
  })
  wrappers.push(w)
  return w
}

interface RecordedCall {
  url: URL
  method: string
  headers: Headers
  body: Record<string, unknown> | null
}

type Handler = (call: RecordedCall) => Promise<Response> | Response

function stubFetch(handler: Handler) {
  const calls: RecordedCall[] = []
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = (init?.method ?? 'GET').toUpperCase()
    let parsedBody: Record<string, unknown> | null = null
    if (typeof init?.body === 'string' && init.body.trim()) {
      try {
        const obj: unknown = JSON.parse(init.body)
        if (typeof obj === 'object' && obj !== null && !Array.isArray(obj)) {
          parsedBody = obj as Record<string, unknown>
        }
      } catch {
        parsedBody = null
      }
    }
    const call: RecordedCall = {
      url,
      method,
      headers: new Headers(init?.headers),
      body: parsedBody,
    }
    calls.push(call)
    return handler(call)
  })
  vi.stubGlobal('fetch', mock)
  return { mock, calls }
}

type AnyWrapper = VueWrapper | DOMWrapper<Element>

async function flushFakeSafe(): Promise<void> {
  for (let i = 0; i < 4; i += 1) {
    await Promise.resolve()
  }
}

function buttonByText(w: AnyWrapper, text: string) {
  const btn = w.findAll('button').find((b) => b.text().includes(text))
  expect(btn, `应存在包含「${text}」的按钮`).toBeTruthy()
  return btn!
}

function cardByItemId(w: VueWrapper, itemId: string) {
  const card = w.findAll('.ex-item').find((el) => el.attributes('data-item-id') === itemId)
  expect(card, `应存在明细卡片 ${itemId}`).toBeTruthy()
  return card!
}

function listRoute(call: RecordedCall): boolean {
  return call.method === 'GET' && call.url.pathname === '/api/v1/admin/experiments'
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  clearStoredAuth()
})

afterEach(() => {
  for (const w of wrappers.splice(0)) {
    try {
      w.unmount()
    } catch {
      // 已卸载组件忽略重复卸载异常。
    }
  }
  for (const s of spies.splice(0)) s.mockRestore()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  clearStoredAuth()
  document.body.innerHTML = ''
})

describe('AdminExperimentsView G4-A13 真实接线', () => {
  it('FE-01 筛选使用 kind/status 参数且绝不发送 mode，空列表显示真实空态', async () => {
    const { calls } = stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody({ items: [], total: 0 }), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()

    await w.get('select[aria-label="按状态筛选"]').setValue('partial_failed')
    await w.get('select[aria-label="按类型筛选"]').setValue('offline')
    await flushPromises()

    const listCalls = calls.filter(listRoute)
    expect(listCalls.length).toBeGreaterThanOrEqual(3)
    for (const c of listCalls) {
      expect(c.url.search).not.toContain('mode=')
      expect(c.url.searchParams.has('mode')).toBe(false)
    }
    const lastUrl = listCalls[listCalls.length - 1]!.url
    expect(lastUrl.searchParams.get('status')).toBe('partial_failed')
    expect(lastUrl.searchParams.get('kind')).toBe('offline')
    expect(w.text()).toContain('暂无已归档离线批次')
    expect(w.text()).not.toContain('FAQ 阈值与缺失依据回答对比')
  })

  it('FE-02 列表 403 不渲染预览假数据；详情 404 关闭弹窗并给出提示', async () => {
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          { code: 'FORBIDDEN', message: '无权限访问实验批次', requestId: 'req-403-exp' },
          { status: 403 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    expect(w.text()).not.toContain('示例：学生奖学金申请条件对照')
    expect(w.text()).toContain('当前账号无权执行该操作')
    w.unmount()

    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({ items: [buildSummaryBody({ runId: '601', status: 'running' })], total: 1 }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/601') {
        return Response.json(
          { code: 'NOT_FOUND', message: '实验批次不存在', requestId: 'req-404-exp' },
          { status: 404 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w3 = mountView()
    await flushPromises()
    await buttonByText(w3, '查看详情').trigger('click')
    await flushPromises()
    expect(w3.find('[aria-label="实验批次详情"]').exists()).toBe(false)
    expect(w3.text()).toContain('不存在或无权访问')
  })

  it('FE-03 创建预览标签与费用口径正确，202 读 runId 并带 UUID 幂等键打开详情', async () => {
    const { calls } = stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody(), { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
        return Response.json(buildAcceptedBody({ runId: '555', groups: ['D', 'E', 'F'], targetGroups: ['D', 'E', 'F'] }), { status: 202 })
      }
      if (call.url.pathname === '/api/v1/admin/experiments/555') {
        return Response.json(
          buildDetailBody({ runId: '555', groups: ['D', 'E', 'F'], question: '奖学金三臂对照固定题面' }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()

    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    expect(modal.findAll('.ex-group-check')).toHaveLength(5)
    const modalText = modal.text()
    for (const kw of ['仅全文检索', '仅向量检索', '混合检索不重排', '混合检索加重排', '完整主链方案']) {
      expect(modalText).toContain(kw)
    }
    expect(modal.find('input[type="checkbox"][value="A"]').exists()).toBe(false)

    await modal.get('textarea').setValue('奖学金三臂对照固定题面')
    expect((modal.get('input[type="text"].ex-mono').element as HTMLInputElement).value).toBe(TEST_SNAP)
    for (const g of ['D', 'E', 'F']) {
      await modal.get(`input[type="checkbox"][value="${g}"]`).setValue(true)
    }
    expect(modal.text()).toContain('deepseek-chat')
    expect(modal.text()).toContain('不可折算')
    expect(modal.text()).not.toContain('¥0.00')
    const strongs = modal.findAll('.ex-run-preview strong').map((s) => s.text())
    expect(strongs).toContain('8 次')

    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()

    const posts = calls.filter((c) => c.method === 'POST' && c.url.pathname === '/api/v1/admin/experiments')
    expect(posts).toHaveLength(1)
    const post = posts[0]!
    expect(post.body).not.toBeNull()
    expect(Object.keys(post.body!).sort()).toEqual(['asOf', 'groups', 'question', 'snapshotId'])
    expect(post.body!.groups).toEqual(['D', 'E', 'F'])
    const idem = post.headers.get('idempotency-key')
    expect(idem).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)
    expect(w.find('[aria-label="新建实验批次"]').exists()).toBe(false)
    expect(calls.some((c) => c.url.pathname === '/api/v1/admin/experiments/555')).toBe(true)
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('奖学金三臂对照固定题面')
  })

  it('FE-04 409 VERSION_CHANGED 不自动重发，手动同步最新快照后再提交触发幂等回放', async () => {
    let postCount = 0
    let currentListSnap = TEST_SNAP
    const postKeys: string[] = []
    const postSnaps: unknown[] = []
    const { calls } = stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            currentSnapshot: {
              snapshotId: currentListSnap,
              asOf: '2026-12-25',
              documentCount: 3,
              chunkCount: 42,
              ready: true,
            },
          }),
          { status: 200 },
        )
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
        postCount += 1
        postKeys.push(call.headers.get('idempotency-key') ?? '')
        postSnaps.push(call.body?.snapshotId)
        if (postCount === 1) {
          currentListSnap = SNAP2
          return Response.json(
            {
              code: 'VERSION_CHANGED',
              message: '语料快照已更新，请核对最新快照标识后再提交',
              requestId: 'req-409-snap',
              details: { field: 'snapshotId', currentSnapshotId: SNAP2 },
            },
            { status: 409 },
          )
        }
        return Response.json(
          buildAcceptedBody({ runId: '556', groups: ['D', 'E'], targetGroups: ['D', 'E'], replayed: true }),
          { status: 202 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/556') {
        return Response.json(buildDetailBody({ runId: '556', groups: ['D', 'E'] }), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    await modal.get('textarea').setValue('快照冲突重试固定题面保留')
    for (const g of ['D', 'E']) {
      await modal.get(`input[type="checkbox"][value="${g}"]`).setValue(true)
    }
    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(postCount).toBe(1)
    expect(w.find('[aria-label="新建实验批次"]').exists()).toBe(true)
    expect((modal.get('textarea').element as HTMLTextAreaElement).value).toBe('快照冲突重试固定题面保留')
    expect(modal.text()).toContain('快照已更新')

    await buttonByText(modal, '同步最新快照').trigger('click')
    await flushPromises()
    expect((w.get('input.ex-mono').element as HTMLInputElement).value).toBe(SNAP2)

    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()
    await flushPromises()
    expect(postCount).toBe(2)
    expect(postKeys[0]).not.toBe(postKeys[1])
    expect(postSnaps).toEqual([TEST_SNAP, SNAP2])
    expect(calls.some((c) => c.url.pathname === '/api/v1/admin/experiments/556')).toBe(true)
  })

  it('FE-05 422 字段错误展示在弹窗内且不伪造成功或详情', async () => {
    let postCount = 0
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody(), { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
        postCount += 1
        return Response.json(
          {
            code: 'VALIDATION_ERROR',
            message: '在线对照仅支持 B～F，A 组仅只读展示离线归档结果',
            requestId: 'req-422-a',
            details: [{ field: 'groups', message: '在线对照不接受 A 组参数' }],
          },
          { status: 422 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const successSpy = vi.spyOn(ElMessage, 'success')
    spies.push(successSpy)
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    await modal.get('textarea').setValue('正常两组奖学金对照题面')
    for (const g of ['B', 'C']) {
      await modal.get(`input[type="checkbox"][value="${g}"]`).setValue(true)
    }
    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()

    expect(postCount).toBe(1)
    expect(w.find('[aria-label="新建实验批次"]').exists()).toBe(true)
    expect(modal.text()).toContain('在线对照仅支持 B～F')
    expect(modal.text()).toContain('在线对照不接受 A 组参数')
    expect(successSpy).not.toHaveBeenCalled()
  })

  it('FE-06 partial_failed 保留成功与失败列，错误码可见且重跑按钮条件精确（含 A 组无重跑）', async () => {
    const items = [
      buildItemBody({ itemId: '701', groupCode: 'D', groupLabel: 'D 组 · 混合检索不重排', status: 'succeeded', visibleAnswer: 'D 列成功答案正文', outcome: 'answered' }),
      buildItemBody({
        itemId: '702',
        groupCode: 'E',
        groupLabel: 'E 组 · 混合检索加重排',
        status: 'failed',
        outcome: null,
        visibleAnswer: '',
        errorCode: 'RERANK_UNAVAILABLE',
        stageMetrics: { ...buildItemBody().stageMetrics, errorMessage: '重排服务不可用或返回异常' },
      }),
      buildItemBody({ itemId: '703', groupCode: 'F', groupLabel: 'F 组 · 完整主链方案', status: 'cancelled', outcome: null, visibleAnswer: '' }),
    ]
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            items: [buildSummaryBody({ runId: '710', status: 'partial_failed', groups: ['D', 'E', 'F'] })],
            total: 1,
          }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/710') {
        return Response.json(
          buildDetailBody({
            runId: '710',
            status: 'partial_failed',
            groups: ['D', 'E', 'F'],
            groupCount: 3,
            items,
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    const modal = w.get('[aria-label="实验批次详情"]')
    expect(modal.text()).toContain('部分失败')
    expect(modal.text()).toContain('D 列成功答案正文')
    expect(modal.text()).toContain('RERANK_UNAVAILABLE')
    expect(modal.text()).toContain('重排服务不可用或返回异常')
    expect(modal.text()).toContain('不作办事依据')

    expect(cardByItemId(w, '701').text()).not.toContain('重跑此列')
    expect(cardByItemId(w, '702').text()).toContain('重跑此列')
    expect(cardByItemId(w, '703').text()).toContain('重跑此列')
    expect(cardByItemId(w, '701').find('select[aria-label="人工判定 verdict"]').exists()).toBe(true)
    expect(cardByItemId(w, '702').find('select[aria-label="人工判定 verdict"]').exists()).toBe(false)

    // A 组离线归档只读展示且无重跑按钮
    w.unmount()
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({ items: [buildSummaryBody({ runId: '720', kind: 'offline', groups: ['A', 'B'] })], total: 1 }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/720') {
        return Response.json(
          buildDetailBody({
            runId: '720',
            kind: 'offline',
            groups: ['A', 'B'],
            items: [
              buildItemBody({ itemId: '7201', groupCode: 'A', groupLabel: 'A 组 · 仅模型直答（离线归档）', status: 'succeeded', citationsSnapshot: { ...buildItemBody().citationsSnapshot, evidenceApplicable: false, rankKind: 'not_applicable' } }),
            ],
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const wA = mountView()
    await flushPromises()
    await buttonByText(wA, '查看详情').trigger('click')
    await flushPromises()
    expect(wA.get('[aria-label="实验批次详情"]').text()).toContain('A 组')
    expect(cardByItemId(wA, '7201').text()).not.toContain('重跑此列')
  })

  it('FE-07 证据抽屉空值不填 0、rankKind/dropReason 中文与校验口径区分正确', async () => {
    const item = buildItemBody({
      itemId: '801',
      groupCode: 'D',
      citationsSnapshot: {
        chainMode: 'baseline_unverified',
        outcomeBasis: 'model_completion_unverified',
        sentenceVerification: 'not_applied',
        citationSemantics: 'model_labels_unverified',
        evidenceApplicable: true,
        rankKind: 'fusion_rrf',
        candidates: [
          {
            chunkId: '9901',
            documentId: '88',
            versionNo: 2,
            docTitle: '奖学金办法',
            sectionTitle: '第三条',
            pageNo: 1,
            pageEnd: 2,
            content: '候选原文快照正文内容XYZ，成绩优秀可申请。',
            excerpt: '候选原文快照正文内容XYZ',
            rank: 1,
            rankKind: 'fusion_rrf',
            vecRank: 3,
            vecScore: 0.81,
            textRank: null,
            textScore: null,
            rrfScore: 0.0123,
            rerankScore: null,
            policyExcluded: false,
            kept: false,
            inputRank: null,
            dropReason: 'rerank_threshold_cutoff',
          },
        ],
        citations: [],
      },
      stageMetrics: {
        ...buildItemBody().stageMetrics,
        usage: { promptTokens: null, completionTokens: null, totalTokens: null },
        cost: { currency: 'CNY', amount: null, inputUnitPrice: null, outputUnitPrice: null, priceDate: null },
      },
    })
    const fItem = buildItemBody({
      itemId: '802',
      groupCode: 'F',
      citationsSnapshot: {
        ...buildItemBody().citationsSnapshot,
        chainMode: 'verified_full',
        sentenceVerification: 'applied',
        citationSemantics: 'verified_used',
      },
    })
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody({ items: [buildSummaryBody({ runId: '800' })] }), { status: 200 })
      }
      if (call.url.pathname === '/api/v1/admin/experiments/800') {
        return Response.json(buildDetailBody({ runId: '800', items: [item, fItem] }), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    await buttonByText(cardByItemId(w, '801'), '证据与阶段详情').trigger('click')
    await buttonByText(cardByItemId(w, '802'), '证据与阶段详情').trigger('click')
    await flushPromises()

    const drawerText = cardByItemId(w, '801').text()
    expect(drawerText).toContain('候选原文快照正文内容XYZ')
    expect(drawerText).toContain('融合 RRF 名次')
    expect(drawerText).toContain('重排阈值过滤')
    expect(drawerText).toContain('rerankScore=—')
    expect(drawerText).toContain('模型输出角标未经过句级校验')
    expect(drawerText).toContain('不适用')
    expect(cardByItemId(w, '802').text()).toContain('已经句级证据校验')
    expect(cardByItemId(w, '801').text()).not.toContain('rerankScore=0.0000')
  })

  it('FE-08 2s 递归轮询在终态收敛并停止，卸载后不再发起请求', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let detailGets = 0
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({ items: [buildSummaryBody({ runId: '900', status: 'running' })] }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/900') {
        detailGets += 1
        const isFirst = detailGets === 1
        return Response.json(
          buildDetailBody({
            runId: '900',
            status: isFirst ? 'running' : 'succeeded',
            finishedAt: isFirst ? null : '2026-12-25T08:01:00Z',
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await vi.advanceTimersByTimeAsync(0)
    await flushFakeSafe()
    await vi.advanceTimersByTimeAsync(0)
    await flushFakeSafe()
    await buttonByText(w, '查看详情').trigger('click')
    await vi.advanceTimersByTimeAsync(0)
    await flushFakeSafe()
    await vi.advanceTimersByTimeAsync(0)
    await flushFakeSafe()
    expect(detailGets).toBe(1)

    await vi.advanceTimersByTimeAsync(2000)
    await flushFakeSafe()
    expect(detailGets).toBe(2)

    await vi.advanceTimersByTimeAsync(6000)
    await flushFakeSafe()
    expect(detailGets).toBe(2)

    w.unmount()
    await vi.advanceTimersByTimeAsync(6000)
    expect(detailGets).toBe(2)
  })

  it('FE-09 切换批次后迟到响应被序号守卫丢弃不串数据', async () => {
    let resolveA: ((r: Response) => void) | null = null
    const aPromise = new Promise<Response>((resolve) => {
      resolveA = resolve
    })
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            items: [
              buildSummaryBody({ runId: '1001', question: '批次A题面' }),
              buildSummaryBody({ runId: '1002', question: '批次B题面' }),
            ],
            total: 2,
          }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1001') return aPromise
      if (call.url.pathname === '/api/v1/admin/experiments/1002') {
        return Response.json(
          buildDetailBody({ runId: '1002', question: '批次B的专属题面XYZ' }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    const detailBtns = w.findAll('button').filter((b) => b.text().includes('查看详情'))
    expect(detailBtns.length).toBe(2)
    await detailBtns[0]!.trigger('click')
    await flushPromises()
    await detailBtns[1]!.trigger('click')
    await flushPromises()
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('批次B的专属题面XYZ')

    resolveA!(
      Response.json(
        buildDetailBody({ runId: '1001', question: '批次A的迟到响应题面ABC' }),
        { status: 200 },
      ),
    )
    await flushPromises()
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('批次B的专属题面XYZ')
    expect(w.get('[aria-label="实验批次详情"]').text()).not.toContain('批次A的迟到响应题面ABC')
  })

  it('FE-10 盲测未解封只渲染匿名别名与本人可见信息，不泄露真实组名/金标/他人评分', async () => {
    const maskedItem = buildItemBody({
      itemId: '1101',
      groupCode: null,
      armAlias: '方案乙',
      groupLabel: '方案乙',
      ratings: [],
      myRating: null,
      finalVerdict: null,
      needsArbitration: true,
    })
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({ items: [buildSummaryBody({ runId: '1100', kind: 'offline', groupMasked: true, groups: [] })] }),
          { status: 200 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1100') {
        return Response.json(
          buildDetailBody({
            runId: '1100',
            kind: 'offline',
            groupMasked: true,
            blind: true,
            groups: [],
            items: [maskedItem],
            blindNotice: '盲测封存中：组别已匿名打乱，解封前不展示真实组名与他人评分。',
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    const modalText = w.get('[aria-label="实验批次详情"]').text()
    expect(modalText).toContain('方案乙')
    expect(modalText).toContain('盲测封存')
    expect(modalText).not.toContain('D 组')
    expect(modalText).not.toContain('B 组 · 仅全文检索')
    expect(modalText).not.toContain('第三人仲裁结论')
  })

  it('FE-11 评分首次 201 If-Match=1、body 无 reviewerId；取最新评分 revision=2 作下次 If-Match', async () => {
    const postCalls: RecordedCall[] = []
    let serverRating: Record<string, unknown> | null = null
    const makeDetail = () =>
      buildDetailBody({
        runId: '1200',
        items: [
          buildItemBody({
            itemId: '1201',
            myRating: serverRating,
            revision: 9,
            ratings: serverRating ? [serverRating] : [],
          }),
        ],
      })

    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody({ items: [buildSummaryBody({ runId: '1200' })] }), { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments/1200/ratings') {
        postCalls.push(call)
        if (postCalls.length === 1) {
          serverRating = buildRatingBody({ revision: 1, verdict: 'correct', reason: '首次评分正确' })
          return Response.json(serverRating, { status: 201 })
        }
        serverRating = buildRatingBody({ revision: 3, verdict: 'correct', reason: String(call.body?.reason) })
        return Response.json(serverRating, { status: 200 })
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1200') {
        return Response.json(makeDetail(), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    const card = cardByItemId(w, '1201')
    await card.get('select[aria-label="人工判定 verdict"]').setValue('correct')
    await card.get('textarea[aria-label="评分理由"]').setValue('首次评分正确')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(postCalls).toHaveLength(1)
    expect(postCalls[0]!.headers.get('if-match')).toBe('1')
    expect(Object.keys(postCalls[0]!.body!).sort()).toEqual(['itemId', 'reason', 'verdict'])
    expect(postCalls[0]!.body!.reviewerId).toBeUndefined()

    // 模拟服务端在两步之间已推进至 myRating.revision=2（上面静默刷新后服务端再变），手动拉一次详情同步
    serverRating = buildRatingBody({ revision: 2, verdict: 'correct', reason: '服务端刷新参考理由' })
    await buttonByText(w, '刷新详情').trigger('click')
    await flushPromises()

    await card.get('textarea[aria-label="评分理由"]').setValue('第二次修改后的理由')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(postCalls).toHaveLength(2)
    expect(postCalls[1]!.headers.get('if-match')).toBe('2')
  })

  it('FE-12 评分 409 REVISION_CONFLICT 不自动重发、保留草稿并刷新 baseRevision 供下次手动提交', async () => {
    let postCount = 0
    const ifMatchSeen: (string | null)[] = []
    let serverRating = buildRatingBody({ id: '8801', itemId: '1301', revision: 1, verdict: 'partial', reason: '初始理由' })
    const makeDetail = () =>
      buildDetailBody({
        runId: '1300',
        items: [buildItemBody({ itemId: '1301', myRating: serverRating, ratings: [serverRating] })],
      })
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody({ items: [buildSummaryBody({ runId: '1300' })] }), { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments/1300/ratings') {
        postCount += 1
        ifMatchSeen.push(call.headers.get('if-match'))
        if (postCount === 1) {
          return Response.json(
            {
              code: 'REVISION_CONFLICT',
              message: '评分已被更新，请刷新后重试',
              requestId: 'req-409-rev',
              details: { currentRevision: 3, itemId: '1301' },
            },
            { status: 409 },
          )
        }
        serverRating = buildRatingBody({ id: '8801', itemId: '1301', revision: 4, verdict: 'correct', reason: String(call.body?.reason) })
        return Response.json(serverRating, { status: 200 })
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1300') {
        return Response.json(makeDetail(), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    serverRating = buildRatingBody({ id: '8801', itemId: '1301', revision: 3, verdict: 'incorrect', reason: '他人并发修改理由' })
    const card = cardByItemId(w, '1301')
    const reasonBox = card.get('textarea[aria-label="评分理由"]')
    await reasonBox.setValue('用户刚输入的新理由')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    await flushPromises()

    expect(postCount).toBe(1)
    expect((reasonBox.element as HTMLTextAreaElement).value).toBe('用户刚输入的新理由')
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('版本冲突')
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('revision=3')

    await card.get('select[aria-label="人工判定 verdict"]').setValue('correct')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    expect(postCount).toBe(2)
    expect(ifMatchSeen).toEqual(['1', '3'])
  })

  it('FE-13 评分幂等 200 提示、503 保留草稿并显示 requestId、轮询失败不清空详情', async () => {
    const successSpy = vi.spyOn(ElMessage, 'success').mockReturnValue({ close: () => undefined } as never)
    spies.push(successSpy)
    let failRate503 = false
    let detailPollFails = false
    const baseRating = buildRatingBody({ id: '8802', itemId: '1401', revision: 1, verdict: 'correct', reason: '相同理由内容' })
    const makeDetail = () =>
      buildDetailBody({
        runId: '1400',
        status: 'running',
        items: [buildItemBody({ itemId: '1401', status: 'succeeded', myRating: baseRating, ratings: [baseRating] })],
      })
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(buildListBody({ items: [buildSummaryBody({ runId: '1400', status: 'running' })] }), { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments/1400/ratings') {
        if (failRate503) {
          return Response.json(
            { code: 'UNAVAILABLE', message: '实验存储暂不可用，请稍后重试', requestId: 'req-503-rate' },
            { status: 503 },
          )
        }
        return Response.json(baseRating, { status: 200 })
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1400') {
        if (detailPollFails) {
          return Response.json(
            { code: 'UNAVAILABLE', message: '统计暂不可用', requestId: 'req-poll-503' },
            { status: 503 },
          )
        }
        return Response.json(makeDetail(), { status: 200 })
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    const card = cardByItemId(w, '1401')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    expect(successSpy).toHaveBeenCalledWith(expect.stringContaining('未重复新增'))

    failRate503 = true
    const reasonBox = card.get('textarea[aria-label="评分理由"]')
    await reasonBox.setValue('503 时保留的草稿内容')
    await buttonByText(card, '保存评分').trigger('click')
    await flushPromises()
    expect((card.get('textarea[aria-label="评分理由"]').element as HTMLTextAreaElement).value).toBe('503 时保留的草稿内容')
    expect(w.get('[aria-label="实验批次详情"]').text()).toContain('req-503-rate')

    detailPollFails = true
    await buttonByText(w, '刷新详情').trigger('click')
    await flushPromises()
    const modalAfter = w.get('[aria-label="实验批次详情"]')
    expect(modalAfter.text()).toContain('自动刷新暂时失败')
    expect(modalAfter.text()).toContain('冻结条件')
  })

  it('FE-14 预览模式创建/取消/评分/详情全程零 fetch 请求', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    vi.spyOn(ElMessage, 'success').mockReturnValue({ close: () => undefined } as never)

    const pinia = adminPinia()
    const auth = useAuthStore(pinia)
    auth.preview = true
    auth.user = { id: '3', username: 'preview-admin', nickname: '预览管理员', role: 'admin' }

    const w = mountView(pinia)
    await flushPromises()
    expect(w.text()).toContain('900001')

    // 打开第一条详情
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()
    expect(w.find('[aria-label="实验批次详情"]').exists()).toBe(true)
    const itemCards = w.findAll('.ex-item')
    expect(itemCards.length).toBeGreaterThan(0)
    const firstCard = itemCards[0]!
    await firstCard.get('select[aria-label="人工判定 verdict"]').setValue('correct')
    await firstCard.get('textarea[aria-label="评分理由"]').setValue('预览模式评分')
    await buttonByText(firstCard, '保存评分').trigger('click')
    await flushPromises()
    await w.get('button[aria-label="关闭详情窗口"]').trigger('click')
    await flushPromises()

    // 新建预览批次
    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    await modal.get('textarea').setValue('预览模式本地新建批次题面')
    for (const g of ['D', 'E']) {
      await modal.get(`input[type="checkbox"][value="${g}"]`).setValue(true)
    }
    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()
    await w.get('button[aria-label="关闭详情窗口"]').trigger('click')
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('FE-15 运行前预览费用折算与 previewMaxCost 一致，仅乘 maxLlmCalls 而非 estimatedCalls', async () => {
    stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            runtimeDefaults: {
              modelId: 'deepseek-reasoner-test',
              modelConfigured: true,
              maxTokens: 2048,
              inputTokenBudgetPerCall: 6000,
              configVersionNo: 9,
              configSnapshot: { topK: 5 },
              inputPricePerMillionTokens: 2,
              outputPricePerMillionTokens: 8,
              priceDate: '2026-12-25',
              currency: 'CNY',
              pricesConfigured: true,
            },
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    for (const g of ['D', 'E']) {
      await modal.get(`input[type="checkbox"][value="${g}"]`).setValue(true)
    }
    await flushPromises()

    const expected = previewMaxCost({
      groupsCount: 2,
      inputPricePerMillion: 2,
      outputPricePerMillion: 8,
      inputTokenBudgetPerCall: 6000,
      maxTokens: 2048,
    })
    expect(estimateCallsPreview(['D', 'E'])).toBe(5)
    expect(expected).not.toBeNull()
    expect(modal.text()).toContain(expected!.toFixed(6))
    expect(modal.text()).toContain('deepseek-reasoner-test')
    const previewPanelText = modal.get('.ex-run-preview').text()
    expect(previewPanelText).toContain('5 次') // estimateCalls 为 5
    expect(previewPanelText).toContain('2 次') // maxLlmCalls 为 2
  })

  describe('单列重跑幂等键与 deferred 防重入', () => {
    function rerunItems() {
      return [
        buildItemBody({
          itemId: '702',
          groupCode: 'E',
          groupLabel: 'E 组 · 混合检索加重排',
          status: 'failed',
          outcome: null,
          visibleAnswer: '',
          errorCode: 'RERANK_UNAVAILABLE',
        }),
        buildItemBody({
          itemId: '704',
          groupCode: 'F',
          groupLabel: 'F 组 · 全链路',
          status: 'failed',
          outcome: null,
          visibleAnswer: '',
          errorCode: 'UNAVAILABLE',
        }),
      ]
    }

    function acceptedFor(runId: string, rerunGroup: string) {
      return Response.json(
        buildAcceptedBody({
          runId,
          parentRunId: '710',
          targetGroups: [rerunGroup],
          groups: ['D', 'E', 'F'],
          replayed: false,
        }),
        { status: 202 },
      )
    }

    async function mountParent710(onPost: (call: RecordedCall, postIndex: number) => Promise<Response>) {
      let postIndex = 0
      const { calls } = stubFetch(async (call) => {
        if (listRoute(call)) {
          return Response.json(
            buildListBody({
              items: [buildSummaryBody({ runId: '710', status: 'partial_failed', groups: ['D', 'E', 'F'] })],
              total: 1,
            }),
            { status: 200 },
          )
        }
        if (call.method === 'GET' && call.url.pathname === '/api/v1/admin/experiments/710') {
          return Response.json(
            buildDetailBody({
              runId: '710',
              status: 'partial_failed',
              groups: ['D', 'E', 'F'],
              groupCount: 3,
              items: rerunItems(),
            }),
            { status: 200 },
          )
        }
        if (call.method === 'GET' && /^\/api\/v1\/admin\/experiments\/\d+$/.test(call.url.pathname)) {
          const childId = call.url.pathname.split('/').pop()!
          return Response.json(
            buildDetailBody({ runId: childId, parentRunId: '710', status: 'queued', items: rerunItems() }),
            { status: 200 },
          )
        }
        if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
          postIndex += 1
          return onPost(call, postIndex)
        }
        return Response.json({}, { status: 404 })
      })
      const w = mountView()
      await flushPromises()
      await buttonByText(w, '查看详情').trigger('click')
      await flushPromises()
      const posts = () => calls.filter((c) => c.method === 'POST' && c.url.pathname === '/api/v1/admin/experiments')
      return { w, calls, posts }
    }

    it('FE-R1 单列重跑网络/503 失败重试复用同一 Idempotency-Key，成功后新意图换新 key', async () => {
      const confirmSpy = vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
      vi.spyOn(ElMessage, 'success').mockReturnValue({ close: () => undefined } as never)
      vi.spyOn(ElMessage, 'error').mockReturnValue({ close: () => undefined } as never)
      const { w, posts } = await mountParent710(async (_call, idx) => {
        if (idx === 1) {
          return Response.json(
            { code: 'UNAVAILABLE', message: '重排上游暂不可用', requestId: 'req-r1-503' },
            { status: 503 },
          )
        }
        return idx === 2 ? acceptedFor('555', 'E') : acceptedFor('556', 'E')
      })

      // 第一次点击：503 失败，不发成功 toast，详情仍停留在父批次
      await buttonByText(cardByItemId(w, '702'), '重跑此列').trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(1)
      const key1 = posts()[0]!.headers.get('Idempotency-Key')
      expect(key1).toBeTruthy()
      expect(posts()[0]!.body).toMatchObject({ parentRunId: '710', rerunGroups: ['E'] })

      // 第二次点击：同一次未成功意图重试，复用同一 Idempotency-Key 且 body 完全一致
      await buttonByText(cardByItemId(w, '702'), '重跑此列').trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(2)
      expect(posts()[1]!.headers.get('Idempotency-Key')).toBe(key1)
      expect(posts()[1]!.body).toEqual(posts()[0]!.body)

      // 第一次已成功创建子批次：关闭子批次详情、重新打开父批次后再次主动重跑，必须换新 key
      await w.get('button[aria-label="关闭详情窗口"]').trigger('click')
      await flushPromises()
      await buttonByText(w, '查看详情').trigger('click')
      await flushPromises()
      await buttonByText(cardByItemId(w, '702'), '重跑此列').trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(3)
      const key3 = posts()[2]!.headers.get('Idempotency-Key')
      expect(key3).toBeTruthy()
      expect(key3).not.toBe(key1)
      expect(posts()[2]!.body).toEqual(posts()[0]!.body)
      expect(confirmSpy).toHaveBeenCalledTimes(3)
    })

    it('FE-R2 换不同重跑分组时请求体指纹变化，生成新的 Idempotency-Key', async () => {
      vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
      vi.spyOn(ElMessage, 'error').mockReturnValue({ close: () => undefined } as never)
      const { w, posts } = await mountParent710(async (_call, idx) => {
        return Response.json(
          { code: 'UNAVAILABLE', message: '暂不可用', requestId: `req-r2-${idx}` },
          { status: 503 },
        )
      })

      await buttonByText(cardByItemId(w, '702'), '重跑此列').trigger('click')
      await flushPromises()
      await buttonByText(cardByItemId(w, '704'), '重跑此列').trigger('click')
      await flushPromises()

      expect(posts()).toHaveLength(2)
      const keyE = posts()[0]!.headers.get('Idempotency-Key')
      const keyF = posts()[1]!.headers.get('Idempotency-Key')
      expect(keyE).toBeTruthy()
      expect(keyF).toBeTruthy()
      expect(keyF).not.toBe(keyE)
      expect(posts()[0]!.body?.rerunGroups).toEqual(['E'])
      expect(posts()[1]!.body?.rerunGroups).toEqual(['F'])
    })

    it('FE-R3 deferred 挂起防重入：确认弹窗并发双确认只发一次，请求挂起中再点他列也不重发', async () => {
      let resolveConfirm!: (value: string) => void
      const confirmDeferred = new Promise<string>((resolve) => {
        resolveConfirm = resolve
      })
      const confirmSpy = vi
        .spyOn(ElMessageBox, 'confirm')
        .mockImplementation(() => confirmDeferred as never)
      vi.spyOn(ElMessage, 'success').mockReturnValue({ close: () => undefined } as never)

      let resolvePost!: (value: Response) => void
      const postDeferred = new Promise<Response>((resolve) => {
        resolvePost = resolve
      })
      const { w, posts } = await mountParent710(async () => postDeferred)

      // 确认弹窗尚未返回时连续触发两次
      const rerunBtnE = () => buttonByText(cardByItemId(w, '702'), '重跑此列')
      await rerunBtnE().trigger('click')
      await rerunBtnE().trigger('click')
      expect(posts()).toHaveLength(0)

      // 两个确认同时放行：只允许第一个继续发送 POST
      resolveConfirm('confirm')
      await flushPromises()
      expect(posts()).toHaveLength(1)

      // 第一个 POST 仍挂起（deferred）：点击另一列重跑按钮不得绕过 busyId 发起第二个 POST
      await buttonByText(cardByItemId(w, '704'), '重跑此列').trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(1)

      resolvePost(acceptedFor('555', 'E'))
      await flushPromises()
      expect(posts()).toHaveLength(1)
      expect(confirmSpy).toHaveBeenCalledTimes(2)
    })
  })
})

describe('AdminExperimentsView customArms 自定义方案臂', () => {
  function customArmsFixture() {
    return [
      {
        armKey: 'arm_a',
        label: '方案 A · 禁用重排',
        scheme: { retrieval: 'rrf', rerankEngine: 'disabled', topK: 5, bm25Alpha: null },
        enabled: true,
        unavailableReason: null,
      },
      {
        armKey: 'arm_b',
        label: '方案 B · BM25_RRF',
        scheme: { retrieval: 'rrf', rerankEngine: 'bm25_rrf', topK: 7, bm25Alpha: 0.35 },
        enabled: true,
        unavailableReason: null,
      },
    ]
  }

  function offlineRefsFixture() {
    return [
      {
        armKey: 'E2',
        label: 'E2 原型离线归档',
        source: 'archive',
        online: false,
        metricBasis: 'fixed_pool10',
        note: '仅离线归档参考',
      },
      {
        armKey: 'E4',
        label: 'ColBERT E4 原型离线归档',
        source: 'archive',
        online: false,
        metricBasis: 'fixed_pool10',
        note: '仅离线只读归档',
      },
    ]
  }

  it('FE-C1 custom 模式展示/提交/预算/离线归档列与 armKey 明细', async () => {
    const customArms = customArmsFixture()
    const offlineReferences = offlineRefsFixture()
    const { calls } = stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            items: [
              buildSummaryBody({
                runId: '1300',
                mode: 'custom',
                groups: [],
                groupCount: 2,
                customArms,
                offlineReferences,
              }),
            ],
            total: 1,
          }),
          { status: 200 },
        )
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
        return Response.json(
          buildAcceptedBody({
            runId: '1301',
            mode: 'custom',
            groups: [],
            targetGroups: ['arm_a', 'arm_b'],
            customArms,
            estimatedCalls: 4,
          }),
          { status: 202 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1301') {
        return Response.json(
          buildDetailBody({
            runId: '1301',
            mode: 'custom',
            question: '自定义重排方案臂对照固定题面',
            groups: [],
            groupCount: 2,
            customArms,
            offlineReferences,
            frozenSpec: buildFrozenSpecBody({
              mode: 'custom',
              customSchemaVersion: 'custom-arm-v1',
              customArms,
            }),
            items: [
              buildItemBody({
                itemId: '13011',
                runId: '1301',
                groupCode: 'arm_a',
                armAlias: '方案 A · 禁用重排',
                groupLabel: '方案 A · 禁用重排',
              }),
              buildItemBody({
                itemId: '13012',
                runId: '1301',
                groupCode: 'arm_b',
                armAlias: '方案 B · BM25_RRF',
                groupLabel: '方案 B · BM25_RRF',
              }),
            ],
          }),
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    expect(w.text()).toContain('自定义方案：arm_a · 方案 A · 禁用重排')
    expect(w.text()).toContain('归档/不与在线延迟比较')

    await buttonByText(w, '新建实验批次').trigger('click')
    const modal = w.get('[aria-label="新建实验批次"]')
    await modal.get('input[type="radio"][value="custom"]').setValue(true)
    await flushPromises()
    expect(modal.find('input[type="checkbox"][value="B"]').exists()).toBe(false)
    expect(modal.findAll('.ex-custom-arm-row')).toHaveLength(2)
    const previewStrongs = modal.findAll('.ex-run-preview strong').map((node) => node.text())
    expect(previewStrongs).toContain('4 次')
    expect(previewStrongs).toContain('2 次')

    await modal.get('textarea').setValue('自定义重排方案臂对照固定题面')
    await buttonByText(w, '提交实验批次').trigger('click')
    await flushPromises()

    const posts = calls.filter((call) => call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments')
    expect(posts).toHaveLength(1)
    const post = posts[0]!
    expect(Object.keys(post.body!).sort()).toEqual(['asOf', 'customArms', 'question', 'snapshotId'])
    expect(post.body).not.toHaveProperty('groups')
    expect(post.body!.customArms).toEqual([
      {
        armKey: 'arm_a',
        label: '方案 A · 禁用重排',
        scheme: { retrieval: 'rrf', rerankEngine: 'disabled', topK: 5 },
      },
      {
        armKey: 'arm_b',
        label: '方案 B · BM25_RRF',
        scheme: { retrieval: 'rrf', rerankEngine: 'bm25_rrf', topK: 5, bm25Alpha: 0.3 },
      },
    ])
    expect(post.headers.get('idempotency-key')).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    )

    const detailModal = w.get('[aria-label="实验批次详情"]')
    expect(detailModal.text()).toContain('custom · 自定义方案臂')
    expect(detailModal.text()).toContain('arm_a · 方案 A · 禁用重排')
    expect(detailModal.text()).toContain('rerankEngine=bm25_rrf')
    expect(detailModal.text()).toContain('bm25Alpha=0.35')
    expect(detailModal.text()).toContain('归档/不与在线延迟比较')
    expect(cardByItemId(w, '13011').text()).toContain('arm_a')
    expect(cardByItemId(w, '13012').text()).toContain('arm_b')
  })

  it('FE-C2 custom 单列重跑提交完整 customArms 与 rerunGroups:[armKey] 且不传 groups', async () => {
    const customArms = customArmsFixture()
    const offlineReferences = offlineRefsFixture()
    vi.spyOn(ElMessageBox, 'confirm').mockResolvedValue('confirm' as never)
    vi.spyOn(ElMessage, 'success').mockReturnValue({ close: () => undefined } as never)
    const parentDetail = buildDetailBody({
      runId: '1400',
      mode: 'custom',
      status: 'partial_failed',
      groups: [],
      groupCount: 2,
      customArms,
      offlineReferences,
      frozenSpec: buildFrozenSpecBody({
        mode: 'custom',
        customSchemaVersion: 'custom-arm-v1',
        customArms,
      }),
      items: [
        buildItemBody({
          itemId: '14001',
          runId: '1400',
          groupCode: 'arm_a',
          armAlias: '方案 A · 禁用重排',
          groupLabel: '方案 A · 禁用重排',
          status: 'succeeded',
        }),
        buildItemBody({
          itemId: '14002',
          runId: '1400',
          groupCode: 'arm_b',
          armAlias: '方案 B · BM25_RRF',
          groupLabel: '方案 B · BM25_RRF',
          status: 'failed',
          outcome: null,
          visibleAnswer: '',
          errorCode: 'RERANK_UNAVAILABLE',
        }),
      ],
    })
    const { calls } = stubFetch(async (call) => {
      if (listRoute(call)) {
        return Response.json(
          buildListBody({
            items: [
              buildSummaryBody({
                runId: '1400',
                mode: 'custom',
                status: 'partial_failed',
                groups: [],
                groupCount: 2,
                customArms,
                offlineReferences,
              }),
            ],
            total: 1,
          }),
          { status: 200 },
        )
      }
      if (call.method === 'GET' && call.url.pathname === '/api/v1/admin/experiments/1400') {
        return Response.json(parentDetail, { status: 200 })
      }
      if (call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments') {
        return Response.json(
          buildAcceptedBody({
            runId: '1401',
            mode: 'custom',
            parentRunId: '1400',
            groups: [],
            targetGroups: ['arm_b'],
            customArms,
            estimatedCalls: 2,
          }),
          { status: 202 },
        )
      }
      if (call.url.pathname === '/api/v1/admin/experiments/1401') {
        return Response.json(
          {
            ...parentDetail,
            runId: '1401',
            parentRunId: '1400',
            status: 'queued',
            items: [parentDetail.items[1]!],
          },
          { status: 200 },
        )
      }
      return Response.json({}, { status: 404 })
    })
    const w = mountView()
    await flushPromises()
    await buttonByText(w, '查看详情').trigger('click')
    await flushPromises()

    expect(cardByItemId(w, '14001').text()).not.toContain('重跑此列')
    expect(cardByItemId(w, '14002').text()).toContain('重跑此列')
    await buttonByText(cardByItemId(w, '14002'), '重跑此列').trigger('click')
    await flushPromises()

    const posts = calls.filter((call) => call.method === 'POST' && call.url.pathname === '/api/v1/admin/experiments')
    expect(posts).toHaveLength(1)
    const post = posts[0]!
    expect(Object.keys(post.body!).sort()).toEqual([
      'asOf',
      'customArms',
      'parentRunId',
      'question',
      'rerunGroups',
      'snapshotId',
    ])
    expect(post.body).not.toHaveProperty('groups')
    expect(post.body!.rerunGroups).toEqual(['arm_b'])
    expect(post.body!.customArms).toEqual([
      {
        armKey: 'arm_a',
        label: '方案 A · 禁用重排',
        scheme: { retrieval: 'rrf', rerankEngine: 'disabled', topK: 5 },
      },
      {
        armKey: 'arm_b',
        label: '方案 B · BM25_RRF',
        scheme: { retrieval: 'rrf', rerankEngine: 'bm25_rrf', topK: 7, bm25Alpha: 0.35 },
      },
    ])
    expect(post.headers.get('idempotency-key')).toBeTruthy()
  })
})
