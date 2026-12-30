import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { defineComponent, h } from 'vue'

import { ApiError, apiGet } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import ErrorNotice from '@/components/ErrorNotice.vue'
import LoadingState from '@/components/LoadingState.vue'
import { useApiData, type ApiViewState } from '@/composables/useApiData'

afterEach(() => vi.unstubAllGlobals())

function makeState(overrides: Partial<ApiViewState> = {}): ApiViewState {
  return {
    loading: false,
    error: null,
    errorCode: null,
    notImplemented: false,
    requestId: null,
    status: null,
    rawError: null,
    ...overrides,
  }
}

test('错误态统一由 ErrorNotice 渲染，503 可重试并透传 requestId 与 code', async () => {
  const error = new ApiError(503, 'UNAVAILABLE', '服务暂不可用', 'req-503')
  const wrapper = mount(ApiState, {
    props: {
      state: makeState({
        error: '服务暂不可用',
        errorCode: 'UNAVAILABLE',
        requestId: 'req-503',
        status: 503,
        rawError: error,
      }),
      apiIds: ['API-001'],
    },
  })
  expect(wrapper.findComponent(ErrorNotice).exists()).toBe(true)
  const alert = wrapper.get('[role="alert"]')
  expect(alert.text()).toContain('requestId: req-503')
  expect(alert.text()).toContain('code: UNAVAILABLE')
  await wrapper.get('button').trigger('click')
  expect(wrapper.emitted('retry')).toHaveLength(1)
})

test('HTTP 成功响应的 JSON 无法解析时可重试并恢复数据加载', async () => {
  const fetchData = vi.fn()
    .mockResolvedValueOnce(new Response('{invalid', { headers: { 'X-Request-Id': 'req-json' } }))
    .mockResolvedValueOnce(Response.json({ name: '已加载' }))
  vi.stubGlobal('fetch', fetchData)
  const wrapper = mount(defineComponent({
    setup() {
      const { data, state, reload } = useApiData(() => apiGet<{ name: string }>('/topics', { auth: false }))
      return () => h(ApiState, { state, apiIds: ['API-001'], onRetry: reload }, () => data.value?.name)
    },
  }))
  await flushPromises()

  const alert = wrapper.get('[role="alert"]')
  expect(alert.text()).toContain('服务响应格式异常，请稍后重试。')
  expect(alert.text()).toContain('code: INVALID_RESPONSE_JSON')
  expect(alert.text()).toContain('requestId: req-json')
  expect(alert.text()).not.toContain('{invalid')
  await alert.get('button').trigger('click')
  await flushPromises()

  expect(fetchData).toHaveBeenCalledTimes(2)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.text()).toBe('已加载')
})

test('422 字段错误经 ErrorNotice 展示字段级 details 且不显示重试按钮', () => {
  const error = new ApiError(422, 'VALIDATION_ERROR', '请求参数校验失败', 'req-422', [
    { loc: ['query', 'pageSize'], msg: '页码大小必须不超过 100' },
  ])
  const wrapper = mount(ApiState, {
    props: {
      state: makeState({
        error: '请求参数校验失败',
        errorCode: 'VALIDATION_ERROR',
        requestId: 'req-422',
        status: 422,
        rawError: error,
      }),
      apiIds: ['API-016'],
    },
  })
  const text = wrapper.text()
  expect(text).toContain('页码大小必须不超过 100')
  expect(text).toContain('code: VALIDATION_ERROR')
  expect(wrapper.find('button').exists()).toBe(false)
})

test('401 AUTH_EXPIRED 显示重新登录并触发 relogin 与全局过期事件', async () => {
  const listener = vi.fn()
  globalThis.addEventListener('campusqa:unauthorized', listener)
  const error = new ApiError(401, 'AUTH_EXPIRED', '登录状态已失效', 'req-401')
  const wrapper = mount(ApiState, {
    props: {
      state: makeState({
        error: '登录状态已失效',
        errorCode: 'AUTH_EXPIRED',
        requestId: 'req-401',
        status: 401,
        rawError: error,
      }),
      apiIds: ['API-019'],
    },
  })
  const button = wrapper.get('button')
  expect(button.text()).toBe('重新登录')
  await button.trigger('click')
  expect(wrapper.emitted('relogin')).toHaveLength(1)
  expect(listener).toHaveBeenCalledTimes(1)
  globalThis.removeEventListener('campusqa:unauthorized', listener)
})

test('501 只展示可操作的重试提示，不展示接口清单', async () => {
  const loading = mount(ApiState, {
    props: { state: makeState({ loading: true }), apiIds: ['API-001'] },
  })
  expect(loading.findComponent(LoadingState).exists()).toBe(true)
  expect(loading.findComponent(ErrorNotice).exists()).toBe(false)

  const todo = mount(ApiState, {
    props: {
      state: makeState({ notImplemented: true }),
      apiIds: ['API-016'],
      hint: '暂时打不开收藏夹。',
    },
  })
  expect(todo.text()).toContain('暂时打不开收藏夹。')
  expect(todo.text()).not.toContain('API-016')
  await todo.get('button').trigger('click')
  expect(todo.emitted('retry')).toHaveLength(1)
})
