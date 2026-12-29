import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { createPinia } from 'pinia'
import { reactive } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'

import { setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import ChatView from '@/views/user/ChatView.vue'

const mockRoute = reactive({
  params: { sessionId: '55' } as Record<string, unknown>,
  query: {} as Record<string, unknown>,
})

vi.mock('vue-router', () => ({
  useRoute: () => mockRoute,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

vi.mock('element-plus', () => ({
  ElMessage: {
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    error: vi.fn(),
  },
}))

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

interface TestMessage {
  id: string
  role: 'assistant' | 'user'
  content: string
  status: string
  createdAt: string
}

interface CapturedPost {
  url: string
  key: string | null
  body: Record<string, unknown>
}

const defaultMessages: TestMessage[] = [
  { id: '9001', role: 'assistant', content: '答案正文甲', status: 'done', createdAt: '2026-12-24T10:00:00+08:00' },
  { id: '9002', role: 'assistant', content: '生成中的答案乙', status: 'streaming', createdAt: '2026-12-24T10:01:00+08:00' },
  { id: '9003', role: 'user', content: '用户提问丙', status: 'done', createdAt: '2026-12-24T10:02:00+08:00' },
]

function mountChat() {
  setActiveToken('test-jwt-token')
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: '101', username: 'jia_user', nickname: '用户甲', role: 'user' }
  return mount(ChatView, {
    global: { plugins: [pinia], stubs: { RouterLink: true } },
  })
}

function rowOf(wrapper: VueWrapper, contentSnippet: string) {
  const row = wrapper.findAll('.message-row').find((item) => item.text().includes(contentSnippet))
  expect(row, `未找到包含「${contentSnippet}」的消息行`).toBeTruthy()
  return row!
}

function correctionButton(row: ReturnType<typeof rowOf>) {
  // 纠错入口收在「更多」菜单里：先展开菜单，再取菜单项。
  const more = row
    .findAll('button.message-action')
    .find((item) => item.attributes('title') === '更多操作')
  expect(more, '未找到更多操作按钮').toBeTruthy()
  return more!
}

async function openCorrectionFor(wrapper: VueWrapper, contentSnippet: string) {
  const row = rowOf(wrapper, contentSnippet)
  await correctionButton(row).trigger('click')
  await flushPromises()
  const menuItem = row
    .findAll('.action-menu__item')
    .find((item) => item.text().includes('纠错'))
  expect(menuItem, '未找到纠错 / 补充菜单项').toBeTruthy()
  await menuItem!.trigger('click')
  await flushPromises()
  expect(wrapper.find('form.correction-dialog').exists()).toBe(true)
}

function textareaOf(wrapper: VueWrapper) {
  return wrapper.get('form.correction-dialog textarea')
}

function dialogOf(wrapper: VueWrapper) {
  return wrapper.get('form.correction-dialog')
}

function alertOf(wrapper: VueWrapper) {
  return wrapper.get('form.correction-dialog [role="alert"]')
}

function messagesPayload(messages: TestMessage[]) {
  return { title: '测试会话', messages }
}

afterEach(() => {
  setActiveToken(null)
  mockRoute.params.sessionId = '55'
  mockRoute.query = {}
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

test('只在已完成助手消息显示纠错入口，supplement 按 kind 契约提交且不改动原消息', async () => {
  const posts: CapturedPost[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      posts.push({ url, key: new Headers(init?.headers).get('Idempotency-Key'), body: JSON.parse(String(init?.body)) })
      return Response.json({ id: '76', status: 'pending' }, { status: 201 })
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(defaultMessages))
    }
    if (url.includes('/profile/corrections')) {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    expect(correctionButton(rowOf(wrapper, '答案正文甲'))).toBeTruthy()
    expect(rowOf(wrapper, '生成中的答案乙').findAll('button.message-action').length).toBe(0)
    expect(rowOf(wrapper, '用户提问丙').findAll('button.message-action').length).toBe(0)

    await openCorrectionFor(wrapper, '答案正文甲')
    await wrapper.get('input[type="radio"][value="supplement"]').setValue(true)
    await textareaOf(wrapper).setValue('  依据在学院通知第 3 条  ')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()

    expect(posts).toHaveLength(1)
    expect(posts[0]!.url).toBe('/api/v1/messages/9001/correction')
    expect(posts[0]!.body).toEqual({ kind: 'supplement', content: '依据在学院通知第 3 条' })
    expect('type' in posts[0]!.body).toBe(false)
    expect(posts[0]!.key).toMatch(UUID_RE)
    expect(wrapper.find('form.correction-dialog').exists()).toBe(false)
    expect(ElMessage.success).toHaveBeenCalled()
    expect(rowOf(wrapper, '答案正文甲').find('[data-test="correction-receipt-9001"]').text()).toContain(
      '已提交 · 待审核',
    )
    // AC-U07-02：提交待审不改写本地原回答
    expect(rowOf(wrapper, '答案正文甲').text()).toContain('答案正文甲')
    expect(rowOf(wrapper, '答案正文甲').text()).not.toContain('依据在学院通知第 3 条')
  } finally {
    wrapper.unmount()
  }
})

test('已审核纠错按 messageId 显示已回复，未匹配消息不显示假状态', async () => {
  const posts: CapturedPost[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
        posts.push({
          url,
          key: new Headers(init?.headers).get('Idempotency-Key'),
          body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        })
        return Response.json({ id: '79', status: 'pending' }, { status: 201 })
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({
          items: [
            {
              id: '78',
              messageId: '9001',
              status: 'accepted',
              updatedAt: '2026-12-29T10:00:00+08:00',
              reply: '已核实并更新',
            },
          ],
          page: 1,
          pageSize: 100,
          total: 1,
        })
      }
      if (url.includes('/chat/sessions/55/messages')) {
        return Response.json(messagesPayload(defaultMessages))
      }
      return Response.json({ items: [] })
    }),
  )

  const wrapper = mountChat()
  try {
    await flushPromises()
    expect(rowOf(wrapper, '答案正文甲').find('[data-test="correction-receipt-9001"]').text()).toContain('已回复')
    expect(rowOf(wrapper, '生成中的答案乙').find('.message-receipt').exists()).toBe(false)
    expect(rowOf(wrapper, '用户提问丙').find('.message-receipt').exists()).toBe(false)
    expect(useProfileActivityStore().receiptFor('9002')).toBeNull()

    await openCorrectionFor(wrapper, '答案正文甲')
    await wrapper.get('input[type="radio"][value="correction"]').setValue(true)
    await textareaOf(wrapper).setValue('原引用版本已过期')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()

    expect(posts).toHaveLength(1)
    expect(rowOf(wrapper, '答案正文甲').find('[data-test="correction-receipt-9001"]').text()).toContain(
      '已提交 · 待审核',
    )
  } finally {
    wrapper.unmount()
  }
})

test('AC-U07-01 按 Unicode 码点 1～500 校验：emoji 与 1 字可提交、纯空白与 501 字拦截且不截断', async () => {
  const posts: Array<{ body: Record<string, unknown> }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      posts.push({ body: JSON.parse(String(init?.body)) })
      return Response.json({ id: '77', status: 'pending' }, { status: 201 })
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(defaultMessages))
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    await openCorrectionFor(wrapper, '答案正文甲')
    expect(textareaOf(wrapper).attributes('maxlength')).toBeUndefined()

    // 纯空白：不发请求，内联报错
    await textareaOf(wrapper).setValue('   ')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(posts).toHaveLength(0)
    expect(alertOf(wrapper).text()).toContain('1～500 字')

    // 501 码点：不发请求，输入不被截断
    await textareaOf(wrapper).setValue('超'.repeat(501))
    expect(textareaOf(wrapper).attributes('disabled')).toBeUndefined()
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(posts).toHaveLength(0)
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toHaveLength(501)

    // 单个 emoji（1 码点、2 UTF-16 码元）可提交
    await textareaOf(wrapper).setValue('😀')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(posts).toHaveLength(1)
    expect(posts[0]!.body).toEqual({ kind: 'correction', content: '😀' })

    // 11 个 emoji（UTF-16 length=22）原样提交
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('😀'.repeat(11))
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(posts).toHaveLength(2)
    expect(Array.from(String(posts[1]!.body.content))).toHaveLength(11)

    // 500 码点恰好可提交
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('字'.repeat(500))
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(posts).toHaveLength(3)
  } finally {
    wrapper.unmount()
  }
})

test('deferred 挂起期间防重复提交并锁定表单与关闭操作，resolve 后正常收尾', async () => {
  const gate = deferred<Response>()
  let postCount = 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      postCount += 1
      return gate.promise
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(defaultMessages))
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('需要核对来源')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()

    const submitButton = dialogOf(wrapper).findAll('button[type="submit"]')[0]!
    expect(submitButton.text()).toContain('提交中…')
    expect(submitButton.attributes('disabled')).toBeDefined()
    expect(textareaOf(wrapper).attributes('disabled')).toBeDefined()

    await dialogOf(wrapper).trigger('submit')
    await dialogOf(wrapper).trigger('submit')
    const cancelButton = wrapper.findAll('form.correction-dialog button').find((b) => b.text().includes('取消'))!
    await cancelButton.trigger('click')
    const overlay = wrapper.findAll('.overlay').find((item) => item.find('form.correction-dialog').exists())!
    await overlay.trigger('click')
    await flushPromises()
    expect(postCount).toBe(1)
    expect(wrapper.find('form.correction-dialog').exists()).toBe(true)

    gate.resolve(Response.json({ id: '501', status: 'pending' }, { status: 201 }))
    await flushPromises()
    expect(wrapper.find('form.correction-dialog').exists()).toBe(false)
    expect(ElMessage.success).toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

test('幂等键生命周期：未改内容的失败重试沿用同键，修改内容后自动换新键', async () => {
  const keys: string[] = []
  const contents: string[] = []
  let attempt = 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      attempt += 1
      keys.push(new Headers(init?.headers).get('Idempotency-Key') ?? '')
      contents.push(JSON.parse(String(init?.body)).content)
      if (attempt <= 2) {
        return Response.json({ code: 'UNAVAILABLE', message: '存储暂不可用' }, { status: 503 })
      }
      return Response.json({ id: '502', status: 'pending' }, { status: 201 })
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(defaultMessages))
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('原始说明内容')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(wrapper.find('form.correction-dialog').exists()).toBe(true)
    expect(alertOf(wrapper).exists()).toBe(true)
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toBe('原始说明内容')

    // 未改正文重试：幂等键不变
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(keys).toHaveLength(2)
    expect(keys[1]).toBe(keys[0])
    expect(alertOf(wrapper).exists()).toBe(true)

    // 修改正文后重试：自动换键，避免 409 IDEMPOTENCY_CONFLICT
    await textareaOf(wrapper).setValue('修改后的说明')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(keys).toHaveLength(3)
    expect(keys[2]).not.toBe(keys[0])
    expect(keys[2]).toMatch(UUID_RE)
    expect(contents).toEqual(['原始说明内容', '原始说明内容', '修改后的说明'])
    expect(wrapper.find('form.correction-dialog').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('409 MESSAGE_NOT_READY、404 与 422 字段错误内联展示并保留输入，不重复 toast', async () => {
  let currentError = { status: 409, code: 'MESSAGE_NOT_READY', message: '助手回复尚未完成', details: undefined as unknown }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      return Response.json(
        { code: currentError.code, message: currentError.message, details: currentError.details },
        { status: currentError.status },
      )
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(defaultMessages))
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('第一条说明内容')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(alertOf(wrapper).text()).toContain('尚未成功完成')
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toBe('第一条说明内容')

    currentError = { status: 404, code: 'NOT_FOUND', message: '消息不存在', details: undefined }
    await textareaOf(wrapper).setValue('第二条说明内容')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(alertOf(wrapper).text()).toContain('资源不存在')
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toBe('第二条说明内容')

    currentError = {
      status: 422,
      code: 'VALIDATION_ERROR',
      message: '参数校验失败',
      details: [{ field: 'content', message: '内容含非法字符' }],
    }
    await textareaOf(wrapper).setValue('第三条说明内容')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(alertOf(wrapper).text()).toContain('内容含非法字符')
    expect(alertOf(wrapper).text()).toContain('content')
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toBe('第三条说明内容')
    expect(ElMessage.error).not.toHaveBeenCalled()
    expect(wrapper.find('form.correction-dialog').exists()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

test('在途提交时切换会话并打开新消息纠错，旧请求完成不误关新弹窗也不清新草稿', async () => {
  const gate = deferred<Response>()
  const messagesBySession: Record<string, TestMessage[]> = {
    '55': defaultMessages,
    '56': [
      { id: '9101', role: 'assistant', content: '会话乙的回答', status: 'done', createdAt: '2026-12-24T11:00:00+08:00' },
    ],
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if ((init?.method ?? 'GET') === 'POST' && url.includes('/correction')) {
      return gate.promise
    }
    if (url.includes('/chat/sessions/56/messages')) {
      return Response.json(messagesPayload(messagesBySession['56']!))
    }
    if (url.includes('/chat/sessions/55/messages')) {
      return Response.json(messagesPayload(messagesBySession['55']!))
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mountChat()
  try {
    await flushPromises()
    await openCorrectionFor(wrapper, '答案正文甲')
    await textareaOf(wrapper).setValue('甲的纠错内容')
    await dialogOf(wrapper).trigger('submit')
    await flushPromises()
    expect(wrapper.find('form.correction-dialog').exists()).toBe(true)

    mockRoute.params.sessionId = '56'
    await flushPromises()
    expect(wrapper.find('form.correction-dialog').exists()).toBe(false)

    await openCorrectionFor(wrapper, '会话乙的回答')
    await textareaOf(wrapper).setValue('乙的新输入')

    gate.resolve(Response.json({ id: '503', status: 'pending' }, { status: 201 }))
    await flushPromises()

    expect(wrapper.find('form.correction-dialog').exists()).toBe(true)
    expect((textareaOf(wrapper).element as HTMLTextAreaElement).value).toBe('乙的新输入')
  } finally {
    wrapper.unmount()
  }
})
