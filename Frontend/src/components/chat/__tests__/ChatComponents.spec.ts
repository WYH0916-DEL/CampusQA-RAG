import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import { nextTick } from 'vue'

import { ApiError } from '@/api/http'
import EmptyState from '@/components/chat/EmptyState.vue'
import EvidenceDrawer from '@/components/chat/EvidenceDrawer.vue'
import QuestionRecommendations from '@/components/chat/QuestionRecommendations.vue'
import TopicSelector from '@/components/chat/TopicSelector.vue'
import type { Citation, RecommendedQuestion, TopicOption } from '@/types/domain'

const TOPICS: TopicOption[] = [
  { id: '1', name: '教务', sortOrder: 10 },
  { id: '2', name: '学工', sortOrder: 20 },
]

const ITEMS: RecommendedQuestion[] = [
  { id: 'q1', question: '如何办理缓考？', topicId: '1', source: 'hot' },
  { id: 'q2', question: '奖学金什么时候评审？', topicId: '2', source: 'preset' },
]

test('TopicSelector 按 modelValue 标记选中并发出选择事件', async () => {
  const wrapper = mount(TopicSelector, {
    props: { topics: TOPICS, modelValue: null },
  })
  const buttons = wrapper.findAll('button')
  expect(buttons.map((item) => item.text())).toEqual(['全部主题', '教务', '学工'])
  expect(buttons[0]?.attributes('aria-pressed')).toBe('true')
  expect(buttons[1]?.attributes('aria-pressed')).toBe('false')

  await buttons[1]?.trigger('click')
  expect(wrapper.emitted('update:modelValue')).toEqual([['1']])

  await wrapper.setProps({ modelValue: '1' })
  expect(wrapper.findAll('button')[1]?.attributes('aria-pressed')).toBe('true')
  expect(wrapper.findAll('button')[0]?.attributes('aria-pressed')).toBe('false')
})

test('TopicSelector 禁用时不发出更新', async () => {
  const wrapper = mount(TopicSelector, {
    props: { topics: TOPICS, modelValue: '1', disabled: true },
  })
  await wrapper.findAll('button')[2]?.trigger('click')
  expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  expect(wrapper.findAll('button').every((item) => item.attributes('disabled') !== undefined)).toBe(true)
})

test('QuestionRecommendations 展示来源/主题名并触发 select', async () => {
  const wrapper = mount(QuestionRecommendations, {
    props: { title: '热门问题', items: ITEMS, topics: TOPICS, selectedId: 'q1' },
  })
  const items = wrapper.findAll('.question-item')
  expect(items).toHaveLength(2)
  expect(items[0]?.text()).toContain('热门')
  expect(items[0]?.text()).toContain('教务')
  expect(items[0]?.attributes('aria-current')).toBe('true')
  expect(items[1]?.text()).toContain('预置')

  await items[1]?.trigger('click')
  expect(wrapper.emitted('select')).toEqual([[ITEMS[1]]])
})

test('QuestionRecommendations 处理加载、空状态与错误重试', async () => {
  const loading = mount(QuestionRecommendations, {
    props: { title: '热门问题', items: [], loading: true },
  })
  expect(loading.find('[role="status"]').text()).toContain('正在加载热门问题')
  expect(loading.findAll('.question-skeleton')).toHaveLength(3)

  const empty = mount(QuestionRecommendations, {
    props: { title: '热门问题', items: [], emptyTitle: '暂无热榜', emptyDescription: '稍后再试' },
  })
  expect(empty.text()).toContain('暂无热榜')
  expect(empty.text()).toContain('稍后再试')

  const failed = mount(QuestionRecommendations, {
    props: {
      title: '热门问题',
      items: [],
      error: new ApiError(503, 'UNAVAILABLE', '服务暂不可用'),
    },
  })
  expect(failed.text()).toContain('暂时无法加载热门问题')
  expect(failed.text()).toContain('服务暂不可用')
  await failed.get('button').trigger('click')
  expect(failed.emitted('retry')).toHaveLength(1)
})

test('QuestionRecommendations 普通 Error 无 status 时默认允许重试', async () => {
  const failed = mount(QuestionRecommendations, {
    props: { title: '热门问题', items: [], error: new Error('network down') },
  })
  expect(failed.text()).toContain('network down')
  const button = failed.get('button')
  expect(button.text()).toContain('重试')
  await button.trigger('click')
  expect(failed.emitted('retry')).toHaveLength(1)
})

test('EmptyState 展示标题说明与可选操作', async () => {
  const wrapper = mount(EmptyState, {
    props: { title: '还没有会话', description: '提交第一个问题开始咨询', actionLabel: '开始提问' },
  })
  expect(wrapper.text()).toContain('还没有会话')
  expect(wrapper.text()).toContain('提交第一个问题开始咨询')
  await wrapper.get('button').trigger('click')
  expect(wrapper.emitted('action')).toHaveLength(1)

  const plain = mount(EmptyState, { props: { title: '空' } })
  expect(plain.find('button').exists()).toBe(false)
})

const CITATION: Citation = {
  rank: 1,
  citationId: 'c-1',
  documentId: 'd-1',
  chunkId: 'chunk-1',
  versionNo: 2,
  docTitle: '本科生缓考管理办法',
  section: '第三章 申请流程',
  page: 2,
  pageEnd: 3,
  score: 0.86,
  excerpt: '学生应在考试前提交缓考申请。',
}

test('EvidenceDrawer 展示引用证据并支持关闭/焦点恢复', async () => {
  const trigger = document.createElement('button')
  trigger.textContent = '打开引用'
  document.body.append(trigger)
  trigger.focus()

  const wrapper = mount(EvidenceDrawer, {
    props: { open: false, citation: CITATION },
    attachTo: document.body,
  })
  expect(wrapper.find('[role="dialog"]').exists()).toBe(false)

  await wrapper.setProps({ open: true })
  await nextTick()
  const dialog = wrapper.get('[role="dialog"]')
  expect(dialog.attributes('aria-modal')).toBe('true')
  expect(wrapper.text()).toContain('本科生缓考管理办法')
  expect(wrapper.text()).toContain('第三章 申请流程')
  expect(wrapper.text()).toContain('第 2–3 页')
  expect(wrapper.text()).toContain('第 2 版')
  expect(wrapper.text()).toContain('0.86')
  expect(wrapper.text()).toContain('学生应在考试前提交缓考申请。')
  expect(document.activeElement).toBe(wrapper.get('[aria-label="关闭证据抽屉"]').element)

  await wrapper.get('[aria-label="关闭证据抽屉"]').trigger('click')
  expect(wrapper.emitted('close')).toHaveLength(1)

  await wrapper.setProps({ open: false })
  await nextTick()
  expect(document.activeElement).toBe(trigger)

  trigger.remove()
  wrapper.unmount()
})

test('EvidenceDrawer 清理片段开头孤立的 PDF 页码并保留正文换行', async () => {
  const wrapper = mount(EvidenceDrawer, {
    props: {
      open: true,
      citation: { ...CITATION, excerpt: '00\n图书馆开放时间\n周一至周五 08:00–22:00' },
    },
  })

  const excerpt = wrapper.get('.evidence-drawer__excerpt')
  expect(excerpt.text()).toBe('图书馆开放时间\n周一至周五 08:00–22:00')
  expect(excerpt.text()).not.toMatch(/^00/)
})

test('EvidenceDrawer 初始打开时接管焦点、循环 Tab 并在关闭或卸载时恢复焦点', async () => {
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()

  const wrapper = mount(EvidenceDrawer, {
    props: { open: true, citation: CITATION },
    attachTo: document.body,
  })
  const closeButton = wrapper.get('[aria-label="关闭证据抽屉"]').element
  const previewButton = wrapper.get('.evidence-drawer__actions button').element
  const pressKey = (key: string, shiftKey = false) =>
    !window.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey, cancelable: true }))

  let restoredFocus: Element | null = null
  try {
    await nextTick()
    expect(document.activeElement).toBe(closeButton)
    expect(pressKey('Tab', true)).toBe(true)
    expect(document.activeElement).toBe(previewButton)
    expect(pressKey('Tab')).toBe(true)
    expect(document.activeElement).toBe(closeButton)

    trigger.focus()
    expect(pressKey('Tab')).toBe(true)
    expect(document.activeElement).toBe(closeButton)
    trigger.focus()
    expect(pressKey('Tab', true)).toBe(true)
    expect(document.activeElement).toBe(previewButton)

    expect(pressKey('Escape')).toBe(true)
    expect(wrapper.emitted('close')).toHaveLength(1)
    await wrapper.setProps({ open: false })
    expect(document.activeElement).toBe(trigger)

    await wrapper.setProps({ open: true })
    await nextTick()
    expect(document.activeElement).toBe(wrapper.get('[aria-label="关闭证据抽屉"]').element)
  } finally {
    wrapper.unmount()
    restoredFocus = document.activeElement
    trigger.remove()
  }
  expect(restoredFocus).toBe(trigger)
})

test('EvidenceDrawer 无页码/片段时降级展示，Esc 关闭，空引用显示空态', async () => {
  const wrapper = mount(EvidenceDrawer, {
    props: {
      open: true,
      citation: { ...CITATION, page: null, pageEnd: null, excerpt: null, score: null, section: null },
    },
    attachTo: document.body,
  })
  await nextTick()
  expect(wrapper.text()).not.toContain('页码')
  expect(wrapper.text()).not.toContain('章节')
  expect(wrapper.text()).not.toContain('相关度')
  expect(wrapper.text()).toContain('原文快照未包含片段')
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  expect(wrapper.emitted('close')?.length).toBeGreaterThanOrEqual(1)

  await wrapper.setProps({ citation: null })
  expect(wrapper.text()).toContain('当前没有可查看的引用证据')
  wrapper.unmount()
})

test('EvidenceDrawer 展示政策适用信息并在有可靠页码时发出带版本的 preview 事件', async () => {
  const wrapper = mount(EvidenceDrawer, {
    props: {
      open: true,
      citation: CITATION,
      policy: {
        department: '教务处',
        audiences: ['本科生', '研究生'],
        validFrom: '2026-09-01',
        validTo: '2027-08-31',
      },
    },
    attachTo: document.body,
  })
  await nextTick()
  const text = wrapper.text()
  expect(text).toContain('政策适用')
  expect(text).toContain('教务处')
  expect(text).toContain('本科生、研究生')
  expect(text).toContain('2026-09-01 至 2027-08-31')

  const previewButton = wrapper
    .findAll('button')
    .find((button) => button.text().includes('查看原文预览'))
  expect(previewButton).toBeTruthy()
  await previewButton!.trigger('click')
  expect(wrapper.emitted('preview')).toEqual([
    [
      {
        citationId: 'c-1',
        documentId: 'd-1',
        versionNo: 2,
        page: 2,
        pageEnd: 3,
        chunkId: 'chunk-1',
      },
    ],
  ])
  wrapper.unmount()
})

test('EvidenceDrawer 区分明确不限与缺少的政策适用信息', async () => {
  const wrapper = mount(EvidenceDrawer, {
    props: {
      open: true,
      citation: CITATION,
      policy: { audiences: [], validFrom: null, validTo: null },
    },
  })

  try {
    const rows = () => wrapper.findAll('[aria-label="政策适用信息"] dl div').map((row) => row.text())
    expect(rows()).toEqual(['适用对象全部', '有效期不限'])

    await wrapper.setProps({ policy: { department: '教务处' } })
    expect(rows()).toEqual(['部门教务处'])

    await wrapper.setProps({ policy: { validFrom: '2026-09-01', validTo: null } })
    expect(rows()).toEqual(['有效期2026-09-01 至 不限'])

    await wrapper.setProps({ policy: { validFrom: null } })
    expect(wrapper.find('[aria-label="政策适用信息"]').exists()).toBe(false)

    await wrapper.setProps({ policy: {} })
    expect(wrapper.find('[aria-label="政策适用信息"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('EvidenceDrawer 旧版/历史快照提示；无政策信息不展示政策区，无页码隐藏预览跳转', async () => {
  const wrapper = mount(EvidenceDrawer, {
    props: {
      open: true,
      citation: { ...CITATION, page: null, pageEnd: null },
      stale: true,
      isHistorical: true,
      queriedAsOf: '2025-10-01',
    },
    attachTo: document.body,
  })
  await nextTick()
  const text = wrapper.text()
  expect(text).toContain('旧版或已失效快照')
  expect(text).toContain('按 2025-10-01 的历史时点查询')
  expect(text).not.toContain('政策适用')
  expect(wrapper.findAll('button').some((button) => button.text().includes('预览'))).toBe(false)
  expect(wrapper.emitted('preview')).toBeUndefined()

  await wrapper.setProps({ citation: CITATION })
  const historyPreview = wrapper
    .findAll('button')
    .find((button) => button.text().includes('查看历史版本预览'))
  expect(historyPreview).toBeTruthy()
  await historyPreview!.trigger('click')
  expect(wrapper.emitted('preview')?.[0]?.[0]).toMatchObject({
    documentId: 'd-1',
    versionNo: 2,
    page: 2,
  })
  wrapper.unmount()
})
