import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

// 守卫测试只断言重定向目标与参数，替换懒加载视图模块为轻量桩组件，
// 避免 17 个 jsdom worker 并发时加载真实重型视图模块导致 5s 冷加载超时；路由表与守卫逻辑完全真实。
vi.mock('@/views/ForbiddenView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/LoginView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/admin/AdminDocsView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/user/HistoryView.vue', () => ({ default: { template: '<div />' } }))

afterEach(() => {
  clearStoredAuth()
  vi.resetModules()
})

test.each([
  '/admin/docs',
  '/admin/docs/101',
  '/admin/model-routes',
  '/admin/experiments',
])('普通用户直达 %s 在渲染前被守卫重定向到 forbidden', async (path) => {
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
  await router.push(path)
  expect(router.currentRoute.value.name).toBe('forbidden')
  expect(router.currentRoute.value.query.from).toBe(path)
  expect(router.currentRoute.value.path).toBe('/forbidden')
}, 15000)

test('未登录访问受保护路由携带 next 跳转登录页', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const { default: router } = await import('@/router')
  await router.push('/history')
  expect(router.currentRoute.value.name).toBe('login')
  expect(router.currentRoute.value.query.next).toBe('/history')
}, 15000)
