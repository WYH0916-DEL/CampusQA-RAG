import { flushPromises, mount } from '@vue/test-utils'
import { ElMessage } from 'element-plus'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import ProfileView from '@/views/user/ProfileView.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('element-plus', () => ({
  ElMessage: {
    success: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    error: vi.fn(),
  },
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
    updatedAt: '2026-12-10T10:00:00+08:00',
  },
  {
    id: '300',
    messageId: '9001',
    status: 'pending',
    reply: null,
    updatedAt: '2026-12-01T08:00:00+08:00',
  },
]

function mountProfile() {
  setActiveToken('test-jwt-token')
  const pinia = createPinia()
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
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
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
  }))

  const wrapper = mountProfile()
  try {
    await flushPromises()
    expect(wrapper.text()).not.toContain('undefined')
    const select = wrapper.get('select.select')
    expect((select.element as HTMLSelectElement).value).toBe('undergraduate')
    expect((wrapper.get('input.input:not([disabled])').element as HTMLInputElement).value).toBe('甲原名')
    expect((wrapper.get('[role="switch"]').element as HTMLElement).getAttribute('aria-checked')).toBe('true')

    const text = wrapper.text()
    expect(text).toContain('已采纳')
    expect(text).toContain('待审核')
    expect(text).toContain('关联消息 #9001')
    expect(text).toContain('已核对原文并修订引用版本。')
    expect(text).toContain('2026-12-10 10:00')
    expect(text).toContain('正在等待工作人员核对')
    expect(text).toContain('通知接口尚未接入')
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

    const saveButton = wrapper.findAll('button.btn-primary').find((btn) => btn.text().includes('保存修改'))
    expect(saveButton).toBeDefined()
    await saveButton!.trigger('click')
    await flushPromises()

    expect(patchBodies).toEqual([
      { nickname: '新昵称甲', identity: 'graduate', notifyEnabled: false },
    ])
    expect(ElMessage.success).toHaveBeenCalledWith('个人资料已保存')
    expect((wrapper.get('input.input:not([disabled])').element as HTMLInputElement).value).toBe('新昵称甲')
    expect(wrapper.text()).toContain('已同步')
    expect(wrapper.text()).not.toContain('undefined')
  } finally {
    wrapper.unmount()
  }
})

test('昵称不足 2 字或超过 20 字时不发送 PATCH', async () => {
  const methods: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    methods.push(init?.method ?? 'GET')
    if (String(input).includes('/profile/corrections')) {
      return Response.json({ items: [], total: 0, page: 1, pageSize: 20 })
    }
    if (String(input).includes('/notifications')) {
      return Response.json({ code: 'NOT_IMPLEMENTED', message: '尚未实现' }, { status: 501 })
    }
    return Response.json(baseProfile)
  }))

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
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
    return Response.json(patchCount > 0 ? { ...baseProfile, nickname: '保存后的昵称' } : baseProfile)
  }))

  const wrapper = mountProfile()
  try {
    await flushPromises()
    await wrapper.get('input.input:not([disabled])').setValue('保存后的昵称')

    const saveButton = wrapper.findAll('button.btn-primary').find((btn) => btn.text().includes('保存修改'))!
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
    const afterButton = wrapper.findAll('button.btn-primary').find((btn) => btn.text().includes('保存修改'))!
    expect(afterButton.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('已同步')
  } finally {
    wrapper.unmount()
  }
})
