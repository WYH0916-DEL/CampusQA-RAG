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

test('管理端重试探测复用幂等键，刷新后按后端字段显示健康状态', async () => {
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
  const attempts: Array<{ key: string | null; ifMatch: string | null; body?: BodyInit | null }> = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === 'GET') return Response.json({ items: [fixtures] })
    expect(url).toMatch(/\/admin\/model-routes\/12\/test$/)
    const headers = new Headers(options.headers)
    attempts.push({
      key: headers.get('Idempotency-Key'),
      ifMatch: headers.get('If-Match'),
      body: options.body,
    })
    if (attempts.length === 1) return Response.json({ code: 'UNAVAILABLE' }, { status: 503 })
    fixtures.healthStatus = 'healthy'
    return Response.json({
      healthy: true, latencyMs: 19, checkedAt: '2026-12-23T10:00:00+08:00', errorCode: null,
    })
  }))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [pinia] } })
  try {
    await flushPromises()
    const healthChip = () => wrapper.get('tbody tr').findAll('.chip').at(-1)?.text()
    expect(healthChip()).toBe('探测未通过')
    expect(wrapper.get('tbody tr').text()).toContain('修订号 2')
    for (let index = 0; index < 2; index += 1) {
      const testButton = wrapper.findAll('button').find((button) => button.text().includes('测试连通'))
      expect(testButton).toBeDefined()
      await testButton?.trigger('click')
      await flushPromises()
    }
    expect(attempts).toHaveLength(2)
    expect(attempts[0]?.key).toMatch(/^[0-9a-f-]{36}$/)
    expect(attempts[1]).toEqual(attempts[0])
    expect(attempts[0]).toMatchObject({ ifMatch: null, body: '{}' })
    expect(healthChip()).toBe('健康')
    expect(wrapper.get('tbody tr').text()).toContain('修订号 2')
    expect(wrapper.get('tbody tr').text()).not.toContain('修订号 3')
    // 列表响应不返回 latencyMs/checkedAt，界面不得显示探测明细或空值占位。
    expect(wrapper.text()).not.toContain('19 ms')
    expect(wrapper.text()).not.toContain('undefined')
    expect(wrapper.text()).not.toContain('null')
  } finally {
    wrapper.unmount()
  }
})

test('按后端字段显示启用、优先级、健康状态与修订号，主路由不取表内首条启用路由', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({
    items: [
      {
        id: '23', name: '待探测备用', provider: 'openai-compatible', modelName: 'pending-model',
        apiKeyRef: 'KEY_C', baseUrl: 'https://c.example/v1', priority: 30, enabled: true,
        healthStatus: null, revision: 3,
      },
      {
        id: '21', name: '表内备用甲', provider: 'openai-compatible', modelName: 'backup-a',
        apiKeyRef: 'KEY_A', baseUrl: 'https://a.example/v1', priority: 20, enabled: true,
        healthStatus: 'healthy', revision: 4,
      },
      {
        id: '22', name: '表内备用乙', provider: 'openai-compatible', modelName: 'backup-b',
        apiKeyRef: 'KEY_B', baseUrl: 'https://b.example/v1', priority: 40, enabled: false,
        healthStatus: 'unhealthy', revision: 2,
      },
      {
        id: '24', name: '字段缺失备用', provider: 'openai-compatible', modelName: 'missing-model',
        apiKeyRef: 'KEY_D', baseUrl: 'https://d.example/v1', priority: 50, enabled: true,
        revision: null,
      },
    ],
  })))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [createPinia()] } })
  try {
    await flushPromises()
    const rows = wrapper.findAll('tbody tr')
    expect(rows.map((row) => row.get('strong').text())).toEqual([
      '表内备用甲', '待探测备用', '表内备用乙', '字段缺失备用',
    ])
    const rowFor = (name: string) => {
      const row = rows.find((item) => item.get('strong').text() === name)
      if (!row) throw new Error(`未找到路由行：${name}`)
      return row
    }
    const chipsFor = (name: string) => rowFor(name).findAll('.chip').map((chip) => chip.text())

    expect(rowFor('表内备用甲').get('.mr-priority').text()).toBe('20')
    expect(rowFor('表内备用甲').text()).toContain('backup-a')
    expect(rowFor('表内备用甲').text()).toContain('KEY_A')
    expect(rowFor('表内备用甲').text()).toContain('修订号 4')
    expect(chipsFor('表内备用甲')).toEqual(['已启用', '健康'])

    expect(rowFor('待探测备用').get('.mr-priority').text()).toBe('30')
    expect(rowFor('待探测备用').text()).toContain('修订号 3')
    expect(chipsFor('待探测备用')).toEqual(['已启用', '未探测'])

    expect(rowFor('表内备用乙').get('.mr-priority').text()).toBe('40')
    expect(rowFor('表内备用乙').text()).toContain('修订号 2')
    expect(chipsFor('表内备用乙')).toEqual(['已停用', '探测未通过'])

    expect(rowFor('字段缺失备用').get('.mr-priority').text()).toBe('50')
    expect(rowFor('字段缺失备用').text()).toContain('修订号 待返回')
    expect(chipsFor('字段缺失备用')).toEqual(['已启用', '未探测'])

    expect(wrapper.get('[data-testid="stat-total"]').text()).toContain('4')
    expect(wrapper.get('[data-testid="stat-enabled"]').text()).toContain('3')
    expect(wrapper.get('[data-testid="stat-healthy"]').text()).toContain('1')

    // 环境变量主路由不在表内：标题说明配置来源，不得把首条已启用备用显示为当前主路由。
    const primary = wrapper.get('[data-testid="primary-route"]')
    expect(primary.text()).toContain('主路由')
    expect(primary.text()).toContain('环境变量')
    expect(primary.text()).toContain('不在表内')
    for (const name of ['表内备用甲', '待探测备用', '表内备用乙', '字段缺失备用']) {
      expect(primary.text()).not.toContain(name)
    }
    expect(wrapper.text()).not.toContain('当前主路由')
    expect(wrapper.text()).not.toContain('undefined')
    expect(wrapper.text()).not.toContain('NaN')
    expect(wrapper.text()).not.toContain('null')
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

function seedAdmin(pinia: ReturnType<typeof createPinia>): void {
  useAuthStore(pinia).setSession({
    accessToken: 'admin-fixture',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '7', username: 'admin', nickname: '管理员', role: 'admin' },
  })
}

function routeItem(revision: string | null = '2') {
  return {
    id: '31', name: '备用甲', provider: 'openai-compatible', modelName: 'model-a',
    apiKeyRef: 'ROUTE_KEY', baseUrl: 'https://example.com/v1', priority: 20,
    enabled: false, healthStatus: 'unknown', revision,
  }
}

test('G4-UI 权限/版本守卫：缺失 revision 的路由禁用编辑与启停，绝不发出缺少 If-Match 的请求', async () => {
  const pinia = createPinia()
  seedAdmin(pinia)
  const patchCalls: unknown[] = []
  vi.stubGlobal('fetch', vi.fn(async (_url: string, options: RequestInit) => {
    if ((options?.method ?? 'GET') === 'PATCH') patchCalls.push(options.body)
    return Response.json({ items: [routeItem(null)] })
  }))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [pinia] } })
  try {
    await flushPromises()
    const editBtn = wrapper.findAll('tbody button').find((b) => b.text().includes('编辑'))
    const toggleBtn = wrapper.findAll('tbody button').find((b) => b.text().includes('启用'))
    expect(editBtn?.attributes('disabled')).toBeDefined()
    expect(toggleBtn?.attributes('disabled')).toBeDefined()
    expect(patchCalls).toHaveLength(0)
  } finally {
    wrapper.unmount()
  }
})

test('G4-UI 409 冲突：编辑保留输入并同步最新 revision（不自动重发），人工再保存用新 If-Match 成功', async () => {
  const pinia = createPinia()
  seedAdmin(pinia)
  const patches: Array<{ body: Record<string, unknown>; ifMatch: string | null }> = []
  let currentRevision = '2'
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    const method = options?.method ?? 'GET'
    const headers = new Headers(options?.headers)
    if (method === 'GET') return Response.json({ items: [routeItem(currentRevision)] })
    if (method === 'PATCH' && url.includes('/admin/model-routes/31')) {
      patches.push({ body: JSON.parse(String(options?.body)), ifMatch: headers.get('If-Match') })
      if (patches.length === 1) {
        currentRevision = '3'
        return Response.json({ code: 'REVISION_CONFLICT', message: '版本冲突' }, { status: 409 })
      }
      currentRevision = '4'
      return Response.json(routeItem('4'))
    }
    throw new Error(`unexpected ${method} ${url}`)
  }))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [pinia] } })
  try {
    await flushPromises()
    await wrapper.findAll('tbody button').find((b) => b.text().includes('编辑'))?.trigger('click')
    await flushPromises()
    const nameInput = wrapper.get('[role="dialog"]').findAll('input')[0]
    await nameInput.setValue('我修改后的名称')
    const saveBtn = () => wrapper.get('[role="dialog"]').findAll('button').find((b) => b.text().includes('保存路由'))!

    await saveBtn().trigger('click')
    await flushPromises()
    // 409 后不自动重发、不关闭弹窗，用户输入保留，最新 revision 已同步为 3。
    expect(patches).toHaveLength(1)
    expect(patches[0]?.ifMatch).toBe('2')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect((nameInput.element as HTMLInputElement).value).toBe('我修改后的名称')

    await saveBtn().trigger('click')
    await flushPromises()
    expect(patches).toHaveLength(2)
    expect(patches[1]?.ifMatch).toBe('3')
    expect(patches[1]?.body.name).toBe('我修改后的名称')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('G4-UI 启停 409 时刷新最新列表状态且不重复提交旧请求', async () => {
  const pinia = createPinia()
  seedAdmin(pinia)
  let enabled = false
  let patchCount = 0
  vi.stubGlobal('fetch', vi.fn(async (_url: string, options: RequestInit) => {
    const method = options?.method ?? 'GET'
    if (method === 'GET') return Response.json({ items: [{ ...routeItem('5'), enabled }] })
    if (method === 'PATCH') {
      patchCount += 1
      enabled = true
      return Response.json({ code: 'REVISION_CONFLICT', message: '版本冲突' }, { status: 409 })
    }
    throw new Error(`unexpected ${method}`)
  }))
  const wrapper = mount(AdminModelRoutesView, { global: { plugins: [pinia] } })
  try {
    await flushPromises()
    const toggleBtn = () => wrapper.findAll('tbody button').find((b) => b.text().includes('启用'))!
    await toggleBtn().trigger('click')
    await flushPromises()
    expect(patchCount).toBe(1)
    // 列表已重载为服务端最新 enabled=true 状态。
    expect(wrapper.findAll('tbody button').some((b) => b.text().trim() === '停用')).toBe(true)
  } finally {
    wrapper.unmount()
  }
})
