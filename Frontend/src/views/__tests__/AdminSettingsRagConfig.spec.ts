import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { RAG_CONFIG_ROWS } from '@/data/adminFixtures'
import AdminSettingsView from '../admin/AdminSettingsView.vue'

const CONFIG_URL = '/api/v1/admin/rag-configs'

function defaultSeven(): Record<string, number | boolean> {
  return Object.fromEntries(RAG_CONFIG_ROWS.map((row) => [row.key, row.defaultValue]))
}

function snapshotBody(versionNo: number, values: Record<string, number | boolean>) {
  return {
    versionNo,
    values,
    changeReason: versionNo === 1 ? '初始化默认 A07 配置快照' : '调整 TopK',
    createdBy: versionNo === 1 ? null : '9001',
    createdAt: '2026-12-24T21:00:00+08:00',
  }
}

interface FetchCall {
  url: string
  method: string
  body?: Record<string, unknown>
  headers: Record<string, string>
}

function stubConfigFetch(options?: { conflictOnce?: boolean }) {
  let currentVersion = 1
  let currentValues = defaultSeven()
  let conflictLeft = options?.conflictOnce ? 1 : 0
  const calls: FetchCall[] = []

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const headers = new Headers(init?.headers)
    const headerMap: Record<string, string> = {}
    headers.forEach((value, key) => {
      headerMap[key] = value
    })
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined
    calls.push({ url, method, body, headers: headerMap })

    if (url.includes(CONFIG_URL) && method === 'GET') {
      return Response.json(snapshotBody(currentVersion, currentValues), { status: 200 })
    }
    if (url.includes(CONFIG_URL) && method === 'PUT' && body) {
      if (conflictLeft > 0) {
        conflictLeft -= 1
        return Response.json(
          { code: 'REVISION_CONFLICT', message: '配置已被其他管理员更新', requestId: 'req-409' },
          { status: 409 },
        )
      }
      currentVersion += 1
      currentValues = body.values as Record<string, number | boolean>
      return Response.json(snapshotBody(currentVersion, currentValues), { status: 200 })
    }
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

async function mountSettings() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/admin/settings', component: AdminSettingsView }],
  })
  await router.push('/admin/settings')
  await router.isReady()
  const wrapper = mount(AdminSettingsView, {
    global: { plugins: [createPinia(), router] },
  })
  await flushPromises()
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  clearStoredAuth()
})

afterEach(() => {
  vi.unstubAllGlobals()
  clearStoredAuth()
  localStorage.clear()
  sessionStorage.clear()
})

test('API-070/071 读取 versionNo 作为 If-Match，PUT 发送完整七键与 changeReason 并刷新版本', async () => {
  const calls = stubConfigFetch()
  const wrapper = await mountSettings()
  expect(wrapper.text()).toContain('当前快照 1')

  const topKInput = wrapper.get('#cfg-topK')
  await topKInput.setValue('8')
  await wrapper.get('#cfg-change-reason').setValue('调整 TopK')
  await wrapper.get('form.cf-form').trigger('submit.prevent')
  await flushPromises()
  await flushPromises()

  const putCalls = calls.filter((c) => c.method === 'PUT')
  expect(putCalls).toHaveLength(1)
  expect(putCalls[0].headers['if-match'] ?? putCalls[0].headers['If-Match']).toBe('1')
  expect(putCalls[0].body?.changeReason).toBe('调整 TopK')
  expect(putCalls[0].body?.values).toMatchObject({ topK: 8 })
  expect(wrapper.text()).toContain('当前快照 2')
  wrapper.unmount()
})

test('本地非法 topK=0 或空白 changeReason 在发请求前拦截', async () => {
  const calls = stubConfigFetch()
  const wrapper = await mountSettings()

  await wrapper.get('#cfg-topK').setValue('0')
  await wrapper.get('form.cf-form').trigger('submit.prevent')
  await flushPromises()
  expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)

  await wrapper.get('#cfg-topK').setValue('5')
  await wrapper.get('#cfg-change-reason').setValue('   ')
  await wrapper.get('form.cf-form').trigger('submit.prevent')
  await flushPromises()
  expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)
  wrapper.unmount()
})

test('409 REVISION_CONFLICT 保留本地草稿不自动覆盖，点击填入默认值可提交默认七键', async () => {
  const calls = stubConfigFetch({ conflictOnce: true })
  const wrapper = await mountSettings()

  await wrapper.get('#cfg-topK').setValue('12')
  await wrapper.get('form.cf-form').trigger('submit.prevent')
  await flushPromises()
  await flushPromises()

  // 409 后草稿保留为 12，未被后台版本覆盖
  expect((wrapper.get('#cfg-topK').element as HTMLInputElement).value).toBe('12')
  expect(wrapper.text()).toContain('当前快照 1')

  // 填入默认值后即使草稿等于当前生效值也可提交（恢复默认必须留审计）
  await wrapper.get('#cfg-change-reason').setValue('恢复默认参数')
  const buttons = wrapper.findAll('button')
  const restoreBtn = buttons.find((b) => b.text().includes('填入默认值'))
  expect(restoreBtn).toBeTruthy()
  await restoreBtn!.trigger('click')
  await wrapper.get('form.cf-form').trigger('submit.prevent')
  await flushPromises()
  await flushPromises()

  const putCalls = calls.filter((c) => c.method === 'PUT')
  expect(putCalls).toHaveLength(2)
  expect(putCalls[1].body?.values).toEqual(defaultSeven())
  expect(putCalls[1].body?.changeReason).toBe('恢复默认参数')
  wrapper.unmount()
})
