import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import ChatView from '@/views/user/ChatView.vue'

const navigation = vi.hoisted(() => ({ sessionId: '101', replace: vi.fn() }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { sessionId: navigation.sessionId }, query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: navigation.replace }),
}))

vi.mock('element-plus', () => ({
  ElMessageBox: { confirm: vi.fn(), alert: vi.fn() },
  ElMessage: Object.assign(vi.fn(), {
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    error: vi.fn(),
  }),
}))

// 将 ChatView 显式传入的轮询常量缩到毫秒级，使组件测试用真实定时器也能毫秒级完成多轮轮询。
vi.mock('@/api/chatRecovery', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/chatRecovery')>()
  return {
    ...actual,
    DEFAULT_POLL_INTERVAL_MS: 5,
    DISCONNECT_POLL_MAX_ATTEMPTS: 4,
    DUPLICATE_POLL_INTERVAL_MS: 5,
    DUPLICATE_POLL_MAX_ATTEMPTS: 8,
  }
})

interface StreamHandle {
  push: (frame: string) => void
  close: () => void
  isCancelled: () => boolean
}

function makeSseStream(): { response: Response; handle: StreamHandle } {
  let ctrl: ReadableStreamDefaultController<Uint8Array> | null = null
  let cancelled = false
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      ctrl = controller
    },
  })
  const handle: StreamHandle = {
    push(frame) {
      if (!ctrl) return
      try {
        ctrl.enqueue(encoder.encode(frame))
      } catch {
        // 已关闭/取消后忽略迟到分片
      }
    },
    close() {
      if (!ctrl) return
      try {
        ctrl.close()
      } catch {
        // 忽略重复 close
      }
    },
    isCancelled: () => cancelled,
  }
  // 当 streamSse 的 signal abort 时模拟浏览器终止读取。
  currentFetchSignal?.addEventListener(
    'abort',
    () => {
      cancelled = true
      handle.close()
    },
    { once: true },
  )
  return {
    response: new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    }),
    handle,
  }
}

let currentFetchSignal: AbortSignal | null = null

function sse(name: string, data: Record<string, unknown>): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`
}

function serverMsg(overrides: Record<string, unknown> = {}) {
  return {
    id: '800',
    role: 'assistant',
    content: '服务端已保存正文',
    status: 'cancelled',
    outcome: null,
    errorCode: null,
    citations: [],
    createdAt: '2026-12-24T10:00:00+08:00',
    clientRequestId: 'crid-placeholder',
    ...overrides,
  }
}

interface Harness {
  askBodies: Array<Record<string, unknown>>
  cancelBodies: Array<Record<string, unknown>>
  keyQueries: number
  streams: StreamHandle[]
}

function mountChat(overrides: {
  onAsk?: (body: Record<string, unknown>, signal: AbortSignal | undefined) => Response
  onCancel?: (body: Record<string, unknown>) => Response
  onKeyHistory?: (crid: string) => unknown
  initialItems?: unknown[]
  historyPage?: (page: number) => unknown
  discovery?: { topics?: unknown[]; hot?: unknown[]; recommended?: unknown[] }
  recentSessions?: unknown[]
}) {
  const h: Harness = { askBodies: [], cancelBodies: [], keyQueries: 0, streams: [] }

  const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(
      typeof input === 'string' ? input : input instanceof URL ? input.href : input.url,
      'http://localhost',
    )
    const method = (init?.method ?? 'GET').toUpperCase()

    if (method === 'GET' && url.pathname === '/api/v1/kb/topics') {
      return Response.json({ items: overrides.discovery?.topics ?? [] })
    }
    if (method === 'GET' && url.pathname === '/api/v1/questions/hot') {
      return Response.json({ items: overrides.discovery?.hot ?? [] })
    }
    if (method === 'GET' && url.pathname === '/api/v1/questions/recommended') {
      return Response.json({ items: overrides.discovery?.recommended ?? [] })
    }
    if (method === 'GET' && url.pathname === '/api/v1/chat/sessions') {
      return Response.json({ items: overrides.recentSessions ?? [] })
    }
    if (method === 'POST' && url.pathname === '/api/v1/chat/sessions') {
      return Response.json(
        {
          id: '101',
          title: '蓝桥奖怎么申请',
          isPinned: false,
          revision: 1,
          createdAt: '2026-12-24T10:00:00+08:00',
          updatedAt: '2026-12-24T10:00:00+08:00',
        },
        { status: 201 },
      )
    }
    if (method === 'POST' && url.pathname === '/api/v1/chat/sessions/101/messages') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      h.askBodies.push(body)
      currentFetchSignal = (init?.signal as AbortSignal | undefined) ?? null
      if (overrides.onAsk) return overrides.onAsk(body, currentFetchSignal)
      const { response, handle } = makeSseStream()
      h.streams.push(handle)
      // 把当前 signal 绑到 handle：在 abort 时关闭流
      currentFetchSignal?.addEventListener('abort', () => handle.close(), { once: true })
      return response
    }
    if (method === 'POST' && url.pathname === '/api/v1/chat/sessions/101/cancel') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      h.cancelBodies.push(body)
      if (overrides.onCancel) return overrides.onCancel(body)
      return Response.json({ messageId: '800', status: 'cancelled' })
    }
    if (method === 'GET' && url.pathname === '/api/v1/chat/sessions/101/messages') {
      if (url.searchParams.has('clientRequestId')) {
        h.keyQueries += 1
        const crid = url.searchParams.get('clientRequestId') ?? ''
        const payload = overrides.onKeyHistory ? overrides.onKeyHistory(crid) : { items: [] }
        return Response.json(payload)
      }
      if (overrides.historyPage) return Response.json(overrides.historyPage(Number(url.searchParams.get('page'))))
      return Response.json({
        items: overrides.initialItems ?? [],
        page: 1,
        pageSize: 20,
        total: (overrides.initialItems ?? []).length,
      })
    }
    return Response.json({ items: [] })
  })

  vi.stubGlobal('fetch', fetchMock)
  const pinia = createPinia()
  const authStore = useAuthStore(pinia)
  authStore.preview = false
  authStore.user = { id: '1', username: 'student1', role: 'user', nickname: '学生' }
  const wrapper = mount(ChatView, {
    attachTo: document.body,
    global: { plugins: [pinia], stubs: { RouterLink: RouterLinkStub } },
  })
  return { wrapper, h }
}

async function startQuestion(wrapper: ReturnType<typeof mount>) {
  for (let i = 0; i < 5; i += 1) await flushPromises()
  await wrapper.get('textarea.composer__input').setValue('蓝桥奖怎么申请')
  await wrapper.get('form.composer').trigger('submit')
  await flushPromises()
}

let hadScrollTo = false
let prevScrollTo: unknown

beforeEach(() => {
  hadScrollTo = 'scrollTo' in Element.prototype
  prevScrollTo = (Element.prototype as unknown as Record<string, unknown>).scrollTo
  Object.defineProperty(Element.prototype, 'scrollTo', {
    configurable: true,
    writable: true,
    value: vi.fn(),
  })
  localStorage.clear()
  localStorage.setItem('campusqa.accessToken', 'test-token')
  localStorage.setItem(
    'campusqa.user',
    JSON.stringify({ id: '1', username: 'student1', role: 'user', nickname: '学生' }),
  )
  setActiveToken('test-token')
})

test('新咨询页不自动恢复历史、主题可见且发送不携带主题硬过滤', async () => {
  navigation.sessionId = ''
  const { wrapper, h } = mountChat({
    discovery: { topics: [{ id: '7', name: '教务', icon: 'book', examples: ['如何办理缓考？'] }] },
  })
  await flushPromises()
  await flushPromises()

  expect(wrapper.find('[data-testid="continue-last-consultation"]').exists()).toBe(false)
  const scopeToggle = wrapper.get('button.scope-toggle')
  expect(scopeToggle.text()).toContain('全部主题')
  await scopeToggle.trigger('click')
  expect(wrapper.get('button.topic-card').text()).toContain('全部主题')
  expect(wrapper.findAll('button.topic-card')).toHaveLength(2)

  await wrapper.findAll('button.topic-card')[1]?.trigger('click')
  expect(wrapper.get('[data-testid="active-topic-filter"]').text()).toContain('提问由问题本身决定')
  await wrapper.get('textarea.composer__input').setValue('如何办理缓考？')
  await wrapper.get('form.composer').trigger('submit')
  await flushPromises()
  expect(h.askBodies[0]).not.toHaveProperty('topicId')
})

afterEach(() => {
  navigation.sessionId = '101'
  navigation.replace.mockClear()
  if (hadScrollTo) {
    Object.defineProperty(Element.prototype, 'scrollTo', {
      configurable: true,
      writable: true,
      value: prevScrollTo,
    })
  } else {
    delete (Element.prototype as unknown as Record<string, unknown>).scrollTo
  }
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  setActiveToken(null)
  localStorage.clear()
})

test('长会话先显示最新回答，再向前加载并保持顺序', async () => {
  const { wrapper } = mountChat({ historyPage: page => ({
    items: [serverMsg({ id: String(page), status: 'done', content: `第${page}页内容` })],
    page, pageSize: 20, total: 42,
  }) })
  try {
    await vi.waitFor(() => expect(wrapper.text()).toContain('第3页内容'))
    for (const page of [2, 1]) {
      await wrapper.findAll('button').find(b => b.text() === '查看更早的消息')!.trigger('click')
      await vi.waitFor(() => expect(wrapper.text()).toContain(`第${page}页内容`))
    }
    expect(wrapper.findAll('.answer-content').map(el => el.text())).toEqual(['第1页内容', '第2页内容', '第3页内容'])
    expect(wrapper.text()).not.toContain('查看更早的消息')
  } finally {
    wrapper.unmount()
  }
})

describe('ChatView 取消与断流恢复联调', () => {
  test('点击停止按钮调用 API-011 并用权威历史收敛气泡（citations 清空、id 收敛）', async () => {
    let capturedCrid = ''
    const { wrapper, h } = mountChat({
      onAsk: (body) => {
        capturedCrid = String(body.clientRequestId)
        const { response, handle } = makeSseStream()
        currentFetchSignal?.addEventListener('abort', () => handle.close(), { once: true })
        setTimeout(() => {
          handle.push(sse('stage', { stage: 'generate', ts: 1 }))
          handle.push(sse('token', { delta: '先展示半句' }))
        }, 5)
        return response
      },
      onKeyHistory: (crid) => ({
        items: [
          serverMsg({ id: '799', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
          serverMsg({
            id: '800',
            status: 'cancelled',
            content: '服务端已保存的验证片段',
            outcome: null,
            errorCode: null,
            citations: [],
          }),
        ].map((it) => ({ ...it, clientRequestId: crid || capturedCrid })),
      }),
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((r) => setTimeout(r, 20))
      await flushPromises()

      const stopBtn = wrapper.get('button.composer__send.btn-soft')
      await stopBtn.trigger('click')
      await flushPromises()
      await new Promise((r) => setTimeout(r, 30))
      await flushPromises()

      expect(h.cancelBodies).toHaveLength(1)
      expect(h.cancelBodies[0]?.clientRequestId).toBe(capturedCrid)
      expect(h.askBodies).toHaveLength(1) // 绝不重发 POST

      const text = wrapper.text()
      expect(text).toContain('已停止生成')
      expect(text).toContain('服务端已保存的验证片段')
      expect(wrapper.get('.assistant-body details').attributes('open')).toBeUndefined()
      expect(wrapper.get('.answer-error-note').text()).toContain('重新回答')
      expect(text).not.toContain('服务端未确认受理')
      // 取消后显示复制等 done 操作按钮消失（cancelled 不允许投票/复制成功框）
      expect(wrapper.find('.message-actions').exists()).toBe(false)
      await wrapper.get('.answer-error-note button').trigger('click')
      await flushPromises()
      expect(h.askBodies).toHaveLength(2)
      expect(h.askBodies[1]?.content).toBe('蓝桥奖怎么申请')
      expect(h.askBodies[1]?.clientRequestId).not.toBe(h.askBodies[0]?.clientRequestId)
      await new Promise((resolve) => setTimeout(resolve, 10))
    } finally {
      wrapper.unmount()
    }
  })

  test('取消与完成 done 竞争：/cancel 返回 done 时气泡收敛为完整 done 而非误标已停止', async () => {
    const { wrapper } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        currentFetchSignal?.addEventListener('abort', () => handle.close(), { once: true })
        setTimeout(() => handle.push(sse('token', { delta: '部分前缀' })), 5)
        return response
      },
      onCancel: () => Response.json({ messageId: '881', status: 'done' }),
      onKeyHistory: (crid) => ({
        items: [
          serverMsg({ id: '798', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
          serverMsg({
            id: '881',
            status: 'done',
            content: '服务端已完整生成的答案[1]',
            outcome: 'answered',
            citations: [
              {
                rank: 1,
                citationId: 'c-1',
                documentId: '7',
                chunkId: '9',
                versionNo: 1,
                docTitle: '办法',
              },
            ],
          }),
        ].map((it) => ({ ...it, clientRequestId: crid })),
      }),
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((r) => setTimeout(r, 20))
      await flushPromises()
      await wrapper.get('button.composer__send.btn-soft').trigger('click')
      await new Promise((r) => setTimeout(r, 30))
      await flushPromises()

      expect(wrapper.text()).toContain('服务端已完整生成的答案[1]')
      expect(wrapper.text()).toContain('查看 1 条依据')
      const marker = wrapper.get('button[data-cite-rank="1"]')
      for (const rank of ['1x', '2', '0', '01']) {
        marker.element.setAttribute('data-cite-rank', rank)
        await marker.trigger('click')
        expect(wrapper.get('.chat-aside').classes()).not.toContain('is-open')
      }
      marker.element.setAttribute('data-cite-rank', '1')
      await marker.trigger('click')
      await flushPromises()
      expect(document.activeElement).toBe(wrapper.get('.aside-citation.is-highlighted').element)
      await wrapper.get('.aside-drawer-head button').trigger('click')
      expect(document.activeElement).toBe(marker.element)
      expect(wrapper.find('.message-actions').exists()).toBe(true) // status=done 操作区可见
      expect(wrapper.findAll('.chip').some((c) => c.text() === '已停止生成')).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  test('SSE 提前 EOF 无终态时轮询至服务端 cancelled，不自动重发也不误报 STREAM_INTERRUPTED', async () => {
    let pollCount = 0
    const { wrapper, h } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        setTimeout(() => {
          handle.push(sse('token', { delta: '已落库前半句' }))
          handle.close() // 模拟代理提前断流 EOF，无 done/error
        }, 5)
        return response
      },
      onKeyHistory: (crid) => {
        pollCount += 1
        const settled = pollCount >= 2
        return {
          items: [
            serverMsg({ id: '700', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
            serverMsg({
              id: '701',
              status: settled ? 'cancelled' : 'streaming',
              interrupted: settled,
              content: '已落库前半句',
              outcome: null,
              errorCode: null,
              citations: [],
            }),
          ].map((it) => ({ ...it, clientRequestId: crid })),
        }
      },
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((r) => setTimeout(r, 80))
      await flushPromises()

      expect(h.askBodies).toHaveLength(1)
      expect(pollCount).toBeGreaterThanOrEqual(2)
      expect(wrapper.text()).toContain('连接中断')
      expect(wrapper.text()).not.toContain('已停止生成')
      expect(wrapper.text()).not.toContain('STREAM_INTERRUPTED')
      expect(wrapper.text()).toContain('已落库前半句')
    } finally {
      wrapper.unmount()
    }
  })

  test.each([false, true])('SSE 提前 EOF 后按已提交的回答恢复截断标记 %s', async (truncated) => {
    const { wrapper, h } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        setTimeout(() => handle.close(), 5)
        return response
      },
      onKeyHistory: (crid) => ({
        items: [
          serverMsg({ id: '600', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
          serverMsg({ id: '601', status: 'done', content: '落库答案[1]', outcome: 'answered', truncated }),
        ].map((it) => ({ ...it, clientRequestId: crid })),
      }),
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((r) => setTimeout(r, 50))
      await flushPromises()

      expect(h.askBodies).toHaveLength(1)
      expect(wrapper.text()).toContain('落库答案[1]')
      expect(wrapper.find('[data-test="answer-truncated-note"]').exists()).toBe(truncated)
      expect(wrapper.find('.message-actions').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('STREAM_INTERRUPTED')
    } finally {
      wrapper.unmount()
    }
  })

  test('轮询超预算仍 streaming 时不伪造 done，提供手动刷新按钮并在服务端终态后收敛', async () => {
    let manualRefreshDone = false
    const { wrapper, h } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        setTimeout(() => handle.close(), 5)
        return response
      },
      onKeyHistory: (crid) => ({
        items: [
          serverMsg({ id: '500', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
          serverMsg({
            id: '501',
            status: manualRefreshDone ? 'done' : 'streaming',
            content: manualRefreshDone ? '后台最终完成答案' : '仍在后台收尾',
            outcome: manualRefreshDone ? 'answered' : null,
          }),
        ].map((it) => ({ ...it, clientRequestId: crid })),
      }),
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      // DISCONNECT_POLL_MAX_ATTEMPTS=4 × 5ms + 请求耗时，约 100ms 内耗尽预算
      await new Promise((r) => setTimeout(r, 200))
      await flushPromises()

      expect(wrapper.text()).toContain('立即刷新状态')
      expect(wrapper.text()).not.toContain('后台最终完成答案')
      expect(h.askBodies).toHaveLength(1)

      manualRefreshDone = true
      const refreshBtn = wrapper
        .findAll('button.text-button')
        .find((b) => b.text() === '立即刷新状态')
      expect(refreshBtn).toBeDefined()
      await refreshBtn!.trigger('click')
      await new Promise((r) => setTimeout(r, 50))
      await flushPromises()

      expect(wrapper.text()).toContain('后台最终完成答案')
      expect(wrapper.text()).not.toContain('立即刷新状态')
      expect(h.askBodies).toHaveLength(1)
    } finally {
      wrapper.unmount()
    }
  })

  test('收到 409 DUPLICATE_REQUEST 时按原 clientRequestId 收敛原轮结果且不重发 POST', async () => {
    const { wrapper, h } = mountChat({
      onAsk: () =>
        Response.json(
          {
            code: 'DUPLICATE_REQUEST',
            message: '该提问已受理',
            requestId: 'r-dup',
            details: { messageId: '910', status: 'done' },
          },
          { status: 409 },
        ),
      onKeyHistory: (crid) => ({
        items: [
          serverMsg({ id: '909', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
          serverMsg({
            id: '910',
            status: 'done',
            content: '原轮已生成的完整答案',
            outcome: 'answered',
          }),
        ].map((it) => ({ ...it, clientRequestId: crid })),
      }),
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((r) => setTimeout(r, 50))
      await flushPromises()

      expect(h.askBodies).toHaveLength(1)
      expect(wrapper.text()).toContain('原轮已生成的完整答案')
      expect(wrapper.text()).not.toContain('发送提问')
      expect(wrapper.find('.message-actions').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  test('点击助手头像打开过程与证据抽屉，Escape 可关闭', async () => {
    const { wrapper } = mountChat({
      initialItems: [
        serverMsg({ id: '900', role: 'user', status: 'done', content: '蓝桥奖怎么申请' }),
        serverMsg({ id: '901', status: 'done', content: '回答内容', outcome: 'answered' }),
      ],
    })
    try {
      for (let index = 0; index < 5; index += 1) await flushPromises()
      expect(wrapper.find('.chat-aside.is-open').exists()).toBe(false)

      const more = wrapper.get('button[aria-haspopup="menu"]')
      expect(wrapper.find('[role="menu"]').exists()).toBe(false)
      await more.trigger('click')
      expect(wrapper.findAll('[role="menuitem"]')).toHaveLength(2)
      await more.trigger('click')
      expect(wrapper.find('[role="menu"]').exists()).toBe(false)
      await wrapper.get('button.assistant-mark').trigger('click')
      expect(wrapper.find('.chat-aside.is-open').exists()).toBe(true)
      expect(wrapper.find('.message-row.is-focused').exists()).toBe(true)

      globalThis.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await flushPromises()
      expect(wrapper.find('.chat-aside.is-open').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })
})

test('问答消息渲染为用户右气泡与带头像的 AI 左侧正文结构', async () => {
  const { wrapper } = mountChat({
    initialItems: [
      serverMsg({ id: '900', role: 'user', status: 'done', content: '怎么申请退学？' }),
      serverMsg({ id: '901', status: 'done', content: '回答内容', outcome: 'answered' }),
    ],
  })
  try {
    for (let index = 0; index < 5; index += 1) await flushPromises()
    const userRow = wrapper.get('.message-row--user')
    expect(userRow.get('.user-bubble').text()).toContain('怎么申请退学？')
    expect(userRow.get('.user-bubble .user-time').exists()).toBe(true)
    const assistantRow = wrapper.get('.message-row--assistant')
    expect(assistantRow.get('.assistant-mark').exists()).toBe(true)
    expect(assistantRow.get('.assistant-body').text()).toContain('回答内容')
  } finally {
    wrapper.unmount()
  }
})

test('首问发生非主动 AbortError 时查询已保存回答，不取消或重发', async () => {
  navigation.sessionId = ''
  const { wrapper, h } = mountChat({
    onAsk: () => { throw new DOMException('stream interrupted', 'AbortError') },
    onKeyHistory: (clientRequestId) => ({ title: '日常交流', items: [
      serverMsg({ id: '600', role: 'user', status: 'done', content: '你好', clientRequestId }),
      serverMsg({ id: '601', status: 'done', content: '你好！我是校园助手', outcome: 'clarify', clientRequestId }),
    ] }),
  })
  try {
    await startQuestion(wrapper)
    await vi.waitFor(() => expect(wrapper.text()).toContain('你好！我是校园助手'))
    expect(wrapper.get('.conversation-head h1').text()).toBe('日常交流')
    expect(wrapper.text()).not.toContain('已停止生成')
    expect(h.askBodies).toHaveLength(1)
    expect(h.cancelBodies).toHaveLength(0)
  } finally {
    wrapper.unmount()
  }
})

test.each([null, 3])('引用阅读链接保留版本，页码为 %s 时不猜测定位', async (page) => {
  const { wrapper } = mountChat({
    initialItems: [
      serverMsg({
        status: 'done',
        outcome: 'answered',
        content: '请参见办事指南[1]',
        citations: [
          { rank: 1, citationId: '91', documentId: '7', chunkId: '9', versionNo: 2, docTitle: '指南', page },
        ],
      }),
    ],
  })
  try {
    await flushPromises()
    await wrapper.get('.citation-card').trigger('click')
    const link = wrapper.findAllComponents(RouterLinkStub).find((item) => item.text().includes('打开文档阅读'))
    expect(link?.props('to')).toEqual({
      path: '/kb/7',
      query: { versionNo: 2, chunk: '9', citationId: '91', session: '101', ...(page ? { page } : {}) },
    })
  } finally {
    wrapper.unmount()
  }
})

test('从历史澄清选项继续提问，关联原回答并保留未发送草稿', async () => {
  const { wrapper, h } = mountChat({ initialItems: [{
    ...serverMsg({ id: '888', status: 'done', outcome: 'clarify', content: '你的身份是？' }),
    choices: ['本科生', '研究生'],
  }] })
  try {
    await flushPromises()
    await wrapper.get('.composer__input').setValue('还要问其他问题')
    await wrapper.get('.clarify-options button').trigger('click')
    await flushPromises()
    expect(h.askBodies[0]).toMatchObject({ content: '本科生', clarifiesMessageId: '888' })
    expect((wrapper.get('.composer__input').element as HTMLTextAreaElement).value).toBe('还要问其他问题')
  } finally {
    wrapper.unmount()
  }
})

test('后续轮更新会话标题，闲聊不显示政策操作，阅读历史时不抢滚动位置', async () => {
  const { wrapper, h } = mountChat({})
  try {
    await startQuestion(wrapper)
    const stream = h.streams[0]!
    const el = wrapper.get('.conversation-scroll').element
    Object.defineProperties(el, {
      scrollHeight: { value: 2000 }, clientHeight: { value: 400 }, scrollTop: { value: 100 },
      scrollTo: { value: vi.fn() },
    })
    stream.push(sse('token', { delta: '现在是北京时间 10:32。' }))
    stream.push(sse('done', {
      messageId: '910', outcome: 'clarify', conversational: true, sessionTitle: '日期与时间',
    }))
    stream.close()
    await vi.waitFor(() => expect(wrapper.get('.conversation-head h1').text()).toBe('日期与时间'))
    expect(wrapper.find('.chat-insight-toggle').exists()).toBe(false)
    expect(wrapper.find('.assistant-body .message-actions').exists()).toBe(false)
    expect(el.scrollTo).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

test('首次提问创建成功后将真实 ID 写进路由并开始一次生成', async () => {
  navigation.sessionId = ''
  const { wrapper, h } = mountChat({})
  try {
    await startQuestion(wrapper)
    expect(navigation.replace).toHaveBeenCalledWith({ name: 'chat', params: { sessionId: '101' } })
    expect(h.streams).toHaveLength(1)
  } finally {
    wrapper.unmount()
  }
})

describe('ChatView UI-2 输入草稿与首页分流', () => {
  const discovery = {
    topics: Array.from({ length: 6 }, (_, index) => ({
      id: String(index + 1),
      name: `主题${index + 1}`,
      description: '',
      icon: 'folder',
      examples: [`主题${index + 1}示例问题`],
    })),
    hot: Array.from({ length: 4 }, (_, index) => ({
      id: `hot-${index + 1}`,
      question: `常见问题${index + 1}`,
      topicId: '1',
      kind: 'hot',
    })),
    recommended: Array.from({ length: 3 }, (_, index) => ({
      id: `recommended-${index + 1}`,
      question: `推荐问题${index + 1}`,
      topicId: '1',
      kind: 'recommended',
    })),
  }

  test('空草稿直接填入；已有草稿可插入光标处、替换并撤销', async () => {
    navigation.sessionId = ''
    const { wrapper } = mountChat({ discovery, recentSessions: [] })
    try {
      for (let index = 0; index < 5; index += 1) await flushPromises()
      const textarea = wrapper.get<HTMLTextAreaElement>('textarea.composer__input')

      await wrapper.get('.suggest-row').trigger('click')
      await flushPromises()
      expect(textarea.element.value).toBe('推荐问题1')
      expect(wrapper.find('.composer__quick-choice').exists()).toBe(false)

      textarea.setValue('已有草稿')
      textarea.element.setSelectionRange(2, 2)
      await wrapper.get('.suggest-row').trigger('click')
      await flushPromises()
      expect(wrapper.get('.composer__quick-choice').text()).toContain('插入光标处')

      await wrapper
        .findAll('.composer__choice')
        .find((button) => button.text() === '插入光标处')!
        .trigger('click')
      await flushPromises()
      expect(textarea.element.value).toBe('已有推荐问题1草稿')
      expect(textarea.element.selectionStart).toBe('已有'.length + '推荐问题1'.length)

      textarea.setValue('需要保留的原草稿')
      await wrapper.get('.suggest-row').trigger('click')
      await wrapper
        .findAll('.composer__choice')
        .find((button) => button.text() === '替换全文')!
        .trigger('click')
      await flushPromises()
      expect(textarea.element.value).toBe('推荐问题1')
      expect(wrapper.get('.composer__quick-choice').text()).toContain('已替换草稿')

      await wrapper
        .findAll('.composer__choice')
        .find((button) => button.text() === '撤销')!
        .trigger('click')
      await flushPromises()
      expect(textarea.element.value).toBe('需要保留的原草稿')
      expect(wrapper.find('.composer__quick-choice').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  test('输入框按内容自适应增高，并可切换十行展开编辑', async () => {
    navigation.sessionId = ''
    const { wrapper } = mountChat({ discovery, recentSessions: [] })
    try {
      for (let index = 0; index < 5; index += 1) await flushPromises()
      const textarea = wrapper.get<HTMLTextAreaElement>('textarea.composer__input')
      Object.defineProperty(textarea.element, 'scrollHeight', {
        configurable: true,
        get: () => 180,
      })

      await textarea.setValue(Array.from({ length: 8 }, (_, index) => `第${index + 1}行`).join('\n'))
      await flushPromises()
      const collapsedHeight = Number.parseFloat(textarea.element.style.height)
      expect(collapsedHeight).toBeGreaterThan(0)
      expect(textarea.attributes('rows')).toBe('2')

      const expand = wrapper.get<HTMLButtonElement>('button.composer__expand')
      expect(expand.attributes('aria-expanded')).toBe('false')
      await expand.trigger('click')
      await flushPromises()
      expect(textarea.attributes('rows')).toBe('10')
      expect(wrapper.get('button.composer__expand').attributes('aria-expanded')).toBe('true')
      expect(Number.parseFloat(textarea.element.style.height)).toBeGreaterThan(collapsedHeight)

      await wrapper.get('button.composer__expand').trigger('click')
      await flushPromises()
      expect(textarea.attributes('rows')).toBe('2')
      expect(wrapper.get('button.composer__expand').attributes('aria-expanded')).toBe('false')
    } finally {
      wrapper.unmount()
    }
  })

  test('新咨询首页保持干净，只保留三条问题并收纳主题', async () => {
    navigation.sessionId = ''
    const { wrapper } = mountChat({
      discovery,
      recentSessions: [
        {
          id: 'session-latest',
          title: '最近一次咨询',
          isPinned: false,
          updatedAt: '2026-12-29T10:00:00+08:00',
        },
        {
          id: 'session-older',
          title: '更早咨询',
          isPinned: false,
          updatedAt: '2026-12-28T10:00:00+08:00',
        },
      ],
    })
    try {
      for (let index = 0; index < 6; index += 1) await flushPromises()

      expect(wrapper.find('[data-testid="continue-last-consultation"]').exists()).toBe(false)
      expect(wrapper.findAll('.suggest-row')).toHaveLength(3)
      expect(wrapper.findAll('.suggest-row').map((row) => row.text())).toEqual([
        '推荐问题1',
        '推荐问题2',
        '推荐问题3',
      ])
      expect(wrapper.get('.topic-grid').isVisible()).toBe(false)

      await wrapper.get('button.scope-toggle').trigger('click')
      await flushPromises()
      expect(wrapper.get('button.scope-toggle').attributes('aria-expanded')).toBe('true')
      expect(wrapper.get('.topic-grid').isVisible()).toBe(true)
      expect(wrapper.findAll('.topic-card')).toHaveLength(7)
      expect(wrapper.find('.topic-card').text()).toContain('全部主题')
    } finally {
      wrapper.unmount()
    }
  })

  test('#140 Top 1：done 帧 truncated=true 显示截断提示且可整轮重问', async () => {
    const { wrapper, h } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        currentFetchSignal?.addEventListener('abort', () => handle.close(), { once: true })
        setTimeout(() => {
          handle.push(sse('stage', { stage: 'verify', ts: 1 }))
          handle.push(sse('token', { delta: '蓝桥奖申请绩点不低于 3.0 可申请。[1]' }))
          handle.push(
            sse('done', {
              messageId: '910',
              outcome: 'partial',
              latencyMs: 12,
              tokenCount: 9,
              truncated: true,
              finishReason: 'length',
            }),
          )
          handle.close()
        }, 5)
        return response
      },
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((resolve) => setTimeout(resolve, 20))
      await flushPromises()

      expect(h.askBodies).toHaveLength(1)
      expect(wrapper.text()).toContain('蓝桥奖申请绩点不低于 3.0 可申请。')

      // done 帧的 truncated 必须真正写进响应式消息状态，否则徽标不显示。
      const note = wrapper.get('[data-test="answer-truncated-note"]')
      expect(note.text()).toContain('回答被截断')
      expect(note.get('button').text()).toBe('重新回答')
      // 截断属于“有结论但不完整”，不得落入 error/cancelled 的“本次未完成”分支。
      expect(wrapper.findAll('.answer-error-note')).toHaveLength(0)
      expect(wrapper.text()).not.toContain('本次未完成')

      await note.get('button').trigger('click')
      await flushPromises()
      expect(h.askBodies).toHaveLength(2)
      expect(h.askBodies[1]?.content).toBe('蓝桥奖怎么申请')
      expect(h.askBodies[1]?.clientRequestId).not.toBe(h.askBodies[0]?.clientRequestId)
      await new Promise((resolve) => setTimeout(resolve, 10))
    } finally {
      wrapper.unmount()
    }
  })

  test('#140 Top 1：done 帧无 truncated 时不出截断提示，渲染与改造前一致', async () => {
    const { wrapper, h } = mountChat({
      onAsk: () => {
        const { response, handle } = makeSseStream()
        currentFetchSignal?.addEventListener('abort', () => handle.close(), { once: true })
        setTimeout(() => {
          handle.push(sse('token', { delta: '蓝桥奖申请绩点不低于 3.0 可申请。[1]' }))
          handle.push(
            sse('done', { messageId: '911', outcome: 'answered', latencyMs: 10, tokenCount: 9 }),
          )
          handle.close()
        }, 5)
        return response
      },
    })
    try {
      await flushPromises()
      await startQuestion(wrapper)
      await new Promise((resolve) => setTimeout(resolve, 20))
      await flushPromises()

      expect(h.askBodies).toHaveLength(1)
      expect(wrapper.find('[data-test="answer-truncated-note"]').exists()).toBe(false)
      expect(wrapper.find('.message-actions').exists()).toBe(true)
      expect(wrapper.text()).toContain('蓝桥奖申请绩点不低于 3.0 可申请。')
    } finally {
      wrapper.unmount()
    }
  })
})
