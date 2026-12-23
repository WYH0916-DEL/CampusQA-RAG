import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { apiGet, clearStoredAuth } from '@/api/http'
import App from '@/App.vue'
import { useAuthStore } from '@/stores/auth'
import type { LoginResponse } from '@/types/api'
import LoginView from '@/views/LoginView.vue'
import ChatView from '@/views/user/ChatView.vue'

function account(id: string): LoginResponse {
  return {
    accessToken: `fixture-session-${id}`,
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id, username: `demo0${id}`, nickname: `测试账号 ${id}`, role: 'user' },
  }
}

function expiredResponse(): Response {
  return Response.json({ code: 'AUTH_EXPIRED', message: '登录状态无效或已过期' }, { status: 401 })
}

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
})

test.each([['1', true], ['2', false]])('过期后以账号 %s 重登时隔离未发送草稿', async (id, sameAccount) => {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.setSession(account('1'))
  const fetchApi = vi.fn(async (path: string) => {
    if (path.endsWith('/expire-for-test')) return expiredResponse()
    if (path.endsWith('/auth/login')) return Response.json(account(id))
    return Response.json({ items: [] })
  })
  vi.stubGlobal('fetch', fetchApi)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { name: 'login', path: '/login', component: LoginView, meta: { public: true } },
      { name: 'chat', path: '/chat', component: ChatView, meta: { requiresAuth: true } },
    ],
  })
  await router.push('/chat')
  const wrapper = mount(App, { global: { plugins: [pinia, router] } })
  try {
    await flushPromises()
    await wrapper.get('textarea').setValue('保留的合成草稿')
    await expect(apiGet('/expire-for-test')).rejects.toMatchObject({ code: 'AUTH_EXPIRED' })
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('login')
    expect(wrapper.text()).toContain('登录状态已失效')
    await wrapper.get('#login-username').setValue(`demo0${id}`)
    await wrapper.get('#login-password').setValue('fixture-password')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('chat')
    expect(wrapper.get<HTMLTextAreaElement>('textarea').element.value).toBe(sameAccount ? '保留的合成草稿' : '')
    expect(fetchApi.mock.calls.some(([path]) => path.includes('/chat/sessions'))).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('旧会话的迟到错误不会注销新账号', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  let completeOldRequest!: (response: Response) => void
  const previous = new Promise<Response>((resolve) => { completeOldRequest = resolve })
  vi.stubGlobal('fetch', vi.fn().mockReturnValue(previous))
  const checkUnauthorized = vi.fn()
  globalThis.addEventListener('campusqa:unauthorized', checkUnauthorized)
  try {
    const pending = apiGet('/fixture-resource')
    auth.setSession(account('2'))
    completeOldRequest(expiredResponse())
    await expect(pending).rejects.toMatchObject({ code: 'AUTH_EXPIRED' })
    expect(checkUnauthorized).not.toHaveBeenCalled()
    expect(auth.user?.id).toBe('2')
  } finally {
    globalThis.removeEventListener('campusqa:unauthorized', checkUnauthorized)
  }
})

test('服务器退出失败时保留会话供重试，确认撤销后清空草稿', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  auth.setChatDraft('', '合成草稿')
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json({ code: 'UNAVAILABLE' }, { status: 503 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 })))

  await expect(auth.logout()).rejects.toMatchObject({ code: 'UNAVAILABLE' })
  expect(auth.isAuthenticated).toBe(true)
  expect(auth.getChatDraft('')).toBe('合成草稿')
  await expect(auth.logout()).resolves.toBe(true)
  expect(auth.isAuthenticated).toBe(false)
  auth.setSession(account('1'))
  expect(auth.getChatDraft('')).toBe('')
})
