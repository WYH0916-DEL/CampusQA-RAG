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
    expect(
      fetchApi.mock.calls.some(([path]) => typeof path === 'string' && path.endsWith('/chat/sessions')),
    ).toBe(false)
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

test('服务端退出返回 503 时仍立即清除本机凭证与草稿，并返回 false 标识撤销未确认', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  auth.setChatDraft('', '合成草稿')
  expect(globalThis.localStorage.getItem('campusqa.accessToken')).toBeTruthy()
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json({ code: 'UNAVAILABLE' }, { status: 503 })))

  await expect(auth.logout()).resolves.toBe(false)
  expect(auth.isAuthenticated).toBe(false)
  expect(auth.token).toBeNull()
  expect(globalThis.localStorage.getItem('campusqa.accessToken')).toBeNull()
  expect(globalThis.localStorage.getItem('campusqa.user')).toBeNull()
  expect(auth.getChatDraft('')).toBe('')
})

test('服务端退出遇到网络异常 reject 时仍清除本机凭证', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('network down')))

  await expect(auth.logout()).resolves.toBe(false)
  expect(auth.isAuthenticated).toBe(false)
  expect(globalThis.localStorage.getItem('campusqa.accessToken')).toBeNull()
})

test('退出请求在途期间切换新账号时不清除新会话', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  let finishLogout!: (response: Response) => void
  const pendingResponse = new Promise<Response>((resolve) => { finishLogout = resolve })
  vi.stubGlobal('fetch', vi.fn().mockReturnValue(pendingResponse))

  const pending = auth.logout()
  auth.setSession(account('2'))
  finishLogout(new Response(null, { status: 204 }))
  await expect(pending).resolves.toBe(true)
  expect(auth.user?.id).toBe('2')
  expect(auth.isAuthenticated).toBe(true)
  expect(globalThis.localStorage.getItem('campusqa.accessToken')).toBe('fixture-session-2')
})

test('跨标签页退出登录时同步清理本标签页会话、草稿并跳转登录页', async () => {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.setSession(account('1'))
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
    auth.setChatDraft('', '未发送草稿')
    globalThis.localStorage.removeItem('campusqa.accessToken')
    globalThis.localStorage.removeItem('campusqa.user')
    globalThis.dispatchEvent(new StorageEvent('storage', { key: 'campusqa.accessToken', newValue: null }))
    await flushPromises()

    expect(auth.isAuthenticated).toBe(false)
    expect(auth.token).toBeNull()
    expect(router.currentRoute.value.name).toBe('login')
    expect(auth.getChatDraft('')).toBe('')
  } finally {
    wrapper.unmount()
  }
})

test('跨标签页切换新账号时同步身份且不串用旧账号草稿', async () => {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.setSession(account('1'))
  auth.setChatDraft('', '账号1草稿')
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
    const nextAccount = account('2')
    globalThis.localStorage.setItem('campusqa.accessToken', nextAccount.accessToken)
    globalThis.localStorage.setItem('campusqa.user', JSON.stringify(nextAccount.user))
    globalThis.dispatchEvent(
      new StorageEvent('storage', { key: 'campusqa.accessToken', newValue: nextAccount.accessToken }),
    )
    await flushPromises()

    expect(auth.token).toBe(nextAccount.accessToken)
    expect(auth.user?.id).toBe('2')
    expect(auth.isAuthenticated).toBe(true)
    expect(router.currentRoute.value.name).toBe('chat')
    expect(auth.getChatDraft('')).toBe('')
  } finally {
    wrapper.unmount()
  }
})


test('跨标签页从管理员切为普通用户后离开管理端页面且不再具备管理权限', async () => {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.setSession({
    ...account('1'),
    user: { id: '1', username: 'admin01', nickname: '管理员', role: 'admin' },
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { name: 'login', path: '/login', component: LoginView, meta: { public: true } },
      { name: 'chat', path: '/chat', component: ChatView, meta: { requiresAuth: true } },
      {
        name: 'admin-docs',
        path: '/admin/docs',
        component: { template: '<div>管理端专属页面</div>' },
        meta: { requiresAuth: true, role: 'admin' },
      },
    ],
  })
  await router.push('/admin/docs')
  const wrapper = mount(App, { global: { plugins: [pinia, router] } })
  try {
    await flushPromises()
    expect(router.currentRoute.value.name).toBe('admin-docs')

    const nextUser = account('2').user
    localStorage.setItem('campusqa.accessToken', 'token-user-2')
    localStorage.setItem('campusqa.user', JSON.stringify(nextUser))
    globalThis.dispatchEvent(
      new StorageEvent('storage', { key: 'campusqa.accessToken', newValue: 'token-user-2' }),
    )
    await flushPromises()

    expect(auth.isAdmin).toBe(false)
    expect(auth.user?.role).toBe('user')
    expect(router.currentRoute.value.name).not.toBe('admin-docs')
    expect(router.currentRoute.value.name).toBe('chat')
    expect(wrapper.text()).not.toContain('管理端专属页面')
  } finally {
    wrapper.unmount()
  }
})

test('user 缺失时 token-2 恢复到 token-3 并发切换不会复用旧请求或被迟到响应覆盖', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  const resolvers = new Map<string, (response: Response) => void>()
  const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
    const requestToken = new Headers(init?.headers).get('Authorization')?.replace(/^Bearer /, '') ?? ''
    return new Promise<Response>((resolve) => { resolvers.set(requestToken, resolve) })
  })
  vi.stubGlobal('fetch', fetchMock)

  localStorage.setItem('campusqa.accessToken', 'token-2')
  localStorage.removeItem('campusqa.user')
  const sync2 = auth.syncStorageSession('campusqa.accessToken')
  localStorage.setItem('campusqa.accessToken', 'token-3')
  localStorage.removeItem('campusqa.user')
  const sync3 = auth.syncStorageSession('campusqa.accessToken')

  expect(fetchMock).toHaveBeenCalledTimes(2)
  const user3 = account('3').user
  resolvers.get('token-3')?.(Response.json(user3))
  await sync3
  expect(auth.token).toBe('token-3')
  expect(auth.user?.id).toBe('3')
  expect(auth.isAuthenticated).toBe(true)

  resolvers.get('token-2')?.(Response.json(account('2').user))
  await sync2
  await flushPromises()
  expect(auth.token).toBe('token-3')
  expect(auth.user?.id).toBe('3')
  expect(localStorage.getItem('campusqa.accessToken')).toBe('token-3')
})

test('user 缺失恢复遇 503 时保留共享 localStorage 新 token 并允许后续同步重试成功', async () => {
  const auth = useAuthStore(createPinia())
  auth.setSession(account('1'))
  localStorage.setItem('campusqa.accessToken', 'token-2')
  localStorage.removeItem('campusqa.user')
  const user2 = account('2').user
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({ code: 'UNAVAILABLE', message: '暂时不可用' }, { status: 503 }))
    .mockResolvedValueOnce(Response.json(user2))
  vi.stubGlobal('fetch', fetchMock)

  await auth.syncStorageSession('campusqa.accessToken')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(localStorage.getItem('campusqa.accessToken')).toBe('token-2')
  expect(auth.token).toBe('token-2')
  expect(auth.user).toBeNull()
  expect(auth.isAuthenticated).toBe(false)

  await auth.syncStorageSession('campusqa.accessToken')
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(auth.token).toBe('token-2')
  expect(auth.user?.id).toBe('2')
  expect(auth.isAuthenticated).toBe(true)
  expect(localStorage.getItem('campusqa.accessToken')).toBe('token-2')
})
