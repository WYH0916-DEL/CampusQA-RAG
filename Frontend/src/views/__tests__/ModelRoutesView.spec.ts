import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'

import { clearStoredAuth } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import AdminModelRoutesView from '@/views/admin/AdminModelRoutesView.vue'

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
})

test('管理端重试探测复用幂等键和起始版本，完成后刷新版本', async () => {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'isolated-ui-fixture',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '3', username: 'admin', nickname: '测试管理员', role: 'admin' },
  })
  const fixtures = {
    id: '12', name: '测试备用', provider: 'openai-compatible', modelName: 'fixture-model',
    apiKeyRef: 'FIXTURE_KEY', baseUrl: 'https://example.com/v1', priority: 10,
    enabled: true, healthStatus: 'unhealthy', revision: 2,
  }
  const attempts: Array<{ key: string | null; revision: string | null; body?: BodyInit | null }> = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === 'GET') return Response.json({ items: [fixtures] })
    expect(url).toMatch(/\/admin\/model-routes\/12\/test$/)
    const headers = new Headers(options.headers)
    attempts.push({
      key: headers.get('Idempotency-Key'),
      revision: headers.get('If-Match'),
      body: options.body,
    })
    if (attempts.length === 1) return Response.json({ code: 'UNAVAILABLE' }, { status: 503 })
    fixtures.revision = 3
    fixtures.healthStatus = 'healthy'
    return Response.json({
      healthy: true, latencyMs: 19, checkedAt: '2026-12-23T10:00:00+08:00', errorCode: null,
    })
  }))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [pinia] } })
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('探测未通过')
    for (let index = 0; index < 2; index += 1) {
      const testButton = wrapper.findAll('button').find((button) => button.text().includes('测试连通'))
      expect(testButton).toBeDefined()
      await testButton?.trigger('click')
      await flushPromises()
    }
    expect(attempts).toHaveLength(2)
    expect(attempts[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(attempts[1]).toEqual(attempts[0])
    expect(attempts[0]).toMatchObject({ revision: '2', body: '{}' })
    expect(wrapper.text()).toContain('修订号 3')
    expect(wrapper.text()).toContain('19 ms')
  } finally {
    wrapper.unmount()
  }
})

test('路由编辑窗口约束键盘焦点，Escape 关闭后恢复焦点', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => Response.json({ items: [] })))
  const wrapper = mount(AdminModelRoutesView, { attachTo: document.body, global: { plugins: [createPinia()] } })
  try {
    const open = wrapper.findAll('button').find((button) => button.text().includes('登记路由'))
    if (!open) throw new Error('找不到路由登记入口')
    open.element.focus()
    await open.trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(document.activeElement).toBe(dialog.get('input').element)
    const buttons = dialog.findAll('button')
    buttons.at(-1)?.element.focus()
    await dialog.trigger('keydown', { key: 'Tab' })
    expect(document.activeElement).toBe(buttons[0]?.element)
    await dialog.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(document.activeElement).toBe(open.element)
  } finally {
    wrapper.unmount()
  }
})
