import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'

import { ApiError } from '@/api/http'
import ErrorNotice from '@/components/ErrorNotice.vue'

test('403 展示无权限标题与请求号且不显示重试/登录按钮', () => {
  const wrapper = mount(ErrorNotice, {
    props: {
      error: new ApiError(403, 'FORBIDDEN', '需要管理员权限', 'req-forbidden'),
      action: '进入管理端',
    },
  })
  expect(wrapper.get('[role="alert"]').text()).toContain('没有操作权限')
  expect(wrapper.text()).toContain('requestId: req-forbidden')
  expect(wrapper.get('details').attributes('open')).toBeUndefined()
  expect(wrapper.get('summary').text()).toBe('技术详情')
  expect(wrapper.find('button').exists()).toBe(false)
})

test('503 可重试，点击重试触发 retry 事件', async () => {
  const wrapper = mount(ErrorNotice, {
    props: { error: new ApiError(503, 'UNAVAILABLE', '不可用', 'req-503') },
  })
  const button = wrapper.get('button')
  expect(button.text()).toContain('重试')
  await button.trigger('click')
  expect(wrapper.emitted('retry')).toHaveLength(1)
})

test('401 AUTH_EXPIRED 提供重新登录动作且保留输入提示', async () => {
  const wrapper = mount(ErrorNotice, {
    props: { error: new ApiError(401, 'AUTH_EXPIRED', '登录已过期') },
  })
  expect(wrapper.text()).toContain('草稿会为你保留')
  const button = wrapper.get('button')
  expect(button.text()).toBe('重新登录')
  await button.trigger('click')
  expect(wrapper.emitted('relogin')).toHaveLength(1)
  expect(wrapper.emitted('retry')).toBeUndefined()
})

test('422 展示字段级 issues 与 code，不显示重试按钮', () => {
  const wrapper = mount(ErrorNotice, {
    props: {
      error: new ApiError(422, 'VALIDATION_ERROR', '请求参数校验失败', 'req-422', [
        { loc: ['body', 'nickname'], msg: '昵称长度需为 2～20 字' },
      ]),
    },
  })
  const text = wrapper.text()
  expect(text).toContain('请求内容有误')
  expect(text).toContain('nickname')
  expect(text).toContain('昵称长度需为 2～20 字')
  expect(text).toContain('code: VALIDATION_ERROR')
  expect(wrapper.find('button').exists()).toBe(false)
})

test('501 TODO 展示信息态提示', () => {
  const wrapper = mount(ErrorNotice, {
    props: {
      error: new ApiError(501, 'NOT_IMPLEMENTED', 'API 未实现'),
      action: '读取主题',
    },
  })
  expect(wrapper.text()).toContain('功能尚未开放')
  expect(wrapper.text()).toContain('「读取主题」的后端接口尚未实现')
  expect(wrapper.find('button').exists()).toBe(false)
})

test('普通 Error 不回显内部报错文本，仅展示统一兜底文案', () => {
  const wrapper = mount(ErrorNotice, {
    props: { error: new Error('ECONNRESET at internal socket'), action: '读取列表' },
  })
  expect(wrapper.text()).toContain('「读取列表」失败。')
  expect(wrapper.text()).not.toContain('重试')
  expect(wrapper.text()).not.toContain('ECONNRESET')
  expect(wrapper.find('button').exists()).toBe(false)
})
