import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

afterEach(() => {
  clearStoredAuth()
  vi.resetModules()
})

test('普通用户访问管理端路由在渲染前被守卫重定向到 forbidden', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.setSession({
    accessToken: 'fixture-user-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '1', username: 'demo01', nickname: '普通用户', role: 'user' },
  })
  const { default: router } = await import('@/router')
  await router.push('/admin/docs')
  expect(router.currentRoute.value.name).toBe('forbidden')
  expect(router.currentRoute.value.query.from).toBe('/admin/docs')
  expect(router.currentRoute.value.path).toBe('/forbidden')
})

test('未登录访问受保护路由携带 next 跳转登录页', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const { default: router } = await import('@/router')
  await router.push('/history')
  expect(router.currentRoute.value.name).toBe('login')
  expect(router.currentRoute.value.query.next).toBe('/history')
})
