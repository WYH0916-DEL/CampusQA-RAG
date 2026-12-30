import { flushPromises, mount } from '@vue/test-utils'
import { ElMessageBox } from 'element-plus'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { useRecentSessionsStore } from '@/stores/recentSessions'
import { useAuthStore } from '@/stores/auth'
import { useListContext } from '@/stores/listContext'
import { previewSessions, resetPreviewSessions } from '@/stores/previewChat'
import HistoryView from '@/views/user/HistoryView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('element-plus', () => ({
  ElMessage: Object.assign(vi.fn(), { success: vi.fn() }),
  ElMessageBox: { prompt: vi.fn(), confirm: vi.fn() },
}))

const summary = {
  id: '17',
  title: '历史会话甲',
  isPinned: false,
  revision: 4,
  createdAt: '2026-12-23T10:00:00+08:00',
  updatedAt: '2026-12-24T10:00:00+08:00',
}

function mountHistory(preview = false) {
  const pinia = createPinia()
  useAuthStore(pinia).preview = preview
  return mount(HistoryView, { global: { plugins: [pinia], stubs: { RouterLink: true } } })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  resetPreviewSessions()
})

test('真实会话摘要可直接显示，正文关键词由服务端搜索并从第一页开始', async () => {
  const requests: Array<Record<string, string>> = []
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const parsed = new URL(url, 'http://localhost')
    expect(parsed.pathname).toBe('/api/v1/chat/sessions')
    const params = Object.fromEntries(parsed.searchParams)
    requests.push(params)
    const items = [params.page === '2' ? { ...summary, id: '18', title: '历史会话乙' } : summary]
    return Response.json({ items, total: params.keyword ? 1 : 21, page: Number(params.page), pageSize: 20 })
  }))
  const wrapper = mountHistory()
  try {
    await flushPromises()
    expect(wrapper.get('.session-row').text()).toContain(summary.title)
    expect(wrapper.find('.session-preview').exists()).toBe(false)
    expect(wrapper.get('.session-row').text()).not.toContain('条消息')
    expect(wrapper.get('.result-count').text()).toBe('21 段会话')

    await wrapper.get('nav[aria-label="会话分页"] button:last-child').trigger('click')
    await flushPromises()
    expect(wrapper.get('.session-row').text()).toContain('历史会话乙')

    await wrapper.get('input[type="search"]').setValue('  只出现在问答正文 & %  ')
    await wrapper.get('form[role="search"]').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.session-row').text()).toContain(summary.title)
    expect(wrapper.get('.result-count').text()).toBe('1 段会话')
    expect(requests).toEqual([
      { page: '1', pageSize: '20' },
      { page: '2', pageSize: '20' },
      { page: '1', pageSize: '20', keyword: '只出现在问答正文 & %' },
    ])
  } finally {
    wrapper.unmount()
  }
})

test('重命名、置顶和删除携带当前修订号，冲突只刷新并由用户重试', async () => {
  let current = { ...summary }
  let deleted = false
  const mutations: unknown[] = []
  vi.mocked(ElMessageBox.prompt).mockResolvedValue({ value: '新标题', action: 'confirm' })
  vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm')
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === 'GET') {
      return Response.json({ items: deleted ? [] : [current], total: deleted ? 0 : 1, page: 1, pageSize: 20 })
    }
    expect(url).toBe('/api/v1/chat/sessions/17')
    const body = typeof options.body === 'string' ? JSON.parse(options.body) : undefined
    const ifMatch = new Headers(options.headers).get('If-Match')
    mutations.push({ method: options.method, ifMatch, body })
    if (ifMatch !== `"${current.revision}"`) {
      return Response.json({ code: 'REVISION_CONFLICT', message: '会话已更新' }, { status: 409 })
    }
    if (options.method === 'DELETE') {
      deleted = true
      return new Response(null, { status: 204 })
    }
    current = { ...current, ...body, revision: current.revision + 1 }
    return Response.json(current)
  }))
  const wrapper = mountHistory()
  const recents = useRecentSessionsStore()
  const refresh = vi.spyOn(recents, 'refreshRecentSessions').mockResolvedValue(undefined)
  try {
    await flushPromises()
    await wrapper.get('[aria-label="重命名会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.session-title').text()).toBe('新标题')

    current = { ...current, title: '其他窗口更新', revision: 6 }
    await wrapper.get('[aria-label="置顶会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.session-title').text()).toBe('其他窗口更新')
    expect(mutations).toHaveLength(2)

    await wrapper.get('[aria-label="置顶会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="取消置顶"]').exists()).toBe(true)
    await wrapper.get('[aria-label="删除会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.session-row').exists()).toBe(false)
    expect(refresh).toHaveBeenCalledTimes(4)
    expect(mutations).toEqual([
      { method: 'PATCH', ifMatch: '"4"', body: { title: '新标题' } },
      { method: 'PATCH', ifMatch: '"5"', body: { isPinned: true } },
      { method: 'PATCH', ifMatch: '"6"', body: { isPinned: true } },
      { method: 'DELETE', ifMatch: '"7"', body: undefined },
    ])
  } finally {
    refresh.mockRestore()
    wrapper.unmount()
  }
})

test('重命名校验与后端一致：去空白后 80 字通过、81 字拒绝', async () => {
  vi.mocked(ElMessageBox.prompt).mockResolvedValue({ value: summary.title, action: 'confirm' })
  vi.stubGlobal('fetch', vi.fn(async () =>
    Response.json({ items: [summary], total: 1, page: 1, pageSize: 20 }),
  ))
  const wrapper = mountHistory()
  try {
    await flushPromises()
    await wrapper.get('[aria-label="重命名会话"]').trigger('click')
    await flushPromises()

    const prompt = vi.mocked(ElMessageBox.prompt).mock.calls[0]
    expect(prompt?.[0]).toContain('1–80 个字符')
    const validate = prompt?.[2].inputValidator
    expect(validate?.(`  ${'题'.repeat(80)}  `)).toBe(true)
    expect(validate?.('题'.repeat(81))).toBe('标题不能超过 80 个字符')
  } finally {
    wrapper.unmount()
  }
})

test('换账号时清空历史和收藏的搜索条件、未提交输入和页码', () => {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: '1', role: 'user', username: 'a', nickname: '甲' }
  const lists = useListContext(pinia)
  Object.assign(lists.history, { page: 2, keyword: '草稿', appliedKeyword: '学籍' })
  Object.assign(lists.favorites, { page: 3, keyword: '贷款', appliedKeyword: '贷款', typeFilter: 'qa' })
  auth.user = { ...auth.user, id: '2' }
  expect(lists.history).toEqual({ page: 1, keyword: '', appliedKeyword: '', scope: 'all' })
  expect(lists.favorites).toEqual({ page: 1, keyword: '', appliedKeyword: '', typeFilter: 'all' })
})

test('开发预览保留本地筛选、消息摘要与会话操作', async () => {
  const fetchApi = vi.fn()
  vi.stubGlobal('fetch', fetchApi)
  vi.mocked(ElMessageBox.prompt).mockResolvedValue({ value: '预览新标题', action: 'confirm' })
  vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm')
  previewSessions.value = previewSessions.value.map((session) =>
    session.id === 'preview-exam' ? { ...session, interrupted: true } : session,
  )
  const wrapper = mountHistory(true)
  try {
    await flushPromises()
    await wrapper.get('[role="tab"]:last-child').trigger('click')
    expect(wrapper.get('.session-row').text()).toContain('含未完成回答')
    await wrapper.get('[role="tab"]:first-child').trigger('click')
    await wrapper.get('input[type="search"]').setValue('突发疾病')
    expect(wrapper.findAll('.session-row')).toHaveLength(1)
    expect(wrapper.get('.session-preview').text()).toContain('突发疾病')
    expect(wrapper.get('.session-row').text()).toContain('条消息')
    await wrapper.get('[aria-label="置顶会话"]').trigger('click')
    expect(wrapper.find('[aria-label="取消置顶"]').exists()).toBe(true)
    await wrapper.get('[aria-label="重命名会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.session-title').text()).toBe('预览新标题')
    await wrapper.get('[aria-label="删除会话"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.session-row').exists()).toBe(false)
    expect(fetchApi).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})
