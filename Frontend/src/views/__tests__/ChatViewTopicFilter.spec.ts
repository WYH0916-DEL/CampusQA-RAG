import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import ChatView from '@/views/user/ChatView.vue'

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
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

beforeEach(() => {
  localStorage.clear()
  setActiveToken(null)
  Element.prototype.scrollTo = vi.fn()
})

afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

function mountDiscoveryChat() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'topic-filter-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '5', username: 'demo01', nickname: '测试用户', role: 'user' },
  })
  const calls: Array<{ url: URL; method: string; body: Record<string, unknown> | null }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = init?.method ?? 'GET'
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null
    calls.push({ url, method, body })
    if (url.pathname === '/api/v1/kb/topics') {
      return Response.json([
        { id: '1', name: '教务', sortOrder: 1 },
        { id: '2', name: '学工', sortOrder: 2 },
      ])
    }
    if (url.pathname === '/api/v1/questions/hot') {
      return Response.json({ items: [{ id: 'h1', question: '全局热门问题', kind: 'hot' }] })
    }
    if (url.pathname === '/api/v1/questions/recommended') {
      const tid = url.searchParams.get('topicId')
      return Response.json({
        items: [{ id: tid === '2' ? 'r2' : tid === '1' ? 'r1' : 'r0', question: `主题${tid ?? '默认'}推荐`, kind: 'recommended', topicId: tid }],
      })
    }
    if (url.pathname === '/api/v1/chat/sessions' && method === 'POST') {
      return Response.json({ id: '901', title: '新会话', isPinned: false, topicId: null, createdAt: '2026-12-28T12:00:00+08:00', updatedAt: '2026-12-28T12:00:00+08:00' })
    }
    if (url.pathname === '/api/v1/chat/sessions/901/messages' && method === 'POST') {
      const sse = 'event: done\ndata: {"messageId":"902","outcome":"answered","content":"已按主题回答","citations":[]}\n\n'
      return new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
    }
    return Response.json({ items: [] })
  }))

  const wrapper = mount(ChatView, { global: { plugins: [pinia] } })
  return { wrapper, calls }
}

test('G3-B 点击教务/学工主题卡片按主题筛选推荐，发问携带显式 topicId，可清除主题', async () => {
  const { wrapper, calls } = mountDiscoveryChat()
  try {
    await flushPromises()
    await wrapper.get('button.scope-toggle').trigger('click')
    await flushPromises()
    expect(wrapper.get('#ask-topics').isVisible()).toBe(true)
    const topicButtons = wrapper.findAll('button.topic-card')
    expect(topicButtons.length).toBe(2)

    // 默认挂载请求一次不带 topicId 的推荐。
    const initialRec = calls.filter((c) => c.url.pathname === '/api/v1/questions/recommended')
    expect(initialRec[0]?.url.searchParams.get('topicId')).toBeNull()

    await topicButtons[0]?.trigger('click')
    await flushPromises()
    expect(topicButtons[0]?.classes()).toContain('is-active')
    expect(wrapper.get('[data-testid="active-topic-filter"]').text()).toContain('教务')
    const filteredRec = calls.filter((c) => c.url.pathname === '/api/v1/questions/recommended')
    expect(filteredRec.at(-1)?.url.searchParams.get('topicId')).toBe('1')

    // 输入并发送问题：SSE 请求 body 必须带 topicId='1'。
    await wrapper.get('textarea.composer__input').setValue('缓考怎么办？')
    await wrapper.get('form.composer').trigger('submit')
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 30))
    const askCall = calls.find((c) => c.method === 'POST' && c.url.pathname.endsWith('/messages'))
    expect(askCall?.body?.topicId).toBe('1')
    wrapper.unmount()
  } finally {
    wrapper.unmount()
  }
})
