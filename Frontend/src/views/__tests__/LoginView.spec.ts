import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'

import LoginView from '../LoginView.vue'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  clearStoredAuth()
  localStorage.clear()
  sessionStorage.clear()
})

async function openLogin() {
  const loginPage = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', component: loginPage },
      { path: '/chat', component: loginPage, meta: { requiresAuth: true } },
    ],
  })
  await router.push('/login')
  const wrapper = mount(LoginView, { global: { plugins: [createPinia(), router] } })
  return { wrapper, router }
}

test('空密码留在登录页且不发请求', async () => {
  const fetchLogin = vi.fn()
  vi.stubGlobal('fetch', fetchLogin)
  const { wrapper, router } = await openLogin()

  await wrapper.get('#login-username').setValue('demo01')
  await wrapper.get('form').trigger('submit')

  expect(wrapper.get('#login-password-error').text()).toBe('请输入密码')
  expect(fetchLogin).not.toHaveBeenCalled()
  expect(router.currentRoute.value.path).toBe('/login')
  wrapper.unmount()
})

test('首个空字段获得键盘焦点', async () => {
  const { wrapper } = await openLogin()
  document.body.append(wrapper.element)
  await wrapper.get('form').trigger('submit')
  expect(document.activeElement).toBe(wrapper.get('#login-username').element)
  await wrapper.get('#login-username').setValue('demo01')
  await wrapper.get('form').trigger('submit')
  expect(document.activeElement).toBe(wrapper.get('#login-password').element)
  wrapper.unmount()
})

test('真实登录走认证契约并原样发送密码', async () => {
  const fetchLogin = vi.fn().mockResolvedValue(
    Response.json({
      accessToken: 'test-session',
      expiresIn: 28800,
      tokenType: 'Bearer',
      user: { id: '1', username: 'demo01', nickname: '测试用户', role: 'user' },
    }),
  )
  vi.stubGlobal('fetch', fetchLogin)
  const { wrapper, router } = await openLogin()

  await wrapper.get('#login-username').setValue(' demo01 ')
  await wrapper.get('#login-password').setValue(' fixture-password ')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(fetchLogin).toHaveBeenCalledTimes(1)
  expect(fetchLogin).toHaveBeenCalledWith(
    expect.stringMatching(/\/auth\/login$/),
    expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ username: 'demo01', password: ' fixture-password ' }),
    }),
  )
  expect(router.currentRoute.value.path).toBe('/chat')
  wrapper.unmount()
})

test('按 Retry-After 禁用提交，解锁时不自动请求', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  const fetchLogin = vi.fn().mockResolvedValue(Response.json(
    { code: 'ACCOUNT_LOCKED', message: '请稍后再试' },
    { status: 429, headers: { 'Retry-After': '2' } },
  ))
  vi.stubGlobal('fetch', fetchLogin)
  const { wrapper } = await openLogin()
  await wrapper.get('#login-username').setValue('demo01')
  await wrapper.get('#login-password').setValue('fixture-password')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(wrapper.get('[role="status"]').text()).toContain('2 秒后')
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get<HTMLInputElement>('#login-password').element.value).toBe('')
  await wrapper.get('form').trigger('submit')
  await vi.advanceTimersByTimeAsync(2000)

  expect(wrapper.find('[role="status"]').exists()).toBe(false)
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
  expect(fetchLogin).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

test('网络结果未知时，用户重新提交同账号沿用该次登录标识', async () => {
  const rejectedLogin = () => Response.json(
    { code: 'INVALID_CREDENTIALS', message: '账号或密码有误' }, { status: 401 },
  )
  const fetchLogin = vi.fn()
    .mockRejectedValueOnce(new TypeError('network unavailable'))
    .mockImplementation(async () => rejectedLogin())
  vi.stubGlobal('fetch', fetchLogin)
  const { wrapper } = await openLogin()
  await wrapper.get('#login-username').setValue('demo01')
  for (let index = 0; index < 3; index += 1) {
    await wrapper.get('#login-password').setValue('fixture-password')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
  }

  const attempts = fetchLogin.mock.calls.map((call) =>
    (call[1].headers as Headers).get('X-Login-Attempt-Id'),
  )
  expect(attempts).toHaveLength(3)
  expect(attempts[0]).toMatch(/^[0-9a-f-]{36}$/)
  expect(attempts[1]).toBe(attempts[0])
  expect(attempts[2]).not.toBe(attempts[0])
  wrapper.unmount()
})
