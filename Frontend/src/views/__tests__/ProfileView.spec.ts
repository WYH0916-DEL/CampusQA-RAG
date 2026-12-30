import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import ProfileView from '@/views/user/ProfileView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('element-plus', () => ({
  ElMessage: Object.assign(vi.fn(), {
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    error: vi.fn(),
  }),
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

const baseProfile = {
  id: '101',
  nickname: '甲原名',
  avatarUrl: null,
  identity: 'undergraduate',
  notifyEnabled: true,
}

const correctionItems = [
  {
    id: '301',
    messageId: '9001',
    status: 'accepted',
    reply: '已核对原文并修订引用版本。',
    updatedAt: '2026-12-10T02:00:00Z',
  },
  {
    id: '300',
    messageId: '9001',
    status: 'pending',
    reply: null,
    updatedAt: '2026-12-01T08:00:00+08:00',
  },
]

function mountProfile(pinia = createPinia()) {
  setActiveToken('test-jwt-token')
  const auth = useAuthStore(pinia)
  auth.user = { id: '101', username: 'jia_user', nickname: '甲原名', role: 'user' }
  return mount(ProfileView, {
    global: { plugins: [pinia], stubs: { RouterLink: true } },
  })
}

afterEach(() => {
  setActiveToken(null)
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

test('真实资料与纠错 DTO 直接渲染，不展示 undefined 且通知 501 互不阻塞', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: correctionItems, total: 2, page: 1, pageSize: 20 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      if (url.endsWith('/profile')) {
        return Response.json(baseProfile)
      }
      return new Response('not found', { status: 404 })
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    expect(wrapper.text()).not.toContain('undefined')
    const select = wrapper.get('select.select')
    expect((select.element as HTMLSelectElement).value).toBe('undergraduate')
    expect((wrapper.get('input.input:not([disabled])').element as HTMLInputElement).value).toBe(
      '甲原名',
    )
    expect(
      (wrapper.get('[role="switch"]').element as HTMLElement).getAttribute('aria-checked'),
    ).toBe('true')

    const text = wrapper.text()
    expect(text).toContain('已采纳')
    expect(text).toContain('待审核')
    expect(text).not.toContain('关联消息 #9001')
    expect(text).toContain('已核对原文并修订引用版本。')
    expect(text).toContain('2026-12-10 10:00')
    expect(text).toContain('正在等待工作人员核对')
    expect(text).toContain('通知暂时无法加载')
  } finally {
    wrapper.unmount()
  }
})

test('已加载纠错缓存后进入个人中心强制刷新，刚提交的新记录立即可见', async () => {
  let correctionCalls = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/profile/corrections')) {
        correctionCalls += 1
        return correctionCalls === 1
          ? Response.json({ items: [], total: 0, page: 1, pageSize: 100 })
          : Response.json({
              items: [
                {
                  id: '302',
                  messageId: '9001',
                  status: 'pending',
                  reply: null,
                  updatedAt: '2026-12-29T11:00:00+08:00',
                },
              ],
              total: 1,
              page: 1,
              pageSize: 100,
            })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      if (url.endsWith('/profile')) return Response.json(baseProfile)
      return new Response('not found', { status: 404 })
    }),
  )

  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: '101', username: 'jia_user', nickname: '甲原名', role: 'user' }
  const store = useProfileActivityStore(pinia)
  await store.ensureCorrections()
  expect(correctionCalls).toBe(1)

  const wrapper = mountProfile(pinia)
  try {
    await flushPromises()
    expect(correctionCalls).toBe(2)
    expect(wrapper.text()).not.toContain('关联消息 #9001')
    expect(wrapper.text()).toContain('待审核')
  } finally {
    wrapper.unmount()
  }
})

test('保存按 identity/notifyEnabled 规范字段提交并重新拉取持久结果', async () => {
  let saved = false
  const patchBodies: unknown[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (method === 'PATCH') {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      patchBodies.push(body)
      saved = true
      return Response.json({
        ...baseProfile,
        nickname: body.nickname,
        identity: body.identity,
        notifyEnabled: body.notifyEnabled,
      })
    }
    if (url.includes('/profile/corrections')) {
      return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
    }
    if (url.includes('/notifications')) {
      return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
    }
    return Response.json(
      saved
        ? { ...baseProfile, nickname: '新昵称甲', identity: 'graduate', notifyEnabled: false }
        : baseProfile,
    )
  })
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await wrapper.get('input.input:not([disabled])').setValue('  新昵称甲  ')
    await wrapper.get('select.select').setValue('graduate')
    await wrapper.get('[role="switch"]').trigger('click')

    const saveButton = wrapper
      .findAll('button.btn-primary')
      .find((btn) => btn.text().includes('保存修改'))
    expect(saveButton).toBeDefined()
    await saveButton!.trigger('click')
    await flushPromises()

    expect(patchBodies).toEqual([
      { nickname: '新昵称甲', identity: 'graduate', notifyEnabled: false },
    ])
    expect(ElMessage.success).toHaveBeenCalledWith('个人资料已保存')
    expect((wrapper.get('input.input:not([disabled])').element as HTMLInputElement).value).toBe(
      '新昵称甲',
    )
    expect(wrapper.text()).toContain('已同步')
    expect(wrapper.text()).not.toContain('undefined')
  } finally {
    wrapper.unmount()
  }
})

test('昵称不足 2 字或超过 20 字时不发送 PATCH', async () => {
  const methods: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      methods.push(init?.method ?? 'GET')
      if (String(input).includes('/profile/corrections')) {
        return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
      }
      if (String(input).includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    methods.length = 0
    const input = wrapper.get('input.input:not([disabled])')
    await input.setValue('甲')
    await wrapper.get('form.profile-form').trigger('submit')
    await input.setValue('超'.repeat(21))
    await wrapper.get('form.profile-form').trigger('submit')
    await flushPromises()

    expect(methods.filter((m) => m === 'PATCH')).toHaveLength(0)
    expect(ElMessage.warning).toHaveBeenCalledWith('昵称长度需为 2～20 字')
  } finally {
    wrapper.unmount()
  }
})

test('保存挂起 deferred 期间禁用按钮并防止重复提交，完成后恢复', async () => {
  const patchGate = deferred<Response>()
  let patchCount = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH') {
        patchCount += 1
        return patchGate.promise
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: correctionItems, total: 2, page: 1, pageSize: 20 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      return Response.json(
        patchCount > 0 ? { ...baseProfile, nickname: '保存后的昵称' } : baseProfile,
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await wrapper.get('input.input:not([disabled])').setValue('保存后的昵称')

    const saveButton = wrapper
      .findAll('button.btn-primary')
      .find((btn) => btn.text().includes('保存修改'))!
    await saveButton.trigger('click')
    await flushPromises()

    expect(patchCount).toBe(1)
    expect(saveButton.attributes('disabled')).toBeDefined()
    expect(saveButton.text()).toContain('保存中…')

    await saveButton.trigger('click')
    await wrapper.get('form.profile-form').trigger('submit')
    await flushPromises()
    expect(patchCount).toBe(1)

    patchGate.resolve(Response.json({ ...baseProfile, nickname: '保存后的昵称' }))
    await flushPromises()

    expect(ElMessage.success).toHaveBeenCalledWith('个人资料已保存')
    const afterButton = wrapper
      .findAll('button.btn-primary')
      .find((btn) => btn.text().includes('保存修改'))!
    expect(afterButton.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('已同步')
  } finally {
    wrapper.unmount()
  }
})

test('identity 为 unset 时下拉初始为 unset，仅改昵称不回写 undergraduate，放弃修改仍为 unset', async () => {
  let currentProfile = { ...baseProfile, identity: 'unset' }
  const patchBodies: Array<Record<string, unknown>> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH' && url.endsWith('/profile')) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        patchBodies.push(body)
        currentProfile = { ...currentProfile, ...body }
        return Response.json(currentProfile)
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      if (url.endsWith('/profile')) {
        return Response.json(currentProfile)
      }
      return new Response('not found', { status: 404 })
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    const getSelectValue = () => (wrapper.get('select.select').element as HTMLSelectElement).value
    expect(getSelectValue()).toBe('unset')
    expect(wrapper.text()).toContain('其他')
    const saveBtn = () =>
      wrapper.findAll('button.btn-primary').find((btn) => btn.text().includes('保存修改'))!
    const resetBtn = () =>
      wrapper.findAll('button.btn-ghost').find((btn) => btn.text().includes('放弃修改'))!
    expect(saveBtn().attributes('disabled')).toBeDefined()

    await wrapper.get('input.input:not([disabled])').setValue('甲的新称呼')
    await saveBtn().trigger('click')
    await flushPromises()

    expect(patchBodies).toHaveLength(1)
    expect(patchBodies[0]).toEqual({ nickname: '甲的新称呼' })
    expect(patchBodies[0]).not.toHaveProperty('identity')
    expect(currentProfile.identity).toBe('unset')
    expect(getSelectValue()).toBe('unset')

    await wrapper.get('select.select').setValue('undergraduate')
    expect(saveBtn().attributes('disabled')).toBeUndefined()
    await resetBtn().trigger('click')
    await flushPromises()
    expect(getSelectValue()).toBe('unset')
    expect(saveBtn().attributes('disabled')).toBeDefined()
    expect(patchBodies).toHaveLength(1)
  } finally {
    wrapper.unmount()
  }
})

test('昵称按 Unicode 码点计长：11 个 emoji 完整录入可提交，21 个与单 emoji 拒绝且不截断', async () => {
  let currentProfile = { ...baseProfile }
  const patchBodies: Array<Record<string, unknown>> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH' && url.endsWith('/profile')) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        patchBodies.push(body)
        currentProfile = { ...currentProfile, ...body }
        return Response.json(currentProfile)
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      return Response.json(currentProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    const input = wrapper.get('input.input:not([disabled])')
    expect(input.attributes('maxlength')).toBeUndefined()
    expect((input.element as HTMLInputElement).maxLength).toBe(-1)

    const emoji11 = '😀'.repeat(11)
    await input.setValue(emoji11)
    expect((input.element as HTMLInputElement).value).toBe(emoji11)
    expect(Array.from((input.element as HTMLInputElement).value)).toHaveLength(11)
    await wrapper.get('form.profile-form').trigger('submit')
    await flushPromises()

    expect(patchBodies).toEqual([{ nickname: emoji11 }])
    expect(ElMessage.success).toHaveBeenCalledWith('个人资料已保存')
    expect((input.element as HTMLInputElement).value).toBe(emoji11)

    for (const invalid of ['😀'.repeat(21), '超'.repeat(21), '😀']) {
      patchBodies.length = 0
      await input.setValue(invalid)
      await wrapper.get('form.profile-form').trigger('submit')
      await flushPromises()
      expect(patchBodies).toHaveLength(0)
      expect((input.element as HTMLInputElement).value).toBe(invalid)
    }
    expect(ElMessage.warning).toHaveBeenCalledTimes(3)
    expect(ElMessage.warning).toHaveBeenCalledWith('昵称长度需为 2～20 字')
  } finally {
    wrapper.unmount()
  }
})

test('仅切换通知开关时 PATCH 只提交 notifyEnabled，不夹带未修改的昵称与身份', async () => {
  const patchBodies: Array<Record<string, unknown>> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH' && url.endsWith('/profile')) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        patchBodies.push(body)
        return Response.json({ ...baseProfile, ...body })
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    const saveBtn = wrapper
      .findAll('button.btn-primary')
      .find((btn) => btn.text().includes('保存修改'))!
    await saveBtn.trigger('click')
    await flushPromises()

    expect(patchBodies).toEqual([{ notifyEnabled: false }])
    expect(ElMessage.success).toHaveBeenCalledWith('个人资料已保存')
  } finally {
    wrapper.unmount()
  }
})

const notificationItems = [
  {
    id: '701',
    kind: 'correction_result',
    correctionId: '301',
    summary: '你的纠错已采纳并修订说明',
    createdAt: '2026-09-01T10:01:00+08:00',
    readAt: null,
  },
  {
    id: '702',
    kind: 'correction_result',
    correctionId: '300',
    summary: '你的补充已审核通过',
    createdAt: '2026-08-31T09:00:00+08:00',
    readAt: '2026-08-31T10:00:00+08:00',
  },
  {
    id: '703',
    kind: 'correction_result',
    correctionId: null,
    summary: '关联纠错清理后的历史摘要',
    createdAt: '2026-08-30T09:00:00+08:00',
    readAt: null,
  },
]

test('通知按 summary/readAt/correctionId DTO 渲染，点击在本人纠错区定位且不跳管理端（AC-U10-09）', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: correctionItems, total: 2, page: 1, pageSize: 100 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ items: notificationItems, total: 3, page: 1, pageSize: 100 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('你的纠错已采纳并修订说明')
    expect(wrapper.text()).toContain('关联纠错清理后的历史摘要')
    expect(wrapper.text()).toContain('2 条未读')
    expect(wrapper.text()).not.toContain('undefined')
    expect(wrapper.text()).not.toContain('通知暂时无法加载')
    expect(wrapper.findAll('.mark-read-btn')).toHaveLength(2)

    const openBtn = wrapper.get('[data-test="open-notification-701"]')
    expect(openBtn.text()).toContain('你的纠错已采纳并修订说明')
    expect(openBtn.text()).toContain('2026-09-01 10:01')
    await openBtn.trigger('click')

    expect(wrapper.get('#correction-301').classes()).toContain('is-highlighted')
    expect(wrapper.get('#correction-300').classes()).not.toContain('is-highlighted')
    expect(wrapper.get('.locate-hint').text()).toContain('已高亮对应的纠错记录')
    expect(wrapper.text()).not.toContain('请前往管理端')
    expect(window.location.pathname).not.toContain('/admin')

    await wrapper.get('[data-test="open-notification-703"]').trigger('click')
    expect(wrapper.get('.locate-hint').text()).toContain('关联纠错已到期清理')
  } finally {
    wrapper.unmount()
  }
})

test('标为已读 deferred 挂起期间禁用并防重复，传 { read: true } body 后采用服务端 readAt', async () => {
  const patchGate = deferred<Response>()
  const patchCalls: Array<{ url: string; body: unknown }> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH' && url.endsWith('/notifications/701')) {
        patchCalls.push({ url, body: JSON.parse(String(init?.body)) })
        return patchGate.promise
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: correctionItems, total: 2, page: 1, pageSize: 100 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ items: notificationItems, total: 3, page: 1, pageSize: 100 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    const firstBtn = wrapper.findAll('.mark-read-btn')[0]
    await firstBtn.trigger('click')
    await flushPromises()

    expect(patchCalls).toEqual([
      { url: expect.stringContaining('/notifications/701'), body: { read: true } },
    ])
    const busyBtns = wrapper.findAll('.mark-read-btn')
    expect(busyBtns).toHaveLength(2)
    expect(busyBtns[0].text()).toContain('标记中…')
    expect(busyBtns[0].attributes('disabled')).toBeDefined()
    expect(busyBtns[1].attributes('disabled')).toBeDefined()

    await busyBtns[0].trigger('click')
    await flushPromises()
    expect(patchCalls).toHaveLength(1)

    patchGate.resolve(
      Response.json({
        ...notificationItems[0],
        readAt: '2026-09-01T12:34:00+08:00',
      }),
    )
    await flushPromises()

    const afterBtns = wrapper.findAll('.mark-read-btn')
    expect(afterBtns).toHaveLength(1)
    expect(wrapper.get('.notification-item.is-unread').attributes('data-test')).toBeUndefined()
    expect(wrapper.findAll('.notification-item.is-unread')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('标记中…')
  } finally {
    wrapper.unmount()
  }
})

test('unreadOnly 筛选切换遇到 deferred 乱序返回时丢弃过期慢响应', async () => {
  const firstUnreadGate = deferred<Response>()
  const backAllGate = deferred<Response>()
  const requestedUrls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      requestedUrls.push(url)
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: [], total: 0, page: 1, pageSize: 100 })
      }
      if (url.includes('unreadOnly=true')) {
        return firstUnreadGate.promise
      }
      if (requestedUrls.filter((u) => u.includes('/notifications')).length >= 3) {
        return backAllGate.promise
      }
      if (url.includes('/notifications')) {
        return Response.json({ items: notificationItems, total: 3, page: 1, pageSize: 100 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    expect(wrapper.findAll('.notification-item')).toHaveLength(3)

    const tabs = wrapper.findAll('.filter-tab')
    await tabs[1].trigger('click')
    await flushPromises()
    expect(requestedUrls.some((u) => u.includes('unreadOnly=true'))).toBe(true)

    await tabs[0].trigger('click')
    await flushPromises()

    const freshItems = [{ ...notificationItems[0], summary: '最新全部列表里的摘要' }]
    backAllGate.resolve(Response.json({ items: freshItems, total: 1, page: 1, pageSize: 100 }))
    await flushPromises()
    expect(wrapper.text()).toContain('最新全部列表里的摘要')

    firstUnreadGate.resolve(
      Response.json({ items: notificationItems, total: 3, page: 1, pageSize: 100 }),
    )
    await flushPromises()
    expect(wrapper.text()).toContain('最新全部列表里的摘要')
    expect(wrapper.findAll('.notification-item')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('关联纠错清理后的历史摘要')

    const beforeRepeat = requestedUrls.length
    await tabs[0].trigger('click')
    await flushPromises()
    expect(requestedUrls.length).toBe(beforeRepeat)
  } finally {
    wrapper.unmount()
  }
})

test('仅看未读模式下标记已读成功后重新拉取未读列表', async () => {
  let unreadGetCount = 0
  const patchBodies: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'PATCH' && url.endsWith('/notifications/701')) {
        patchBodies.push(JSON.parse(String(init?.body)))
        return Response.json({ ...notificationItems[0], readAt: '2026-09-01T12:00:00+08:00' })
      }
      if (url.includes('unreadOnly=true')) {
        unreadGetCount += 1
        const remaining = unreadGetCount === 1 ? [notificationItems[0]] : []
        return Response.json({ items: remaining, total: remaining.length, page: 1, pageSize: 100 })
      }
      if (url.includes('/profile/corrections')) {
        return Response.json({ items: correctionItems, total: 2, page: 1, pageSize: 100 })
      }
      if (url.includes('/notifications')) {
        return Response.json({ items: notificationItems, total: 3, page: 1, pageSize: 100 })
      }
      return Response.json(baseProfile)
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await wrapper.findAll('.filter-tab')[1].trigger('click')
    await flushPromises()
    expect(unreadGetCount).toBe(1)
    expect(wrapper.findAll('.notification-item')).toHaveLength(1)

    await wrapper.get('.mark-read-btn').trigger('click')
    await flushPromises()

    expect(patchBodies).toEqual([{ read: true }])
    expect(unreadGetCount).toBe(2)
    expect(wrapper.findAll('.notification-item')).toHaveLength(0)
    expect(wrapper.text()).toContain('没有未读通知。')
  } finally {
    wrapper.unmount()
  }
})

// ---------------------------------------------------------------------------
// API-021 头像上传与鉴权显示（Bearer blob、切号防串图、幂等键与 deferred 延迟测试）
// ---------------------------------------------------------------------------

async function selectAvatarFile(wrapper: ReturnType<typeof mountProfile>, file: File) {
  const input = wrapper.get('input[type="file"]')
  Object.defineProperty(input.element, 'files', {
    value: [file],
    configurable: true,
  })
  await input.trigger('change')
}

function baseProfileFetch(profileState: () => Record<string, unknown>) {
  return (input: RequestInfo | URL, init?: RequestInit): Promise<Response> | null => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (method === 'POST' && url.includes('/profile/avatar')) return null
    if (url.includes('/profile/corrections')) {
      return Promise.resolve(Response.json({ items: [], total: 0, page: 1, pageSize: 20 }))
    }
    if (url.includes('/notifications')) {
      return Promise.resolve(Response.json({ items: [], total: 0, page: 1, pageSize: 20 }))
    }
    if (url.endsWith('/profile')) {
      return Promise.resolve(Response.json(profileState()))
    }
    return null
  }
}

test('头像通过 Bearer 鉴权拉取渲染，图片加载失败回退昵称首字', async () => {
  const seenAuth: Array<string | null> = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/v1/media/avatars/101.png') || url.endsWith('/media/avatars/101.png')) {
        seenAuth.push(new Headers(init?.headers).get('Authorization'))
        return new Response(new Uint8Array([1, 2, 3, 4]), {
          status: 200,
          headers: { 'Content-Type': 'image/png' },
        })
      }
      return (
        baseProfileFetch(() => ({ ...baseProfile, avatarUrl: '/api/v1/media/avatars/101.png' }))(
          input,
          init,
        ) ?? new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await flushPromises()
    await flushPromises()
    const img = wrapper.get('img.avatar__img')
    expect(img.attributes('src')).toMatch(/^data:/)
    expect(seenAuth).toContain('Bearer test-jwt-token')
  } finally {
    wrapper.unmount()
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/media/avatars/101.png')) {
        return Response.json({ code: 'NOT_FOUND', message: '头像不存在' }, { status: 404 })
      }
      return (
        baseProfileFetch(() => ({ ...baseProfile, avatarUrl: '/api/v1/media/avatars/101.png' }))(
          input,
          init,
        ) ?? new Response('not found', { status: 404 })
      )
    }),
  )
  const fallbackWrapper = mountProfile()
  try {
    await flushPromises()
    await flushPromises()
    await flushPromises()
    expect(fallbackWrapper.find('img.avatar__img').exists()).toBe(false)
    expect(fallbackWrapper.get('span.avatar').text()).toBe('甲')
  } finally {
    fallbackWrapper.unmount()
  }
})

test('切换 token 后旧头像立即清空且迟到的旧图响应不会覆盖新账号头像', async () => {
  const slowOldImage = deferred<Response>()
  const oldBytes = new Uint8Array([10, 20, 30, 40])
  const newBytes = new Uint8Array([50, 60, 70, 80])
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const token = new Headers(init?.headers).get('Authorization')
      if (url.includes('/media/avatars/101.png')) return slowOldImage.promise
      if (url.includes('/media/avatars/202.png')) {
        return new Response(newBytes, { status: 200, headers: { 'Content-Type': 'image/png' } })
      }
      const isB = token === 'Bearer token-user-b'
      return (
        baseProfileFetch(() =>
          isB
            ? { ...baseProfile, nickname: '乙同学', avatarUrl: '/api/v1/media/avatars/202.png' }
            : { ...baseProfile, avatarUrl: '/api/v1/media/avatars/101.png' },
        )(input, init) ?? new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    expect(wrapper.find('img.avatar__img').exists()).toBe(false)

    // 切换 token 为账号 B：旧头像立即清空，并重拉资料与 B 头像（与真实登录一致同步更新 store 与 http token）。
    const authStore = useAuthStore()
    authStore.token = 'token-user-b'
    setActiveToken('token-user-b')
    await flushPromises()
    await flushPromises()
    await flushPromises()
    const imgB = wrapper.get('img.avatar__img')
    const expectedB = `data:image/png;base64,${btoa(String.fromCharCode(...newBytes))}`
    expect(imgB.attributes('src')).toBe(expectedB)

    // 账号 A 的迟到慢响应此时才返回，也绝不能覆盖 B 的图。
    slowOldImage.resolve(
      new Response(oldBytes, { status: 200, headers: { 'Content-Type': 'image/png' } }),
    )
    await flushPromises()
    await flushPromises()
    expect(wrapper.get('img.avatar__img').attributes('src')).toBe(expectedB)
  } finally {
    wrapper.unmount()
  }
})

test('头像上传携带 Idempotency-Key：5xx 网络重试复用同一键，4xx 后重置新键', async () => {
  const postKeys: Array<string | null> = []
  let profileState: Record<string, unknown> = { ...baseProfile, avatarUrl: null }
  let postHandler: (callNo: number) => Response
  let callNo = 0

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'POST' && url.includes('/profile/avatar')) {
        expect(init?.body).toBeInstanceOf(FormData)
        postKeys.push(new Headers(init?.headers).get('Idempotency-Key'))
        callNo += 1
        return postHandler(callNo)
      }
      if (url.includes('/media/avatars/101.png')) {
        return new Response(new Uint8Array([7, 8, 9]), {
          status: 200,
          headers: { 'Content-Type': 'image/png' },
        })
      }
      return (
        baseProfileFetch(() => profileState)(input, init) ??
        new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    const file = new File([new Uint8Array([9, 9, 9])], 'me.png', {
      type: 'image/png',
      lastModified: 1700000000000,
    })

    postHandler = () => Response.json({ code: 'UNAVAILABLE', message: '稍后再试' }, { status: 503 })
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postKeys).toHaveLength(1)
    expect(postKeys[0]).toBeTruthy()

    postHandler = () => {
      profileState = { ...baseProfile, avatarUrl: '/api/v1/media/avatars/101.png' }
      return Response.json({ avatarUrl: '/api/v1/media/avatars/101.png' })
    }
    // 同一文件重试：复用第一次生成的 key
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postKeys).toHaveLength(2)
    expect(postKeys[1]).toBe(postKeys[0])
    expect(ElMessage.success).toHaveBeenCalledWith('头像已更新')

    // 新成功后更换文件，收到 415/413 → 下一次重试生成全新 key
    const file2 = new File([new Uint8Array([1, 1])], 'bad.png', {
      type: 'image/png',
      lastModified: 1700000001000,
    })
    postHandler = () =>
      Response.json({ code: 'UNSUPPORTED_TYPE', message: '不支持' }, { status: 415 })
    await selectAvatarFile(wrapper, file2)
    await flushPromises()
    expect(postKeys).toHaveLength(3)

    await selectAvatarFile(wrapper, file2)
    await flushPromises()
    expect(postKeys).toHaveLength(4)
    expect(postKeys[3]).not.toBe(postKeys[2])
    expect(postKeys[3]).toBeTruthy()
  } finally {
    wrapper.unmount()
  }
})

test('上传头像 deferred 挂起期间禁用按钮并忽略重复触发，完成后恢复', async () => {
  const gate = deferred<Response>()
  let postCount = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'POST' && url.includes('/profile/avatar')) {
        postCount += 1
        return gate.promise
      }
      return (
        baseProfileFetch(() => ({ ...baseProfile, avatarUrl: null }))(input, init) ??
        new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    const file = new File([new Uint8Array([5, 6, 7])], 'slow.png', { type: 'image/png' })
    await selectAvatarFile(wrapper, file)
    await flushPromises()

    const btn = () =>
      wrapper
        .findAll('button.btn-soft')
        .find((b) => b.text().includes('头像') || b.text().includes('上传'))!
    expect(btn().text()).toContain('上传中…')
    expect(btn().attributes('disabled')).toBeDefined()

    // 挂起期间再次选择同一文件不应发出第二次请求
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postCount).toBe(1)

    const nickname = wrapper.get('input.input:not([disabled])')
    await nickname.setValue('尚未保存')
    gate.resolve(Response.json({ avatarUrl: null }))
    await flushPromises()
    expect((nickname.element as HTMLInputElement).value).toBe('尚未保存')
    expect(btn().text()).toContain('更换头像')
    expect(btn().attributes('disabled')).toBeUndefined()
  } finally {
    wrapper.unmount()
  }
})

test('头像本地校验拦截 GIF 与超 2MB 文件，不发出上传请求', async () => {
  let postCount = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if ((init?.method ?? 'GET') === 'POST' && String(input).includes('/profile/avatar')) {
        postCount += 1
      }
      return (
        baseProfileFetch(() => ({ ...baseProfile, avatarUrl: null }))(input, init) ??
        new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await selectAvatarFile(wrapper, new File(['gif'], 'a.gif', { type: 'image/gif' }))
    await selectAvatarFile(
      wrapper,
      new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'big.png', { type: 'image/png' }),
    )
    expect(postCount).toBe(0)
    expect(ElMessage.warning).toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

test('拒绝外部 http(s) 头像 URL 拉取以防 Bearer Token 外带', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('evil.example.com')) {
      throw new Error('external request must not happen')
    }
    return (
      baseProfileFetch(() => ({
        ...baseProfile,
        avatarUrl: 'https://evil.example.com/steal.png',
      }))(input) ?? new Response('not found', { status: 404 })
    )
  })
  vi.stubGlobal('fetch', fetchMock)

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await flushPromises()
    await flushPromises()
    const calledUrls = fetchMock.mock.calls.map((c) => String(c[0]))
    expect(calledUrls.some((u) => u.includes('evil.example.com'))).toBe(false)
    expect(wrapper.find('img.avatar__img').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('连续 3 次 IN_PROGRESS 后停止复用同一键、deferred 核对挂起期间禁用上传并采用 GET /profile 最新头像', async () => {
  const reconcileGate = deferred<Response>()
  const postKeys: Array<string | null> = []
  let postCount = 0
  let inReconcilePhase = false
  let reconcileRequested = false
  let profileState: Record<string, unknown> = { ...baseProfile, avatarUrl: null }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (method === 'POST' && url.includes('/profile/avatar')) {
        postKeys.push(new Headers(init?.headers).get('Idempotency-Key'))
        postCount += 1
        if (postCount <= 3) {
          return Response.json({ code: 'IN_PROGRESS', message: '处理中' }, { status: 409 })
        }
        return Response.json({ avatarUrl: '/api/v1/media/avatars/101-updated.webp' })
      }
      if (url.includes('/media/avatars/101-updated.webp')) {
        return new Response(new Uint8Array([4, 5, 6]), {
          status: 200,
          headers: { 'Content-Type': 'image/webp' },
        })
      }
      if (method === 'GET' && url.endsWith('/profile') && inReconcilePhase && !reconcileRequested) {
        reconcileRequested = true
        return reconcileGate.promise
      }
      return (
        baseProfileFetch(() => profileState)(input, init) ??
        new Response('not found', { status: 404 })
      )
    }),
  )

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await flushPromises()
    const file = new File([new Uint8Array([8, 8, 8])], 'stuck.png', {
      type: 'image/png',
      lastModified: 1700000000999,
    })

    // 前两次 IN_PROGRESS 复用同一键
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postKeys).toHaveLength(2)
    expect(postKeys[1]).toBe(postKeys[0])

    // 第 3 次 IN_PROGRESS 进入 GET /profile 核对（用 deferred 挂起核对请求，验证按钮仍禁用且未提前放行）
    inReconcilePhase = true
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postKeys).toHaveLength(3)
    expect(postKeys[2]).toBe(postKeys[0])
    expect(reconcileRequested).toBe(true)
    const btn = () =>
      wrapper
        .findAll('button.btn-soft')
        .find((b) => b.text().includes('头像') || b.text().includes('上传'))!
    expect(btn().attributes('disabled')).toBeDefined()

    // 核对返回服务端实际已更新的新头像：同步展示新头像
    profileState = { ...baseProfile, avatarUrl: '/api/v1/media/avatars/101-updated.webp' }
    reconcileGate.resolve(Response.json(profileState))
    await flushPromises()
    await flushPromises()
    await flushPromises()
    expect(ElMessage.success).toHaveBeenCalledWith('头像已由服务端处理完成，已同步最新头像')
    expect(btn().attributes('disabled')).toBeUndefined()

    // 后续若再次上传同一文件，因已停止复用旧键，必须携带全新 Idempotency-Key
    inReconcilePhase = false
    await selectAvatarFile(wrapper, file)
    await flushPromises()
    expect(postKeys).toHaveLength(4)
    expect(postKeys[3]).not.toBe(postKeys[0])
    expect(postKeys[3]).toBeTruthy()
  } finally {
    wrapper.unmount()
  }
})
