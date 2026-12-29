import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import UserLayout from '@/layouts/UserLayout.vue'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function mountUserLayout(role: 'user' | 'admin') {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.setSession({
    accessToken: 'fixture-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: {
      id: role === 'admin' ? '2' : '1',
      username: role === 'admin' ? 'admin' : 'demo01',
      nickname: role === 'admin' ? '管理员' : '普通用户',
      role,
    },
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/chat',
        name: 'chat',
        component: { template: '<div>chat</div>' },
        meta: { title: '智能咨询' },
      },
      {
        path: '/profile',
        name: 'profile',
        component: { template: '<div>profile</div>' },
        meta: { title: '个人中心' },
      },
      {
        path: '/admin/docs',
        name: 'admin-docs',
        component: { template: '<div>admin</div>' },
        meta: { title: '文档工作台' },
      },
      {
        path: '/forbidden',
        name: 'forbidden',
        component: { template: '<div>forbidden</div>' },
        meta: { title: '无权限' },
      },
    ],
  })
  await router.push(role === 'admin' ? '/admin/docs' : '/chat')
  await router.isReady()
  const wrapper = mount(UserLayout, { global: { plugins: [pinia, router] } })
  return { wrapper, router }
}

test('普通用户菜单不显示运营管理入口', async () => {
  const { wrapper } = await mountUserLayout('user')
  expect(wrapper.find('.admin-entry').exists()).toBe(false)
  expect(wrapper.find('.topbar-admin').exists()).toBe(false)
  expect(wrapper.text()).toContain('学生用户')
  wrapper.unmount()
})

test('管理员菜单显示运营管理入口与管理员身份', async () => {
  const { wrapper } = await mountUserLayout('admin')
  expect(wrapper.find('.admin-entry').exists()).toBe(true)
  expect(wrapper.find('.topbar-admin').exists()).toBe(true)
  expect(wrapper.text()).toContain('管理员')
  wrapper.unmount()
})

test('个人资料入口显示未读通知徽标，清零后立即隐藏', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ items: [], page: 1, pageSize: 1, total: 3 })),
  )
  const { wrapper } = await mountUserLayout('user')
  await flushPromises()

  const badge = wrapper.find('.nav-badge')
  expect(badge.exists()).toBe(true)
  expect(badge.text()).toBe('3')
  expect(badge.attributes('aria-label')).toBe('3 条未读通知')

  const profileActivity = useProfileActivityStore()
  profileActivity.unreadTotal = 0
  await wrapper.vm.$nextTick()
  expect(wrapper.find('.nav-badge').exists()).toBe(false)
  wrapper.unmount()
})
