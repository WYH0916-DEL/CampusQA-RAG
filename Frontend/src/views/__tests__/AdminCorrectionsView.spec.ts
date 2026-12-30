import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminCorrectionsView from '@/views/admin/AdminCorrectionsView.vue'

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

function adminPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'corrections-test-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '9', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  return pinia
}

function correctionItem(overrides: Record<string, unknown> = {}) {
  return {
    id: '76',
    messageId: '301',
    userId: '202',
    kind: 'correction',
    content: '奖学金申请条件写错了',
    status: 'pending',
    handledBy: null,
    handledAt: null,
    reply: null,
    createdAt: '2026-12-25T08:00:00+08:00',
    updatedAt: '2026-12-25T08:00:00+08:00',
    revision: 3,
    ...overrides,
  }
}

function sampleItems() {
  return [
    correctionItem(),
    correctionItem({
      id: '77',
      messageId: '302',
      userId: '203',
      kind: 'supplement',
      status: 'accepted',
      reply: '已收到补充材料',
      content: '补充当年红头文件编号',
      revision: 2,
    }),
    correctionItem({
      id: '78',
      messageId: '303',
      userId: '305',
      content: '宿舍报修电话已经变更',
      revision: 1,
    }),
  ]
}

function mountView() {
  return mount(AdminCorrectionsView, {
    global: { plugins: [adminPinia()] },
  })
}

function findButton(wrapper: ReturnType<typeof mountView>, label: string, scope = '') {
  const scopeRoot = scope ? wrapper.get(scope) : wrapper
  const buttons = scopeRoot.findAll('button')
  const target = buttons.find((btn) => btn.text().includes(label))
  if (!target) throw new Error(`未找到按钮：${label}`)
  return target
}

describe('AdminCorrectionsView 真实契约对齐', () => {
  it('可查看第 100 条以后的反馈，切换状态回到第一页', async () => {
    const pages: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const page = new URL(String(input), 'http://localhost').searchParams.get('page')!
      pages.push(page)
      return Response.json({ items: sampleItems(), total: 101 })
    }))
    const wrapper = mountView()
    try {
      await flushPromises()
      await wrapper.findAll('button').find(b => b.text() === '下一页')!.trigger('click')
      await flushPromises()
      await wrapper.get('select[aria-label="处理状态"]').setValue('pending')
      await flushPromises()
      expect(pages).toEqual(['1', '2', '1'])
    } finally {
      wrapper.unmount()
    }
  })

  it('按后端真实 DTO（kind/userId/revision）映射，查询参数不带 keyword', async () => {
    const items = sampleItems()
    const seenUrls: URL[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost')
      seenUrls.push(url)
      return Response.json({ items, page: 1, pageSize: 100, total: items.length })
    })
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mountView()
    await flushPromises()

    expect(seenUrls).toHaveLength(1)
    expect(seenUrls[0]!.pathname).toBe('/api/v1/admin/corrections')
    expect(seenUrls[0]!.searchParams.get('page')).toBe('1')
    expect(seenUrls[0]!.searchParams.get('pageSize')).toBe('100')
    expect(seenUrls[0]!.searchParams.has('keyword')).toBe(false)

    const cards = wrapper.findAll('.correction-card')
    expect(cards).toHaveLength(3)
    expect(cards[0]!.text()).toContain('纠错')
    expect(cards[0]!.text()).toContain('用户 #202')
    expect(cards[1]!.text()).toContain('补充依据')
    expect(cards[2]!.text()).not.toContain('其他')
    expect(wrapper.text()).not.toContain('匿名用户')
  })

  it('关键字在本地过滤（内容、用户 ID、消息 ID），不重新请求也不发 keyword 参数', async () => {
    const items = sampleItems()
    const seenUrls: URL[] = []
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      seenUrls.push(new URL(String(input), 'http://localhost'))
      return Response.json({ items, page: 1, pageSize: 100, total: items.length })
    }))

    const wrapper = mountView()
    await flushPromises()
    const initialCalls = seenUrls.length

    await wrapper.get('input[aria-label="搜索纠错反馈"]').setValue('宿舍')
    await wrapper.get('form.ap-search').trigger('submit.prevent')
    expect(wrapper.findAll('.correction-card')).toHaveLength(1)
    expect(wrapper.text()).toContain('宿舍报修电话已经变更')
    expect(seenUrls).toHaveLength(initialCalls)

    await wrapper.get('input[aria-label="搜索纠错反馈"]').setValue('303')
    await wrapper.get('form.ap-search').trigger('submit.prevent')
    expect(wrapper.findAll('.correction-card')).toHaveLength(1)
    expect(wrapper.findAll('.correction-card')[0]!.text()).toContain('78')

    await wrapper.get('input[aria-label="搜索纠错反馈"]').setValue('#202')
    await wrapper.get('form.ap-search').trigger('submit.prevent')
    expect(wrapper.findAll('.correction-card')).toHaveLength(1)
    expect(wrapper.findAll('.correction-card')[0]!.text()).toContain('用户 #202')

    await findButton(wrapper, '重置').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.correction-card')).toHaveLength(3)
    expect(seenUrls.at(-1)!.searchParams.has('keyword')).toBe(false)

    await wrapper.get('select[aria-label="处理状态"]').setValue('pending')
    await flushPromises()
    expect(seenUrls.at(-1)!.searchParams.get('status')).toBe('pending')
    expect(seenUrls.at(-1)!.searchParams.has('keyword')).toBe(false)
  })

  it('裁决带 If-Match，deferred 挂起防重复提交并丢弃旧延迟响应', async () => {
    let rows = sampleItems()
    let getSeq = 0
    let resolveStaleGet!: (response: Response) => void
    let resolvePatch!: (response: Response) => void
    const patchCalls: Array<{ url: string; ifMatch: string | null; body: unknown }> = []

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      const method = init?.method ?? 'GET'
      if (method === 'GET') {
        getSeq += 1
        if (getSeq === 2) {
          return new Promise<Response>((resolve) => {
            resolveStaleGet = resolve
          })
        }
        return Response.json({ items: rows, page: 1, pageSize: 100, total: rows.length })
      }
      if (method === 'PATCH') {
        patchCalls.push({
          url: url.pathname,
          ifMatch: new Headers(init?.headers).get('If-Match'),
          body: JSON.parse(String(init?.body ?? '{}')),
        })
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve
        })
      }
      throw new Error(`unexpected request ${method} ${url.pathname}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mountView()
    await flushPromises()

    await findButton(wrapper, '处理反馈', '.correction-card').trigger('click')
    await wrapper.get('textarea').setValue('  已核实并记录  ')
    await findButton(wrapper, '提交处理结果', '.ap-modal').trigger('click')
    await flushPromises()

    expect(patchCalls).toHaveLength(1)
    expect(patchCalls[0]!.ifMatch).toBe('3')
    expect(patchCalls[0]!.body).toEqual({ status: 'accepted', reply: '已核实并记录' })

    const submitBtn = findButton(wrapper, '提交中', '.ap-modal')
    expect(submitBtn.attributes('disabled')).toBeDefined()
    await submitBtn.trigger('click')
    expect(patchCalls).toHaveLength(1)

    // PATCH 挂起期间手动点“刷新”触发一次慢 GET（getSeq=2），随后 PATCH 成功又会触发新 GET（getSeq=3）
    await findButton(wrapper, '刷新').trigger('click')
    await flushPromises()

    rows = [
      correctionItem({ status: 'accepted', revision: 4, reply: '已核实并记录', handledBy: '9' }),
      ...rows.slice(1),
    ]
    resolvePatch(Response.json(rows[0]))
    await flushPromises()

    // 旧的慢 GET 最后才返回过期 pending 数据，应被 sequence 丢弃、不覆盖新列表
    resolveStaleGet(Response.json({ items: sampleItems(), page: 1, pageSize: 100, total: 3 }))
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.get('.correction-card').text()).toContain('已采纳')
    expect(wrapper.get('.correction-card').text()).toContain('已核实并记录')
    expect(patchCalls).toHaveLength(1)
  })

  it.each(['REVISION_CONFLICT', 'ALREADY_HANDLED'])(
    '裁决收到 409 %s 时提示、关闭弹窗并刷新列表',
    async (code) => {
      const items = sampleItems()
      let getCount = 0
      const warningSpy = vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
      const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if ((init?.method ?? 'GET') === 'PATCH') {
          return Response.json({ code, message: '状态已变化', requestId: 'req-409' }, { status: 409 })
        }
        getCount += 1
        return Response.json({ items, page: 1, pageSize: 100, total: items.length })
      })
      vi.stubGlobal('fetch', fetchMock)

      const wrapper = mountView()
      await flushPromises()
      expect(getCount).toBe(1)

      await findButton(wrapper, '处理反馈', '.correction-card').trigger('click')
      await wrapper.get('textarea').setValue('尝试裁决')
      await findButton(wrapper, '提交处理结果', '.ap-modal').trigger('click')
      await flushPromises()

      expect(getCount).toBe(2)
      expect(warningSpy).toHaveBeenCalledTimes(1)
      expect(String(warningSpy.mock.calls[0]?.[0])).toContain('列表已刷新')
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    },
  )
})
