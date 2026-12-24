import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { expect, test } from 'vitest'

import { ApiError } from '@/api/http'
import { useApiData, type ApiViewState } from '@/composables/useApiData'

test('useApiData 保留原始 ApiError 供统一错误组件读取 details/code', async () => {
  const error = new ApiError(422, 'VALIDATION_ERROR', '请求参数校验失败', 'req-422', [
    { loc: ['body', 'title'], msg: '标题不能为空' },
  ])
  const wrapper = mount(
    defineComponent({
      setup() {
        const { state, reload } = useApiData(
          async () => {
            throw error
          },
          { immediate: false },
        )
        return { state, reload }
      },
      template: '<div />',
    }),
  )
  const vm = wrapper.vm as unknown as {
    state: ApiViewState
    reload: () => Promise<void>
  }
  await vm.reload()
  expect(vm.state.rawError).toBe(error)
  expect(vm.state.status).toBe(422)
  expect(vm.state.errorCode).toBe('VALIDATION_ERROR')
  expect(vm.state.requestId).toBe('req-422')
  expect(vm.state.error).toBe('请检查填写内容后重试。')
})
